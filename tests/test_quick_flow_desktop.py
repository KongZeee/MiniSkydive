"""Generated frames and isolated files only. No real desktop, browser or Office application required."""

import asyncio
import io
import json
import os
import queue
import sys
import threading
import time
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image, ImageDraw

from skydive_agent.agent.quick_flow import valid_export
from skydive_agent.types import ScreenFrame
from windows.quick import (
    flow_desktop,
    flow_vision,
    guarded_ui,
    office_tools,
    task_status,
)


def test_frame_cache_is_optional_bounded_and_never_defaults_to_the_latest():
    from windows.miniskydive_win import _FramePublisher

    async def send(data):
        if isinstance(data, str):
            assert "foreground" not in data and "998877" not in data

    async def check():
        enabled = False
        frames = _FramePublisher(SimpleNamespace(send=send), time.monotonic(), retain_visual=lambda: enabled)
        raw = shot((75, 80))
        await frames.publish(raw, "meta", foreground=(998877, 998878))
        assert frames.foreground_for(1) == (998877, 998878)
        assert frames.foreground_for(2) is None
        assert not frames.observed(1) and not frames.latest.jpeg_bytes
        enabled = True
        for _ in range(13):
            await frames.publish(raw, "meta")
        assert frames.observed(2) is None
        assert frames.observed("3").jpeg_bytes == raw.jpeg_bytes
        assert not frames.observed(None)
        large = replace(raw, jpeg_bytes=b"0" * (3 * 1024 * 1024 + 1))
        await frames.publish(large, "meta")
        await frames.publish(large, "meta")
        assert frames.observed(15) is None and frames.observed(16)
        frames.select_target("new")
        assert frames.foreground_for(1) is None
        assert frames.observed(16) is None
        await frames.publish(raw, "meta")
        frames.clear_visual()
        assert frames.observed(17) is None

    asyncio.run(check())


def shot(*points, color="#1658ac"):
    canvas = Image.new("RGB", (380, 260), "#fbfbfd")
    paint = ImageDraw.Draw(canvas)
    for x, y in points:
        paint.rounded_rectangle((x - 18, y - 20, x + 18, y + 20), radius=6, fill=color)
        paint.polygon([(x - 9, y - 8), (x + 10, y - 1), (x - 7, y + 13)], fill="#fcdf27")
    buf = io.BytesIO()
    canvas.save(buf, "JPEG", quality=94)
    return ScreenFrame(buf.getvalue(), 380, 260, display_id="tag", display_bounds=(100, 20, 380, 260))


def test_fresh_region_ignores_unrelated_changes_but_rejects_moved_or_lost_target():
    before = shot((55, 52))
    cancel = threading.Event()
    latest = shot((55, 52), (290, 180))
    watcher = flow_vision.Observer(lambda: latest, cancel)
    assert watcher.target_current(before, 55, 52)
    latest = shot((101, 96))
    assert not watcher.target_current(before, 55, 52)
    latest = replace(before, display_id="new")
    assert not watcher.target_current(before, 55, 52)
    latest = before
    cancel.set()
    assert not watcher.target_current(before, 55, 52)


def test_late_ocr_cannot_supply_evidence_for_new_target_or_window():
    old, new = shot((55, 52)), shot((72, 80))
    release, started, cancel = threading.Event(), threading.Event(), threading.Event()
    frame = old

    def read(image):
        if image is old:
            started.set()
            release.wait(1)
        return ("before",) if image is old else ("after",)

    watcher = flow_vision.Observer(lambda: frame, cancel, read=read, interval=0.002)
    watcher.start()
    try:
        assert started.wait(1)
        frame = new
        watcher.invalidate()
        release.set()
        deadline = time.monotonic() + 1.5
        while watcher.lines(new) != ("after",) and time.monotonic() < deadline:
            assert not watcher.lines(old)
            time.sleep(0.005)
        assert watcher.lines(new) == ("after",)
        assert not watcher.lines(replace(new, display_bounds=(0, 0, 380, 260)))
        assert not watcher.lines(old)
    finally:
        cancel.set()
        release.set()
        watcher.wake.set()
        watcher.thread.join(1)
    assert not watcher.lines(new)
    assert not watcher.thread.is_alive() and watcher.frame is watcher.result is None


def test_unique_template_moves_and_refuses_ambiguous_or_featureless_patches():
    pytest.importorskip("cv2")
    reference = shot((64, 74))
    matcher = flow_vision.Template(reference, 64, 74)
    moved = shot((264, 118))
    assert matcher.find(moved) == (264, 118)
    assert matcher.departed(moved, (64, 74))
    assert not matcher.departed(moved, (264, 118))
    assert not matcher.find(shot())
    assert not matcher.find(shot((264, 118), color="#ca3524"))
    with pytest.raises(ValueError, match="Ambiguous"):
        matcher.find(shot((64, 74), (264, 118)))
    with pytest.raises(ValueError, match="Display changed"):
        matcher.find(replace(reference, display_id=22))
    with pytest.raises(ValueError):
        flow_vision.Template(shot(), 104, 104)
    with pytest.raises(ValueError):
        flow_vision.Template(reference, 4, 4)


@pytest.mark.parametrize(
    "first,second,valid",
    [
        ("https://example.com", "https://example.org/about", True),
        ("https://example.com", "https://example.com", False),
        ("https://example.com", "file:///tmp/text.txt", False),
        ("https://example.com", "javascript:noop()", False),
        ("https://example.com", "https://untrusted@site.invalid", False),
        ("https://example.com", "http://127.0.0.1:9911/new", False),
        ("http://127.0.0.1:8383/a", "http://127.0.0.1:8383/b", True),
        ("http://127.0.0.1:8383/a", "http://127.0.0.1:8888/b", False),
        ("http://example.com", "https://example.com", False),
        ("https://example.com", "https://bad\\test/abc", False),
    ],
)
def test_web_link_boundaries(first, second, valid):
    assert flow_desktop._link_allowed(first, second) is valid


