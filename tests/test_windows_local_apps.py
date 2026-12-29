"""Exercise Quick's local typing path without activating or starting any real application."""

import sys
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest

from skydive_agent.actions.windows_executor import _find_windows_shortcut

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from windows.quick import local_apps as apps


@pytest.mark.parametrize(
    "words", ["打开微信", "请帮我打开 微信。", "启动WeChat", "Open Weixin!", "open weCHAT"]
)
def test_exact_alias(words):
    assert apps.match(words) == apps.match("open WeChat")
    app, switch = apps.match(words)
    assert "weixin.exe" in app.processes and not switch


@pytest.mark.parametrize(
    "words",
    [
        "别打开微信",
        "打开微信后发送消息",
        "打开微信并搜索",
        "打开微信，算了",
        "打开企业微信",
        "打开微信吗？",
        "打开微信\n打开记事本",
        "打开微信.exe",
        "open WeChat & calc",
        "open https://example.org",
        "launch cmd",
        "切换到",
        "输入打开微信",
        "open C:\\calc.exe",
        "打开浏览器，然后搜索天气",
        "打开浏览器看看今天的热榜",
        "打开浏览器登录网站",
        "打开微信登录",
        "帮我登录微信",
        "打开没有登录的微信",
        "打开已登录的微信给同事发消息",
        "打开已经登录的浏览器",
        "切到默认浏览器 & calc",
    ],
)
def test_other_input_is_not_intercepted(words):
    assert apps.match(words) is None


def test_chinese_shortcut_with_english_model_command(monkeypatch, tmp_path):
    for var in ("APPDATA", "PROGRAMDATA", "USERPROFILE"):
        monkeypatch.setenv(var, str(tmp_path))
    programs = tmp_path / "Microsoft/Windows/Start Menu/Programs"
    programs.mkdir(parents=True)
    (programs / "企业微信.lnk").touch()
    assert _find_windows_shortcut("微信") is None
    (programs / "微信.lnk").touch()
    assert _find_windows_shortcut("WeChat") == _find_windows_shortcut("Weixin") == str(programs / "微信.lnk")


@pytest.fixture()
def platform(monkeypatch):
    win = Mock()
    win.find.return_value = None
    win.in_front.return_value = True
    monkeypatch.setattr(apps, "Windows", lambda: win)
    monkeypatch.setattr(apps, "resolve", Mock(return_value="resolved"))
    launch = Mock()
    monkeypatch.setattr(apps.os, "startfile", launch, raising=False)
    return win, launch


def test_activate_existing_and_do_not_launch_twice(platform):
    win, launch = platform
    win.find.return_value = 123
    assert apps.run(apps.match("打开微信"), threading.Event()) == "done"
    win.focus.assert_called_once_with(123)
    win.in_front.assert_called_once()
    launch.assert_not_called()
    apps.resolve.assert_not_called()


def test_switch_only_does_not_launch(platform):
    _, launch = platform
    for words in ("切换到微信", "Switch to WeChat"):
        assert apps.run(apps.match(words), threading.Event()) == "not_running"
    launch.assert_not_called()


def test_launch_uses_resolved_target(platform):
    win, launch = platform
    assert apps.run(apps.match("打开计算器"), threading.Event()) == "done"
    launch.assert_called_once_with("resolved")
    win.in_front.assert_called_once()


def test_stop_during_lookup(platform):
    _, launch = platform
    cancel = threading.Event()
    apps.resolve.side_effect = lambda _: cancel.set() or "unused"
    assert apps.run(apps.match("打开微信"), cancel) == "stopped"
    launch.assert_not_called()


def test_failed_confirmation_never_relaunches(platform, monkeypatch):
    win, launch = platform
    win.in_front.return_value = False
    monkeypatch.setattr(apps, "time", Mock(monotonic=Mock(side_effect=[0, 4])))
    assert apps.run(apps.match("打开微信"), threading.Event()) == "unconfirmed"
    launch.assert_called_once()


