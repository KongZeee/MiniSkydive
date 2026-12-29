"""No shell launches, networking or desktop access. The chart and all windows are fakes."""

import sys
import threading
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from windows.quick import local_apps, local_start
from windows.quick import local_web as web

PICK = "打开浏览器，搜索b站，然后找个好看的视频"
LINK = "https://www.bilibili.com/video/BV1234567890/"


@pytest.mark.parametrize("text,kind", [
    ("打开B站，然后找两个好看的视频收藏", "site"),
    ("打开 GitHub，看看今天有什么热门项目", "site"),
    ("打开记事本然后查看字体大小", "app"),
    ("请先打开微信，看看最近有什么新消息", "app"),
    ("切换到浏览器再寻找昨天的比赛", "app"),
    ("Open calculator and then tell me the biggest button", "app"),
])
def test_clear_first_destination(text, kind):
    result = local_start.parse(text, websites=True)
    assert result and ("app" if result.command else "site") == kind
    assert bool(local_start.parse(text, websites=False)) == (kind == "app")


@pytest.mark.parametrize("text", [
    "先看情况，打开B站，然后搜动画", "不要打开B站，然后找比赛", "打开微信，然后发送消息",
    "打开微信，看看是否需要登录", "打开 Edge 然后如果卡就换一个", "打开B站，然后",
    "打开B站，还是打开知乎", "打开B站，然后找视频吗？", "打开浏览器，然后不要操作",
    "打开B站搜索电影，然后看第一条", "打开 https://invalid.test，然后点击第一个",
    "打开计算器，5秒后查看结果", "打开B站，点一下然后确认付款", "打开浏览器，然后打开B站之前要先问我",
    "打开微信，查找后删除记录", "open edge and then check if it is installed",
    "打开记事本，运行程序", "打开B站\n再搜索动漫",
])
def test_no_local_start_on_compound_ambiguity(text):
    assert local_start.parse(text, websites=True) is None


def test_first_site_must_match_exact_document():
    expected = "https://www.bilibili.com/"
    assert local_start.same_homepage(expected + "?param=test", expected)
    for value in (
        expected + "login", "https://www.bilibili.com.invalid/", "https://www.bilibili.com@invalid/",
        "https://invalid@www.bilibili.com/", "https://[", "http://www.bilibili.com/",
    ):
        assert not local_start.same_homepage(value, expected)


def test_open_then_select_requires_named_controls():
    typed = "打开记事本，然后切到『笔记』标签，再切到『档案』标签"
    job = local_start.parse(typed, websites=False)
    assert job.labels == ("笔记", "档案")
    assert local_start.parse("打开浏览器，然后选两个好看的视频收藏", websites=True).labels is None
    assert local_start.parse("打开计算器，然后选中设置选项卡", websites=False).labels == ("设置",)
    assert local_start.parse("打开浏览器，然后切换到记事本", websites=True).labels is None
    assert local_start.guarded_ui.parse("切到「看板」，然后选择『地图』标签，再选择天气列表项") == (
        "看板", ("地图", "天气"),
    )
    assert local_start.guarded_ui.parse("切换到看板，然后选择两个合适的文档") is None
    assert local_start.guarded_ui.parse("切换到看板，然后选择「首页」再点一下提交") is None


def test_opening_is_bound_to_same_window_and_input(monkeypatch):
    current = [(12, 24, 77)]
    desktop = SimpleNamespace(state=lambda: current[0])
    monkeypatch.setattr(local_start.guarded_ui, "Desktop", lambda: desktop)
    monkeypatch.setattr(local_apps, "Windows", lambda: SimpleNamespace(matches=lambda h, a: h == 12))
    run = Mock(return_value="done")
    monkeypatch.setattr(local_apps, "run", run)
    job = local_start.parse("打开微信，然后看看新消息", websites=False)
    assert job.run() and job.current()
    for state in ((12, 25, 77), (13, 24, 77), (12, 24, 78), None):
        current[0] = state
        assert not job.current()
    current[0] = (12, 24, 77)
    job.expiry = 0
    assert not job.current()
    job.cancel.set()
    assert not job.run()
    run.assert_called_once()


@pytest.mark.parametrize("result", ["unconfirmed", "not_running", "missing", "stopped"])
def test_no_handoff_after_failed_launch(monkeypatch, result):
    monkeypatch.setattr(local_start.guarded_ui, "Desktop", lambda: None)
    monkeypatch.setattr(local_apps, "run", lambda *_: result)
    job = local_start.parse("打开浏览器，然后看看有哪些标签页", websites=True)
    assert not job.run() and not job.current()


@pytest.mark.parametrize("text", [PICK, "打开 B 站，找个好看的视频", "打开哔哩哔哩，随便挑一个热门视频！"])
def test_whole_chart_request(text):
    assert web.parse(text) == web.Route("https://www.bilibili.com/v/popular/rank/all", pick_video=True)