def session():
    desktop = SimpleNamespace(state=lambda: (700, 9999999, 84))
    owner = SimpleNamespace(
        display_target="auto",
        allow_navigation=True,
        input_blocked=lambda: False,
        prior_window=(700, 9999999),
        dock_hwnd=11,
    )
    run = flow_desktop.Run(owner, "3", "勾选「状态」", lambda: None, desktop=desktop)
    owner.flow = run
    return owner, run


@pytest.mark.parametrize("pause", ["manual_hold", "voice_hold", "typing_task"])
def test_pause_during_uia_write_can_observe_but_never_authorize_more_input(pause):
    client, run = session()
    client.input_blocked = lambda: bool(getattr(client, pause, False))
    item = SimpleNamespace(
        CurrentName="状态", CachedName="状态", CurrentIsOffscreen=False,
        CurrentIsPassword=False, CurrentIsEnabled=True, CurrentControlType=1, CachedControlType=1,
    )

    def guard(token):
        if token.is_set():
            raise RuntimeError("cancelled")

    win = SimpleNamespace(_guard=guard)
    change = Mock(side_effect=lambda: setattr(client, pause, True))
    assert run._commit(win, item, change)
    assert run.is_set() and run.lost()
    assert flow_desktop._Readback(run).confirm(win, lambda: True)
    with pytest.raises(RuntimeError, match="cancelled"):
        run._commit(win, item, change)
    change.assert_called_once()


@pytest.mark.parametrize("reason", ["window", "keyboard", "replaced", "stop", "cancel", "display", "unsent"])
def test_readback_never_crosses_an_ownership_boundary(reason):
    client, run = session()
    run.sent = reason != "unsent"
    proof = flow_desktop._Readback(run)
    if reason == "window":
        run.desktop.state = lambda: (705, 9999999, 84)
    elif reason == "keyboard":
        run.desktop.state = lambda: (700, 9999999, 85)
    elif reason == "replaced":
        client.flow = None
    elif reason == "stop":
        run.close()
    elif reason == "cancel":
        client.control_hold = True
    elif reason == "display":
        client.display_target = "new"
    assert proof.is_set()


def test_pause_does_not_expire_and_stop_remains_final(monkeypatch):
    client, run = session()
    client.input_blocked = lambda: True
    assert run.is_set()
    future = flow_desktop.time.monotonic() + 900
    monkeypatch.setattr(flow_desktop.time, "monotonic", lambda: future)
    client.input_blocked = lambda: False
    assert not run.is_set() and not run.lost()
    run.close()
    assert run.is_set()


def test_editor_handoff_never_rebinds_to_a_different_application():
    client, run = session()
    dock = (11, os.getpid(), 133)
    run.desktop.state = lambda: dock
    client.prior_window = (800, 56)
    run.return_from_editor()
    assert run.lost()
    client.prior_window = (700, 9999999)
    run.return_from_editor()
    assert not run.lost() and run.prior == (700, 9999999)
    assert run.anchor == dock
    client.display_target = "external"
    assert run.is_set()
    run.close()
    client.display_target = "auto"
    assert run.is_set()


class InputDesktop:
    def __init__(self, owner):
        self.origin = owner.prior_window
        self.dock = (owner.dock_hwnd, os.getpid())
        self.front = self.dock
        self.stamp = 84
        self.moved = None
        self.position = (20, 30)
        self.down = set()
        self.transitions = []
        self.restores = 0
        self.user = SimpleNamespace(SetForegroundWindow=self.restore)

    def state(self):
        if self.transitions:
            self.front = self.transitions.pop(0)
        return (*self.front, self.stamp) if self.front else None

    def describe(self, hwnd):
        assert hwnd == self.origin[0]
        return SimpleNamespace(value=self.origin)

    def identity(self, hwnd):
        return self.origin if hwnd == self.origin[0] else None

    def point(self, x, y):
        return self.origin[0]

    def restore(self, hwnd):
        assert hwnd.value == self.origin[0]
        self.restores += 1
        self.transitions = [self.dock, None, self.origin]
        return True

    def key_down(self, button):
        return button in self.down

    def pointer(self):
        return self.position

    def motion_at(self, position, stamp):
        return stamp == self.moved


def dock_run(*, held=False):
    owner, old = session()
    old.close()
    desk = InputDesktop(owner)
    if held:
        desk.down.add(13)
    owner.flow = flow_desktop.Run(owner, "5", "勾选「状态」", lambda: None, desktop=desk)
    return owner.flow, desk


def test_enter_up_then_async_foreground_handoff_and_pointer_motion():
    run, desk = dock_run(held=True)
    desk.down.clear()
    desk.stamp += 1
    assert run._bind() and desk.restores == 1 and run.anchor[:2] == desk.origin
    for i in range(3):
        desk.position = (20 + i, 30)
        desk.stamp = desk.moved = desk.stamp + 1
        assert not run.lost()
    # A second keyboard event must not inherit permission from submission.
    desk.stamp += 1
    assert run.lost() and run.stop_reason == "input"
    desk.stamp = desk.moved = desk.stamp + 1
    assert run.lost()


def test_dock_can_give_back_focus_before_first_action_without_reactivating():
    run, desk = dock_run()
    desk.front = desk.origin
    assert run._bind() and desk.restores == 0
    assert run.anchor[:2] == desk.origin


