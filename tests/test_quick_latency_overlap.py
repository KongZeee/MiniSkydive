"""No network, microphone, desktop or user profile. Use pytest -s to see the timing samples."""

import asyncio
import io
import json
import time
from dataclasses import replace

import httpx
import pytest
from PIL import Image, ImageDraw

from skydive_agent.actions.executor import DryRunExecutor
from skydive_agent.agent.runtime import SkyDiveRuntime
from skydive_agent.audio.asr import MockASR
from skydive_agent.config import AppConfig, VADConfig
from skydive_agent.llm.client import LLMCallResult, UnifiedDualModeLLM
from skydive_agent.types import ActionResult, ScreenFrame


def config(folder):
    cfg = AppConfig(vad=VADConfig(backend="energy"))
    cfg.llm.base_url, cfg.llm.dialect, cfg.llm.model = "https://fixture.invalid/v1", "openai", "test"
    cfg.llm.api_key_cleared = True
    cfg.agent.device_target, cfg.agent.coord_space = "windows", "pixel"
    cfg.agent.auto_capture_screen = cfg.agent.proactive_screen_watch = cfg.agent.dry_run = False
    cfg.context.runs_dir = str(folder)
    cfg.context.persistent_desktop_memory = cfg.context.restore_recent_memory = False
    cfg.context.prefill_on_rollover = False
    return cfg


def frame(seq, color="#555555"):
    image = Image.new("RGB", (320, 180), "#fffefe")
    ImageDraw.Draw(image).rectangle((80, 52, 242, 120), fill=color)
    buf = io.BytesIO()
    image.save(buf, "JPEG")
    return ScreenFrame(buf.getvalue(), 320, 180, seq=seq, display_id="mock", display_bounds=(0, 0, 320, 180))


def runtime(cfg, model, execute, pull=frame):
    executor = DryRunExecutor()
    executor.execute = execute
    rt = SkyDiveRuntime(
        cfg,
        llm=model,
        asr=MockASR(),
        executor=executor,
        frame_provider=frame,
        fresh_frame_provider=pull,
        pull_after_wait=lambda: True,
    )
    rt.track_action_wait = rt.duplex_control = rt.quick_flow = rt.guarded_navigation = True
    return rt


def event(content):
    delta = json.dumps({"choices": [{"delta": {"content": content}}]})
    return f"data: {delta}\n\ndata: [DONE]\n\n".encode()


@pytest.mark.parametrize("case", ["overlap", "direct", "history", "long", "close"])
def test_quick_discovery_order_and_cleanup(tmp_path, case):
    async def run():
        cfg = config(tmp_path)
        posts, gets, cancelled, sent = [], [], [], []
        chat, started = asyncio.Event(), asyncio.Event()
        cold = case in ("overlap", "close")

        async def handler(request):
            assert request.url.host == "fixture.invalid" and "authorization" not in request.headers
            path = request.url.path
            if request.method == "GET":
                gets.append(path)
                if len(gets) == 2:
                    started.set()
                try:
                    if case == "close":
                        await asyncio.Event().wait()
                    elif cold:
                        await chat.wait()
                    if path == "/v1/models":
                        return httpx.Response(200, json={"data": [{"id": "test", "max_model_len": 8192}]})
                    return httpx.Response(200, json={"image_dedup": True})
                except asyncio.CancelledError:
                    cancelled.append(path)
                    raise
            if request.method == "DELETE":
                return httpx.Response(200)
            posts.append(path)
            assert path == "/v1/chat/completions"
            assert b"cache://" not in request.content and b"data:image/" in request.content
            if not cold:
                assert rt.memory.effective_max_tokens == 8192
            chat.set()
            await started.wait()
            return httpx.Response(200, content=event('flow ["check","Preview",true]\ndone\n'))

        async def execute(cmd, _):
            sent.append(cmd.args["record"])
            return ActionResult(cmd, ok=True, receipt={"status": "verified", "sent": True})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False) as client:
            model = UnifiedDualModeLLM(cfg.llm, http_client=client)
            rt = runtime(cfg, model, execute)
            if case in ("history", "direct"):
                rt.memory.append_user("Existing text", frame=frame(1))
                rt.memory.append_assistant("OK")
            rt.quick_direct = case == "direct"
            goal = "勾选「Preview」"
            if case == "long":
                goal += " " + "很长的附加文字" * 40
            try:
                info = await asyncio.wait_for(rt.submit_text(goal), timeout=2)
                assert info["status"] == "completed"
                assert sent == [["check", "Preview", True]]
                if case == "direct":
                    assert gets == posts == [] and not rt._server_len_checked
                else:
                    assert sorted(gets) == ["/_dedup_health", "/v1/models"]
                    assert len(posts) == 1
                    if case == "overlap":
                        await rt._model_limit_task
                        await model._dedup_probe
                        assert rt.memory.effective_max_tokens == 8192 and model._dedup_enabled
                        assert not model._uploaded_img_keys
            finally:
                await rt.aclose()
            if case == "close":
                assert sorted(cancelled) == ["/_dedup_health", "/v1/models"]
                assert model._dedup_probe is rt._model_limit_task is None

    asyncio.run(run())


