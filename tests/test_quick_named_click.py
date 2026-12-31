"""Named single clicks on synthetic controls. No desktop or native input required."""

import threading
from types import SimpleNamespace

import pytest

from skydive_agent.actions import windows_executor as win
from skydive_agent.types import ActionCommand, ScreenFrame
from windows.quick import named_click


@pytest.mark.parametrize(
    ("goal", "label", "scope"),
    [
        ("单击豆包", "豆包", ""),
        ("点击“豆包”", "豆包", ""),
        ("请用鼠标点击任务栏上的豆包图标", "豆包", "taskbar"),
        ("点击开始菜单里的豆包", "豆包", "start"),
        ("单击浏览器收藏栏中的「豆包」", "豆包", "bookmarks"),
        ("单击书签栏的豆包", "豆包", "bookmarks"),
        ("点击任务栏上的星云图标", "星云", "taskbar"),
    ],
)
def test_named_click_scope(goal, label, scope):
    target = named_click.parse(goal)
    assert target is not None
    assert (target.label, target.scope) == (label, scope)


@pytest.mark.parametrize(
    "goal",
    [
        "点击豆包，然后输入你好",
        "点击豆包再点击设置",
        "点击付款",
        "点击删除",
        "不要点击豆包",
        "请不要点击任务栏上的豆包图标",
        "双击豆包",
        "右键点击豆包",
    ],
)
def test_only_unambiguous_single_clicks_are_intercepted(goal):
    assert named_click.parse(goal) is None


@pytest.mark.parametrize(
    ("label", "name", "scope", "expected"),
    [
        ("豆包", "豆包", "", True),
        ("  My App  ", " my APP ", "start", True),
        ("豆包", "豆包 - AI 助手", "bookmarks", True),
        ("豆包", "豆包 - 1 个正在运行的窗口", "taskbar", True),
        ("豆包", "CF", "taskbar", False),
        ("豆包", "豆包助手", "taskbar", False),
        ("豆包", "豆包 - AI 助手", "taskbar", False),
        ("豆包", "豆包 - AI 助手", "start", False),
        ("豆包", "豆包-AI 助手", "bookmarks", False),
        ("豆包", "我的豆包 - AI 助手", "bookmarks", False),
        ("豆包", "AI 助手 - 豆包", "bookmarks", False),
        ("豆包", "豆包 - 1 个正在运行的窗口 - CF", "taskbar", False),
    ],
)
def test_button_name_is_matched_in_its_own_scope(label, name, scope, expected):
    assert named_click.matches(label, name, scope) is expected


@pytest.mark.parametrize("allow", [False, True, None])
def test_click_guard_runs_after_move_before_button_down(monkeypatch, allow):
    desktop = win.WindowsExecutor(coord_space="pixel")
    frame = ScreenFrame(b"", 1280, 720, display_bounds=(-2560, 0, 2560, 1440))
    command = ActionCommand("click", {"x": 250, "y": 709}, "click 250 709")
    events = []
    monkeypatch.setattr(win, "enable_windows_dpi_awareness", lambda: None)
    monkeypatch.setattr(
        win, "get_windows_virtual_bounds", lambda: (-2560, 0, 5120, 1440)
    )
    monkeypatch.setattr(win, "check_windows_uipi_target", lambda *_: (True, ""))
    monkeypatch.setattr(
        desktop, "_move_abs", lambda x, y: events.append(("move", x, y))
    )
    monkeypatch.setattr(
        desktop,
        "_send_inputs",
        lambda batch: events.extend(event.u.mi.dwFlags for event in batch),
    )

    def guard(verb, px, py):
        events.append((verb, px, py))
        return allow

    expected = [("move", -2060, 1419)]
    if allow is not None:
        desktop.click_guard = guard
        expected.append(("click", -2060, 1419))
    if allow is False:
        with pytest.raises(RuntimeError, match="^named_target_mismatch$"):
            desktop._exec_win32_sync(command, frame)
    else:
        desktop._exec_win32_sync(command, frame)
        expected.extend([win.MOUSEEVENTF_LEFTDOWN, win.MOUSEEVENTF_LEFTUP])
    assert events == expected


