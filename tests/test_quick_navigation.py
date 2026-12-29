"""Windows Quick streaming, using synthetic frames, a fake desktop and fake controls."""

import asyncio
import json
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from skydive_agent.actions.executor import DryRunExecutor
from skydive_agent.agent.quick_plan import (
    QUICK_SYSTEM,
    QuickParser,
    navigation,
    suitable,
)
from skydive_agent.agent.runtime import SkyDiveRuntime
from skydive_agent.api.skydive_session import SkydiveAppSession
from skydive_agent.audio.asr import MockASR
from skydive_agent.cli import _make_synthetic_screen
from skydive_agent.config import AppConfig, VADConfig
from skydive_agent.llm.client import LLMCallResult
from skydive_agent.types import ScreenFrame

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from windows.quick import guarded_ui, vision_uia

GOAL = "先打开「海岛」，在里面选中「自然步道」，再切换到「位置」标签。"


def test_explicit_window_title_and_names_have_no_app_allowlist():
    assert guarded_ui.parse(
        "在「研发看板」窗口里先选中「研发组」，再切到「本月」标签页，最后选择「第三周」。"
    ) == ("研发看板", ("研发组", "本月", "第三周"))
    assert guarded_ui.parse('在"Lab One"窗口中选择“测试数据”树节点') == ("Lab One", ("测试数据",))


@pytest.mark.parametrize(
    "bad",
    [
        "选中「测试」",
        "在「任意」窗口里选择「提交」",
        "在「测试」窗口里选择「」",
        "在「」窗口里选中「资料」",
        "在「工具」窗口里先选中「资料」，再",
        "在「工具」窗口里选择「A」，然后关机",
        "在「工具」窗口选择「A」再选中「A」",
        "在「工具」窗口里选择「A」，选择「B」，再选择「C」，再选择「D」",
        "在「工具」窗口里选择“ A”",
        "在工具里面点击「发送」",
        "不要在「工具」窗口选中「A」",
    ],
)
def test_reject_partial_or_unsafe_title_requests(bad):
    assert guarded_ui.parse(bad) is None


@pytest.mark.parametrize(
    ("case", "status"),
    [
        ("success", "done"),
        ("ambiguous", "no_target"),
        ("lost", "unconfirmed"),
        ("reused", "unconfirmed"),
        ("missing", "no_control"),
        ("partial", "partial"),
        ("unverified", "unverified"),
        ("cancel", "unconfirmed"),
    ],
)
def test_explicit_title_protects_against_focus_loss_and_handle_reuse(monkeypatch, case, status):
    desktop = Mock()
    desktop.candidates.return_value = []
    desktop.named_window.side_effect = [
        None if case == "ambiguous" else (101, 300),
        (101, 301) if case == "reused" else (101, 300),
    ]
    desktop.state.return_value = (102 if case == "lost" else 101, 300, 1)
    monkeypatch.setattr(guarded_ui, "Desktop", lambda: desktop)
    cancel = threading.Event()
    if case == "cancel":
        cancel.set()
    called = []

    def select(self, name):
        called.append(name)
        if case == "missing" or (case == "partial" and len(called) == 2):
            return False, "nav_missing"
        if case == "unverified":
            return False, "nav_unverified"
        return True, None

    monkeypatch.setattr(guarded_ui.Navigation, "select", select)
    outcome, _ = guarded_ui.run(("测试窗口", ("A", "B", "C")), 77, cancel, Mock(), True)
    assert outcome == status
    assert len(called) == {"done": 3, "partial": 2, "no_control": 1, "unverified": 1}.get(status, 0)
    desktop.user.SetForegroundWindow.assert_not_called()


def test_only_stream_complete_lines():
    parser = QuickParser(GOAL)
    assert not parser.feed("cli")
    assert [m.verb for m in parser.feed('ck 3 4\nnav "自然')] == ["click"]
    assert [m.args["text"] for m in parser.feed('步道"\nnav "位置"')] == ["自然步道"]
    assert [m.args["text"] for m in parser.flush()] == ["位置"]
    assert not parser.blocked


@pytest.mark.parametrize(
    "text",
    [
        'open_app "unfinished',
        'type "a" press enter',
        'open_url "file:///tmp"',
        "click 2 3 then 4 5",
        'type "hello\\nthere"',
        'type "unfinished',
        "click -1 1",
    ],
)
def test_reject_incomplete_or_compound_inputs(text):
    parser = QuickParser("Open my list")
    assert not parser.feed(text + "\nclick 30 21\n") and parser.blocked


