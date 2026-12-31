"""Window-scoped, opt-in Windows UI Automation. Run from a worker thread."""

import ctypes
import math
import operator
import os
import re
import time
from ctypes import wintypes

if __package__:
    from . import aliases
else:
    import aliases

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
    _url_prefixes = ("https://",)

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

    def _elements(self, control=None, *, root=None, exact_name=None, condition=None, properties=()):
        api = self.api
        self._guard()
        cache = self._uia.CreateCacheRequest()
        for prop in ("Name", "AutomationId", "IsEnabled", "IsPassword", "IsOffscreen", "ControlType", *properties):
            cache.AddProperty(getattr(api, "UIA_" + prop + "PropertyId"))
        if condition is None:
            condition = (
                self._uia.CreatePropertyCondition(api.UIA_ControlTypePropertyId, control)
                if control is not None
                else self._uia.CreateTrueCondition()
            )
        if exact_name is not None:
            condition = self._uia.CreatePropertyCondition(api.UIA_NamePropertyId, exact_name)
        parent = self._root if root is None else root
        nodes = parent.FindAllBuildCache(api.TreeScope_Descendants, condition, cache)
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

    def _radio_role(self, control, handle):
        # Win32 BS_PUSHLIKE changes a radio's appearance, not its native button type.
        if handle:
            name = ctypes.create_unicode_buffer(256)
            hwnd = wintypes.HWND(handle)
            if not self._user.GetClassNameW(hwnd, name, len(name)):
                raise RuntimeError("Control disappeared")
            if name.value.casefold() == "button":
                style = self._user.GetWindowLongW(hwnd, -16) & 0xF  # GWL_STYLE, BS_TYPEMASK
                return {4: "radio", 9: "radio", 7: "group"}.get(style)
        if control == self.api.UIA_RadioButtonControlTypeId:
            return "radio"
        if control == self.api.UIA_GroupControlTypeId:
            return "group"
        return None

    def option_headings(self):
        """Short static captions for disambiguating a spoken panel name. Never read edit values."""
        title = (self._root.CurrentName or "").strip()
        captions = [title] if 2 <= len(title) <= 96 else []
        for item in self._elements(self.api.UIA_TextControlTypeId):
            label = (item.CachedName or "").strip()
            if 2 <= len(label) <= 32 and label.isprintable():
                captions.append(label)
                if len(captions) == 16:
                    break
        self._guard()
        return tuple(captions)

    def radio_controls(self, pid):
        """Read option groups and radio states in one provider traversal."""
        api = self.api
        condition = self._uia.CreateOrCondition(
            self._uia.CreatePropertyCondition(api.UIA_ClassNamePropertyId, "Button"),
            self._uia.CreateOrCondition(
                self._uia.CreatePropertyCondition(api.UIA_ControlTypePropertyId, api.UIA_GroupControlTypeId),
                self._uia.CreatePropertyCondition(api.UIA_ControlTypePropertyId, api.UIA_RadioButtonControlTypeId),
            ),
        )
        properties = ("ProcessId", "NativeWindowHandle", "BoundingRectangle", "SelectionItemIsSelected",
                      "IsSelectionItemPatternAvailable")
        for item in self._elements(condition=condition, properties=properties):
            role = self._radio_role(item.CachedControlType, item.CachedNativeWindowHandle)
            if not role or not item.CachedIsEnabled or item.CachedProcessId != pid:
                continue
            label = (item.CachedName or "").strip()
            if not label or not label.isprintable() or len(label) > 96:
                continue
            r = item.CachedBoundingRectangle
            if r.right <= r.left or r.bottom <= r.top:
                continue
            selected = False
            if role == "radio":
                if item.GetCachedPropertyValue(api.UIA_IsSelectionItemPatternAvailablePropertyId):
                    selected = bool(item.GetCachedPropertyValue(api.UIA_SelectionItemIsSelectedPropertyId))
                else:
                    selected = bool(self._pattern(item, "SelectionItem").CurrentIsSelected)
            yield role, label, (r.left, r.top, r.right, r.bottom), selected, item

    def select_radio(self, item, pid, cancel):
        pattern = self._pattern(item, "SelectionItem")
        if (
            self._radio_role(item.CurrentControlType, item.CurrentNativeWindowHandle) != "radio"
            or item.CurrentProcessId != pid
            or item.CurrentNativeWindowHandle != item.CachedNativeWindowHandle
            or item.CurrentName != item.CachedName
            or bytes(item.CurrentBoundingRectangle) != bytes(item.CachedBoundingRectangle)
            or pattern.CurrentIsSelected
        ):
            raise RuntimeError("Radio control changed")
        self._guard(cancel)
        pattern.Select()

    def _address(self, item):
        # Browser documents and hyperlinks may expose their URL through either provider.
        for name in ("Value", "LegacyIAccessible"):
            try:
                value = self._pattern(item, name).CurrentValue
            except (OSError, RuntimeError, self._com.COMError):
                continue
            if value and value.startswith(self._url_prefixes):
                return value
        return ""

    def document(self, matches, cancel):
        self._guard(cancel)
        docs = [
            doc for doc in self._elements(self.api.UIA_DocumentControlTypeId) if matches(self._address(doc))
        ]
        self._guard(cancel)
        return docs[0] if len(docs) == 1 else None

    def visible_links(self, document, cancel):
        """Read links in a previously checked web document. Never invoke page controls."""
        for index, item in enumerate(self._elements(self.api.UIA_HyperlinkControlTypeId, root=document)):
            if index >= 60:
                return
            self._guard(cancel)
            if item.CachedIsEnabled:
                yield self._address(item), (item.CachedName or "").strip()

    def still_at(self, document, matches, cancel):
        current = matches(self._address(document))
        self._guard(cancel)
        return current

    def select_navigation(self, label, cancel):
        """Select exactly one visible navigation item. Never invoke, type, or press Enter."""
        from skydive_agent.agent.quick_plan import safe_label

        self._guard(cancel)
        roles = {
            self.api.UIA_TabItemControlTypeId, self.api.UIA_TreeItemControlTypeId,
            self.api.UIA_ListItemControlTypeId, self.api.UIA_DataItemControlTypeId,
        }
        matches = [
            e for e in self._elements(exact_name=label)
            if e.CachedIsEnabled and (e.CachedName or "").strip() == label
        ]
        if not matches and getattr(cancel, "aliases", False):
            candidates = [
                aliases.Candidate((e.CachedName or "").strip(), e)
                for e in self._elements()
                if e.CachedIsEnabled and e.CachedControlType in roles
            ]
            matches = aliases.resolve(label, candidates)
            if len(matches) > 1:
                cancel.options = [m.name for m in matches if safe_label(m.name)]
                return "nav_ambiguous"
            if matches:
                label = matches[0].name
                matches = [matches[0].value]
        if not matches:
            return "not_ready"
        if len(matches) != 1 or matches[0].CachedControlType not in roles or not safe_label(label):
            return "nav_missing"
        if label in getattr(cancel, "confirmed", set()):
            return "nav_interrupted"
        item = matches[0]
        try:
            pattern = self._pattern(item, "SelectionItem")
        except RuntimeError:
            return "nav_missing"
        if (item.CurrentName or "").strip() != label or item.CurrentControlType != item.CachedControlType:
            return "nav_missing"
        self._guard(cancel)
        if not pattern.CurrentIsSelected:
            self._guard(cancel)
            pattern.Select()
        deadline = time.monotonic() + 0.25
        while True:
            self._guard(cancel)
            if pattern.CurrentIsSelected and (item.CurrentName or "").strip() == label:
                if hasattr(cancel, "confirmed"):
                    cancel.confirmed.add(label)
                return "done"
            if time.monotonic() >= deadline:
                return "nav_unverified"
            cancel.wait(0.015)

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
