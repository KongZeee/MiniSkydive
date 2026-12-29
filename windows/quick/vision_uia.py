"""Window-scoped, opt-in Windows UI Automation. Run from a worker thread."""

import ctypes
import math
import operator
import os
import re
import time
from ctypes import wintypes

_OPERATIONS = {
    "+": ("plusButton", operator.add),
    "-": ("minusButton", operator.sub),
    "*": ("multiplyButton", operator.mul),
    "/": ("divideButton", operator.truediv),
}
_SEARCH = {"搜索", "查找", "搜索框", "查找框", "搜索联系人", "搜索聊天", "search", "search box", "find"}


def _parse(expression):
    match = re.fullmatch(r" *([0-9]{1,8}) *([-+*/]) *([0-9]{1,8}) *", expression)
    if not match:
        raise ValueError("Expected two short integers and one operator")
    left, op, right = match.groups()
    if op == "/" and not int(right):
        raise ValueError("Division by zero")
    button, operation = _OPERATIONS[op]
    keys = ["clearButton", *(f"num{digit}Button" for digit in left), button]
    keys.extend(f"num{digit}Button" for digit in right)
    keys.append("equalButton")
    return keys, operation(int(left), int(right))


def _result(display, expected):
    # Calculator exposes a localized accessibility label, for example "显示为 84".
    match = re.search(r"[-−]?[0-9][0-9.,\s\u2019']*$", display.strip())
    if not match:
        return None
    value = re.sub(r"[\s\u2019']", "", match[0]).replace("−", "-")
    for candidate in (value.replace(",", ""), value.replace(".", "").replace(",", ".")):
        try:
            if math.isclose(float(candidate), expected, rel_tol=1e-14):
                return candidate
        except ValueError:
            continue
    return None


class Window:
    def __init__(self, hwnd):
        self.hwnd = int(hwnd)
        self._com = self._uia = self._root = None

    def __enter__(self):
        try:
            import comtypes
            from comtypes import client

            comtypes.CoInitialize()
            self._com = comtypes
            self.api = client.GetModule(
                os.path.join(os.environ["SystemRoot"], "System32", "UIAutomationCore.dll")
            )
            self._uia = client.CreateObject(self.api.CUIAutomation8, interface=self.api.IUIAutomation2)
            self._uia.ConnectionTimeout = 1100
            self._uia.TransactionTimeout = 850
            self._user = ctypes.WinDLL("user32")
            self._user.GetForegroundWindow.restype = wintypes.HWND
            self._user.IsWindowVisible.argtypes = [wintypes.HWND]
            self._user.IsIconic.argtypes = [wintypes.HWND]
            self._guard()
            self._root = self._uia.ElementFromHandle(self.hwnd)
            return self
        except Exception as exc:
            self.__exit__(None, None, None)
            raise RuntimeError("UI Automation or target unavailable") from exc

    def __exit__(self, kind, exc, tb):
        self._root = self._uia = None
        if self._com:
            self._com.CoUninitialize()
            self._com = None
        if kind and issubclass(kind, Exception) and not issubclass(kind, (ValueError, RuntimeError)):
            raise RuntimeError("UI Automation operation failed") from exc

    def _guard(self, cancel=None):
        if cancel is not None and cancel.is_set():
            raise RuntimeError("Cancelled")
        if (
            not self.hwnd
            or self._user.GetForegroundWindow() != self.hwnd
            or not self._user.IsWindowVisible(self.hwnd)
            or self._user.IsIconic(self.hwnd)
        ):
            raise RuntimeError("Foreground window changed")

    def _elements(self, control=None):
        api = self.api
        self._guard()
        cache = self._uia.CreateCacheRequest()
        for prop in ("Name", "AutomationId", "IsEnabled", "IsPassword", "IsOffscreen", "ControlType"):
            cache.AddProperty(getattr(api, "UIA_" + prop + "PropertyId"))
        condition = (
            self._uia.CreatePropertyCondition(api.UIA_ControlTypePropertyId, control)
            if control is not None
            else self._uia.CreateTrueCondition()
        )
        nodes = self._root.FindAllBuildCache(api.TreeScope_Descendants, condition, cache)
        if nodes.Length > 2500:
            raise RuntimeError("Window too large for reliable control matching")
        for index in range(nodes.Length):
            item = nodes.GetElement(index)
            if not item.CachedIsOffscreen and not item.CachedIsPassword:
                yield item

    def names(self):
        labels = {}
        for item in self._elements():
            name = (item.CachedName or "").strip()
            if name:
                labels[name[:160]] = None
                if len(labels) == 100:
                    break
        self._guard()
        return list(labels)

    def _pattern(self, item, name):
        if item.CurrentIsPassword or item.CurrentIsOffscreen or not item.CurrentIsEnabled:
            raise RuntimeError("Control is no longer available")
        pattern = item.GetCurrentPattern(getattr(self.api, "UIA_" + name + "PatternId"))
        if not pattern:
            raise RuntimeError("Control does not support this operation")
        return pattern.QueryInterface(getattr(self.api, "IUIAutomation" + name + "Pattern"))

    def search(self, query, cancel):
        """Only populate one unambiguous, empty search box. Do not submit."""
        if not 0 < len(query) <= 80 or not query.strip() or not query.isprintable():
            raise ValueError("Expected a short search query")
        self._guard(cancel)
        edits = [
            e
            for e in self._elements(self.api.UIA_EditControlTypeId)
            if e.CachedIsEnabled and (e.CachedName or "").strip().casefold().rstrip(".…") in _SEARCH
        ]
        if len(edits) != 1:
            raise RuntimeError("Expected one search box")
        box = self._pattern(edits[0], "Value")
        if box.CurrentIsReadOnly or box.CurrentValue:
            raise RuntimeError("Search box is not editable or already contains text")
        self._guard(cancel)
        box.SetValue(query)
        self._guard(cancel)
        if box.CurrentValue != query:
            raise RuntimeError("Could not confirm search text")

    def calculate(self, expression, cancel):
        """Invoke the Windows Calculator controls and verify the visible result."""
        keys, expected = _parse(expression)
        self._guard(cancel)
        wanted = {*keys, "CalculatorResults"}
        items = {}
        for item in self._elements():
            key = item.CachedAutomationId
            if key not in wanted:
                continue
            if key in items or not item.CachedIsEnabled:
                raise RuntimeError("Ambiguous or disabled calculator controls")
            if key != "CalculatorResults" and item.CachedControlType != self.api.UIA_ButtonControlTypeId:
                raise RuntimeError("Unexpected calculator control")
            items[key] = item
        if items.keys() != wanted:
            raise RuntimeError("Standard Calculator not ready")
        for key in keys:
            self._guard(cancel)
            target = self._pattern(items[key], "Invoke")
            self._guard(cancel)
            target.Invoke()
        until = time.monotonic() + 0.5
        while True:
            self._guard(cancel)
            value = _result(items["CalculatorResults"].CurrentName, expected)
            if value is not None:
                return value
            if time.monotonic() >= until:
                raise RuntimeError("Could not verify calculator result")
            cancel.wait(0.02)
