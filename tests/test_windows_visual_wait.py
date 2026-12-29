"""Synthetic Windows transitions, no real display or external model."""

import asyncio
import io
import time

import pytest
from PIL import Image

from skydive_agent.actions.executor import DryRunExecutor
from skydive_agent.agent.runtime import SkyDiveRuntime
from skydive_agent.audio.asr import MockASR
from skydive_agent.config import AppConfig, VADConfig
from skydive_agent.llm.client import LLMCallResult
from skydive_agent.types import ScreenFrame


def image(color):
    buffer = io.BytesIO()
    Image.new("RGB", (320, 180), color).save(buffer, format="JPEG")
    return buffer.getvalue()


class Model:
    last_ttft_ms = 1.0

    def __init__(self, wait):
        self.last_usage = {}
        self.turns = []
        self.commands = iter(['click 100 100', wait, 'done "OK"'])

    async def stream_fast_action(self, messages):
        self.turns.append(messages[-1]["content"])
        yield next(self.commands) + "\n"

    async def reflect_low_thinking(self, messages):
        return LLMCallResult(content='{"task_completed":true,"should_continue":false,"next_action_plan":""}')


async def run_transition(tmp_path, scenario, goal="Open the panel", command="wait 800"):
    cfg = AppConfig(vad=VADConfig(backend="energy"))
    cfg.context.runs_dir = str(tmp_path)
    cfg.agent.auto_capture_screen = False
    cfg.agent.post_action_settle_ms = 0
    cfg.agent.post_action_fresh_timeout_ms = 0
    cfg.agent.device_target = "windows"
    model = Model(command)
    probes = []
    archived = []
    started = asyncio.Event()
    released = asyncio.Event()
    pending = False
    dark, light = image("black"), image("white")

    def make(data, seq, age=0):
        return ScreenFrame(data, 320, 180, seq=seq, ts=time.time() + 0.001 - age)

    async def pull(seq):
        if not pending:
            return make(dark, seq)
        probes.append(seq)
        if scenario == "unchanged":
            return make(dark, seq)
        if scenario == "moving":
            return make(dark if len(probes) % 2 else light, seq)
        if scenario == "stale" and len(probes) == 1:
            return make(light, seq, age=2)
        if scenario in ("cancel", "speech") and len(probes) == 1:
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                released.set()
        # Two fresh, stable samples need not be byte-identical.
        return make(image("#fefefe") if len(probes) == 1 else light, seq)

    rt = SkyDiveRuntime(
        cfg,
        llm=model,
        asr=MockASR(),
        executor=DryRunExecutor(),
        frame_provider=lambda seq: make(dark, seq),
        fresh_frame_provider=pull,
        pull_after_wait=lambda: True,
    )
    original = rt.history.save_frame

    def save(frame, label):
        archived.append((label, frame.jpeg_bytes))
        return original(frame, label=label)

    rt.history.save_frame = save
    durations = []

    def capture(event):
        nonlocal pending
        if event.type == "action.emit" and event.data["verb"] == "wait":
            pending = True
        if event.type == "action.result" and event.data["verb"] == "wait":
            durations.append(event.data["elapsed_ms"])

    rt.on_event(capture)
    try:
        await rt.submit_text(goal, wait=False)
        task = rt._active_task
        if scenario in ("cancel", "speech"):
            await asyncio.wait_for(started.wait(), timeout=2)
            if scenario == "cancel":
                await rt.stop_current()
                assert released.is_set() and len(model.turns) == 2
                return
            rt.push_live_stream_update(speech="stop")
            await asyncio.wait_for(released.wait(), timeout=0.5)
        result = await asyncio.wait_for(task, timeout=4)
        assert result["status"] == "completed"
        assert len(model.turns) == 3
        if scenario == "settled":
            assert image("#fefefe") not in [contents for _, contents in archived]
            assert ("after_step_2", light) in archived
            assert make(light, 0).data_url() in str(model.turns[2])
        return durations[0], len(probes)
    finally:
        await rt.aclose()


def test_stable_change_reuses_last_probe(tmp_path):
    elapsed, probes = asyncio.run(run_transition(tmp_path, "settled", command="wait 1500"))
    assert probes == 2 and elapsed < 1350


@pytest.mark.parametrize("scenario", ["moving", "unchanged", "stale"])
def test_keep_waiting_without_a_confirmed_transition(tmp_path, scenario):
    elapsed, probes = asyncio.run(run_transition(tmp_path, scenario))
    assert elapsed >= 780
    assert 1 < probes <= 5  # At most four observations and one final capture.


@pytest.mark.parametrize("goal", ["打开面板后等一秒", "Open and pause for a second"])
def test_explicit_duration_is_not_shortened(tmp_path, goal):
    elapsed, probes = asyncio.run(run_transition(tmp_path, "timed", goal=goal))
    assert elapsed >= 780 and probes == 1


def test_wait_with_a_following_command_is_never_shortened(tmp_path):
    elapsed, probes = asyncio.run(run_transition(tmp_path, "multiple", command="wait 800\nclick 12 30"))
    assert elapsed >= 780 and probes == 1


def test_speech_interrupts_even_an_inflight_capture(tmp_path):
    elapsed, _ = asyncio.run(run_transition(tmp_path, "speech", command="wait 1500"))
    assert elapsed < 900


def test_stop_cancels_the_probe_and_worker(tmp_path):
    asyncio.run(run_transition(tmp_path, "cancel"))