@pytest.mark.parametrize("change", ["focus", "pid", "hwnd", "prior", "expired", "click", "unproven", "failed"])
def test_handoff_does_not_ignore_other_activity_or_steal_focus(change, monkeypatch):
    run, desk = dock_run(held=change == "expired")
    if change == "focus":
        desk.front = (500, 890)
    elif change == "pid":
        desk.front = (desk.origin[0], 1234)
    elif change == "hwnd":
        desk.front = (500, desk.origin[1])
    elif change == "prior":
        run.owner.prior_window = (600, 78)
    elif change == "expired":
        desk.down.clear()
        desk.stamp += 1
        monkeypatch.setattr(flow_desktop.time, "monotonic", lambda: run.activity.release_by + 2)
    elif change == "click":
        desk.down.add(1)
        desk.stamp = desk.moved = 88
    elif change == "unproven":
        desk.position = (31, 52)
        desk.stamp += 1
    else:
        desk.user.SetForegroundWindow = lambda hwnd: False
    assert not run._bind() and desk.restores == 0
    assert run.stop_reason in ("input", "window", "focus")


def test_third_window_interrupts_pending_activation_even_if_original_would_follow():
    run, desk = dock_run()

    def switch(hwnd):
        desk.transitions = [None, (300, 45), desk.origin]
        return True

    desk.user.SetForegroundWindow = switch
    assert not run._bind() and run.stop_reason == "window"
    assert desk.transitions == [desk.origin]


@pytest.mark.parametrize("case", ["delay", "late_model", "other_app", "other_window", "user_input", "timeout"])
def test_launch_requires_matching_process_without_user_input(case, monkeypatch):
    run, desk = dock_run()
    assert run._bind()
    launched = (987, 432)
    monkeypatch.setattr(
        flow_desktop.local_apps,
        "Windows",
        lambda: SimpleNamespace(matches=lambda hwnd, app: app == flow_desktop.local_apps.BROWSER and case != "other_app"),
    )
    run.after_launch(SimpleNamespace(verb="open_url"))
    desk.front = launched
    if case in ("late_model", "other_window"):
        run._note_launch_window(desk.state())
    if case == "other_window":
        desk.front = (998, launched[1])
    if case == "user_input":
        desk.stamp += 1
    if case in ("late_model", "timeout"):
        deadline = run.launch[1]
        monkeypatch.setattr(flow_desktop.time, "monotonic", lambda: deadline + 12)
    if case in ("delay", "late_model"):
        assert not run.lost() and run.anchor[:2] == launched
        desk.front = desk.origin
    assert run.lost()


def test_only_own_successful_input_advances_the_input_stamp():
    run, desk = dock_run()
    assert run._bind()
    with run.injecting():
        desk.stamp += 1
        run.after_external_input()
    assert not run.lost() and not run.activity.sending
    desk.stamp += 1
    assert run.lost()
    assert "鼠标" in task_status.stopped(run.stop_reason, True)
    assert "window" in task_status.stopped("window", False)
    assert "原窗口" in task_status.stopped("focus", True)


@pytest.fixture
def quick_client(monkeypatch):
    win = Path(__file__).resolve().parents[1] / "windows"
    monkeypatch.syspath_prepend(str(win))
    monkeypatch.syspath_prepend(str(win / "quick"))
    import transport

    client = transport.Client.__new__(transport.Client)
    client.ui_queue, client.stop_flag = queue.Queue(), threading.Event()
    client.control_hold = client.voice_hold = client.live_on = False
    client.allow_flow = client.allow_navigation = client.owns_backend = True
    client.dock_hwnd, client.prior_window = 11, (700, 9999999)
    client.display_target, client.navigation = "auto", None
    client.executor = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(ok=True, error=None)))
    desk = InputDesktop(client)
    client.flow = transport.flow_desktop.Run(client, "5", "勾选「状态」", lambda: None, desktop=desk)
    client.flow.vision.target_current = lambda *_: True
    frame = shot((55, 52))
    frames = SimpleNamespace(lookup=lambda _: frame, observed=lambda _: frame, latest=frame)
    return client, desk, frames, transport


@pytest.mark.parametrize("verb", ["move", "scroll"])
def test_pointer_actions_do_not_forget_dock_return_target(quick_client, verb):
    client, desk, frames, _ = quick_client
    command = SimpleNamespace(verb=verb, args={"x": 55, "y": 52, "dy": 30})
    assert asyncio.run(client._execute_frame_action(command, None, frames, 1)) == (True, None)
    assert client.flow._bind() and desk.restores == 1 and client.flow.anchor[:2] == desk.origin


@pytest.mark.parametrize(
    "goal, expected",
    [
        ("用鼠标打开微信，给测试联系人发一句话", "微信"),
        ("请帮我用鼠标打开微信给测试联系人发一句话", "微信"),
        ("请用鼠标点击任务栏上的微信图标，然后看一下界面", "微信"),
        ("用鼠标双击桌面上的画图图标", "画图"),
        ("切换到记事本，再输入测试", "记事本"),
        ("Open Microsoft Edge and show the page", "Edge"),
        ("use the mouse to open WeChat, then look at the screen", "微信"),
        ("给某人输入“打开微信”", None),
        ("不要打开微信", None),
        ("打开微信支付", None),
        ("打开微信或者QQ", None),
        ("如果找不到就打开微信", None),
        ("请点击图标", None),
        ("open wechat.exe --settings", None),
        ("打开微信.com", None),
        ("打开自定义聊天工具", None),
    ],
)
def test_mouse_launch_requires_an_explicit_app_in_the_opening_clause(goal, expected):
    apps = flow_desktop.local_apps
    assert apps.mouse_open_target(goal) == (apps.by_name(expected) if expected else None)