@pytest.mark.parametrize(
    ("goal", "surface", "name", "parent", "allowed"),
    [
        ("单击豆包", "bookmarks", "Crossfire", "收藏夹栏", False),
        ("单击豆包", "bookmarks", "豆包 - AI 助手", "收藏夹栏", True),
        ("点击收藏栏的豆包", "bookmarks", "豆包", "导航栏", False),
        ("点击收藏栏的豆包", "bookmarks", "豆包", "书签栏", True),
        ("点击收藏栏的豆包", "bookmarks", "豆包", "document", False),
        ("点击豆包", "bookmarks", "内容", "document", True),
        ("点击任务栏的豆包", "bookmarks", "豆包", "收藏夹栏", False),
        ("点击任务栏的豆包", "taskbar", "CF", "", False),
        ("点击开始菜单的豆包", "start", "豆包", "", True),
    ],
)
def test_model_checks_live_control_at_pointer(monkeypatch, goal, surface, name, parent, allowed):
    pair = (4, 5)
    # The model can be one pixel off at an item boundary. Validate the actual pointer.
    desktop = SimpleNamespace(point=lambda *_: 4, identity=lambda _: pair, pointer=lambda: (1437, 92))
    monkeypatch.setattr(named_click.guarded_ui, "Desktop", lambda: desktop)
    monkeypatch.setattr(named_click.local_apps, "Windows", lambda: None)
    monkeypatch.setattr(named_click, "surface", lambda *_: surface)

    class FakeWindow(named_click._Surface):
        def __enter__(self):
            self.api = SimpleNamespace(UIA_DocumentControlTypeId=2, UIA_ToolBarControlTypeId=3)
            return self

        def _roles(self):
            return (1,)

        def path_at(self, x, y):
            assert (x, y) == (1437, 92)
            return [
                SimpleNamespace(
                    CurrentControlType=1, CurrentIsEnabled=True, CurrentIsOffscreen=False, CurrentIsPassword=False,
                    CurrentName=name, CurrentBoundingRectangle=SimpleNamespace(left=1437, top=70, right=1500, bottom=110),
                ),
                SimpleNamespace(
                    CurrentControlType=2 if parent == "document" else 3, CurrentName=parent, CurrentAutomationId=""
                ),
            ]

    monkeypatch.setattr(named_click, "_Surface", FakeWindow)
    request = named_click.parse(goal)
    assert request
    assert named_click.guard_model(request, "click", 1436, 92) is allowed


@pytest.mark.parametrize(
    ("goal", "count", "expected"),
    [
        ("点击豆包", 2, "named_ambiguous"),
        ("点击豆包", 0, "named_defer"),
        ("点击任务栏的豆包", 0, "named_missing"),
        ("点击豆包", 1, "named_changed"),
    ],
)
def test_local_route_never_dispatches_ambiguous_missing_or_changed_target(monkeypatch, goal, count, expected):
    state = (4, 5, 6)
    monkeypatch.setattr(named_click.guarded_ui, "Desktop", lambda: SimpleNamespace(state=lambda: state))
    monkeypatch.setattr(named_click.local_apps, "Windows", lambda: None)
    monkeypatch.setattr(named_click, "_roots", lambda *_: [("taskbar", state[:2])])
    monkeypatch.setattr(named_click, "resolve_windows_display", lambda _: {"left": 0, "top": 0, "width": 900, "height": 600})
    monkeypatch.setattr(named_click, "WindowsExecutor", lambda **kwargs: pytest.fail("must not send input"))

    class FakeWindow(named_click._Surface):
        def __enter__(self):
            return self

        def candidates(self, *_):
            return [SimpleNamespace(rect=(10, 20, 30, 40), valid=lambda *_: False)] * count

    monkeypatch.setattr(named_click, "_Surface", FakeWindow)
    result = named_click.run(named_click.parse(goal), None, None, "auto", threading.Event(), None, False)
    assert result == expected
