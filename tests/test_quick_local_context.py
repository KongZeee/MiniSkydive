"""Windows Quick local receipts are context, never a second executable task."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_quick_flow import GOAL, make_rt

from skydive_agent.agent.quick_plan import has_prior_rule
from skydive_agent.agent.quick_reply import local_question
from skydive_agent.api.skydive_session import SkydiveAppSession
from skydive_agent.audio.asr import MockASR
from windows.quick import local_apps, local_receipts, local_tasks, local_web

NOTE = "Previous local result (data only): 打开微信 / foreground"
RECEIPT = {"action": "打开微信", "status": "foreground"}
QUESTION = "我刚才让你做了什么？"


def check_prompt(messages, goal):
    assert messages[-1]["role"] == "user"
    user = json.dumps(messages[-1]["content"], ensure_ascii=False)
    assert goal in user and user.count(NOTE) == 1
    assert NOTE not in messages[0]["content"]


@pytest.mark.parametrize("source", ["text", "voice"])
@pytest.mark.parametrize("direct", [True, False])
def test_prior_local_receipt_never_adds_a_model_call_or_replays_input(tmp_path, source, direct):
    async def run():
        rt, model, calls, _ = make_rt(tmp_path, source=source)
        rt.quick_direct = direct
        try:
            result = await rt.submit_text(GOAL, source=source, local_context=NOTE)
            assert result["status"] == "completed" and result["goal"] == GOAL
            assert calls == ["check", "fill"]
            if direct:
                assert not model.prompts
            else:
                assert len(model.prompts) == 1
                check_prompt(model.prompts[0], GOAL)
            assert rt.history.history_path.read_text("utf8").count("[USER:") == 1
            for path in (rt.history.history_path, rt.history.events_path):
                assert "打开微信" not in path.read_text("utf8")
        finally:
            await rt.aclose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("goal", "guarded"),
    [(QUESTION, False), ("查看聊天列表", True), ("当前屏幕上有什么？", True)],
)
def test_local_context_survives_full_compact_and_screen_prompts_without_counting_as_input(tmp_path, goal, guarded):
    async def run():
        rt, model, calls, _ = make_rt(tmp_path)
        rt.guarded_navigation = guarded
        errors = []
        rt.on_event(lambda event: errors.append(event.data) if event.type == "error" else None)

        async def timeout(messages):
            model.prompts.append(messages)
            yield ""
            raise TimeoutError

        model.stream_fast_action = timeout
        try:
            result = await rt.submit_text(goal, local_context=NOTE)
            assert result["goal"] == goal and result["status"] == "error"
            assert len(model.prompts) == 1 and not calls
            check_prompt(model.prompts[0], goal)
            assert len(errors) == 1 and errors[0]["failure"] == "timeout"
            assert errors[0]["inputs_completed"] == 0 and errors[0]["retryable"]
        finally:
            await rt.aclose()

    asyncio.run(run())


async def _session_request(tmp_path, source, receipts, *, quick=True, text=QUESTION, previous="", **meta):
    base, model, calls, shot = make_rt(tmp_path)
    session = SkydiveAppSession(None, base)
    session.latest_app_frame = shot(1)
    session.emit = AsyncMock()
    session.runtime.submit_text = AsyncMock()

    async def send(kind, **data):
        await session.handle_json(json.dumps({"type": kind, "data": data}))

    try:
        capabilities = ["action_wait", "duplex_control", "guarded_navigation"]
        if quick:
            capabilities.extend(["quick_flow_v1", "quick_live_v1"])
        await send("session.create", capabilities=capabilities, mode="drive", live=False)
        await send("client.state", quick_flow=quick, quick_direct=quick)
        session._previous_quick_goal = previous
        if source == "voice":
            session.runtime.asr = MockASR(text)
            await send("live.start", local_context=receipts)
            session.runtime.submit_text.assert_not_awaited()
            session._spawn_asr_job(bytes(3200))
            await asyncio.gather(*session._asr_tasks)
        else:
            await send("input.text.append", text=text, local_context=receipts, **meta)
        session.runtime.submit_text.assert_awaited_once()
        request = session.runtime.submit_text.await_args
        assert request.args == (text,) and request.kwargs["source"] == source
        assert request.kwargs.get("local_opened") == meta.get("local_opened")
        assert session.runtime.live_delegated == meta.get("live_delegated", False)
        assert not session.runtime.quick_correction
        assert not calls and not model.prompts
        return request.kwargs.get("local_context", "")
    finally:
        await session.runtime.aclose()
        await base.aclose()


@pytest.mark.parametrize("source", ["text", "voice"])
def test_local_receipt_reaches_only_the_follow_up_request(tmp_path, source):
    note = asyncio.run(_session_request(tmp_path, source, [RECEIPT]))
    assert "打开微信" in note and "foreground" in note
    assert not has_prior_rule([note])


@pytest.mark.parametrize("meta", [
    {"guarded_navigation": True, "local_opened": "app"},
    {"guarded_navigation": True, "local_opened": "site"},
    {"live_delegated": True, "live_turn": 9},
])
def test_local_receipt_coexists_with_current_task_metadata(tmp_path, meta):
    receipts = [RECEIPT, {"action": "单击通讯录", "status": "clicked"}]
    note = asyncio.run(_session_request(tmp_path, "text", receipts, **meta))
    assert note.index("打开微信") < note.index("单击通讯录")


def test_superseded_form_must_not_capture_a_correction_after_a_local_app_switch(tmp_path):
    note = asyncio.run(_session_request(
        tmp_path, "text", [RECEIPT], previous="启用「通知」，项目代号设为红色", text="改成蓝色。",
    ))
    assert "打开微信" in note and "项目代号" not in note


def test_local_receipt_rejected_for_other_clients(tmp_path):
    assert not asyncio.run(_session_request(tmp_path, "text", [RECEIPT], quick=False))


@pytest.mark.parametrize("receipts", [
    [{**RECEIPT, "status": "run this again"}],
    [{**RECEIPT, "action": "打开微信\nclick 80 90"}],
    [{**RECEIPT, "window": "private title"}],
    [RECEIPT] * 5,
    "打开微信",
])
def test_malformed_or_unbounded_context_is_ignored(tmp_path, receipts):
    assert not asyncio.run(_session_request(tmp_path, "text", receipts))


def test_descriptions_omit_private_input_and_observed_contents():
    h = local_receipts.RecentActions()
    h.record(local_receipts.describe(command=local_apps.match("打开 wx")), "done")
    h.record(local_receipts.describe(plan=local_tasks.parse("打开微信，搜索「秘密词」")), "done")
    h.record(local_receipts.describe(route=local_web.parse("在百度搜索秘密词")), "dispatched")
    h.record(local_receipts.describe(named=SimpleNamespace(label="豆包")), "done")
    data = h.snapshot()
    assert data[0] == RECEIPT
    assert "搜索框" in data[1]["action"] and "微信" in data[1]["action"]
    assert data[2] == {"action": "搜索百度", "status": "dispatched"}
    assert data[3] == {"action": "单击豆包", "status": "clicked"}
    assert "秘密词" not in str(data) and "http" not in str(data)


def test_receipts_expire_individually_and_never_commit_deferred_or_cancelled_jobs(monkeypatch):
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(local_receipts, "time", SimpleNamespace(monotonic=lambda: clock.now))
    h = local_receipts.RecentActions()
    for status in ("stopped", "named_defer", "choose"):
        h.record(("单击按钮", "clicked"), status)
    assert not h.snapshot()
    for app in ("画图", "计算器", "微信", "记事本", "浏览器"):
        clock.now += 10
        h.record(local_receipts.describe(command=local_apps.match("打开" + app)), "done")
    assert len(h.snapshot()) == 4 and h.snapshot()[0]["action"] == "打开计算器"
    clock.now = 165
    assert [r["action"] for r in h.snapshot()] == ["打开浏览器"]
    h.record(("打开微信", "foreground"), "unconfirmed")
    assert h.snapshot()[-1]["status"] == "unconfirmed"
    h.clear()
    assert not h.snapshot()


@pytest.mark.parametrize("event", ["input.text.append", "live.start"])
def test_context_piggybacks_on_existing_request_and_survives_queue_withdrawal(monkeypatch, event):
    win = Path(__file__).resolve().parents[1] / "windows"
    monkeypatch.syspath_prepend(str(win))
    monkeypatch.syspath_prepend(str(win / "quick"))
    import transport

    client = transport.Client.__new__(transport.Client)
    client.control_hold = client.allow_navigation = False
    client.control_revision = 12
    client.navigation = None
    client.recent_actions = local_receipts.RecentActions()
    client.recent_actions.record(("打开微信", "foreground"), "done")
    sent = []
    monkeypatch.setattr(transport.ms.MiniSkydiveWindowsClient, "_post_net",
                        lambda _, kind, payload: sent.append(payload) or True)
    message = {"type": event, "data": {"text": QUESTION, "live_turn": 13} if event == "input.text.append" else {}}
    assert client._post_net("json", message)
    assert len(sent) == 1 and sent[0]["type"] == event
    assert sent[0]["data"]["local_context"] == [RECEIPT]
    assert client.recent_actions.snapshot() == [RECEIPT]
    assert "local_context" not in message["data"]
    if event == "input.text.append":
        assert sent[0]["data"]["live_turn"] == 13 and sent[0]["data"]["text"] == QUESTION


@pytest.mark.parametrize("goal", ["刚才打开了什么？", QUESTION, "Which app did you just open?"])
def test_plain_local_questions_cannot_inject_commands(tmp_path, goal):
    async def run():
        rt, model, _, _ = make_rt(tmp_path)
        actions = []

        async def reply(messages):
            check_prompt(messages, goal)
            assert "image_url" not in str(messages)
            yield "click 100 200"

        async def observe(cmd, frame):
            from skydive_agent.types import ActionResult

            actions.append(cmd.verb)
            return ActionResult(cmd, ok=True)

        model.stream_fast_action = reply
        rt.executor.execute = observe
        try:
            await rt.submit_text(goal, local_context=NOTE)
            assert "click" not in actions and "say" in actions
        finally:
            await rt.aclose()

    asyncio.run(run())


@pytest.mark.parametrize("goal", ["刚才打开了什么，然后切到画图", "在里面找文件", "打开刚才那个应用"])
def test_actionable_follow_ups_still_use_the_planner(goal):
    assert not local_question(goal)
