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

from windows.quick import local_apps
from windows.quick import local_web as web

PICK = "打开浏览器，搜索b站，然后找个好看的视频"
LINK = "https://www.bilibili.com/video/BV1234567890/"


@pytest.mark.parametrize("text", [PICK, "打开 B 站，找个好看的视频", "打开哔哩哔哩，随便挑一个热门视频！"])
def test_whole_chart_request(text):
    assert web.parse(text) == web.Route("https://www.bilibili.com/v/popular/rank/all", pick_video=True)


@pytest.mark.parametrize(
    ("text", "target"),
    [
        ("打开b站", "https://www.bilibili.com/"),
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