def test_shell_and_wechat_main_require_os_identity_and_unique_main():
    apps = flow_desktop.local_apps
    win = apps.Windows.__new__(apps.Windows)
    win.class_name = lambda hwnd: "Shell_TrayWnd"
    win.executable = lambda hwnd: "explorer.exe"
    win.pid = lambda hwnd: 351
    assert win.is_launcher((9, 351))
    assert not win.is_launcher((9, 352))
    win.executable = lambda hwnd: "other.exe"
    assert not win.is_launcher((9, 351))
    win.executable = lambda hwnd: "explorer.exe"
    win.class_name = lambda hwnd: "CabinetWClass"
    assert not win.is_launcher((9, 351))
    win.matches = lambda *args: True
    win.standalone = lambda hwnd: True
    win.user = SimpleNamespace(IsIconic=lambda hwnd: False)
    win.wechat_main = lambda: None
    assert not win.opened_main((9, 351), apps.WECHAT)
    win.wechat_main = lambda: SimpleNamespace(hwnd=9, pid=351)
    assert win.opened_main((9, 351), apps.WECHAT)
    assert not win.opened_main((12, 351), apps.WECHAT)
    assert not win.opened_main((9, 352), apps.WECHAT)
    win.standalone = lambda hwnd: False
    assert not win.opened_main((9, 351), apps.WECHAT)


@pytest.fixture
def shell_click(quick_client, monkeypatch):
    client, desk, frames, transport = quick_client
    run = client.flow
    run.goal = "用鼠标打开微信，查看窗口"
    desk.app = (823, 555)
    desk.other = (912, 777)
    desk.input_stamp = lambda: desk.stamp
    desk.launcher = True
    apps = transport.flow_desktop.local_apps
    win = SimpleNamespace(
        is_launcher=lambda pair: desk.launcher and pair == desk.origin,
        executable=lambda hwnd: "weixin.exe" if hwnd == desk.app[0] else "other.exe",
        opened_main=lambda pair, app: pair == desk.app and app == apps.WECHAT,
    )
    monkeypatch.setattr(apps, "Windows", lambda: win)
    frames.latest = replace(frames.latest, seq=7)
    frames.clear_visual = Mock()
    click = SimpleNamespace(verb="click", args={"x": 55, "y": 52})
    return client, desk, frames, click


@pytest.fixture
def follow_windows(shell_click):
    import transport

    client, desk, frames, click = shell_click
    client.flow.close()
    client.stop_on_takeover = False
    client.flow = transport.flow_desktop.Run(client, "5", "勾选「状态」", lambda: None, desktop=desk)
    client.flow.vision.target_current = lambda *_: True
    frames.windows = {7: desk.dock}
    frames.foreground_for = frames.windows.get
    return client, desk, frames, click


def test_stop_on_takeover_requires_explicit_false(quick_client, monkeypatch, tmp_path):
    from skydive_agent.config import AppConfig

    client, _, _, transport = quick_client
    path = tmp_path / "preferences.json"
    monkeypatch.setattr(transport.ms, "_win_settings_path", lambda: path)
    monkeypatch.setattr(transport, "list_windows_displays", list)
    monkeypatch.setattr(transport, "load_config", lambda _: AppConfig())
    assert transport.preferences()["stop_on_takeover"] is True
    for bad in ("false", 0, None):
        with pytest.raises(ValueError, match="stop_on_takeover"):
            transport.save_options({"stop_on_takeover": bad})
    config = transport.save_options({"stop_on_takeover": False})
    assert transport.preferences()["stop_on_takeover"] is False
    client.options(config)
    assert not client.stop_on_takeover
    assert client.flow.stop_on_takeover  # The current task retains the original policy.
    assert transport.save_options({"stop_on_takeover": True})["stop_on_takeover"] is True


@pytest.mark.parametrize("committed", [False, True])
def test_focus_race_at_native_dispatch_distinguishes_partial_input(follow_windows, committed):
    client, desk, frames, _ = follow_windows
    client.executor.input_commits = 0
    desk.front = desk.origin
    frames.windows[7] = desk.front

    async def worker(*_):
        assert not await asyncio.to_thread(client._input_cancelled)
        client.executor.input_commits += int(committed)
        desk.front = desk.other
        assert await asyncio.to_thread(client._input_cancelled)
        return SimpleNamespace(ok=False, error="superseded")

    client.executor.execute.side_effect = worker
    cmd = SimpleNamespace(verb="type", args={"text": "sample"})
    result = asyncio.run(client._execute_frame_action(cmd, None, frames, 7))
    assert result == (False, "input_unverified" if committed else "foreground_changed")
    assert client.flow.closed == committed and not client.flow.revoked
    client.executor.execute.assert_awaited_once()


def test_navigation_ignores_input_but_drops_old_labels_on_switch(follow_windows):
    _, desk, _, _ = follow_windows
    nav = guarded_ui.Navigation("选中「状态」", stop_on_takeover=False)
    nav.begin(desk, desk.dock[0])
    desk.down.add(1)
    desk.stamp += 1
    assert not nav.is_set()
    desk.front = desk.other
    assert nav.select("状态") == (False, "nav_missing")
    assert not nav.cancel.is_set()
    nav.begin(desk, desk.other[0])
    assert not nav.is_set()
    nav.cancel.set()
    assert nav.is_set()


def test_named_burst_after_dock_return_does_not_require_a_new_model_turn(follow_windows):
    client, desk, frames, _ = follow_windows
    run = client.flow
    assert run.prepare_frame(frames, 7, named=True) and run._bind()
    assert desk.front == desk.origin and desk.restores == 1
    assert run.prepare_frame(frames, 7, named=True)
    assert not run.prepare_frame(frames, 7)
    desk.front = desk.other
    assert not run.prepare_frame(frames, 7, named=True)


