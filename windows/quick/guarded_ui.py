"""Bind selections to one identified window or a single preceding click."""

import ctypes as ct
import os
import re
import threading
import time
from ctypes import wintypes as wt
from dataclasses import dataclass

from skydive_agent.agent.quick_plan import named_position, safe_label, suitable

if __package__:
    from . import aliases, local_apps, vision_uia
else:
    import aliases
    import local_apps
    import vision_uia


_QUOTED = r'(?:「([^」]{1,96})」|“([^”]{1,96})”|"([^"]{1,96})"|『([^』]{1,96})』)'
_WINDOW = re.compile(
    rf"^(?:请)?(?:帮我)?在\s*(?:{_QUOTED}|([\w .+#-]{{1,48}}?))\s*"
    r"(?:的?窗口(?:中|里)?|里面|里|中|上)\s*[,，]?\s*(?=先?(?:切换到|切到|选))"
)
_SWITCH_WINDOW = re.compile(
    rf"^(?:请)?(?:帮我)?(?:先)?(?:切到|切换到|切回)\s*(?:{_QUOTED}|([\w .+#-]{{1,48}}?))\s*"
    r"(?:的?窗口)?\s*(?:[,，]\s*(?:然后|接着|再)?|然后|接着|再)\s*(?=先?(?:切换到|切到|选))"
)
_SELECT = re.compile(
    rf"(?:切换到|切到|选中|选择|选)\s*(?:{_QUOTED}|([\w .+#-]{{1,48}}?))"
    r"\s*(?:选项卡|标签页?|列表项|树节点)?(?=\s*(?:$|[、，,]|然后|接着|最后|并且|并|再))"
)
_NEXT = re.compile(r"[\s、，,]*(?:然后|接着|最后|并且|并)?再?\s*")
_EXTRA = re.compile(r"然后|接着|最后|打开|点击|按下|执行|回车|帮我|搜索|并且|切到|切换到|选中|选择|再|并")


def parse(text):
    """Require the entire instruction to consist of selections in one named window."""
    if not text or len(text) > 360 or not text.isprintable() or not suitable(text):
        return None
    text = text.strip().rstrip("。！!")
    title = _WINDOW.match(text) or _SWITCH_WINDOW.match(text)
    if not title:
        return None
    name = next(s for s in title.groups() if s).strip()
    if title.groups()[-1] and _EXTRA.search(name):
        return None
    labels = selections(text[title.end() :], explicit=title.re is _SWITCH_WINDOW)
    return (name, labels) if name and labels else None


def selections(rest, *, explicit=False):
    """All remaining steps must be named selections, not guessed coordinates."""
    if not rest or not rest.isprintable() or not suitable(rest):
        return None
    rest = rest.strip().rstrip("。！!").removeprefix("先").lstrip()
    labels = []
    while rest and len(labels) < 3:
        item = _SELECT.match(rest)
        if not item:
            return None
        label = next(s for s in item.groups() if s)
        if item.groups()[-1] and (
            _EXTRA.search(label)
            or (explicit and not re.search(r"(?:选项卡|标签页?|列表项|树节点)$", item[0]))
        ):
            return None
        if not label.strip() or label != label.strip() or len(label) > 48 or label in labels:
            return None
        labels.append(label)
        rest = rest[item.end() :].strip()
        if rest:
            rest = _NEXT.sub("", rest, count=1)
            if not rest:
                return None
    if labels and not rest:
        return tuple(labels)
    return None


@dataclass(frozen=True)
class Continuation:
    name: str
    labels: tuple[str, ...]
    target: tuple[int, int]
    exact_first: bool = False


@dataclass(frozen=True)
class Choices:
    names: tuple[str, ...]
    plans: tuple[Continuation, ...]


def choices(names, plans):
    if 2 <= len(names) <= 4 and len(set(names)) == len(names) and all(safe_label(n) for n in names):
        return Choices(tuple(names), tuple(plans))
    return None


class _MousePoint(ct.Structure):
    _fields_ = [("x", ct.c_int), ("y", ct.c_int), ("time", wt.DWORD), ("extra", ct.c_size_t)]


