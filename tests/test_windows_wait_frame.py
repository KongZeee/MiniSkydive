"""Paused Quick sessions must observe the result of a wait, not repeat a stale command."""

import asyncio
import base64
import io
import json
import time

import pytest
from PIL import Image

from skydive_agent.actions.executor import DryRunExecutor
from skydive_agent.agent.runtime import SkyDiveRuntime
from skydive_agent.api.skydive_session import SkydiveAppSession
from skydive_agent.audio.asr import MockASR
from skydive_agent.config import AppConfig, VADConfig
from skydive_agent.llm.client import LLMCallResult
from skydive_agent.types import ScreenFrame


def frame(color, seq, ts):
    buffer = io.BytesIO()
    Image.new("RGB", (320, 180), color).save(buffer, format="JPEG")
    return ScreenFrame(buffer.getvalue(), 320, 180, seq=seq, ts=ts)


class WaitModel:
    last_ttft_ms = 1.0

    def __init__(self):
        self.last_usage = {}
        self.prompts = []

    async def stream_fast_action(self, messages):
        self.prompts.append(messages[-1]["content"])
        yield "wait 50\n" if len(self.prompts) == 1 else 'done "checked"\n'

    async def reflect_low_thinking(self, messages):
        return LLMCallResult(content='{"task_completed":true,"should_continue":false,"next_action_plan":""}')


async def run_wait(
    tmp_path,
    *,
    target="windows",
    caps=("action_wait", "fresh_frame"),
    live=False,
    dry=False,
    source="text",
    scenario="fresh",
):
    cfg = AppConfig(vad=VADConfig(backend="energy"))
    cfg.context.runs_dir = str(tmp_path)
    cfg.agent.device_target = target
    cfg.agent.auto_capture_screen = False
    cfg.agent.post_action_fresh_timeout_ms = 0
    model = WaitModel()
    base = SkyDiveRuntime(cfg, llm=model, asr=MockASR(), executor=DryRunExecutor())
    session = SkydiveAppSession(None, base)
    session.runtime.executor = DryRunExecutor()
    old = frame("red", 1, time.time() - 5)
    session.latest_app_frame = old
    session.latest_app_seq = old.seq
    requests = []
    terminal = []
    requested = asyncio.Event()

    async def send(kind, **data):
        await session.handle_json(json.dumps({"type": kind, "data": data}))

    async def emit(kind, **data):
        if kind == "task.updated" and data["state"] != "active":
            terminal.append(data)
        if kind == "media.frame.request":
            requests.append(data["request_id"])
            requested.set()
            if scenario == "cancel":
                return
            # Distinct timestamps even on systems with coarse wall clocks.
            fresh = frame("green", 2, time.time() + 0.01)
            if scenario == "fresh":
                session.latest_app_frame = fresh
                session.latest_app_seq = fresh.seq
            await send(
                "media.frame.result", request_id=data["request_id"], ok=scenario == "fresh", seq=fresh.seq
            )

    async def on_action(event):
        if event.type == "action.emit" and event.data.get("verb") == "wait":
            if scenario == "speech":
                session.runtime.push_live_stream_update(speech="stop")
            elif scenario == "motion":
                session.runtime.push_live_stream_update(frame=frame("green", 2, time.time()))

    session.emit = emit
    session.runtime.on_event(on_action)
    try:
        await send("session.create", capabilities=list(caps), mode="dry-run" if dry else "drive", live=live)
        await session._start_task("Check the new screen", source=source)
        if scenario == "cancel":
            await asyncio.wait_for(requested.wait(), timeout=2)
            await send("computer.input.nack", scope="user")
            assert len(terminal) == 1 and terminal[0]["outcome"] == "cancelled"
            assert not session._fresh_frame_futures and len(model.prompts) == 1
            return
        await asyncio.wait_for(session.runtime._active_task, timeout=3)
        assert len(terminal) == 1 and terminal[0]["state"] == "done"
        assert len(model.prompts) == 2
        content = model.prompts[-1]
        image = next(part["image_url"]["url"] for part in reversed(content) if part["type"] == "image_url")
        text = "\n".join(part["text"] for part in content if part["type"] == "text")
        return len(requests), base64.b64decode(image.split(",", 1)[1]), text
    finally:
        await session.runtime.aclose()
        await base.aclose()


def test_wait_pulls_one_new_frame_before_next_step(tmp_path):
    count, image, text = asyncio.run(run_wait(tmp_path))
    assert count == 1 and image == frame("green", 2, 0).jpeg_bytes
    assert "could NOT be confirmed as fresh" not in text


def test_failed_pull_warns_against_repeated_actions(tmp_path):
    count, image, text = asyncio.run(run_wait(tmp_path, scenario="failure"))
    assert count == 1 and image == frame("red", 1, 0).jpeg_bytes
    assert "could NOT be confirmed as fresh" in text and "Do NOT blindly repeat" in text


@pytest.mark.parametrize(
    "options",
    [
        {"caps": ("fresh_frame",)},
        {"caps": ("action_wait",)},
        {"target": "linux"},
        {"live": True},
        {"dry": True},
        {"source": "voice"},
        {"scenario": "speech"},
    ],
)
def test_no_extra_pull_for_other_modes(tmp_path, options):
    count, _, _ = asyncio.run(run_wait(tmp_path, **options))
    assert count == 0


def test_wait_preserves_motion_frame(tmp_path):
    count, image, _ = asyncio.run(run_wait(tmp_path, scenario="motion"))
    assert count == 0 and image == frame("green", 2, 0).jpeg_bytes


def test_stop_cancels_pending_capture_before_next_step(tmp_path):
    asyncio.run(run_wait(tmp_path, scenario="cancel"))
