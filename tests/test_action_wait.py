"""Opt-in model wait and safe retry protocol, without a screen, a network or OS input."""

import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from skydive_agent.actions.executor import DryRunExecutor
from skydive_agent.agent.runtime import SkyDiveRuntime
from skydive_agent.api.skydive_session import SkydiveAppSession
from skydive_agent.audio.asr import MockASR
from skydive_agent.cli import _make_synthetic_screen
from skydive_agent.config import AppConfig
from skydive_agent.llm.client import LLMCallResult, ModelResponseError
from skydive_agent.types import ScreenFrame


class Model:
    last_ttft_ms = None

    def __init__(self, mode):
        self.last_usage = {}
        self.mode = mode
        self.entered = asyncio.Event()
        self.calls = 0

    async def stream_fast_action(self, messages):
        self.entered.set()
        self.calls += 1
        if self.mode in ("gateway", "after_open", "during_open"):
            if self.mode != "gateway" and self.calls == 1:
                yield 'open_app "Synthetic"\n'
                await asyncio.sleep(0.015)
                if self.mode == "after_open":
                    return
            raise ModelResponseError("Fast action", error={"code": "429", "message": "secret-fixture"})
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
        if self.mode != "no_done":
            yield 'done "ok"\n'

    async def reflect_low_thinking(self, messages):
        if self.mode == "planning":
            await asyncio.Event().wait()
        if self.mode in ("unavailable", "no_done", "failure"):
            raise RuntimeError("Reflection LLM HTTP 500: unavailable")
        return LLMCallResult(content='{"task_completed":true,"should_continue":false,"next_action_plan":""}')


async def run_task(tmp_path, mode, enabled=True, cancel=False, opened=""):
    cfg = AppConfig()
    cfg.context.runs_dir = str(tmp_path)
    cfg.agent.auto_capture_screen = False
    cfg.agent.dry_run = True
    if opened:
        cfg.agent.device_target = "windows"
    cfg.agent.reflect_mode = "always"
    cfg.llm.timeout_s = 0.07
    model = Model(mode)
    base = SkyDiveRuntime(cfg, llm=model, asr=MockASR())
    session = SkydiveAppSession(None, base)
    session.runtime.executor = DryRunExecutor()
    if mode == "failure":
        execute = session.runtime.executor.execute

        async def failing(cmd, frame):
            return replace(await execute(cmd, frame), ok=False, error="rejected")

        session.runtime.executor.execute = failing
    session.latest_app_frame = ScreenFrame(_make_synthetic_screen(), 896, 560)
    events = []

    async def capture(kind, **data):
        events.append((kind, data))

    async def send(kind, **data):
        await session.handle_json(json.dumps({"type": kind, "data": data}))

    session.emit = capture
    try:
        capabilities = ["action_wait"] if enabled else []
        if opened and enabled:
            capabilities.append("guarded_navigation")
        await send("session.create", mode="dry-run", capabilities=capabilities)
        assert not base.track_action_wait
        await send("input.text.append", text="Read the label", local_opened=opened, guarded_navigation=bool(opened))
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


@pytest.mark.parametrize("opened", ["app", "site", "invalid"])
def test_no_replay_after_first_destination_opened_locally(tmp_path, opened):
    row, _ = asyncio.run(run_task(tmp_path, "read", opened=opened))
    assert row["outcome"] == "error"
    assert row.get("inputs_completed", 0) == int(opened != "invalid")
    assert row["retryable"] is (opened == "invalid")


@pytest.mark.parametrize("mode", ["planning", "unavailable", "no_done"])
def test_verification_outage_keeps_action_status(tmp_path, mode):
    row, phases = asyncio.run(run_task(tmp_path, mode))
    assert ("Planning" if mode == "no_done" else "Verifying") in phases
    assert row["outcome"] == ("unverified" if mode == "no_done" else "completed_unverified")
    assert row["state"] == ("stopped" if mode == "no_done" else "done")
    assert "failure" not in row and not row.get("retryable")


def test_failed_action_and_verifier_outage_still_reports_error(tmp_path):
    row, _ = asyncio.run(run_task(tmp_path, "failure"))
    assert row["outcome"] == "error"
    assert not row.get("retryable")


def test_stop_during_wait_is_not_a_timeout(tmp_path):
    row, _ = asyncio.run(run_task(tmp_path, "wait", cancel=True))
    assert row["outcome"] == "cancelled"
    assert "retryable" not in row and "failure" not in row


@pytest.mark.parametrize("mode,step,count", [("gateway", 1, 0), ("during_open", 1, 1), ("after_open", 2, 1)])
def test_partial_progress_is_not_retryable_and_durations_are_separate(tmp_path, mode, step, count):
    row, _ = asyncio.run(run_task(tmp_path, mode))
    assert row["outcome"] == "error" and row["failure_cause"] == "stream"
    assert row["provider_status"] == 429 and row["failure_step"] == step
    assert row["inputs_completed"] == count and row["retryable"] == (count == 0)
    assert row["total_s"] >= row.get("wait_s", 0)
    assert "secret-fixture" not in str(row)


def test_other_clients_keep_existing_deadlines(tmp_path):
    row, phases = asyncio.run(run_task(tmp_path, "slow", enabled=False))
    assert row["state"] == "done"
    assert "Waiting" not in phases