class Desktop:
    def __init__(self):
        self.user = ct.WinDLL("user32")
        self.user.GetForegroundWindow.restype = wt.HWND
        self.user.WindowFromPoint.argtypes = [wt.POINT]
        self.user.WindowFromPoint.restype = wt.HWND
        self.user.GetAncestor.argtypes = [wt.HWND, wt.UINT]
        self.user.GetAncestor.restype = wt.HWND
        self.user.GetWindow.restype = wt.HWND

    def point(self, x, y):
        child = self.user.WindowFromPoint(wt.POINT(x, y))
        return self.user.GetAncestor(child, 2) if child else None

    def identity(self, hwnd):
        pid = wt.DWORD()
        if hwnd and self.user.GetWindowThreadProcessId(wt.HWND(hwnd), ct.byref(pid)):
            return hwnd, pid.value
        return None

    def owned_by(self, pair, destination):
        hwnd, pid = pair
        if pid == os.getpid():
            return False
        owner = self.identity(self.user.GetWindow(wt.HWND(hwnd), 4))  # GW_OWNER
        return bool(owner and owner[1] == pid and owner == destination)

    def key_down(self, button):
        return bool(self.user.GetAsyncKeyState(button) & 0x8000)

    def pointer(self):
        position = wt.POINT()
        if self.user.GetCursorPos(ct.byref(position)):
            return position.x, position.y
        return None

    def motion_at(self, position, stamp):
        # Match the event timestamp exactly. Another move can arrive between
        # GetLastInputInfo and GetCursorPos on a high-polling-rate mouse.
        # Windows expects unsigned 16-bit display coordinates on negative monitors.
        query = _MousePoint(position[0] & 0xFFFF, position[1] & 0xFFFF, 0, 0)
        points = (_MousePoint * 8)()
        count = self.user.GetMouseMovePointsEx(ct.sizeof(query), ct.byref(query), points, len(points), 1)
        return any(points[i].time == stamp for i in range(count))

    def named_window(self, title):
        user = self.user
        user.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
        user.FindWindowExW.restype = wt.HWND
        hwnd = user.FindWindowExW(None, None, None, title)
        if not hwnd or user.FindWindowExW(None, hwnd, None, title):
            return None
        result = self.describe(hwnd)
        return result.value if result and result.name == title else None

    def describe(self, hwnd):
        user = self.user
        handle = wt.HWND(hwnd)
        pid = wt.DWORD()
        if not user.GetWindowThreadProcessId(handle, ct.byref(pid)) or pid.value == os.getpid():
            return None
        if (
            not user.IsWindowVisible(handle)
            or user.IsIconic(handle)
            or not user.IsWindowEnabled(handle)
            or user.GetWindow(handle, 4)
            or user.GetWindowLongW(handle, -20) & 0x08000080
        ):
            return None
        caption = ct.create_unicode_buffer(258)
        if not user.GetWindowTextW(handle, caption, len(caption)) or len(caption.value) > 256:
            return None
        return aliases.Candidate(caption.value, (hwnd, pid.value))

    def candidates(self):
        # Only on a complete local request. Never send window titles or process names to the model.
        windows = local_apps.Windows()
        result = []

        @windows.callback
        def visit(hwnd, _):
            item = self.describe(hwnd)
            if item:
                exe = windows.executable(hwnd)
                app = next((a for a in local_apps.APPS if exe in a.processes), None)
                extra = app.names if app else ()
                result.append(aliases.Candidate(item.name, item.value, (*extra, exe.removesuffix(".exe"))))
            return True

        if not windows.user.EnumWindows(visit, 0):
            return []
        return result

    def input_stamp(self):
        stamp = (wt.DWORD * 2)(8, 0)
        return stamp[1] if self.user.GetLastInputInfo(ct.byref(stamp)) else None

    def state(self):
        hwnd = self.user.GetForegroundWindow()
        if hwnd and (pair := self.identity(hwnd)) and (stamp := self.input_stamp()) is not None:
            return (*pair, stamp)
        return None


def same_window(anchor, state, stop_on_takeover):
    """A named target always needs the original HWND and process. The input stamp is optional."""
    return bool(anchor and state and (anchor == state or (not stop_on_takeover and anchor[:2] == state[:2])))


