"""Ordered streaming and image budgeting, using synthetic frames and no network or OS input."""

import asyncio
import io
import time
from dataclasses import replace

import pytest
from PIL import Image

from skydive_agent.actions.executor import DryRunExecutor
from skydive_agent.agent.runtime import SkyDiveRuntime
from skydive_agent.audio.asr import MockASR
from skydive_agent.config import AppConfig, VADConfig
from skydive_agent.context.memory import SharedKVCacheMemory32K
from skydive_agent.llm.client import LLMCallResult
from skydive_agent.types import ScreenFrame


def frame(i):
    data = io.BytesIO()
    Image.new("RGB", (320, 180), (i * 31 % 256, 10, 30)).save(data, "JPEG")
    return ScreenFrame(data.getvalue(), 320, 180, seq=i, ts=time.time() + 0.001)


def images(messages):
    return [
        part["image_url"]["url"]
        for msg in messages
        if isinstance(msg["content"], list)
        for part in msg["content"]
        if part.get("type") == "image_url"
    ]


def test_wire_view_is_non_destructive_and_keeps_motion_together():
    mem = SharedKVCacheMemory32K("system")
    frames = [frame(i) for i in range(6)]
    for i in range(4):
        mem.append_user(f"step{i}", frame=frames[i], pinned=i == 0)
        mem.append_assistant("ok")
    mem.append_user("motion", frame=frames[4], extra_frames=[frames[5]])
    original = mem.messages()
    before = mem.stats()
    limited = mem.messages(recent_visual_turns=2)
    assert images(limited) == [f.data_url() for f in frames[3:]]
    assert all(f"step{i}" in str(limited) for i in range(4))
    assert mem.messages() == original and mem.stats() == before
    assert len(images(original)) == 6


class Model:
    last_ttft_ms = 1

    def __init__(self, scenario):
        self.scenario = scenario
        self.last_usage = {}
        self.observed = asyncio.Event()
        self.tail = False
        self.prompts = []
        self.reviews = []

    def _is_deepseek_official(self):
        return self.scenario not in ("proxy", "guarded_proxy", "dedup")

    async def stream_fast_action(self, messages):
        self.prompts.append(messages)
        if len(self.prompts) > 1:
            yield 'done "done"\n'
            return
        yield "click 32 42\n"
        if self.scenario in {"overlap", "second", "stale", "error", "cancel"}:
            # No fixed sleep can make the ordering test pass. Capture must actually
            # start before the stream is allowed to finish.
            await asyncio.wait_for(self.observed.wait(), 1.5)
            if self.scenario == "second":
                yield "press tab\n"
            if self.scenario == "cancel":
                await asyncio.Event().wait()
        self.tail = True

    async def reflect_low_thinking(self, messages):
        self.reviews.append(messages)
        if self.scenario == "recall" and len(self.reviews) == 1:
            return LLMCallResult(
                content='{"task_completed":false,"should_continue":true,"next_action_plan":"recall_history last 5m"}'
            )
        return LLMCallResult(content='{"task_completed":true,"should_continue":false,"next_action_plan":""}')


