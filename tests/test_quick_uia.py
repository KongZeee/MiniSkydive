"""Use fake UI Automation controls so tests never launch or inspect desktop apps."""

import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from windows.quick import vision_uia as uia


@pytest.fixture
def window():
    target = uia.Window(101)
    target._user = Mock()
    target._user.GetForegroundWindow.return_value = 101
    target._user.IsIconic.return_value = False
    target.api = SimpleNamespace(UIA_ButtonControlTypeId=50000, UIA_EditControlTypeId=50004)
    return target


@pytest.mark.parametrize("bad", ["1/0", "1/00", "1+2+3", "1e4", "2.5*2", "1+2\n", "1" * 12 + "*1", "1; open"])
def test_reject_unsupported_expressions(bad):
    with pytest.raises(ValueError):
        uia._parse(bad)


def test_calculator_uses_only_known_controls_and_stops_on_focus_change(window):
    seq = ["clearButton", "num1Button", "num2Button", "multiplyButton", "num7Button", "equalButton"]
    controls = [
        SimpleNamespace(CachedAutomationId=key, CachedControlType=50000, CachedIsEnabled=True)
        for key in [*seq, "CalculatorResults"]
    ]
    controls[-1].CurrentName = "显示为 84"
    window._elements = lambda: iter(controls)
    actions = []
    window._pattern = lambda item, _: SimpleNamespace(Invoke=lambda: actions.append(item.CachedAutomationId))
    cancel = threading.Event()
    assert window.calculate("12 * 7", cancel) == "84" and actions == seq
    actions.clear()
    window._user.GetForegroundWindow.side_effect = [101, 101, 101, 202]
    with pytest.raises(RuntimeError):
        window.calculate("12*7", cancel)
    assert actions == ["clearButton"]


def test_numeric_readback_must_match():
    assert uia._result("显示为 36", 84) is None
    assert uia._result("Display is 1,500", 1500) == "1500"
    assert uia._result("显示为 −8", -8) == "-8"
    assert uia._result("显示为 0,5", 0.5) == "0.5"


@pytest.mark.parametrize("case", ["valid", "duplicate", "other", "busy", "cancel", "disabled", "readonly"])
def test_only_one_usable_empty_search_field_may_be_changed(window, case):
    edit = SimpleNamespace(
        CachedName="Message" if case == "other" else "搜索", CachedIsEnabled=case != "disabled"
    )
    fields = [edit, edit] if case == "duplicate" else [edit]
    window._elements = lambda _: iter(fields)
    box = SimpleNamespace(
        CurrentIsReadOnly=case == "readonly", CurrentValue="existing" if case == "busy" else ""
    )
    box.SetValue = Mock(side_effect=lambda value: setattr(box, "CurrentValue", value))
    window._pattern = lambda item, name: box
    cancel = threading.Event()
    if case == "cancel":
        cancel.set()
    if case == "valid":
        window.search("demo", cancel)
        box.SetValue.assert_called_once_with("demo")
    else:
        with pytest.raises(RuntimeError):
            window.search("demo", cancel)
        box.SetValue.assert_not_called()
    with pytest.raises(ValueError):
        window.search("demo\n", cancel)


def test_names_skip_hidden_and_passwords(window):
    window.api = Mock()
    window._uia = Mock()
    window._root = Mock()
    nodes = window._root.FindAllBuildCache.return_value
    nodes.Length = 4
    nodes.GetElement.side_effect = [
        SimpleNamespace(CachedIsOffscreen=hidden, CachedIsPassword=password, CachedName=name)
        for hidden, password, name in (
            (True, False, "hidden"),
            (False, True, "password"),
            (False, False, "公开"),
            (False, False, "公开"),
        )
    ]
    assert window.names() == ["公开"]
