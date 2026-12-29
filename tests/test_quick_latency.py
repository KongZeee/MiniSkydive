"""Offline latency regression cases. No desktop input, inference API or account required."""

import asyncio
import io
import json
import time
from dataclasses import replace

import httpx
import pytest
from PIL import Image, ImageDraw

from skydive_agent.actions.executor import DryRunExecutor
from skydive_agent.actions.parser import parse_action_line
from skydive_agent.agent.quick_observe import (
    blank_content,
    click_change,
    loading_transition,
    single_click,
)
from skydive_agent.agent.quick_plan import compact_messages, independent
from skydive_agent.agent.runtime import SkyDiveRuntime
from skydive_agent.audio.asr import MockASR
from skydive_agent.config import AppConfig, LLMConfig, VADConfig
from skydive_agent.llm.client import (
    LLMCallResult,
    ModelResponseError,
    UnifiedDualModeLLM,
)
from skydive_agent.types import ScreenFrame


def screen(kind="start"):
    im = Image.new("RGB", (480, 270), "#223344" if kind == "next" else "#ffffff")
    draw = ImageDraw.Draw(im)
    draw.rectangle((0, 0, 479, 28), fill="#777888")
    if kind == "dark":
        draw.rectangle((0, 29, 479, 269), fill="#040506")
    if kind not in ("light", "dark"):
        draw.rectangle((20, 63, 129, 140), fill="#ffee77" if kind == "next" else "#663399")
    if kind == "ad":
        draw.rectangle((220, 58, 479, 269), fill="#0050dd")
    if kind == "check":
        draw.rectangle((73, 91, 78, 94), fill="white")
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=93)
    return ScreenFrame(buf.getvalue(), 480, 270, display_id="main", ts=time.time() + 0.001)


def test_underlying_content_not_toolbar_or_distant_changes():
    first = screen()
    for kind in ("light", "dark"):
        blank = screen(kind)
        assert blank_content(blank) and loading_transition(first, blank)
        assert not loading_transition(blank, blank)
        assert not loading_transition(first, replace(blank, display_id="other"))
    assert blank_content(replace(first, jpeg_bytes=b"truncated")) is None
    assert click_change(first, screen("ad"), (70, 90)) == "unchanged"
    assert click_change(first, screen("check"), (70, 90)) == "changed"
    assert click_change(first, screen("next"), (70, 90)) == "replaced"
    assert click_change(first, replace(first, width=640), (70, 90)) == "unknown"
    assert click_change(first, first, (-1, 90)) == "unknown"


@pytest.mark.parametrize("goal", ["连点三次", "按两下", "重复点击", "double click", "click twice"])
def test_requested_repetition(goal):
    assert single_click(goal, parse_action_line("click 70 90")) is None


@pytest.mark.parametrize(
    "goal", ["打开它", "继续搜索", "跟上次一样", "open it", "do that again", "yes", "不要打开"]
)
def test_no_history_trimming_for_references(goal):
    assert not independent(goal)


def test_compact_task_preserves_earlier_actions_and_bounds():
    assert independent("找两个好看的视频收藏")
    assert not independent("Open a page", ["Only use the left window"])
    actions = [{"raw": "click 10 24", "ok": True}, {"raw": "press tab", "ok": False}]
    steps = [{"step": 1, "actions": actions}, {"step": 2, "actions": []}]
    req = compact_messages("Goal: find two", screen(), steps)
    text = req[1]["content"][0]["text"]
    assert "click 10 24" in text and "press tab" in text and '"error"' in text
    actions.append({"raw": "X" * 4000, "ok": True})
    assert compact_messages("Goal", screen(), steps) is None


class Scenario:
    last_ttft_ms = 1.0

    def __init__(self, responses):
        self.responses = iter(responses)
        self.prompts, self.review, self.modes, self.last_usage = [], [], [], {}

    async def stream_fast_action(self, messages):
        self.modes.append("standard")
        self.prompts.append(messages)
        yield next(self.responses) + "\n"

    async def stream_quick_action(self, messages):
        self.modes.append("quick")
        self.prompts.append(messages)
        yield next(self.responses) + "\n"

    async def reflect_low_thinking(self, messages):
        self.review.append(messages)
        return LLMCallResult(content='{"task_completed":true,"should_continue":false,"next_action_plan":""}')