@pytest.mark.parametrize(
    "bad",
    [
        'nav "删除"',
        "nav 8",
        'nav " "',
        'nav "字\\n段"',
        'nav "目录" true',
        'nav "位置',
        "nav " + json.dumps("x" * 50),
        'nav "发送邮件"',
        'nav "pay now"',
        "nav []",
    ],
)
def test_invalid_wire_navigation(bad):
    assert navigation(bad) is None


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ('nav "位置"', []),
        ("bogus\nclick 1 1", []),
        ('{"verb":"nav","text":"位置"}', []),
        ('click 2 3\nclick 3 4\nnav "位置"', ["click"]),
        ("click 2 3\npress enter", ["click"]),
        ('click 2 3\ntype "text"', ["click"]),
        ('click 2 3 right\nnav "位置"', ["click"]),
        ('click 2 3\nnav "未知"\nnav "位置"', ["click"]),
        ('click 2 3\nnav "自然"', ["click"]),
        ('click 2 3\nnav "位置"\nnav "自然步道"', ["click", "nav"]),
        ('click 2 3\nnav "位置"\nnav "位置"', ["click", "nav"]),
        ('click 2 3\nnav "位置"\ndone "premature"', ["click", "nav"]),
        ('say "hello"\nclick 3 3', ["say"]),
        ('say "hello"\ndone "ok"\npress x', ["say", "done"]),
    ],
)
def test_reject_unsupported_suffixes(lines, expected):
    parser = QuickParser(GOAL)
    commands = parser.feed(lines) + parser.flush()
    assert [cmd.verb for cmd in commands] == expected
    assert parser.blocked


@pytest.mark.parametrize("goal", ["不要选中位置", "支付", "Never click delete", "安装并授权", "圈出新图标"])
def test_use_full_planner_for_sensitive_or_visual_tasks(goal):
    assert not suitable(goal)


def test_bound_and_order():
    parser = QuickParser("A → B → C → D → E")
    commands = parser.feed('click 3 4\nnav "B"\nnav "C"\nnav "D"\nnav "E"\n')
    assert [cmd.verb for cmd in commands] == ["click", "nav", "nav", "nav"]
    assert parser.blocked


@pytest.mark.parametrize("state", [(2, 30, 400), (1, 31, 400), (1, 30, 401), None, "expired", "cancel"])
def test_do_not_touch_provider_if_ownership_changed(state, monkeypatch):
    desktop = Mock()
    desktop.state.return_value = (1, 30, 400)
    chain = guarded_ui.Navigation(GOAL)
    chain.begin(desktop, 1)
    if state == "expired":
        chain.expires = 0
    elif state == "cancel":
        chain.cancel.set()
    else:
        desktop.state.return_value = state
    factory = Mock()
    monkeypatch.setattr(vision_uia, "Window", factory)
    assert chain.select("位置") == (False, "nav_interrupted")
    factory.assert_not_called()


@pytest.mark.parametrize(
    "case", ["ok", "disabled", "duplicate", "wrong_role", "changed", "selected", "missing_pattern", "stopped"]
)
def test_unique_navigation_item_only(case):
    window = vision_uia.Window(1)
    window._user = Mock()
    window._user.GetForegroundWindow.return_value = 1
    window._user.IsIconic.return_value = False
    window.api = SimpleNamespace(
        UIA_TabItemControlTypeId=1,
        UIA_ListItemControlTypeId=2,
        UIA_TreeItemControlTypeId=3,
        UIA_DataItemControlTypeId=4,
    )
    item = SimpleNamespace(
        CachedIsEnabled=case != "disabled",
        CachedName="位置",
        CachedControlType=0 if case == "wrong_role" else 1,
        CurrentName="变动" if case == "changed" else "位置",
        CurrentControlType=1,
    )
    window._elements = lambda **_: [item, item] if case == "duplicate" else [item]
    pattern = SimpleNamespace(CurrentIsSelected=case == "selected")
    pattern.Select = Mock(side_effect=lambda: setattr(pattern, "CurrentIsSelected", True))
    cancel = threading.Event()

    def get_pattern(_, kind):
        assert kind == "SelectionItem"
        if case == "missing_pattern":
            raise RuntimeError("unsupported")
        if case == "stopped":
            cancel.set()
        return pattern

    window._pattern = get_pattern
    if case == "stopped":
        with pytest.raises(RuntimeError):
            window.select_navigation("位置", cancel)
    else:
        status = window.select_navigation("位置", cancel)
        assert status == (
            "done" if case in ("ok", "selected") else ("not_ready" if case == "disabled" else "nav_missing")
        )
    assert pattern.Select.call_count == (1 if case == "ok" else 0)