async def simulate(tmp_path, scenario):
    cfg = AppConfig(vad=VADConfig(backend="energy"))
    cfg.context.runs_dir = str(tmp_path)
    cfg.agent.device_target = "windows"
    cfg.agent.dry_run = False
    cfg.agent.post_action_settle_ms = 5
    cfg.agent.auto_capture_screen = False
    executor = DryRunExecutor()
    model = Model(scenario)
    model._dedup_enabled = scenario == "dedup"
    requests = []
    closed = asyncio.Event()

    async def pull(seq):
        requests.append((model.tail, [cmd.verb for cmd in executor.executed]))
        model.observed.set()
        if scenario == "cancel":
            try:
                await asyncio.Event().wait()
            finally:
                closed.set()
        if len(requests) == 1 and scenario == "error":
            raise OSError("unavailable")
        data = frame(10 + len(requests))
        if len(requests) == 1 and scenario == "stale":
            data = replace(data, ts=data.ts - 10)
        return data

    rt = SkyDiveRuntime(
        cfg,
        llm=model,
        executor=executor,
        asr=MockASR(),
        frame_provider=frame,
        fresh_frame_provider=pull,
        pull_after_wait=lambda: scenario != "live",
    )
    rt.track_action_wait = scenario != "other"
    rt.guarded_navigation = scenario in ("guarded_proxy", "dedup", "followup", "preference")
    for i in range(1, 5):
        rt.memory.append_user("old", frame=frame(i))
        rt.memory.append_assistant("ok")
    if scenario == "preference":
        rt.memory.append_user("New user request (text): 以后只用左边窗口")
        rt.memory.append_assistant("ok")
    try:
        goal = {"compare": "对比之前的图片", "followup": "再打开那个文件夹"}.get(scenario, "Open the folder")
        await rt.submit_text(
            goal,
            source="voice" if scenario == "voice" else "text",
            wait=False,
        )
        if scenario == "cancel":
            await asyncio.wait_for(model.observed.wait(), 1.5)
            await rt.stop_current()
            assert closed.is_set() and len(executor.executed) == 1
            return
        result = await asyncio.wait_for(rt._active_task, 3)
        assert result["status"] == "completed"
        assert len(model.prompts) == 2 and model.reviews
        return model, requests
    finally:
        await rt.aclose()


def test_capture_starts_after_action_before_stream_end(tmp_path):
    model, requests = asyncio.run(simulate(tmp_path, "overlap"))
    assert requests == [(False, ["click"])]
    assert [len(images(m)) for m in [*model.prompts, *model.reviews]] == [2, 2, 2]


@pytest.mark.parametrize("scenario", ["stale", "error", "second"])
def test_discard_invalid_or_superseded_capture(tmp_path, scenario):
    _, requests = asyncio.run(simulate(tmp_path, scenario))
    assert requests[0] == (False, ["click"])
    assert len(requests) == 2 and requests[1][0]
    assert requests[1][1] == (["click", "press"] if scenario == "second" else ["click"])


@pytest.mark.parametrize("scenario", ["other", "compare", "voice", "live", "proxy", "dedup"])
def test_unlimited_visual_context(tmp_path, scenario):
    model, _ = asyncio.run(simulate(tmp_path, scenario))
    assert all(len(images(m)) >= 5 for m in [*model.prompts, *model.reviews])


def test_recall_reenables_full_context(tmp_path):
    model, _ = asyncio.run(simulate(tmp_path, "recall"))
    assert len(images(model.reviews[0])) == 2
    assert len(images(model.reviews[1])) >= 5


def test_guarded_proxy_uses_recent_images_for_ordinary_typed_requests(tmp_path):
    model, _ = asyncio.run(simulate(tmp_path, "guarded_proxy"))
    assert [len(images(m)) for m in [*model.prompts, *model.reviews]] == [1, 1, 2]
    assert all(len(m) == 2 and "Open the folder" in str(m) for m in model.prompts)
    assert "click 32 42" in str(model.prompts[1][-1]["content"][0])
    assert any(isinstance(m["content"], str) and m["content"].splitlines()[0].endswith("old")
               for m in model.reviews[0] if m["role"] == "user")


@pytest.mark.parametrize("scenario", ["followup", "preference"])
def test_guarded_request_needing_history_preserves_it(tmp_path, scenario):
    model, _ = asyncio.run(simulate(tmp_path, scenario))
    assert [len(images(m)) for m in [*model.prompts, *model.reviews]] == [2, 2, 2]
    assert all(len(m) > 2 for m in model.prompts)


def test_stop_cleans_up_inflight_capture(tmp_path):
    asyncio.run(simulate(tmp_path, "cancel"))