async def task(tmp_path, frames, responses, goal="打开文件夹", mode="normal"):
    cfg = AppConfig(vad=VADConfig(backend="energy"))
    cfg.context.runs_dir = str(tmp_path)
    cfg.agent.device_target = "windows"
    cfg.agent.coord_space = "pixel"
    cfg.agent.dry_run = False
    cfg.agent.auto_capture_screen = False
    cfg.agent.post_action_settle_ms = 1
    executor, llm, pulls = DryRunExecutor(), Scenario(responses), []
    capturing = asyncio.Event()
    closed = asyncio.Event()

    async def pull(seq):
        if len(pulls) == 1 and mode == "cancel":
            capturing.set()
            try:
                await asyncio.Event().wait()
            finally:
                closed.set()
        kind = frames[min(len(pulls), len(frames) - 1)]
        pulls.append(kind)
        if kind == "stale":
            return replace(screen("next"), ts=time.time() - 5)
        if kind == "other":
            return replace(screen("next"), display_id="other")
        if kind == "error":
            raise OSError("capture failed")
        return screen(kind)

    rt = SkyDiveRuntime(
        cfg,
        llm=llm,
        executor=executor,
        asr=MockASR(),
        frame_provider=lambda i: screen("light" if mode == "local_open" else "start"),
        fresh_frame_provider=pull,
        pull_after_wait=lambda: True,
    )
    rt.guarded_navigation = mode != "off"
    rt.track_action_wait = True
    try:
        await rt.submit_text(
            goal, source="text", wait=False, local_opened="site" if mode == "local_open" else ""
        )
        if mode == "cancel":
            await asyncio.wait_for(capturing.wait(), 2)
            await rt.stop_current()
            assert closed.is_set() and not llm.review
        else:
            report = await asyncio.wait_for(rt._active_task, 3)
            assert report["status"] == "completed" and len(llm.review) == 1
        return llm, pulls, [c.raw for c in executor.executed]
    finally:
        await rt.aclose()


OPEN = ['open_app "Files"', 'done "visible"']
CLICK = "click 70 90"


def test_opened_homepage_gets_content_before_first_request(tmp_path):
    goal = "打开一个网站，然后选择入口"
    model, pulls, actions = asyncio.run(task(tmp_path, ["next"], [CLICK, 'done "ok"'], goal, "local_open"))
    assert len(pulls) == 2 and actions == [CLICK, 'done "ok"']
    assert screen("next").data_url() in str(model.prompts[0])
    for prompt in model.prompts:
        assert goal in str(prompt) and "already been opened" in str(prompt)


def test_loading_completed_locally_without_model_wait(tmp_path):
    llm, pulls, actions = asyncio.run(task(tmp_path, ["light", "stale", "dark", "next"], OPEN))
    assert pulls == ["light", "stale", "dark", "next"]
    assert actions == OPEN and llm.modes == ["quick", "quick"]
    assert screen("next").data_url() in str(llm.prompts[1])
    assert screen("light").data_url() not in str(llm.prompts[1])


@pytest.mark.parametrize("end", ["error", "other", "light"])
def test_loading_probe_is_bounded_and_rejects_wrong_display(tmp_path, end):
    llm, pulls, _ = asyncio.run(task(tmp_path, ["light", end], OPEN))
    assert len(pulls) == (5 if end == "light" else 2)
    assert screen("light").data_url() in str(llm.prompts[1])


def test_interrupt_during_loading_probe(tmp_path):
    _, pulls, actions = asyncio.run(task(tmp_path, ["light"], OPEN, mode="cancel"))
    assert actions == OPEN[:1] and pulls == ["light"]


