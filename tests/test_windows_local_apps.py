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