def test_verified_opening_can_handoff_a_fresh_screen_without_retargeting_labels(follow_windows, monkeypatch):
    import local_start

    _, desk, _, _ = follow_windows
    monkeypatch.setattr(local_start.guarded_ui, "Desktop", lambda: desk)
    job = local_start.Opening(stop_on_takeover=False, anchor=desk.state(), expiry=time.monotonic() + 2)
    desk.front = desk.other
    assert job.current()
    job.labels = ("设置",)
    assert not job.current()
    desk.front = desk.dock
    desk.stamp += 1
    assert job.current()
    job.cancel.set()
    assert not job.current()


def test_manual_switch_while_waiting_for_registered_launch(follow_windows, monkeypatch):
    import transport

    client, desk, _, _ = follow_windows
    apps = transport.flow_desktop.local_apps
    win = SimpleNamespace(matches=lambda hwnd, app: hwnd == desk.app[0] and "notepad.exe" in app.processes)
    monkeypatch.setattr(apps, "Windows", lambda: win)

    async def check():
        desk.front = desk.other
        desk.stamp += 1
        item = {"mode": "drive", "cmd_id": "7", "flow_task": "5", "launch": ["open_app", "记事本"]}
        job = asyncio.create_task(client.execute_launch(item))
        await asyncio.sleep(0.04)
        assert not job.done()
        desk.front = desk.app
        desk.stamp += 1
        return await asyncio.wait_for(job, 1.0)

    assert asyncio.run(check()) == (True, None)
    client.executor.execute.assert_awaited_once()
    assert client.flow.anchor[:2] == desk.app


def test_multi_application_round_trip_and_input_stamp(follow_windows):
    client, desk, frames, click = follow_windows
    run = client.flow
    assert not run.activity.available
    key = SimpleNamespace(verb="hotkey", args={"keys": ["alt", "tab"]})

    async def dispatch(*_):
        desk.stamp += 1
        if desk.front == desk.dock:
            desk.front = None
            asyncio.get_running_loop().call_later(0.04, setattr, desk, "front", desk.app)
        else:
            desk.front = desk.app if desk.front == desk.other else desk.other
        return SimpleNamespace(ok=True, error=None)

    client.executor.execute.side_effect = dispatch
    for seq, expected in enumerate((desk.app, desk.other, desk.app, desk.other), 7):
        frames.windows[seq] = desk.front
        frames.latest = replace(frames.latest, seq=seq)
        desk.stamp += 3
        desk.down.add(1)
        assert asyncio.run(client._execute_frame_action(click if seq == 7 else key, None, frames, seq)) == (True, None)
        assert run.anchor[:2] == expected and not run.lost()
        assert asyncio.run(client._execute_frame_action(key, None, frames, seq)) == (False, "foreground_changed")
    assert client.executor.execute.await_count == 4 and not run.activity.intervened
    assert frames.clear_visual.call_count == 4


@pytest.mark.parametrize("verb", ["type", "click", "press", "scroll", "nav", "move", "drag"])
def test_manual_switch_requires_the_new_window_picture(follow_windows, verb):
    client, desk, frames, _ = follow_windows
    desk.front = desk.app
    stale = SimpleNamespace(verb=verb, args={})
    assert asyncio.run(client._execute_frame_action(stale, None, frames, 7)) == (False, "foreground_changed")
    client.executor.execute.assert_not_awaited()
    frames.windows[8] = desk.app
    desk.stamp += 1
    key = SimpleNamespace(verb="press", args={"keys": ["tab"]})
    assert asyncio.run(client._execute_frame_action(key, None, frames, 8)) == (True, None)
    assert client.flow.anchor[:2] == desk.app and not client.flow.revoked
    client.executor.execute.assert_awaited_once()


def test_named_action_rebinds_between_frames_only(follow_windows):
    client, desk, frames, _ = follow_windows
    run = client.flow
    desk.front = desk.app
    run._named = Mock(return_value={"status": "verified", "sent": False})
    item = {"flow": ["check", "状态", True], "flow_task": "5", "frame_seq": 7, "mode": "drive", "size": [400, 300]}
    assert asyncio.run(run.execute(item, frames)) == {"status": "refresh", "sent": False}
    assert not run.closed and not run.writes
    run._named.assert_not_called()
    frames.windows[8] = desk.app
    assert asyncio.run(run.execute(dict(item, frame_seq=8), frames))["status"] == "verified"
    assert run.anchor[:2] == desk.app
    run._named.assert_called_once()


@pytest.mark.parametrize("reason", ["replacement", "manual_hold", "voice_hold", "typing_task", "close", "control_hold"])
def test_following_windows_preserves_explicit_interruptions(follow_windows, reason):
    client, _, frames, click = follow_windows
    run = client.flow
    if reason == "replacement":
        run.close()
        client.flow = None
    elif reason == "close":
        run.close()
    else:
        setattr(client, reason, True)
    assert run.is_set() and not run.prepare_frame(frames, 7)
    if reason != "replacement":
        assert not asyncio.run(client._execute_frame_action(click, None, frames, 7))[0]
    client.executor.execute.assert_not_awaited()