class Navigation:
    """A chain of named selections on one window, scoped to a single task."""

    def __init__(self, goal, stop=None, *, stop_on_takeover=True):
        self.goal = goal
        self.stop_on_takeover = stop_on_takeover
        self.stop = stop
        self.cancel = threading.Event()
        self.desktop = None
        self.anchor = None
        self.expires = 0.0
        self.labels = set()
        self.position = 0
        self.aliases = True
        self.options = []
        self.confirmed = set()

    def begin(self, desktop, hwnd):
        self.anchor = None
        state = desktop.state()
        if self.stop_on_takeover and hwnd and (not state or state[0] != hwnd):
            self.cancel.set()
        if hwnd and state and state[0] == hwnd and not self.cancel.is_set():
            self.desktop = desktop
            self.anchor = state
            self.expires = time.monotonic() + 4.0
            self.labels.clear()
            self.confirmed.clear()
            self.position = 0

    def _same_target(self):
        state = self.desktop.state()
        if same_window(self.anchor, state, self.stop_on_takeover):
            return True
        if not self.stop_on_takeover:
            self.anchor = None
            return False
        if (
            state and state[:2] == self.anchor[:2] and hasattr(self.desktop, "motion_at")
            and not any(self.desktop.key_down(button) for button in (1, 2, 4, 5, 6))
        ):
            position = self.desktop.pointer()
            if position and self.desktop.motion_at(position, state[2]) is True:
                self.anchor = state
                return True
        self.cancel.set()
        return False

    def is_set(self):
        return (
            self.cancel.is_set()
            or (self.stop is not None and self.stop.is_set())
            or not self.anchor
            or time.monotonic() >= self.expires
            or not self._same_target()
        )

    def wait(self, seconds):
        return self.cancel.wait(seconds) or self.is_set()

    def select(self, label):
        self.options = []
        if self.cancel.is_set():
            return False, "nav_interrupted"
        if not self.anchor:
            return False, "nav_missing"
        position = named_position(self.goal, label, self.position)
        if position is None or label in self.labels or len(self.labels) >= 3 or self.is_set():
            return False, "nav_missing" if not self.anchor else "nav_interrupted"
        self.labels.add(label)
        self.position = position
        until = time.monotonic() + 0.65
        try:
            with vision_uia.Window(self.anchor[0]) as win:
                while not self.is_set():
                    result = win.select_navigation(label, self)
                    if result == "done":
                        return True, None
                    if result != "not_ready":
                        return False, result
                    if time.monotonic() >= until:
                        return False, "nav_missing"
                    self.wait(0.055)
        except (RuntimeError, OSError, ValueError, ct.ArgumentError):
            # Provider calls can fail after applying an input. Never replay on exception.
            return False, "nav_unverified"
        return False, "nav_interrupted"


def run(plan, dock, cancel, progress, zh, *, stop_on_takeover=True):
    """Resolve just the named window. A partial selection never triggers a model retry."""
    resume = isinstance(plan, Continuation)
    name, labels = (plan.name, plan.labels) if resume else plan
    desktop = Desktop()
    before = desktop.state()
    if cancel.is_set() or not before:
        return "unconfirmed", ""
    target = desktop.named_window(name)
    if resume and target != plan.target:
        return "unconfirmed", ""
    if not target and not resume:
        matches = aliases.resolve(name, desktop.candidates())
        if len(matches) > 1:
            options = choices(
                [m.name for m in matches],
                [Continuation(m.name, labels, m.value) for m in matches],
            )
            return ("choose", options) if options else ("no_target", "")
        if matches:
            name, target = matches[0].name, matches[0].value
            if desktop.named_window(name) != target:
                return "no_target", ""
    if not target:
        return "no_target", ""
    hwnd, pid = target
    if cancel.is_set() or not same_window(before, desktop.state(), stop_on_takeover):
        return "unconfirmed", ""
    if stop_on_takeover and before[0] not in (dock, hwnd):
        return "unconfirmed", ""
    if before[0] != hwnd:
        desktop.user.SetForegroundWindow(wt.HWND(hwnd))
        deadline = time.monotonic() + 0.45
        while desktop.user.GetForegroundWindow() != hwnd:
            if (
                cancel.wait(0.015)
                or time.monotonic() >= deadline
                or (stop_on_takeover and desktop.user.GetForegroundWindow() != dock)
            ):
                break
    if cancel.is_set() or desktop.named_window(name) != target:
        return "unconfirmed", ""
    chain = Navigation(
        " ".join("「" + label + "」" for label in labels), stop=cancel, stop_on_takeover=stop_on_takeover,
    )
    chain.begin(desktop, hwnd)
    if not chain.anchor or chain.anchor[1] != pid:
        return "unconfirmed", ""
    progress("LocalAction")
    for i, label in enumerate(labels):
        chain.aliases = not (resume and plan.exact_first and i == 0)
        ok, error = chain.select(label)
        if not ok:
            if error == "nav_ambiguous" and not chain.is_set():
                # Resume from the unresolved selection only. Never repeat verified inputs.
                current = desktop.describe(hwnd)
                if current and current.value == target:
                    options = choices(
                        chain.options,
                        [
                            Continuation(current.name, (option, *labels[i + 1 :]), target, True)
                            for option in chain.options
                        ],
                    )
                    if options:
                        return "choose", options
            if i:
                note = (
                    f"已核对 {i} 项，后续选择未确认，已停止。"
                    if zh
                    else f"Verified {i} selections. Stopped before confirming the rest."
                )
                return "partial", note
            return ("no_control" if error == "nav_missing" else "unverified"), ""
    return "done", ""