class Model:
    last_ttft_ms = 11

    def __init__(self):
        self.last_usage = {}
        self.prompt = []
        self.click = asyncio.Event()
        self.verifications = []

    async def stream_fast_action(self, messages):
        self.prompt.append(messages)
        if len(self.prompt) > 1:
            yield 'done "到达位置"\n'
            return
        yield "click 50 24\n"
        # First click must be acknowledged before we generate the rest of the plan.
        await asyncio.wait_for(self.click.wait(), 1)
        yield 'nav "自然步道"\nnav "位置"\n'

    async def reflect_low_thinking(self, messages):
        self.verifications.append(messages)
        return LLMCallResult(content='{"task_completed":true,"should_continue":false,"next_action_plan":""}')


async def run(tmp_path, outcome):
    cfg = AppConfig(vad=VADConfig(backend="energy"))
    cfg.context.runs_dir = str(tmp_path)
    cfg.agent.device_target = "windows"
    cfg.agent.dry_run = False
    cfg.agent.auto_capture_screen = False
    cfg.agent.post_action_settle_ms = 1
    cfg.agent.coord_space = "pixel"
    model = Model()
    executor = DryRunExecutor()
    calls = []

    async def execute(cmd, frame):
        calls.append(cmd.verb)
        if cmd.verb == "click":
            model.click.set()
        res = await DryRunExecutor.execute(executor, cmd, frame)
        if cmd.verb == "nav" and outcome.startswith("nav_"):
            return replace(res, ok=False, error=outcome)
        if cmd.verb == "click" and outcome == "rejected":
            return replace(res, ok=False, error="click rejected")
        return res

    executor.execute = execute
    data = _make_synthetic_screen()
    shots = []

    def shot(i):
        shots.append(i)
        # A synchronous fake must postdate the request even on coarse Windows clocks.
        return ScreenFrame(data, 896, 560, seq=i, ts=time.time() + 0.005)

    rt = SkyDiveRuntime(
        cfg,
        llm=model,
        executor=executor,
        asr=MockASR(),
        frame_provider=shot,
        fresh_frame_provider=shot,
        pull_after_wait=lambda: outcome != "live",
    )
    rt.track_action_wait = True
    rt.guarded_navigation = outcome != "disabled"
    try:
        await rt.submit_text(GOAL, source="text", wait=False)
        report = await asyncio.wait_for(rt._active_task, 3)
        return report["status"], calls, shots, model
    finally:
        await rt.aclose()


@pytest.mark.parametrize(
    "case", ["ok", "nav_missing", "nav_interrupted", "nav_unverified", "disabled", "live", "rejected"]
)
def test_streaming_runtime(tmp_path, case):
    status, calls, shots, model = asyncio.run(run(tmp_path, case))
    if case in ("disabled", "live"):
        assert QUICK_SYSTEM != model.prompt[0][0]["content"]
    else:
        assert QUICK_SYSTEM == model.prompt[0][0]["content"]
        assert GOAL in str(model.prompt[0][-1])
    if case in ("nav_interrupted", "nav_unverified"):
        assert status == "unverified" and calls == ["click", "nav"] and len(model.prompt) == 1
        return
    if case == "ok":
        assert calls == ["click", "nav", "nav", "done"]
        assert len(shots) == 2
    elif case == "nav_missing":
        assert calls == ["click", "nav", "done"]
        assert "No further input" in str(model.prompt[1][-1])
        assert model.prompt[1][0]["content"] != QUICK_SYSTEM
    else:
        assert "nav" not in calls
    assert len(model.prompt) == 2 and model.verifications
    assert QUICK_SYSTEM != model.verifications[0][0]["content"]
    if case != "rejected":
        assert status == "completed"


def test_wire_does_not_send_again_when_ack_lost(tmp_path):
    async def check():
        cfg = AppConfig(vad=VADConfig(backend="energy"))
        cfg.context.runs_dir = str(tmp_path)
        cfg.agent.device_target = "windows"
        cfg.agent.auto_capture_screen = False
        base = SkyDiveRuntime(cfg, llm=Model(), asr=MockASR())
        session = SkydiveAppSession(None, base)
        session._start_task = AsyncMock()
        session.request_cmd = AsyncMock(return_value=None)
        session._should_pull_after_wait = lambda: True
        cmd = navigation('nav "位置"')
        try:
            for supported, enabled in ((False, True), (True, False), (True, True)):
                session.client_capabilities = {"guarded_navigation"} if supported else set()
                await session.handle_json(
                    json.dumps(
                        {"type": "input.text.append", "data": {"text": GOAL, "guarded_navigation": enabled}}
                    )
                )
                res = await session.runtime.executor.execute(cmd, None)
                assert not res.ok and res.error == (
                    "nav_unverified" if enabled and supported else "nav_disabled"
                )
            session.request_cmd.assert_awaited_once()
        finally:
            await session.runtime.aclose()
            await base.aclose()

    asyncio.run(check())
