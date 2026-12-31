"""Run the real model-stream parser with a generated GUI frame and fake input sink."""

import asyncio
import json

import pytest

from skydive_agent.agent.quick_plan import suitable
from skydive_agent.agent.runtime import _unsupported_live_click
from skydive_agent.llm.client import LLMCallResult
from skydive_agent.types import ActionResult
from test_quick_flow import make_rt

GOAL = "把显示模式改为紧凑，并将排序改成按名称"
INVALID = 'flow ["click","紧凑模式"]\n'


@pytest.mark.parametrize("raw", [
    'flow ["select","另一个选项"]', 'flow ["press","预览","未授权"]', 'flow ["click","发送消息"]',
    'flow ["click","支付"]', 'flow ["click","delete"]', 'flow ["click","下载"]',
    'flow ["click",120,100]', 'flow ["click",null]', 'flow ["click","未完', INVALID + "done",
])
def test_do_not_rescue_forbidden_or_malformed_records(raw):
    assert not _unsupported_live_click(raw)


def exercise(tmp_path, *, goal=GOAL, source="text", delegated=True, first=INVALID, retry="click 140 110\n", stale=False):
    async def run():
        rt, model, _, shot = make_rt(tmp_path, source=source)
        rt.live_delegated = delegated
        events = []
        draws = []
        actions = []

        async def stream(messages):
            events.append("plan")
            model.prompts.append(messages)
            yield [first, retry, "done\n"][len(model.prompts) - 1]

        async def reflect(messages):
            events.append("verify")
            return LLMCallResult(json.dumps({
                "task_completed": bool(actions), "should_continue": False, "next_action_plan": "",
            }))

        async def send(command, frame):
            events.append(command.verb)
            actions.append(command.raw)
            return ActionResult(command, ok=True, receipt={"status": "verified", "sent": True})

        async def capture(label, *, fresh_after):
            draws.append(label)
            if stale and label == "live_replan":
                return shot(1), False
            return await original_capture(label, fresh_after=fresh_after)

        original_capture = rt._capture_post_action_frame
        rt._capture_post_action_frame = capture
        model.stream_fast_action = stream
        model.reflect_low_thinking = reflect
        rt.executor.execute = send
        try:
            await asyncio.wait_for(rt.submit_text(goal, source=source), 3)
            return events, model.prompts, actions, draws
        finally:
            await rt.aclose()

    return asyncio.run(run())


@pytest.mark.parametrize(("source", "delegated"), [("text", True), ("voice", False)])
def test_live_unknown_click_replans_once_without_early_reflection(tmp_path, source, delegated):
    assert suitable(GOAL)
    events, prompts, actions, draws = exercise(tmp_path, source=source, delegated=delegated)
    assert events[:3] == ["plan", "plan", "click"]
    assert events[-1] == "verify" and draws.count("live_replan") == 1
    assert actions == ["click 140 110"]
    retry = json.dumps(prompts[1], ensure_ascii=False)
    assert GOAL in retry and "紧凑模式" not in retry and "flow [" not in retry


@pytest.mark.parametrize("options", [
    {"delegated": False}, {"first": 'flow ["select","未授权"]\n'}, {"stale": True},
    {"first": 'flow ["click","付款"]\n'},
])
def test_plain_text_policy_rejection_and_stale_frames_keep_normal_verifier(tmp_path, options):
    events, _, actions, _ = exercise(tmp_path, **options)
    assert events == ["plan", "verify"] and not actions


@pytest.mark.parametrize("retry", [INVALID, 'type "文本"\n', "click 999 999\n"])
def test_retry_only_allows_one_in_frame_visual_choice(tmp_path, retry):
    events, _, actions, _ = exercise(tmp_path, retry=retry)
    assert events == ["plan", "plan", "verify"] and not actions


def test_rejected_suffix_never_replays_a_dispatched_record(tmp_path):
    events, _, actions, draws = exercise(
        tmp_path, goal="选择紧凑，然后选择横向", first='flow ["select","紧凑"]\n' + INVALID,
    )
    assert events == ["plan", "flow"] and len(actions) == 1 and "live_replan" not in draws
