"""Bind an explicitly named click to a visible Windows item, not a neighboring icon."""

from __future__ import annotations

import re
import time
import unicodedata
from contextlib import ExitStack
from ctypes import wintypes as wt
from dataclasses import dataclass

from skydive_agent.actions.windows_executor import (
    WindowsExecutor,
    resolve_windows_display,
)
from skydive_agent.agent.quick_plan import selection_target
from skydive_agent.types import ActionCommand

if __package__:
    from . import guarded_ui, local_apps, vision_uia
else:
    import guarded_ui
    import local_apps
    import vision_uia


@dataclass(frozen=True)
class Target:
    label: str
    scope: str = ""


_COMMAND = re.compile(
    r"^(?:请)?(?:帮我|给我)?(?:用鼠标)?(?:左键)?(?:单击|点击|点一下|点按|点)\s*"
    r"|^(?:please\s+)?(?:single[- ]?)?click\s+(?:on\s+)?(?:the\s+)?", re.IGNORECASE,
)
_SCOPE = re.compile(
    r"^(?:在)?(?:(任务栏|taskbar)|(开始菜单|start menu)|"
    r"((?:浏览器的?)?(?:收藏夹?栏|书签栏)|bookmarks? bar|favorites? bar))"
    r"(?:上|里|中)?的?\s*", re.IGNORECASE,
)
_QUOTES = {"“": "”", "「": "」", "『": "』", '"': '"', "'": "'"}
_BROWSERS = {"msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "vivaldi.exe", "opera.exe"}
_BARS = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
_BOOKMARKS = re.compile(r"收藏夹?栏|书签栏|书签工具栏|favou?rites? bar|bookmarks? (?:bar|toolbar)", re.IGNORECASE)


def _bookmark_bar(name, automation_id):
    return bool(_BOOKMARKS.search(name or "") or "bookmark" in (automation_id or "").lower()
                or "favoritesbar" in (automation_id or "").lower())


def parse(text):
    """Only one literal left click. Leave multi-step and descriptive tasks to the planner."""
    if not isinstance(text, str) or len(text) > 120 or not text.isprintable():
        return None
    text = text.strip().rstrip("。！!")
    prefix = _COMMAND.match(text)
    if not prefix:
        return None
    rest = text[prefix.end():]
    part = _SCOPE.match(rest)
    scope = ""
    if part:
        scope = ("taskbar", "start", "bookmarks")[part.lastindex - 1]
        rest = rest[part.end():]
    label = re.sub(r"(?:的?图标|按钮|\s+icon|\s+button)$", "", rest, flags=re.IGNORECASE).strip()
    if label[:1] in _QUOTES:
        if not label.endswith(_QUOTES[label[0]]):
            return None
        label = label[1:-1].strip()
    if not re.fullmatch(r"[\w .+#&·-]{1,48}", label) or not re.search(r"[^\W\d_]", label):
        return None
    if re.search(r"左边|右边|上面|下面|旁边|中间|位置|坐标|两下|一下|第\d|再点|点开|^开|打开|单击|点击", label):
        return None
    if selection_target(f"点击「{label}」") != label:
        return None
    return Target(label, scope)


def _norm(value):
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()


def matches(label, name, scope):
    """Whole names or delimited titles only. Never use edit distance or a naked substring."""
    wanted, actual = _norm(label), _norm(name)
    if not wanted or not actual:
        return False
    if actual == wanted:
        return True
    if not actual.startswith(wanted):
        return False
    suffix = actual[len(wanted):]
    if scope == "bookmarks":
        return bool(re.fullmatch(r" (?:[-–—|]) \S.*", suffix))
    if scope == "taskbar":
        return bool(re.fullmatch(
            r"(?:\s*[-–—,:]\s*|\s+)(?:已固定|正在运行|已打开|pinned|running|"
            r"\d+\s*个?(?:正在运行的|已打开的|打开的)?窗口|\d+\s+(?:running |open )?windows?)[.。]?",
            suffix,
        ))
    return False


def surface(win, hwnd):
    if not hwnd:
        return ""
    cls = win.class_name(hwnd)
    exe = win.executable(hwnd)
    if cls in _BARS and exe == "explorer.exe":
        return "taskbar"
    if exe == "startmenuexperiencehost.exe":
        return "start"
    if exe in _BROWSERS:
        return "bookmarks"
    return ""


def _roots(win, desktop, active, dock, prior, scope):
    pair = prior if active[0] == dock else active[:2]
    if (scope != "taskbar" and pair and desktop.identity(pair[0]) == pair
            and win.user.IsWindowVisible(pair[0]) and not win.user.IsIconic(pair[0])):
        location = surface(win, pair[0])
        if location in ("bookmarks", "start") and scope in ("", location):
            yield location, pair
    if scope in ("", "taskbar"):
        found = []

        @win.callback
        def visit(hwnd, _):
            if (win.class_name(hwnd) in _BARS and win.user.IsWindowVisible(hwnd)
                    and surface(win, hwnd) == "taskbar" and (item := desktop.identity(hwnd))):
                found.append(item)
            return True

        if not win.user.EnumWindows(visit, 0):
            raise RuntimeError("No shell windows")
        for item in found:
            yield "taskbar", item


def _rect(r):
    return r.left, r.top, r.right, r.bottom


def _center(rect):
    l, t, r, b = rect
    return (l + r) // 2, (t + b) // 2


def _contains(rect, x, y):
    l, t, r, b = rect
    return l <= x < r and t <= y < b


class _Surface(vision_uia.Window):
    """Read-only UIA access scoped to one identified shell or browser window.

    The floating input bar may still have focus. Require an unobstructed real
    hit on this window instead of restoring focus or invoking background UI.
    """

    def __init__(self, desktop, pair, scope):
        super().__init__(pair[0])
        self.desktop, self.pair, self.scope = desktop, pair, scope

    def _guard(self, cancel=None):
        if (cancel and cancel.is_set()) or self.desktop.identity(self.hwnd) != self.pair:
            raise RuntimeError("Window changed")
        if not self._user.IsWindowVisible(self.hwnd) or self._user.IsIconic(self.hwnd):
            raise RuntimeError("Window hidden")

    def _roles(self):
        a = self.api
        return (a.UIA_ButtonControlTypeId, a.UIA_ListItemControlTypeId, a.UIA_HyperlinkControlTypeId,
                a.UIA_MenuItemControlTypeId, a.UIA_DataItemControlTypeId, a.UIA_TabItemControlTypeId)

    def _bars(self):
        if self.scope != "bookmarks":
            yield self._root
            return
        for bar in self._elements(self.api.UIA_ToolBarControlTypeId):
            if _bookmark_bar(bar.CachedName, bar.CachedAutomationId):
                yield bar

    def candidates(self, request, bounds, cancel):
        roles = self._roles()
        for root in self._bars():
            self._guard(cancel)
            for item in self._elements(root=root, properties=("BoundingRectangle",)):
                if item.CachedControlType not in roles or not item.CachedIsEnabled:
                    continue
                if not matches(request.label, item.CachedName or "", self.scope):
                    continue
                rect = _rect(item.CachedBoundingRectangle)
                x, y = _center(rect)
                if _contains(rect, x, y) and _contains(bounds, x, y) and self.desktop.point(x, y) == self.hwnd:
                    yield _Hit(self, item, rect)

    def path_at(self, x, y):
        self._guard()
        if self.desktop.point(x, y) != self.hwnd:
            return []
        walker = self._uia.ControlViewWalker
        node = self._uia.ElementFromPoint(wt.POINT(x, y))
        path = []
        for _ in range(32):
            if not node:
                break
            if self._uia.CompareElements(node, self._root):
                return path
            path.append(node)
            node = walker.GetParentElement(node)
        return []

    def document_hit(self, path):
        return self.scope == "bookmarks" and any(
            item.CurrentControlType == self.api.UIA_DocumentControlTypeId for item in path
        )

    def verified(self, request, path, point, expected=None):
        if not path or self.document_hit(path):
            return False
        if request.scope == "bookmarks" and not any(
            item.CurrentControlType == self.api.UIA_ToolBarControlTypeId
            and _bookmark_bar(item.CurrentName, item.CurrentAutomationId) for item in path
        ):
            return False
        roles = self._roles()
        for item in path:
            if item.CurrentControlType not in roles:
                continue
            if item.CurrentIsOffscreen or item.CurrentIsPassword or not item.CurrentIsEnabled:
                return False
            if not matches(request.label, item.CurrentName or "", self.scope):
                return False
            rect = _rect(item.CurrentBoundingRectangle)
            if expected and (rect != expected.rect or not self._uia.CompareElements(item, expected.item)
                             or item.CurrentName != expected.item.CachedName):
                return False
            return _contains(rect, *point)
        return False


@dataclass(frozen=True)
class _Hit:
    window: _Surface
    item: object
    rect: tuple

    def valid(self, request, point):
        return self.window.verified(request, self.window.path_at(*point), point, self)


def guard_model(request, verb, x, y):
    """A model's proposed pixel cannot authorize a different shell/browser button."""
    if request is None:
        return True
    try:
        desktop = guarded_ui.Desktop()
        pair = desktop.identity(desktop.point(x, y))
        if not pair:
            return False
        scope = surface(local_apps.Windows(), pair[0])
        if request.scope and scope != request.scope:
            return False
        if not scope:
            return True
        with _Surface(desktop, pair, scope) as win:
            actual = desktop.pointer()
            if not actual or abs(actual[0] - x) > 1 or abs(actual[1] - y) > 1:
                return False
            path = win.path_at(*actual)
            if not request.scope and win.document_hit(path):
                return True  # Page content is not a browser toolbar.
            if verb != "click" or not win.verified(request, path, actual):
                return False
            return desktop.pointer() == actual and desktop.identity(desktop.point(*actual)) == pair
    except Exception:  # noqa: BLE001 - COM and Win32 errors must veto the native press.
        return False


def run(request, dock, prior, display, cancel, point_event, stop_on_takeover):
    """Resolve a unique native item, then commit at most one mouse click."""
    desktop = guarded_ui.Desktop()
    active = desktop.state()
    if not active or cancel.is_set():
        return "unverified"
    mon = resolve_windows_display(display)
    left, top = mon["left"], mon["top"]
    bounds = (left, top, left + mon["width"], top + mon["height"])
    deadline = time.monotonic() + 2.5
    with ExitStack() as stack:
        hits = []
        for scope, pair in _roots(local_apps.Windows(), desktop, active, dock, prior, request.scope):
            if cancel.is_set() or time.monotonic() > deadline:
                return "unverified"
            win = stack.enter_context(_Surface(desktop, pair, scope))
            for hit in win.candidates(request, bounds, cancel):
                hits.append(hit)
                if len(hits) > 1:
                    return "named_ambiguous"
        if cancel.is_set() or time.monotonic() > deadline:
            return "unverified"
        if not hits:
            return "named_missing" if request.scope else "named_defer"
        hit = hits[0]
        point = _center(hit.rect)

        def cancelled():
            state = desktop.state()
            return bool(cancel.is_set() or time.monotonic() > deadline or not state or state[:2] != active[:2])

        if (cancelled() or not hit.valid(request, point)
                or not guarded_ui.same_window(active, desktop.state(), stop_on_takeover)):
            return "named_changed"

        def verify(verb, x, y):
            if verb != "click" or (x, y) != point or cancelled() or not hit.valid(request, point):
                return False
            pos = desktop.pointer()
            return bool(pos and _contains(hit.rect, *pos) and desktop.point(*pos) == hit.window.hwnd
                        and abs(pos[0] - x) <= 1 and abs(pos[1] - y) <= 1)

        executor = WindowsExecutor(display_target=display)
        executor.input_cancelled = cancelled
        executor.click_guard = verify
        command = ActionCommand("click", {"x": point[0] - left, "y": point[1] - top}, "click")
        try:
            executor._exec_win32_sync(command, None)
        except (OSError, RuntimeError, ValueError):
            return "named_changed"
        point_event((left, top, mon["width"], mon["height"]), point[0] - left, point[1] - top)
        return "done"