@pytest.mark.parametrize("start", ["immediate", "taskbar", "previous", "no_foreground"])
def test_taskbar_click_only_resumes_on_new_app_observation(shell_click, start):
    client, desk, frames, click = shell_click
    run = client.flow

    async def dispatch(*_):
        desk.stamp += 1
        desk.front = {
            "immediate": desk.app, "taskbar": desk.origin, "previous": desk.dock, "no_foreground": None,
        }[start]
        asyncio.get_running_loop().call_later(0.04, setattr, desk, "front", desk.app)
        return SimpleNamespace(ok=True, error=None)

    client.executor.execute.side_effect = dispatch
    assert asyncio.run(client._execute_frame_action(click, None, frames, 7)) == (True, None)
    assert run.anchor[:2] == desk.app and not run.lost() and run.prior is None
    frames.clear_visual.assert_called_once()
    assert not run.launcher_target(desk.origin)
    key = SimpleNamespace(verb="press", args={"keys": ["tab"]})
    for seq in (None, 6, 7):
        assert asyncio.run(client._execute_frame_action(key, None, frames, seq)) == (False, "visual_target_changed")
    client.executor.execute.assert_awaited_once()
    client.executor.execute.side_effect = None
    frames.latest = replace(frames.latest, seq=8)
    assert asyncio.run(client._execute_frame_action(key, None, frames, 8)) == (True, None)
    desk.front = desk.other
    assert asyncio.run(client._execute_frame_action(key, None, frames, 9)) == (False, "desktop_taken_over")
    assert client.executor.execute.await_count == 2


@pytest.mark.parametrize(
    "case", ["other_app", "real_input", "outside_shell", "no_request", "right_click", "swapped", "pause", "wrong_then_app"]
)
def test_taskbar_launch_never_grants_unrelated_input(shell_click, case):
    client, desk, frames, click = shell_click
    run = client.flow
    if case == "outside_shell":
        desk.launcher = False
    if case == "no_request":
        run.goal = "我想查查微信的使用说明"
    if case == "right_click":
        click.verb = "right_click"

    async def dispatch(*_):
        desk.stamp += 1
        desk.front = desk.other if case == "other_app" else desk.app
        if case in ("real_input", "swapped", "pause", "wrong_then_app"):
            desk.front = desk.origin

            def interfere():
                if case == "real_input":
                    desk.stamp += 1
                elif case == "swapped":
                    client.flow = None
                elif case == "pause":
                    client.manual_hold = True
                else:
                    run._note_launch_window((*desk.other, desk.stamp))
                desk.front = desk.app

            asyncio.get_running_loop().call_later(0.015, interfere)
        return SimpleNamespace(ok=True, error=None)

    client.executor.execute.side_effect = dispatch
    expected = "superseded" if case in ("swapped", "pause") else "desktop_taken_over"
    assert asyncio.run(client._execute_frame_action(click, None, frames, 7)) == (False, expected)
    assert run.anchor[:2] == desk.dock and not run.activity.sending
    if case == "real_input":
        assert run.stop_reason == "input"
    client.executor.execute.assert_awaited_once()
    frames.clear_visual.assert_not_called()


def test_launcher_without_verified_window_stops_once(shell_click, monkeypatch):
    client, _, frames, click = shell_click
    run = client.flow
    original = run.confirm_launch

    async def timeout():
        run.launch = (run.launch[0], time.monotonic() - 0.1)
        return await original()

    monkeypatch.setattr(run, "confirm_launch", timeout)
    assert asyncio.run(client._execute_frame_action(click, None, frames, 7)) == (False, "desktop_taken_over")
    assert run.stop_reason == "launch" and run.lost()
    assert "未能确认" in task_status.stopped(run.stop_reason, True)
    client.executor.execute.assert_awaited_once()


def test_early_input_preserves_only_the_original_enter_release():
    run, desk = dock_run(held=True)
    deadline = run.activity.release_by
    with run.injecting():
        desk.stamp += 1
        assert run.after_external_input()
    assert run.activity.release_by == deadline
    desk.down.clear()
    desk.stamp += 1
    assert run._bind() and not run.activity.return_held
    desk.stamp += 1
    assert run.lost()


def test_type_chunks_stop_when_focus_switches(quick_client, monkeypatch):
    from skydive_agent.actions import windows_executor as executor

    client, desk, frames, _ = quick_client
    assert client.flow._bind()
    command = SimpleNamespace(verb="type", args={"text": "A" * 95})
    monkeypatch.setattr(executor, "enable_windows_dpi_awareness", lambda: None)
    monkeypatch.setattr(executor, "get_windows_virtual_bounds", lambda: (0, 0, 380, 260))
    monkeypatch.setattr(executor, "check_windows_uipi_target", lambda *_: (True, ""))
    engine = executor.WindowsExecutor()
    engine.input_cancelled = client._input_cancelled
    batches = []

    def simulated_send(events):
        batches.append(len(events))
        desk.front = (996, 780)

    monkeypatch.setattr(engine, "_send_inputs", simulated_send)

    async def run():
        with client.flow.injecting(), pytest.raises(InterruptedError):
            await asyncio.to_thread(engine._exec_win32_sync, command, frames.latest)

    asyncio.run(run())
    assert batches == [64] and client.flow.lost()


@pytest.mark.parametrize("switch", ["click", "other", "reused", "drag", "replacement"])
def test_input_worker_keeps_original_run_and_destination_across_threads(quick_client, switch):
    client, desk, frames, _ = quick_client
    run = client.flow
    command = SimpleNamespace(verb="click", args={"x": 55, "y": 52})
    if switch == "drag":
        command = SimpleNamespace(verb="drag", args={"x1": 55, "y1": 52, "x2": 61, "y2": 70})
    checks = []

    async def execute(*_):
        checks.append(await asyncio.to_thread(client._input_cancelled))
        desk.stamp += 1
        if switch == "replacement":
            client.flow = None
        else:
            desk.front = {"click": desk.origin, "reused": (desk.origin[0], 667)}.get(switch, (800, 22))
        checks.append(await asyncio.to_thread(client._input_cancelled))
        return SimpleNamespace(ok=True, error=None)

    client.executor.execute = execute
    ok, error = asyncio.run(client._execute_frame_action(command, None, frames, 1))
    assert checks == [False, switch != "click"]
    assert not run.activity.sending and not client._input_cancelled()
    if switch == "click":
        assert ok and run.anchor[:2] == desk.origin and not run.lost()
    else:
        assert not ok and error == ("superseded" if switch == "replacement" else "desktop_taken_over")
        assert run.anchor[:2] == desk.dock and run.lost()


