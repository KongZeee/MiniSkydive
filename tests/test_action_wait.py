"""Opt-in model wait and safe retry protocol, without a screen, a network or OS input."""

import asyncio
import json

import httpx
import pytest

from skydive_agent.actions.executor import DryRunExecutor
from skydive_agent.agent.runtime import SkyDiveRuntime
from skydive_agent.api.skydive_session import SkydiveAppSession
from skydive_agent.audio.asr import MockASR
from skydive_agent.cli import _make_synthetic_screen
from skydive_agent.config import AppConfig
from skydive_agent.llm.client import LLMCallResult
from skydive_agent.types import ScreenFrame


class Model:
    last_usage = {}
    last_ttft_ms = None

    def __init__(self, mode):
        self.mode = mode
        self.entered = asyncio.Event()

    async def stream_fast_action(self, messages):
        self.entered.set()
        if self.mode == "wait":
            await asyncio.Event().wait()
        if self.mode == "read":
            raise httpx.ReadTimeout("")
        if self.mode == "empty":
            return
        if self.mode == "slow":
            await asyncio.sleep(0.15)
        yield 'say "ok"\n'
        if self.mode == "partial":
            raise httpx.ReadTimeout("")
        # Simulate the rest of the stream taking longer than the first token budget.
        await asyncio.sleep(0.15)
        yield 'done "ok"\n'

    async def reflect_low_thinking(self, messages):
        if self.mode == "planning":
            await asyncio.Event().wait()
        return LLMCallResult(content='{"task_completed":true,"should_continue":false,"next_action_plan":""}')


async def run_task(tmp_path, mode, enabled=True, cancel=False):
    cfg = AppConfig()
    cfg.context.runs_dir = str(tmp_path)
    cfg.agent.auto_capture_screen = False
    cfg.agent.dry_run = True
    cfg.agent.reflect_mode = "always"
    cfg.llm.timeout_s = 0.07
    model = Model(mode)
    base = SkyDiveRuntime(cfg, llm=model, asr=MockASR())
    session = SkydiveAppSession(None, base)
    session.runtime.executor = DryRunExecutor()
    session.latest_app_frame = ScreenFrame(_make_synthetic_screen(), 896, 560)
    events = []

    async def capture(kind, **data):
        events.append((kind, data))

    async def send(kind, **data):
        await session.handle_json(json.dumps({"type": kind, "data": data}))

    session.emit = capture
    try:
        await send("session.create", mode="dry-run", capabilities=["action_wait"] if enabled else [])
        assert not base.track_action_wait
        await send("input.text.append", text="Read the label")
        task = session.runtime._active_task
        if cancel:
            await asyncio.wait_for(model.entered.wait(), 2)
            await send("computer.input.nack", scope="user")
        else:
            await asyncio.wait_for(task, 3)
        assert session.runtime.is_idle
        closed = [d for k, d in events if k == "task.updated" and d["state"] != "active"]
        assert len(closed) == 1
        return closed[0], [d.get("detail") for k, d in events if k == "computer.label.updated"]
    finally:
        await session.runtime.aclose()
        await base.aclose()


@pytest.mark.parametrize("mode", ["wait", "read", "empty", "partial"])
def test_first_content_failure(tmp_path, mode):
    row, phases = asyncio.run(run_task(tmp_path, mode))
    assert "Waiting" in phases
    assert row["outcome"] == "error"
    assert row["failure"] == ("error" if mode == "empty" else "timeout")
    assert row["retryable"] is (mode != "partial")
    assert ("wait_s" in row) is (mode != "partial")
    assert "Unknown error" not in row["reason"]


def test_action_deadline_ends_at_first_content(tmp_path):
    row, phases = asyncio.run(run_task(tmp_path, "success"))
    assert row["state"] == "done" and "retryable" not in row
    assert phases[phases.index("Waiting") + 1] == "Action"


def test_no_replay_after_action_during_planning(tmp_path):
    row, phases = asyncio.run(run_task(tmp_path, "planning"))
    assert "Planning" in phases
    assert row["failure"] == "timeout" and not row["retryable"]


def test_stop_during_wait_is_not_a_timeout(tmp_path):
    row, _ = asyncio.run(run_task(tmp_path, "wait", cancel=True))
    assert row["outcome"] == "cancelled"
    assert "retryable" not in row and "failure" not in row


def test_other_clients_keep_existing_deadlines(tmp_path):
    row, phases = asyncio.run(run_task(tmp_path, "slow", enabled=False))
    assert row["state"] == "done"
    assert "Waiting" not in phases
