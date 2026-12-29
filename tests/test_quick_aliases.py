"""Name resolution and disambiguation use only synthetic visible items."""

import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from windows.quick import aliases, guarded_ui, local_apps, local_tasks, vision_uia


@pytest.mark.parametrize(
    ("query", "items", "matches"),
    [
        ("图", ["地图", "图"], ["图"]),
        ("图", ["地图", "图表"], []),
        ("看板", ["研发看板", "销售看板"], ["研发看板", "销售看板"]),
        ("看板", ["项目看板 - 研发部", "其他"], ["项目看板 - 研发部"]),
        ("偏好", ["设置", "外观"], ["设置"]),
        ("偏好", ["Preferences", "设置"], ["Preferences", "设置"]),
        ("偏好", ["偏好", "设置"], ["偏好"]),
        ("收件箱", ["收件箱 (23)", "发件箱"], ["收件箱 (23)"]),
        ("首页", ["首页", "首页"], ["首页", "首页"]),
        ("ｖｓＣｏｄｅ", ["app.py - Visual Studio Code", "Text editor"], ["app.py - Visual Studio Code"]),
        ("vsc", ["Visual Studio Code"], ["Visual Studio Code"]),
        ("art", ["Start"], []),
        ("", ["x"], []),
        ("c++", ["C#", "C++"], ["C++"]),
        ("  ", [" "], []),
    ],
)
def test_exact_normalized_short_and_equivalent_names(query, items, matches):
    values = [aliases.Candidate(name, i) for i, name in enumerate(items)]
    assert [item.name for item in aliases.resolve(query, values)] == matches
    assert [item.name for item in aliases.resolve(query, reversed(values))] == matches[::-1]


def test_process_names_and_common_app_aliases():
    first = aliases.Candidate("会话 1", 1, ("微信", "WX", "weixin"))
    second = aliases.Candidate("会话 2", 2, ("WeChat", "wx", "wechat"))
    assert aliases.resolve("wx", [first, second]) == [first, second]
    assert aliases.resolve("weixin", [first, second]) == [first]


def test_initials_and_pinyin_are_derived_from_names():
    pytest.importorskip("pypinyin")
    example = aliases.Candidate("项目看板 - 研发部", 1)
    for query in ["xmKB", "xiangmukanban", "X M K B", "研发"]:
        assert aliases.resolve(query, [example]) == [example]
    assert local_apps.match("打开jsq") == local_apps.match("打开计算器")
    assert local_apps.match("打开jishiben") == local_apps.match("打开记事本")
    assert local_tasks.parse("打开jsq，计算7×9") == local_tasks.parse("打开计算器，计算7×9")
    assert local_apps.match("打开jsq.exe") is None
    assert local_apps.match("打开js") is None
    assert local_apps.match("打开jsq并计算") is None


@pytest.mark.parametrize(
    "goal",
    [
        "在看板里选步道，再切到地图",
        "帮我在看板中选择步道然后切换到地图标签页。",
        "在「看板」窗口先选中「步道」，最后选择“地图”",
        "在看板里选步道再切到地图",
    ],
)
def test_quoted_and_spoken_forms(goal):
    assert guarded_ui.parse(goal) == ("看板", ("步道", "地图"))


@pytest.mark.parametrize(
    "goal",
    [
        "不要在看板里选地图",
        "在看板里选地图然后点确定",
        "在看板里选地图再打开页面",
        "在看板里选地图，再点击别的",
        "在看板里选地图，按下回车",
        "在看板里选地图再",
        "在看板里选地图，再选地图",
        "在看板里选步道后发送",
        "在看板里选删除",
        "在看板里选列表\n下一步",
    ],
)
def test_ambiguous_intent_never_starts_a_local_action(goal):
    assert guarded_ui.parse(goal) is None


def test_choose_one_window_and_revalidate_before_operating(monkeypatch):
    desk = Mock()
    desk.state.return_value = (101, 22, 900)
    desk.named_window.return_value = None
    desk.candidates.return_value = [
        aliases.Candidate("研发看板", (101, 22)),
        aliases.Candidate("发布看板", (102, 44)),
    ]
    monkeypatch.setattr(guarded_ui, "Desktop", lambda: desk)
    step = Mock(return_value=(True, None))
    monkeypatch.setattr(guarded_ui.Navigation, "select", step)
    cancel = threading.Event()
    state, options = guarded_ui.run(("看板", ("地图",)), 88, cancel, Mock(), True)
    assert state == "choose" and options.names == ("研发看板", "发布看板")
    step.assert_not_called()
    desk.user.SetForegroundWindow.assert_not_called()
    desk.named_window.return_value = (101, 77)
    assert guarded_ui.run(options.plans[0], 88, cancel, Mock(), True)[0] == "unconfirmed"
    step.assert_not_called()
    desk.named_window.return_value = (101, 22)
    assert guarded_ui.run(options.plans[0], 88, cancel, Mock(), True)[0] == "done"
    step.assert_called_once_with("地图")


def test_choose_one_step_without_repeating_previous_actions(monkeypatch):
    desk = Mock()
    desk.state.return_value = (101, 22, 900)
    desk.named_window.return_value = (101, 22)
    desk.describe.return_value = aliases.Candidate("看板", (101, 22))
    monkeypatch.setattr(guarded_ui, "Desktop", lambda: desk)
    selected = []

    def select(chain, label):
        if label == "步道":
            chain.options = ["南线步道", "北线步道"]
            return False, "nav_ambiguous"
        selected.append((label, chain.aliases))
        return True, None

    monkeypatch.setattr(guarded_ui.Navigation, "select", select)
    cancel = threading.Event()
    state, options = guarded_ui.run(("看板", ("入口", "步道", "地图")), 88, cancel, Mock(), True)
    assert state == "choose" and options.names == ("南线步道", "北线步道")
    assert selected == [("入口", True)]
    assert guarded_ui.run(options.plans[1], 88, cancel, Mock(), True)[0] == "done"
    assert selected == [("入口", True), ("北线步道", False), ("地图", True)]


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["北线步道"], "done"),
        (["北线步道", "南线步道"], "nav_ambiguous"),
        (["删除步道"], "nav_missing"),
        (["别的"], "not_ready"),
    ],
)
def test_visible_named_items_only(names, expected):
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
    items = [
        SimpleNamespace(
            CachedIsEnabled=True, CachedName=name, CurrentName=name, CachedControlType=1, CurrentControlType=1
        )
        for name in names
    ]
    items.append(SimpleNamespace(CachedName="按钮步道", CachedIsEnabled=True, CachedControlType=0))
    window._elements = lambda **kwargs: [] if kwargs else items
    pattern = SimpleNamespace(CurrentIsSelected=False)
    pattern.Select = Mock(side_effect=lambda: setattr(pattern, "CurrentIsSelected", True))
    window._pattern = lambda *_: pattern
    chain = guarded_ui.Navigation("步道")
    desk = Mock()
    desk.state.return_value = (1, 2, 3)
    chain.begin(desk, 1)
    assert window.select_navigation("步道", chain) == expected
    assert pattern.Select.call_count == (1 if expected == "done" else 0)
    if expected == "done":
        assert chain.confirmed == {"北线步道"}
    if expected == "nav_ambiguous":
        assert chain.options == names