def test_cold_probe_latency(tmp_path):
    async def measure(quick):
        cfg = config(tmp_path / str(quick))
        requests = []

        async def handler(request):
            requests.append(request.url.path)
            if request.url.path == "/v1/models":
                await asyncio.sleep(0.080)
                return httpx.Response(200, json={"data": []})
            if request.url.path == "/_dedup_health":
                await asyncio.sleep(0.060)
                return httpx.Response(404)
            await asyncio.sleep(0.020)
            return httpx.Response(200, content=event('say "ready"\ndone\n'))

        async def execute(cmd, _):
            return ActionResult(cmd, ok=True)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False) as client:
            model = UnifiedDualModeLLM(cfg.llm, http_client=client)
            rt = runtime(cfg, model, execute)
            rt.quick_flow = rt.track_action_wait = rt.duplex_control = rt.guarded_navigation = quick
            try:
                start = time.monotonic()
                info = await rt.submit_text("请说 ready")
                elapsed = round(1000 * (time.monotonic() - start))
                assert info["status"] == "completed"
                assert sorted(requests) == ["/_dedup_health", "/v1/chat/completions", "/v1/models"]
                return elapsed
            finally:
                await rt.aclose()

    serial = asyncio.run(measure(False))
    parallel = asyncio.run(measure(True))
    print(f"Simulated 80/60ms discovery and 20ms reply (ms) ordinary {serial}, Quick {parallel}")


def test_regular_stream_still_discovers_dedup_before_first_image():
    async def run():
        cfg = config(".")
        calls = []

        async def provider(request):
            calls.append(request.method)
            if request.method == "GET":
                return httpx.Response(200, json={"image_dedup": True})
            if request.method == "POST":
                assert b"cache_key" in request.content
                return httpx.Response(200, content=event("done\n"))
            return httpx.Response(200)

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as client:
            model = UnifiedDualModeLLM(cfg.llm, http_client=client)
            msg = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": frame(1).data_url()}}]}]
            assert [part async for part in model.stream_fast_action(msg)] == ["done\n"]
            await model.aclose()
            assert calls == ["GET", "POST", "DELETE"]

    asyncio.run(run())


class ClickModel:
    last_ttft_ms = 0

    def __init__(self):
        self.last_usage = {}
        self.prompts = []

    async def stream_fast_action(self, messages):
        self.prompts.append(messages)
        yield "click 126 85\n" if len(self.prompts) == 1 else 'done "finished"\n'

    async def reflect_low_thinking(self, messages):
        return LLMCallResult(content='{"task_completed":true,"should_continue":false,"next_action_plan":""}')


def test_cancel_during_capture_closes_model_and_provider(tmp_path):
    async def run():
        model = ClickModel()
        entered, stream_closed, capture_closed = asyncio.Event(), asyncio.Event(), asyncio.Event()
        calls = []

        async def stream(_):
            try:
                yield "click 126 85\n"
                await asyncio.Event().wait()
            finally:
                stream_closed.set()

        async def execute(cmd, _):
            calls.append(cmd.verb)
            return ActionResult(cmd, ok=True)

        async def pull(_):
            try:
                entered.set()
                await asyncio.Event().wait()
            finally:
                capture_closed.set()

        model.stream_fast_action = stream
        rt = runtime(config(tmp_path), model, execute, pull)
        try:
            await rt.submit_text("点击绿色图标", wait=False)
            await asyncio.wait_for(entered.wait(), timeout=1)
            await asyncio.wait_for(rt.stop_current(), timeout=1)
            assert stream_closed.is_set() and capture_closed.is_set() and calls == ["click"]
        finally:
            await rt.aclose()

    asyncio.run(run())


async def simulate(folder, case):
    cfg = config(folder)
    model = ClickModel()
    pulls, actions = [], []
    waiting, closed = asyncio.Event(), asyncio.Event()

    async def execute(cmd, _):
        actions.append(cmd.verb)
        if cmd.verb == "click":
            model.input_at = time.monotonic()
        return ActionResult(cmd, ok=True)

    async def pull(seq):
        pulls.append(time.monotonic() - model.input_at)
        image = frame(seq, "#4fcd70")
        if case == "cancel":
            try:
                waiting.set()
                await asyncio.Event().wait()
            finally:
                closed.set()
        if len(pulls) == 1:
            if case == "stale":
                return replace(image, ts=time.time() - 1)
            if case == "unchanged":
                return frame(seq)
            if case == "monitor":
                return replace(image, display_id="other")
            if case == "broken":
                raise OSError("fixture")
            if case == "pause":
                rt.hold_for_typing(True)
                rt.hold_for_typing(False)
        elif len(pulls) == 2 and case == "animation":
            return frame(seq, "#121cbd")
        return image

    rt = runtime(cfg, model, execute, pull)
    rt.quick_flow = case != "normal"
    goal = "点击绿色图标，等两秒" if case == "timed" else "点击绿色图标"
    try:
        await rt.submit_text(goal, wait=False)
        if case == "cancel":
            await asyncio.wait_for(waiting.wait(), 1)
            await rt.stop_current()
            assert closed.is_set() and len(model.prompts) == 1 and actions == ["click"]
        else:
            info = await asyncio.wait_for(rt._active_task, 2)
            assert info["status"] == "completed"
            assert actions == ["click", "done"] and len(model.prompts) == 2
        return [round(1000 * delay) for delay in pulls]
    finally:
        await rt.aclose()


@pytest.mark.parametrize(
    "case", ["normal", "timed", "stale", "unchanged", "monitor", "broken", "pause", "animation", "cancel"]
)
def test_ineligible_or_inconclusive_frame_never_accelerates(tmp_path, case):
    pulls = asyncio.run(simulate(tmp_path, case))
    if case == "cancel":
        return
    assert pulls[-1] >= 230
    if case in ("timed", "normal"):
        assert len(pulls) == 1
    if case == "animation":
        assert len(pulls) == 3


def test_quick_stable_frame_latency(tmp_path):
    normal = asyncio.run(simulate(tmp_path / "ordinary", "normal"))
    quick = asyncio.run(simulate(tmp_path / "quick", "quick"))
    print(f"Post-input frame acquisition (ms) ordinary {normal}, Quick {quick}")
    assert len(normal) == 1 and len(quick) == 2
    assert quick[-1] < normal[-1]