@pytest.mark.parametrize("mode,goal", [("off", "打开文件夹"), ("normal", "打开文件夹等5秒")])
def test_timing_and_opt_out_do_not_probe(tmp_path, mode, goal):
    llm, pulls, _ = asyncio.run(task(tmp_path, ["light", "next"], OPEN, goal, mode))
    assert pulls == ["light"]
    if mode == "off":
        assert llm.modes == ["standard", "standard"]


def test_no_duplicate_on_unchanged_target_while_ad_moves(tmp_path):
    llm, pulls, sent = asyncio.run(task(tmp_path, ["ad", "next"], [CLICK, CLICK]))
    assert sent == [CLICK] and pulls == ["ad", "next"]
    assert "Target area unchanged" in str(llm.prompts[1])
    assert "duplicate click" in str(llm.review[0]) and screen("next").data_url() in str(llm.review[0])


def test_same_point_on_new_page_does_not_force_intermediate_review(tmp_path):
    actions = [CLICK, CLICK, 'done "complete"']
    llm, pulls, sent = asyncio.run(task(tmp_path, ["next", "start"], actions))
    assert sent == actions and len(llm.prompts) == 3 and len(pulls) == 2
    assert "Earlier inputs" in str(llm.prompts[2])


def test_collision_allowance_does_not_disable_loop_guard(tmp_path):
    llm, _, sent = asyncio.run(task(tmp_path, ["next", "start", "next"], [CLICK] * 3))
    assert sent == [CLICK] * 3 and "repeating loop" in str(llm.review[0])


def test_explicit_repetition_reaches_executor(tmp_path):
    _, _, sent = asyncio.run(task(tmp_path, ["ad", "ad"], [CLICK, CLICK], "点击两次"))
    assert sent == [CLICK, CLICK]


async def provider(calls, failure=None, *, model="deepseek-v4-test", dialect="deepseek"):
    def handle(request):
        if request.method == "GET":
            return httpx.Response(404)
        calls.append(json.loads(request.content))
        if len(calls) == 1 and failure:
            return httpx.Response(failure[0], text=failure[1])
        return httpx.Response(
            200, text='data: {"choices":[{"delta":{"content":"wait 80"}}]}\n\ndata: [DONE]\n\n'
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        llm = UnifiedDualModeLLM(
            LLMConfig(base_url="https://relay.invalid/v1", dialect=dialect, model=model), http_client=http
        )
        messages = [{"role": "user", "content": "mock"}]
        assert [s async for s in llm.stream_quick_action(messages)] == ["wait 80"]
        for fn in (llm.for_session("new").stream_quick_action, llm.stream_fast_action):
            assert [s async for s in fn(messages)] == ["wait 80"]
        assert "thinking" not in llm.build_low_reflect_payload([])


@pytest.mark.parametrize("status", [400, 422])
def test_provider_argument_rejected_once_then_remembered(status):
    calls = []
    asyncio.run(provider(calls, (status, "Unknown field: thinking")))
    assert calls[0]["thinking"] == {"type": "disabled"}
    assert len(calls) == 4 and all("thinking" not in c for c in calls[1:])


@pytest.mark.parametrize(
    "case",
    [
        (400, "invalid image"),
        (401, "unknown thinking"),
        (429, "rate limit"),
        (422, "unsupported enable_thinking"),
        (400, "unknown thinking_mode"),
    ],
)
def test_unrelated_error_not_retried(case):
    calls = []
    with pytest.raises(ModelResponseError):
        asyncio.run(provider(calls, case))
    assert len(calls) == 1


@pytest.mark.parametrize(
    "model,dialect,expected",
    [
        ("deepseek-v4-1-flash", "deepseek", True),
        ("other", "deepseek", False),
        ("deepseek-v4-1-flash", "openai", False),
        ("other", "qwen4", False),
    ],
)
def test_quick_hint_only_for_supported_action_requests(model, dialect, expected):
    calls = []
    asyncio.run(provider(calls, model=model, dialect=dialect))
    assert ["thinking" in c for c in calls] == [expected, expected, False]