@pytest.mark.parametrize("reason", ["voice_hold", "manual_hold", "typing_task", "replacement"])
def test_interruption_during_visual_recheck_does_not_report_takeover(quick_client, reason):
    client, _, frames, _ = quick_client

    def interrupt(*_):
        if reason == "replacement":
            client._end_flow()
        else:
            setattr(client, reason, "5" if reason == "typing_task" else True)
        return True

    client.flow.vision.target_current = interrupt
    command = SimpleNamespace(verb="click", args={"x": 55, "y": 52})
    expected = "superseded" if reason == "replacement" else "visual_target_changed"
    assert asyncio.run(client._execute_frame_action(command, None, frames, 1)) == (False, expected)
    client.executor.execute.assert_not_called()


def test_navigation_accepts_motion_but_latches_a_manual_click():
    run, desk = dock_run()
    assert run._bind()
    chain = guarded_ui.Navigation("选择「天气」")
    chain.begin(desk, desk.origin[0])
    desk.stamp = desk.moved = desk.stamp + 1
    assert not chain.is_set()
    desk.stamp += 1
    assert chain.is_set()
    desk.stamp = desk.moved = desk.stamp + 1
    assert chain.is_set()


@pytest.mark.parametrize("verb", ["type", "click"])
def test_pause_resume_between_preflight_and_dispatch_drops_stale_action(quick_client, verb):
    client, _, frames, _ = quick_client

    def resumed(*args):
        client.flow.refresh_required = True
        return True

    client.flow.vision.target_current = client.flow._bind = resumed
    command = SimpleNamespace(verb=verb, args={"x": 55, "y": 52, "text": "stale"})
    assert asyncio.run(client._execute_frame_action(command, None, frames, 1)) == (False, "visual_target_changed")
    assert not client.flow.refresh_required
    client.executor.execute.assert_not_called()


@pytest.mark.parametrize("record", [
    ["open_url", "file:///example"], ["open_url", "https://user:pass@example.org/"],
    ["open_url", "javascript:alert(1)"], ["open_app", "example.exe && whoami"],
    ["open_app", r"C:\test.cmd"], ["type", "test"], ["open_app", ""], None,
])
def test_reject_bad_launch_records(record):
    assert flow_desktop.launch_command(record) is None


def test_command_capability_and_owned_launch_ack(quick_client, monkeypatch):
    import websockets

    client, desk, _, transport = quick_client
    client.ws_url = "ws://unused.invalid/v1/session"
    client.screen_w, client.screen_h = 800, 600
    client._hydrate_saved_settings_to_backend = client._sync_runtime_config_from_backend = Mock()
    client.owns_backend = False
    assert "quick_launch_ack_v1" not in client.extra_capabilities
    client.owns_backend = True
    sent = []
    completed = asyncio.Event()
    item = {"mode": "drive", "cmd_id": "launch", "flow_task": "5", "launch": ["open_url", "https://example.org"]}

    async def execute(cmd, frame):
        assert cmd.verb == "open_url" and frame is None
        desk.front = desk.origin
        return SimpleNamespace(ok=True)

    client.executor.execute = AsyncMock(side_effect=execute)
    apps = transport.flow_desktop.local_apps
    monkeypatch.setattr(apps, "Windows", lambda: SimpleNamespace(matches=lambda hwnd, app: app == apps.BROWSER))

    class Socket:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            client.stop_flag.set()

        async def send(self, payload):
            if isinstance(payload, str):
                sent.append(json.loads(payload))
                if sent[-1]["type"] == "computer.command.results":
                    completed.set()

        async def __aiter__(self):
            yield json.dumps({"type": "computer.commands", "data": {"cmds": [
                {**item, "mode": "dry-run"}, {**item, "flow_task": "expired"},
                {"mode": "drive", "line": 'open_url "https://example.org"'},
                {"mode": "drive", "flow_task": "expired", "line": 'type "old"'},
                item, item,
            ]}})
            await completed.wait()
            yield json.dumps({"type": "quick.answer", "data": {"text": "进行中", "partial": True}})

    monkeypatch.setattr(websockets, "connect", lambda *_args, **_kwargs: Socket())
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    monkeypatch.setattr(transport.ms, "_ensure_loopback_no_proxy", lambda: None)
    monkeypatch.setattr(transport.ms, "capture_windows_screen", lambda **kwargs: shot((55, 52)))
    asyncio.run(asyncio.wait_for(client._network_main(), timeout=3))
    assert "quick_launch_ack_v1" in sent[0]["data"]["capabilities"]
    results = next(e["data"]["results"] for e in sent if e["type"] == "computer.command.results")
    assert [r["ok"] for r in results] == [False, False, False, False, True, False]
    assert results[3]["error"] == "superseded" and results[4]["cmd_id"] == "launch"
    assert ("aside_answer", {"text": "进行中", "partial": True}) in list(client.ui_queue.queue)
    client.executor.execute.assert_awaited_once()


