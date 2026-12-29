"""Generated frames and isolated files only. No real desktop, browser or Office application required."""

import asyncio
import io
import os
import threading
import time
import zipfile
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from skydive_agent.agent.quick_flow import valid_export
from skydive_agent.types import ScreenFrame
from windows.quick import flow_desktop, flow_vision, office_tools, task_status


def test_frame_cache_is_optional_bounded_and_never_defaults_to_the_latest():
    from windows.miniskydive_win import _FramePublisher

    async def send(_):
        return None

    async def check():
        enabled = False
        frames = _FramePublisher(SimpleNamespace(send=send), time.monotonic(), retain_visual=lambda: enabled)
        raw = shot((75, 80))
        await frames.publish(raw, "meta")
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