@pytest.mark.parametrize(
    "phrase",
    ["打开浏览器", "打开默认浏览器", "请帮我打开一下浏览器。", "打开网页浏览器", "Open the default browser"],
)
def test_current_default_existing_window_without_launch(platform, monkeypatch, phrase):
    win, launch = platform
    monkeypatch.setattr(apps, "browser_target", lambda: Path("fixture/firefox.exe"))
    win.find.return_value = 80
    assert apps.run(apps.match(phrase), threading.Event()) == "done"
    browser = win.find.call_args.args[0]
    assert browser.processes == ("firefox.exe",)
    win.focus.assert_called_once_with(80)
    win.in_front.assert_called_once_with(browser)
    launch.assert_not_called()
    apps.resolve.assert_not_called()


def test_browser_launch_only_once_and_only_for_open(platform, monkeypatch):
    _, launch = platform
    endpoint = Path("fixture/msedge.exe")
    monkeypatch.setattr(apps, "browser_target", lambda: endpoint)
    for text in ("切回默认浏览器", "切换到浏览器", "打开已经打开的浏览器窗口"):
        assert apps.run(apps.match(text), threading.Event()) == "not_running"
    launch.assert_not_called()
    assert apps.run(apps.match("打开浏览器"), threading.Event()) == "done"
    launch.assert_called_once_with(str(endpoint))
    monkeypatch.setattr(apps, "browser_target", lambda: None)
    assert apps.run(apps.match("打开浏览器"), threading.Event()) == "browser_missing"
    assert launch.call_count == 1


def test_qt_window_requires_unique_main_with_matching_tray_owner():
    small = apps.MainCandidate(1, 101, "Qt51514QWindowIcon", 296, 388)
    main = apps.MainCandidate(2, 102, "Qt51514QWindowIcon", 1200, 850)
    large = apps.MainCandidate(3, 103, "Qt51514QWindowIcon", 1300, 950)
    assert apps.choose_main([small], {101}) is None
    assert apps.choose_main([small, main], {101}) is None
    assert apps.choose_main([large, main, small], {101, 102}) == main
    assert apps.choose_main([main, large], {102, 103}) is None
    legacy = apps.MainCandidate(4, 104, "WeChatMainWndForPC", 750, 600)
    login = apps.MainCandidate(5, 105, "WeChatLoginWndForPC", 750, 600)
    assert apps.choose_main([login, legacy], set()) == legacy


@pytest.mark.parametrize(
    "phrase",
    [
        "打开已经登录的微信",
        "切到已登陆的wx",
        "打开微信的主窗口",
        "打开微信主界面",
        "切换到登录着的WeChat",
        "打开微信，已经登录的那个",
        "请帮我打开已经登录了的微信。",
    ],
)
def test_explicit_main_only_checks_exact_hwnd_without_opening_another_instance(platform, phrase):
    win, launch = platform
    win.wechat_main.return_value = apps.MainCandidate(789, 123, "WeChatMainWndForPC", 830, 720)
    win.pid.return_value = 123
    win.executable.return_value = "weixin.exe"
    win.user.GetForegroundWindow.return_value = 789
    assert apps.run(apps.match(phrase), threading.Event()) == "done"
    win.focus.assert_called_once_with(789)
    win.find.assert_not_called()
    apps.resolve.assert_not_called()
    launch.assert_not_called()


def test_never_fall_back_to_login_window_on_mismatch(platform, monkeypatch):
    win, launch = platform
    cmd = apps.match("打开已经登录的微信")
    win.wechat_main.return_value = None
    assert apps.run(cmd, threading.Event()) == "no_main"
    win.wechat_main.return_value = apps.MainCandidate(21, 123, "WeChatMainWndForPC", 850, 720)
    win.pid.return_value = 124
    assert apps.run(cmd, threading.Event()) == "no_main"
    win.focus.assert_not_called()
    win.pid.return_value = 123
    win.executable.return_value = "wechat.exe"
    win.user.GetForegroundWindow.return_value = 22
    monkeypatch.setattr(apps, "time", Mock(monotonic=Mock(side_effect=[0, 1])))
    assert apps.run(cmd, threading.Event()) == "unconfirmed"
    win.focus.assert_called_once_with(21)
    launch.assert_not_called()