def test_unknown_launch_does_not_rebind_to_an_arbitrary_foreground(monkeypatch):
    run, desk = dock_run()
    assert run._bind()
    original = run.anchor
    seen = []
    monkeypatch.setattr(
        flow_desktop.local_apps, "Windows",
        lambda: SimpleNamespace(matches=lambda hwnd, app: seen.append(app.processes) or False),
    )
    desk.front = (802, 57)
    run.after_launch(SimpleNamespace(verb="open_app", args={"text": "Example.EXE"}))
    assert run.lost() and run.anchor == original and seen == [("example.exe",)]


@pytest.mark.parametrize("cancel", [True, False])
def test_launch_wait_can_be_cancelled_without_retry(quick_client, monkeypatch, cancel):
    client, desk, _, transport = quick_client
    run = client.flow
    apps = transport.flow_desktop.local_apps
    windows = SimpleNamespace(matches=lambda hwnd, app: hwnd == desk.origin[0] and "notepad.exe" in app.processes)
    monkeypatch.setattr(apps, "Windows", lambda: windows)

    async def check():
        item = {"mode": "drive", "cmd_id": "7", "flow_task": "5", "launch": ["open_app", "记事本"]}
        job = asyncio.create_task(client.execute_launch(item))
        await asyncio.sleep(0)
        assert not job.done()
        if cancel:
            client._end_flow()
        else:
            desk.front = desk.origin
        return await asyncio.wait_for(job, 1.0)

    assert asyncio.run(check()) == ((False, "superseded") if cancel else (True, None))
    assert run.stop.is_set() if cancel else run.anchor[:2] == desk.origin
    client.executor.execute.assert_awaited_once()


def test_owner_task_and_mode_gate_each_action_and_unknown_effect_closes_run():
    async def check():
        client, run = session()
        seen = []

        def handle(parts):
            seen.append(parts)
            run.sent = True
            return run._result("unknown")

        run._named = handle
        cmd = {"size": [400, 300], "flow": ["check", "状态", True], "flow_task": "3", "mode": "drive"}
        for wrong in [
            {"mode": "dry-run"},
            {"flow_task": "2"},
            {"size": [300, False]},
            {"flow": ["check", "别的", True]},
        ]:
            assert (await run.execute({**cmd, **wrong}, None))["status"] == "waiting"
        client.flow = None
        assert (await run.execute(cmd, None))["status"] == "waiting"
        client.flow = run
        assert not seen
        assert (await run.execute(cmd, None)) == {"status": "unknown", "sent": True}
        assert (await run.execute(cmd, None))["status"] == "waiting"
        assert len(seen) == 1
        run.close()

    asyncio.run(check())


@pytest.mark.parametrize(
    "kind,module,rows,chart",
    [
        ("docx", "docx", [["目标", "中文测试"], ["结论", "不改动已有文件"]], ""),
        ("xlsx", "openpyxl", [["月份", "数量"], ["01", 12], ["02", 27]], "bar"),
        ("xlsx", "openpyxl", [["城市", "低温", "高温"], ["广州", 10, 21], ["北京", -3, 7]], "line"),
        ("pptx", "pptx", [["小节一", "短段落"], ["小节二", "测试" * 112]], ""),
    ],
)
def test_export_verified_offline_unique_and_confined(tmp_path, kind, module, rows, chart):
    pytest.importorskip(module)
    cancel = threading.Event()
    data = ["export", kind, "../文件/测试", rows, chart]
    doc = office_tools.create(data, tmp_path, cancel)
    second = office_tools.create(data, tmp_path, cancel)
    assert doc != second and doc.parent == tmp_path and doc.suffix == "." + kind
    assert sorted(tmp_path.iterdir()) == sorted([doc, second])
    with zipfile.ZipFile(doc) as z:
        assert z.testzip() is None
        assert not any("vbaProject" in name for name in z.namelist())
        if chart:
            assert "xl/charts/chart1.xml" in z.namelist()
            assert b"<f>" not in z.read("xl/worksheets/sheet1.xml")


@pytest.mark.parametrize(
    "cell", ["=1+2", "+SUM(A1:A3)", "@Link", "-foo", "\t=1", float("nan"), float("inf"), True, {"value": 1}, ["x"]]
)
def test_disallow_formulas_and_non_cells(tmp_path, cell):
    data = ["export", "xlsx", "标题", [["名称", "值"], ["A", cell]], ""]
    assert not valid_export(data)
    with pytest.raises(ValueError):
        office_tools.create(data, tmp_path, threading.Event())
    assert not list(tmp_path.iterdir())


def test_cancellation_between_save_and_commit_publishes_nothing(monkeypatch, tmp_path):
    cancelled = threading.Event()

    def writer(path, *_):
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("test", "payload")
        cancelled.set()

    monkeypatch.setattr(office_tools, "_word", writer)
    data = ["export", "docx", "标题", [["段落", "正文"]], ""]
    assert office_tools.create(data, tmp_path, cancelled) is None
    assert not list(tmp_path.iterdir())


def test_no_overwrite_even_with_same_name_and_timestamp(monkeypatch, tmp_path):
    pytest.importorskip("docx")
    monkeypatch.setattr(office_tools, "uuid", SimpleNamespace(uuid4=lambda: SimpleNamespace(hex="abcd1234")))
    monkeypatch.setattr(
        office_tools,
        "datetime",
        SimpleNamespace(
            datetime=SimpleNamespace(now=lambda: SimpleNamespace(strftime=lambda fmt: "20300202-010101"))
        ),
    )
    data = ["export", "docx", "标题", [["段落", "一"]], ""]
    original = office_tools.create(data, tmp_path, threading.Event())
    previous = original.read_bytes()
    with pytest.raises(FileExistsError):
        office_tools.create([*data[:3], [["段落", "二"]], ""], tmp_path, threading.Event())
    assert original.read_bytes() == previous and list(tmp_path.iterdir()) == [original]
