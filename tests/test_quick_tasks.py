"""Local workflows, with synthetic pixels and no real desktop, input or network."""

import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call

import pytest
from PIL import Image, ImageGrab

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from windows.quick import local_tasks as tasks


def test_parse_complete_sequence():
    first, second = tasks.parse("打开计算器并计算12×7，再打开记事本并放到右半屏")
    assert first.command == tasks.local_apps.match("打开计算器")
    assert first.actions == (("calculate", "12*7"),)
    assert second.command == tasks.local_apps.match("打开记事本")
    assert second.actions == (("layout", "右半屏"),)
    (step,) = tasks.parse("切换到微信并最大化，然后搜索「张三」")
    assert step.command == tasks.local_apps.match("切换到微信")
    assert step.actions == (("layout", "最大化"), ("search", "张三"))
    (step,) = tasks.parse("请帮我打开计算器，然后再计算一下12乘以7")
    assert step.actions == (("calculate", "12*7"),)
    left, right = tasks.parse("把微信窗口放到左半屏，再把计算器放到右半屏")
    assert left.actions == (("layout", "左半屏"),)
    assert right.actions == (("layout", "右半屏"),)


@pytest.mark.parametrize(
    "words",
    [
        "不要打开微信",
        "打开微信然后发送给小张",
        "打开计算器计算7÷0",
        "打开计算器计算2+3*4",
        "打开记事本后删除文件",
        "打开微信搜索「张三」再发消息",
        "打开微信搜索张三然后点击确认",
        "在微信里搜索张三发你好",
        "在微信里搜索「 」",
        "打开微信查找密码",
        "打开记事本再运行脚本",
        "打开微信\n搜索小张",
        "打开微信，之后随便处理",
        "打开计算器计算1+2；关闭计算器并转账",
        "打开微信再打开记事本再打开画图再打开计算器",
    ],
)
def test_reject_entire_unsupported_instruction(words):
    assert tasks.parse(words) is None


@pytest.fixture()
def desktop(monkeypatch):
    windows = Mock()
    windows.user.GetForegroundWindow.return_value = 73
    windows.matches.return_value = True
    activate = Mock(return_value="done")
    controls = MagicMock()
    window = MagicMock()
    window.return_value.__enter__.return_value = controls
    controls.names.return_value = []
    ocr = Mock(return_value=[("Status Ready", 4, 10, 170, 40)])
    grab = Mock(side_effect=lambda **_: Image.new("RGB", (240, 60), "white"))
    monkeypatch.setattr(tasks.local_apps, "Windows", lambda: windows)
    monkeypatch.setattr(tasks.local_apps, "run", activate)
    monkeypatch.setattr(tasks.vision_uia, "Window", window)
    monkeypatch.setattr(tasks.vision_ocr, "recognize", ocr)
    monkeypatch.setattr(ImageGrab, "grab", grab)
    cancel = threading.Event()
    progress = []

    def run(text):
        plan = tasks.parse(text)
        assert plan
        return tasks.run(plan, cancel, progress.append, True)

    return SimpleNamespace(
        run=run,
        cancel=cancel,
        progress=progress,
        windows=windows,
        activate=activate,
        window=window,
        controls=controls,
        ocr=ocr,
        grab=grab,
    )


def test_ocr_respects_target_window_and_skips_control_tree_on_match(desktop):
    status, text = desktop.run("打开记事本查找文字「ready」")
    assert status == "done" and "Status Ready" in text
    desktop.grab.assert_called_once_with(window=73)
    assert desktop.ocr.call_args.args[0].startswith(b"\xff\xd8")
    desktop.window.assert_not_called()
    assert "LocalVision" in desktop.progress


@pytest.mark.parametrize("unavailable", [False, True])
def test_local_control_fallback_for_unreadable_or_missing_text(desktop, unavailable):
    if unavailable:
        desktop.ocr.side_effect = RuntimeError("OCR unavailable")
    desktop.controls.names.return_value = ["主窗口", "会话列表"]
    status, text = desktop.run("打开微信查找文字「会话」")
    assert status == "done" and "会话列表" in text
    desktop.window.assert_called_once_with(73)
    desktop.controls.search.assert_not_called()


def test_no_visual_data_does_not_claim_success(desktop):
    desktop.ocr.return_value = []
    desktop.controls.names.side_effect = RuntimeError("No UIA")
    with pytest.raises(RuntimeError):
        desktop.run("读取微信窗口中的文字")
    desktop.activate.assert_called_once()


def test_changed_focus_discards_result_and_stops_next_step(desktop):
    def interrupted(_):
        desktop.windows.user.GetForegroundWindow.return_value = 74
        return [("stale", 0, 0, 1, 1)]

    desktop.ocr.side_effect = interrupted
    with pytest.raises(RuntimeError):
        desktop.run("打开记事本读取文字，再打开计算器")
    desktop.activate.assert_called_once()
    desktop.window.assert_not_called()


def test_cancel_before_start_or_while_activating(desktop):
    desktop.cancel.set()
    assert desktop.run("打开计算器计算12×7")[0] == "stopped"
    desktop.activate.assert_not_called()
    desktop.cancel.clear()
    desktop.activate.side_effect = lambda *_: desktop.cancel.set() or "done"
    with pytest.raises(RuntimeError):
        desktop.run("打开微信搜索「小张」")
    desktop.controls.search.assert_not_called()


def test_unconfirmed_first_app_blocks_all_remaining_actions(desktop):
    desktop.activate.return_value = "unconfirmed"
    assert desktop.run("打开计算器计算12×7，然后打开记事本")[0] == "unconfirmed"
    desktop.activate.assert_called_once()
    desktop.window.assert_not_called()


def test_only_calculator_discovery_retries_not_partial_execution(desktop):
    desktop.controls.calculate.side_effect = [RuntimeError("Standard Calculator not ready"), "84"]
    status, result = desktop.run("打开计算器并计算12×7")
    assert status == "done" and "84" in result
    assert desktop.controls.calculate.call_args_list == [call("12*7", desktop.cancel)] * 2
    desktop.controls.calculate.reset_mock()
    desktop.controls.calculate.side_effect = RuntimeError("Could not verify calculator result")
    with pytest.raises(RuntimeError):
        desktop.run("打开计算器计算12×7，再打开记事本")
    desktop.controls.calculate.assert_called_once()
    assert desktop.activate.call_count == 2


def test_search_only_fills_the_named_box(desktop):
    assert desktop.run("切换到微信搜索「小张」")[0] == "done"
    desktop.window.assert_called_once_with(73)
    assert desktop.controls.method_calls == [call.search("小张", desktop.cancel)]
    desktop.grab.assert_not_called()