@pytest.mark.parametrize(
    ("text", "target"),
    [
        ("打开b站", "https://www.bilibili.com/"),
        ("搜索b站", "https://www.bilibili.com/"),
        ("请帮我搜索一下 B 站官网！", "https://www.bilibili.com/"),
        ("搜一下哔哩哔哩", "https://www.bilibili.com/"),
        ("查找 GitHub", "https://github.com/"),
        ("search for bing", "https://www.bing.com/"),
        ("搜知乎", "https://www.zhihu.com/"),
        ("打开 b 站排行榜", "https://www.bilibili.com/v/popular/rank/all"),
        ("在B站搜索「C++」", "https://search.bilibili.com/all?keyword=C%2B%2B"),
        ("打开浏览器，打开 GitHub", "https://github.com/"),
        ("在必应搜索“X & Y”", "https://www.bing.com/search?q=X%20%26%20Y"),
        ("打开百度，搜索mini skydive", "https://www.baidu.com/s?wd=mini%20skydive"),
    ],
)
def test_exact_web_destinations(text, target):
    assert web.parse(text) == web.Route(target)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "在B站",
        "搜索b站然后收藏",
        "搜一下 B 站舞蹈",
        "不要搜索知乎",
        "搜索b站是什么",
        "search for github issues",
        "打开B站，登录",
        "不要打开B站",
        "在B站搜「」",
        "打开B站，帮我点赞",
        "在B站搜索「X」并点第一个",
        "打开B站，搜索后播放第一个",
        "打开b站后找个编程视频",
        "打开b站，找个好看的视频并收藏",
        "在B站搜索「https://example.com」",
        "打开B站\n确认",
        "打开B站.exe",
        "打开B站，搜索X然后投币",
        "打开浏览器，访问https://www.bilibili.com",
        "打开B站，找个好看的视频然后发给朋友",
        "在谷歌搜索汉字再打开",
        "打开B站，搜索密码",
    ],
)
def test_never_run_a_partial_request(text):
    assert web.parse(text) is None


@pytest.mark.parametrize(
    "link",
    [
        "https://www.bilibili.com.attacker.test/video/BV1234567890/",
        "https://www.bilibili.com@other.test/video/BV1234567890/",
        "http://www.bilibili.com/video/BV1234567890/",
        "https://www.bilibili.com/video/BV1234567890/extra",
        "https://www.bilibili.com/video/BV中234567890/",
        "https://www.bilibili.com/video/AV1234567890/",
        "javascript:alert(1)",
        "file:///video/BV1234567890/",
        "https://[",
    ],
)
def test_reject_untrusted_links(link):
    assert web._video_id(link) is None


@pytest.mark.parametrize(
    "case", ["ok", "cancel", "focus", "changed", "stale", "never_opened", "lost_after_launch"]
)
def test_read_chart_and_verify_once(case, monkeypatch):
    cancel = threading.Event()
    focus = [22]
    launch = []
    docs = [web._RANK + "?source=x"]
    clock = [0.0]
    monkeypatch.setattr(web.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(cancel, "wait", lambda t: clock.__setitem__(0, clock[0] + t))
    desktop = SimpleNamespace(
        user=SimpleNamespace(GetForegroundWindow=lambda: focus[0]),
        executable=lambda _: "msedge.exe",
    )
    monkeypatch.setattr(local_apps, "Windows", lambda: desktop)
    page = Mock()
    page.document.side_effect = lambda predicate, _: next((u for u in docs if predicate(u)), None)
    page.visible_links.return_value = [
        ("https://example.com/video/BV1234567890", "X"),
        (LINK, ""),
        (LINK + "?untrusted=1", "视频"),
    ]
    page.still_at.return_value = case != "changed"
    monkeypatch.setattr(web.vision_uia, "Window", lambda hwnd: nullcontext(page))

    def progress(phase):
        if phase == "LocalLinks" and case == "stale":
            docs.clear()
        if phase == "LocalVideo":
            if case == "cancel":
                cancel.set()
            if case == "focus":
                focus[0] = 23

    def open_url(url):
        launch.append(url)
        if len(launch) == 2:
            if case == "lost_after_launch":
                focus[0] = 24
            if case != "never_opened":
                docs[:] = [LINK]

    monkeypatch.setattr(web.os, "startfile", open_url, raising=False)
    status, _ = web.run(web.parse(PICK), cancel, progress, True)
    if case in ("ok", "never_opened", "lost_after_launch"):
        assert launch == [web._RANK, LINK]
        assert status == ("done" if case == "ok" else "dispatched")
    else:
        assert launch == [web._RANK]
        assert status == "partial"


def test_recent_app_is_specific_and_expires():
    wx, switch = local_apps.match("打开WX")
    assert not switch and local_apps.match("打开微信")[0] == wx
    recent = local_apps.RecentWindow(wx, 55, time.monotonic())
    assert local_apps.other_window("另一个窗口的", recent) == recent
    assert local_apps.other_window("切到微信的另一个窗口", recent) == recent
    assert local_apps.other_window("另一个窗口的", None) is None
    assert local_apps.other_window("切到QQ的另一个窗口", recent) is None
    assert local_apps.other_window("切到另一个窗口然后发消息", recent) is None
    old = local_apps.RecentWindow(wx, 55, time.monotonic() - 130)
    assert local_apps.other_window("另一个窗口的", old) is None


def test_other_window_never_launches_or_selects_same_window(monkeypatch):
    desktop = Mock()
    monkeypatch.setattr(local_apps, "Windows", lambda: desktop)
    recent = local_apps.RecentWindow(local_apps.match("打开wx")[0], 55, time.monotonic())
    cancel = threading.Event()
    desktop.alternative.return_value = 55
    assert local_apps.switch_other(recent, cancel) == "no_other"
    desktop.focus.assert_not_called()
    desktop.alternative.return_value = 64
    desktop.user.GetForegroundWindow.return_value = 64
    assert local_apps.switch_other(recent, cancel) == "done"
    cancel.set()
    assert local_apps.switch_other(recent, cancel) == "stopped"
    desktop.focus.assert_called_once_with(64)
