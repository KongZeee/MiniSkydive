"""Windows Quick tools. The foreground desktop has one owner. Only that owner can commit an input."""

from __future__ import annotations

import asyncio
import os
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from ctypes import wintypes
from pathlib import Path
from urllib.parse import urlsplit

if __package__:
    from . import aliases, guarded_ui, local_apps, local_web, office_tools, vision_uia
    from .flow_vision import Observer, Template, wait_label
else:
    import aliases
    import guarded_ui
    import local_apps
    import local_web
    import office_tools
    import vision_uia
    from flow_vision import Observer, Template, wait_label
from skydive_agent.actions.windows_executor import (
    WINDOWS_APP_ALIASES,
    map_windows_coords,
)
from skydive_agent.agent.quick_flow import allowed, repeat_count, safe_control
from skydive_agent.types import ActionCommand

# asyncio.to_thread copies the caller's context. A delayed input worker must
# keep checking the original Run, even if the client has switched to a new one.
_DISPATCH_CHECK = ContextVar("quick_dispatch_check", default=None)


def dispatch_cancelled():
    check = _DISPATCH_CHECK.get()
    return check is not None and check()


@contextmanager
def checked_dispatch(check):
    token = _DISPATCH_CHECK.set(check)
    try:
        yield
    finally:
        _DISPATCH_CHECK.reset(token)


def launch_command(record):
    if not isinstance(record, list) or len(record) != 2 or not all(isinstance(s, str) for s in record):
        return None
    verb, text = record
    if not text or text != text.strip() or not text.isprintable():
        return None
    if verb == "open_url":
        try:
            url = urlsplit(text if "://" in text else "https://" + text)
            if (
                len(text) > 4096 or url.scheme not in ("http", "https") or not url.hostname
                or url.username is not None or url.password is not None or "\\" in text
                or any(c.isspace() for c in url.netloc) or url.port == 0
            ):
                return None
        except ValueError:
            return None
    elif verb == "open_app":
        # The launch channel takes an application name, never a shell line,
        # filesystem path, custom URL handler or arguments for another command.
        if not re.fullmatch(r"[\w][\w ().+\-]{0,95}", text) or text.lower().endswith(
            (".bat", ".cmd", ".ps1", ".vbs", ".js", ".lnk", ".url", ".msi")
        ):
            return None
    else:
        return None
    return ActionCommand(verb, {"text": text}, verb)


def _expected_app(action):
    if action.verb == "open_url":
        return local_apps.BROWSER
    name = action.args["text"].strip().casefold()
    mapped = WINDOWS_APP_ALIASES.get(name, name).casefold()
    if mapped == "ms-settings:":
        return local_apps.by_name("settings")
    executable = mapped.removesuffix(".exe") + ".exe"
    for app in local_apps.APPS:
        if executable in app.processes:
            return app
    return local_apps.by_name(name.removesuffix(".exe")) or local_apps.App((name,), (executable,))


class _WebWindow(vision_uia.Window):
    # Localhost dashboards and offline help pages may be served over loopback.
    _url_prefixes = ("https://", "http://127.0.0.1:", "http://localhost:")


def _web_url(url):
    try:
        p = urlsplit(url)
        local = p.scheme == "http" and p.hostname in ("127.0.0.1", "localhost") and p.port
        return bool(
            (p.scheme == "https" or local)
            and p.hostname
            and p.username is None
            and p.password is None
            and "\\" not in url
            and url.isprintable()
        )
    except (ValueError, TypeError):
        return False


def _link_allowed(before, url):
    if not _web_url(before) or not _web_url(url) or before == url:
        return False
    origin, target = urlsplit(before), urlsplit(url)
    if "http" in (origin.scheme, target.scheme):
        return origin.scheme == target.scheme and origin.netloc == target.netloc
    return True


def _label(item):
    return (item.CachedName or "").strip()


def _count_visible(win, label, guard):
    win._guard(guard)
    matches = [
        e
        for e in win._elements(exact_name=label)
        if _label(e) == label and guard._inside(e.CurrentBoundingRectangle)
    ]
    win._guard(guard)
    return len(matches)


class _Activity:
    """Classify changes to LastInputInfo without recording keyboard input."""

    def __init__(self, desktop, *, enabled=True):
        self.desktop = desktop
        self.lock = threading.Lock()
        self.available = enabled and hasattr(desktop, "motion_at")
        self.sending = False
        self.intervened = False

    def reset(self, state, *, submitting=False, preserve_release=False):
        with self.lock:
            self.stamp = state[2] if state else None
            self.position = self.desktop.pointer() if self.available else None
            self.intervened = False
            if preserve_release:
                self.return_held = self.return_held and self.desktop.key_down(0x0D)
            else:
                self.return_held = self.available and submitting and self.desktop.key_down(0x0D)
                self.release_by = time.monotonic() + 1.0

    def check(self, state):
        if self.intervened or not state:
            return False
        if state[2] == self.stamp:
            return True
        if self.available and self.stamp is not None and not any(
            self.desktop.key_down(button) for button in (1, 2, 4, 5, 6)
        ):
            pos = self.desktop.pointer()
            released = self.return_held and not self.desktop.key_down(0x0D)
            if released:
                self.return_held = False
            # Only the upstroke of Enter already held on our dock gets a pass.
            # A cursor displacement alone does not prove the latest event was a move.
            if pos and self.position and (
                (released and pos == self.position and time.monotonic() <= self.release_by)
                or self.desktop.motion_at(pos, state[2])
            ):
                self.stamp, self.position = state[2], pos
                return True
        self.intervened = True
        return False


class _Readback:
    """Read the result of one dispatched UIA action, even during a soft pause.

    Never use this guard for input or activation. It can only observe the exact
    window we already wrote to, without rebinding or authorizing a second write.
    """

    def __init__(self, run):
        self.run = run
        self.window = run.anchor[:2]

    def is_set(self):
        run = self.run
        owner = run.owner
        if (
            not run.sent or run.revoked or run.stop.is_set() or owner.flow is not run
            or run.target != owner.display_target or not owner.allow_navigation
            or getattr(owner, "control_hold", False) or getattr(owner, "stop_flag", run.stop).is_set()
            or not run.anchor or run.anchor[:2] != self.window
        ):
            return True
        current = run._current()
        return not current or current[:2] != self.window

    def _inside(self, rect):
        return self.run._inside(rect)

    def confirm(self, win, predicate):
        deadline = time.monotonic() + 0.60
        while True:
            win._guard(self)
            if predicate():
                win._guard(self)
                return True
            if time.monotonic() >= deadline or self.run.stop.wait(0.026):
                return False


class Run:
    """A task-scoped capability. Old workers keep their own permanently revoked event."""

    def __init__(self, owner, task_id, goal, capture, *, desktop=None):
        self.owner, self.task_id, self.goal = owner, task_id, goal
        self.stop = threading.Event()
        self.desktop = desktop or guarded_ui.Desktop()
        self.target = owner.display_target
        self.anchor = self.desktop.state()
        self.prior = getattr(owner, "prior_window", None)
        self.stop_on_takeover = getattr(owner, "stop_on_takeover", True) is not False
        self.activity = _Activity(self.desktop, enabled=self.stop_on_takeover)
        self.activity.reset(self.anchor, submitting=self._on_dock(self.anchor))
        self.stop_reason = ""
        self.launch = None
        self.launch_window = None
        self.launch_source = None
        self.launch_frame = None
        self.launch_ids = set()
        self.revoked = False
        self.dispatch_changed = False
        self.vision = Observer(capture, self.stop, enabled=lambda: not self.is_set())
        self.writes = set()
        self.sent = False
        self.processed = 0
        self.closed = False
        self.refresh_required = False

    def start(self):
        if self.is_set():
            return
        if self.activity.available:
            threading.Thread(target=self._watch_input, name="quick-input", daemon=True).start()
        if not repeat_count(self.goal):
            self.vision.start()

    def _watch_input(self):
        # A subsequent pointer move must not hide a click while the model is busy.
        # Only poll during a live task, never during our own SendInput operations.
        while not self.stop.wait(0.012):
            with self.activity.lock:
                if self.activity.sending or self.activity.intervened or self.is_set():
                    continue
                state = self.desktop.state()
                if state:
                    self.activity.check(state)
                    if self.launch:
                        self._note_launch_window(state)

    def close(self):
        self.stop.set()
        self.vision.invalidate()

    def is_set(self):
        return (
            self.stop.is_set()
            or self.owner.input_blocked()
            or self.owner.flow is not self
            or self.owner.display_target != self.target
            or not self.owner.allow_navigation
        )

    def wait(self, seconds):
        return self.stop.wait(seconds) or self.is_set()

    @contextmanager
    def injecting(self, destination=None, *, launcher_point=None):
        with self.activity.lock:
            self.activity.sending = True
            self.dispatch_changed = False

        def invalid():
            if self._input_invalid(destination):
                return True
            if launcher_point and self.desktop.identity(self.desktop.point(*launcher_point)) != destination:
                self.dispatch_changed = True
                self.revoked = self.stop_on_takeover
                self._reject("window")
                return True
            return False

        try:
            with checked_dispatch(invalid):
                yield
        finally:
            with self.activity.lock:
                self.activity.sending = False

    def _input_invalid(self, destination, state=None):
        if self.is_set() or self.revoked or self.dispatch_changed or not self.anchor or self.activity.intervened:
            return True
        finished = state is not None
        state = state or self.desktop.state()
        allowed = (self.anchor[:2], destination)
        if state and state[:2] in allowed:
            return False
        # A click can open an owned dialog. It cannot grant input to an
        # unrelated window, even one hosted by the same process.
        if (
            finished and destination and hasattr(self.desktop, "owned_by")
            and self.desktop.owned_by(state[:2], destination) is True
        ):
            return False
        self.dispatch_changed = True
        self.revoked = self.stop_on_takeover
        self._reject("window" if state else "focus")
        return True

    def after_external_input(self, destination=None):
        self.vision.invalidate()
        state = self.desktop.state()
        if not self.stop_on_takeover:
            # A successful click or Alt+Tab can return during a gap with no
            # foreground HWND. The next action must bind to its own picture.
            if self.is_set() or self.revoked:
                return False
            self._follow(state)
            return True
        if not state:
            self.revoked = True
            return self._reject("focus")
        if self._input_invalid(destination, state):
            return False
        self.anchor = state
        self.activity.reset(self.anchor, preserve_release=True)
        # Moving the cursor or scrolling can leave the dock in front. Retain
        # only its original return target for the next keyboard / named action.
        if not self._on_dock(state):
            self.prior = None
        return True

    def _follow(self, state):
        self.anchor = state
        if not self._on_dock(state):
            self.prior = None
        self.stop_reason = ""

    def prepare_frame(self, frames, seq, *, named=False):
        """Rebind only between actions, and only to the window in this exact frame."""
        if self.stop_on_takeover:
            return True
        if self.is_set() or self.revoked or self.before_launch_frame(seq):
            return False
        state = self.desktop.state()
        pictured = frames.foreground_for(seq)
        # A local burst can hand focus back from the dock on its first
        # lookup. Subsequent named lookups query the same verified window.
        if (
            named and state and self._on_dock(pictured) and self.anchor
            and state[:2] == self.anchor[:2] == self.prior and self.prior == self.owner.prior_window
        ):
            return True
        if not state or state[:2] != pictured:
            self.vision.invalidate()
            return False
        if state[1] == os.getpid() and not self._on_dock(state):
            return False
        if not self.anchor or state[:2] != self.anchor[:2]:
            self.vision.invalidate()
            self._follow(state)
        return True

    async def follow_shell(self, origin, destination):
        """Give Explorer a chance to activate a window before requesting the next picture."""
        deadline = time.monotonic() + 0.8
        while not self.is_set() and time.monotonic() < deadline:
            state = self.desktop.state()
            if state and state[:2] not in (origin, destination) and state[1] != os.getpid():
                self._follow(state)
                break
            await asyncio.sleep(0.02)

    def launcher_target(self, destination):
        if not destination or self.launch_frame is not None or self.launch or self.launch_ids:
            return None
        app = local_apps.mouse_open_target(self.goal)
        if app and local_apps.Windows().is_launcher(destination):
            return app
        return None

    def before_launch_frame(self, seq):
        return self.launch_frame is not None and (type(seq) is not int or seq <= self.launch_frame)

    def after_launcher_click(self, destination, expected):
        # A taskbar/desktop icon belongs to Explorer. The actual application
        # can appear before SendInput returns, or asynchronously afterwards.
        # Record our click stamp exactly once, then observe (never inject)
        # until the requested app owns the foreground.
        if self.is_set() or self.revoked or self.activity.intervened or not self.anchor:
            return False
        state = self.desktop.state()
        if not state:
            # There can briefly be no foreground HWND. Keep the mouse-up
            # timestamp so a subsequent human keystroke still cancels the wait.
            stamp = self.desktop.input_stamp()
            if stamp is None:
                return self._reject("focus")
            self.activity.reset((*self.anchor[:2], stamp), preserve_release=True)
        else:
            self.activity.reset(state, preserve_release=True)
        self._watch_launch(expected, destination, state)
        return True

    def after_launch(self, action):
        # Starting an app does not inject keys. Keep observing user input even
        # while waiting for its window, which may arrive after the executor ACK.
        self._watch_launch(_expected_app(action), None, self.desktop.state())

    def _watch_launch(self, expected, source, state):
        self.vision.invalidate()
        with self.activity.lock:
            self.launch_window = None
            self.launch_source = source
            self.launch = (expected, time.monotonic() + 3.0)
            self._note_launch_window(state)

    async def confirm_launch(self):
        # Process startup may take longer than the executor's launch delay.
        # Poll for readiness without delaying cancellation or repeating launch.
        while not self.is_set() and self.launch and time.monotonic() <= self.launch[1]:
            current = self._current()
            if self.activity.intervened or self.revoked or (self.launch_source and self.refresh_required):
                return False
            if current and self._accept_launch(current):
                return True
            if current and self.launch_window and current[:2] != self.launch_window:
                return False
            await asyncio.sleep(0.03)
        return False

    def _note_launch_window(self, state):
        if not self.stop_on_takeover:
            return
        # Limit the foreground transition itself, not the next model's latency.
        if state and self.launch_source and self.launch_window and state[:2] != self.launch_window:
            # Never follow a second, unrelated switch, even if the app regains focus.
            self.revoked = True
            self._reject("window")
        if (
            state and self.anchor and self.launch_window is None
            and state[:2] not in (self.anchor[:2], self.launch_source) and time.monotonic() <= self.launch[1]
        ):
            self.launch_window = state[:2]

    def _accept_launch(self, state):
        with self.activity.lock:
            self._note_launch_window(state)
        if self.revoked or (self.launch_source and self.launch_window is None):
            return False
        if self.stop_on_takeover and state[:2] != (self.launch_window or self.anchor[:2]):
            return self._reject("window")
        try:
            windows = local_apps.Windows()
            if self.launch_source:
                exe = windows.executable(state[0])
                if exe and exe != "applicationframehost.exe" and exe not in self.launch[0].processes:
                    self.revoked = True
                    return self._reject("window")
                if not windows.opened_main(state[:2], self.launch[0]):
                    return self._reject("launch")
            elif not windows.matches(state[0], self.launch[0]):
                if not self.stop_on_takeover:
                    return self._reject("launch")
                return self._reject("focus" if state[:2] == self.anchor[:2] else "window")
        except OSError:
            return self._reject("focus")
        current = self._current()
        if not current or self.is_set():
            return False
        if current[:2] != state[:2]:
            return self._reject("window")
        with self.activity.lock:
            if self.revoked or self.activity.intervened or self.is_set():
                return False
            self.anchor, self.prior, self.launch = current, None, None
            self.launch_source = None
        self.stop_reason = ""
        self.vision.invalidate()
        return True

    def return_from_editor(self):
        """Resume only via our own dock, back to the original window and process."""
        state = self.desktop.state()
        dock = getattr(self.owner, "dock_hwnd", 0)
        if not self.anchor or not state or state[:2] != (dock, os.getpid()):
            return
        origin = self.anchor[:2] if self.anchor[1] != os.getpid() else self.prior
        if origin and getattr(self.owner, "prior_window", None) == origin:
            self.anchor, self.prior = state, origin
            self.activity.reset(state, submitting=True)
            self.stop_reason = ""

    def _on_dock(self, state):
        return bool(state and state[:2] == (getattr(self.owner, "dock_hwnd", 0), os.getpid()))

    def _reject(self, reason):
        self.stop_reason = reason
        return False

    def _current(self):
        with self.activity.lock:
            state = self.desktop.state()
            if not state:
                self._reject("focus")
            elif not self.stop_on_takeover or self.activity.check(state):
                return state
            else:
                self._reject("input")
        return None

    def _returned(self, state):
        if (
            not self.prior or state[:2] != self.prior or self.is_set()
            or getattr(self.owner, "prior_window", None) != self.prior
        ):
            return self._reject("window")
        target = self.desktop.describe(self.prior[0])
        if not target or target.value != self.prior:
            return self._reject("focus")
        self.anchor = state
        self.stop_reason = ""
        self.vision.invalidate()
        return True

    def _bind(self):
        if self.lost():
            return False
        # Typing into Quick puts the dock in front. Only restore the same external
        # window that held focus immediately before the dock. Never guess by title.
        if self.anchor[1] == os.getpid():
            if (
                not self.prior or not self._on_dock(self.anchor)
                or getattr(self.owner, "prior_window", None) != self.prior
            ):
                return self._reject("focus")
            target = self.desktop.describe(self.prior[0])
            if not target or target.value != self.prior:
                return self._reject("focus")
            if self.lost():
                return False
            if not self._on_dock(self.anchor):
                return True
            if not self.desktop.user.SetForegroundWindow(wintypes.HWND(self.prior[0])):
                return self._reject("focus")
            # Activation across input queues can finish after SetForegroundWindow.
            # Wait only through the dock / no-foreground interval. Never chase a third window.
            deadline = time.monotonic() + 0.18
            while not self.is_set():
                new = self._current()
                if new and not self._on_dock(new):
                    return self._returned(new) and not self.lost()
                if self.activity.intervened:
                    return False
                if time.monotonic() >= deadline or self.wait(0.008):
                    return self._reject("focus")
            return False
        return True

    def lost(self):
        if self.is_set() or self.revoked or not self.anchor:
            return True
        current = self._current()
        if not current:
            return True
        if self.launch:
            return not self._accept_launch(current)
        if current[:2] != self.anchor[:2]:
            if self._on_dock(self.anchor) and current[:2] == self.prior:
                return not self._returned(current)
            self._reject("window")
            return True
        return False

    def _check(self, win):
        win._guard(self)
        if self.lost():
            raise RuntimeError("Desktop taken over")

    def _wait_for(self, win, predicate, duration=0.60):
        deadline = time.monotonic() + duration
        while True:
            self._check(win)
            if predicate():
                self._check(win)
                return True
            if time.monotonic() >= deadline or self.wait(0.026):
                return False

    def _commit(self, win, item, operation):
        if (
            item.CurrentIsOffscreen
            or item.CurrentIsPassword
            or not item.CurrentIsEnabled
            or item.CurrentControlType != item.CachedControlType
            or (item.CurrentName or "").strip() != _label(item)
        ):
            return False
        self._check(win)
        self.sent = True
        operation()
        self.vision.invalidate()
        # The caller must verify the operation. A pause racing with an
        # already committed write must not turn it into a retry.
        return True

    def _web(self, win, parts):
        if local_apps.Windows().executable(win.hwnd) not in local_web._BROWSERS:
            return self._result("missing")
        doc = win.document(_web_url, self)
        if doc is None:
            return self._result("missing")
        before = win._address(doc)
        if parts[0] == "read":
            lines, length = [], 0
            roles = {win.api.UIA_TextControlTypeId, win.api.UIA_HyperlinkControlTypeId}
            for node in win._elements(root=doc):
                if node.CachedControlType not in roles:
                    continue
                name = _label(node)
                if not name or name in lines:
                    continue
                # Off-screen children, edit controls and hidden accessible names
                # must not turn a visible-page read into an entire document dump.
                self._check(win)
                rect = node.CurrentBoundingRectangle
                if not self._inside(rect):
                    continue
                lines.append(name[:350])
                length += len(lines[-1])
                if length >= 3000 or len(lines) == 70:
                    break
            self._check(win)
            if not lines or not win.still_at(doc, lambda address: address == before, self):
                return self._result("missing")
            return self._result("verified", page="\n".join(lines)[:3200])
        matches = [
            node
            for node in win._elements(win.api.UIA_HyperlinkControlTypeId, root=doc)
            if _label(node) == parts[1] and node.CachedIsEnabled
        ]
        if len(matches) != 1 or not self._inside(matches[0].CurrentBoundingRectangle):
            return self._result("missing")
        link = matches[0]
        url = win._address(link)
        if not _link_allowed(before, url) or not win.still_at(doc, lambda address: address == before, self):
            return self._result("waiting")
        invoke = win._pattern(link, "Invoke")
        if win._address(link) != url or not self._commit(win, link, invoke.Invoke):
            return self._result("waiting")
        ok = self._wait_for(win, lambda: win.document(lambda address: address == url, self) is not None, 1.25)
        return self._result("verified" if ok else "unknown")

    def _inside(self, rect):
        return (
            rect.right > rect.left
            and rect.bottom > rect.top
            and self.desktop.point((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2) == self.anchor[0]
        )

    def _named(self, parts):
        if not self._bind():
            return self._result("takeover")
        window = _WebWindow if parts[0] in ("read", "link") else vision_uia.Window
        with window(self.anchor[0]) as win:
            op = parts[0]
            if op in ("read", "link"):
                return self._web(win, parts)
            label = parts[1]
            if op == "wait":
                ok = self._wait_for(win, lambda: _count_visible(win, label, self) == 1, 0.40)
                if not ok:
                    ok = wait_label(self.vision, label, time.monotonic() + 0.55, self)
                self._check(win)
                return self._result("verified" if ok else "missing")
            roles = {
                "select": ("TabItem", "ListItem", "TreeItem", "DataItem", "RadioButton"),
                "check": ("CheckBox",),
                "fill": ("Edit",),
                "press": ("Button",),
            }[op]
            ids = {getattr(win.api, "UIA_" + name + "ControlTypeId") for name in roles}
            deadline = time.monotonic() + (0.5 if self.processed > 1 else 0.14)
            while True:
                self._check(win)
                items = [
                    e
                    for e in win._elements(exact_name=label)
                    if _label(e) == label and e.CachedIsEnabled and e.CachedControlType in ids
                ]
                if items or time.monotonic() >= deadline or self.wait(0.03):
                    break
            if len(items) != 1:
                if items or op == "press":
                    return self._result("waiting" if items else "missing")
                self._check(win)
                candidates = [
                    aliases.Candidate(_label(e), e)
                    for e in win._elements()
                    if e.CachedIsEnabled and e.CachedControlType in ids and safe_control(_label(e))
                ]
                items = [
                    match.value
                    for match in aliases.resolve(label, candidates)
                    if op == "select" or aliases.equivalent(label, match.name)
                ]
                if len(items) != 1:
                    return self._result("waiting" if items else "missing")
                label = _label(items[0])
            item = items[0]
            if not self._inside(item.CurrentBoundingRectangle):
                return self._result("waiting")
            if op == "select":
                pattern = win._pattern(item, "SelectionItem")

                def verified():
                    return bool(pattern.CurrentIsSelected)

                dispatch = pattern.Select
            elif op == "check":
                pattern = win._pattern(item, "Toggle")
                if pattern.CurrentToggleState not in (0, 1):
                    return self._result("waiting")

                def verified():
                    return pattern.CurrentToggleState == int(parts[2])

                dispatch = pattern.Toggle
            elif op == "fill":
                pattern = win._pattern(item, "Value")
                if pattern.CurrentIsReadOnly or pattern.CurrentValue not in ("", parts[2]):
                    return self._result("waiting")

                def verified():
                    return pattern.CurrentValue == parts[2]

                def dispatch():
                    if pattern.CurrentValue != "" or self.lost():
                        raise RuntimeError("Field changed")
                    pattern.SetValue(parts[2])
            else:
                if _count_visible(win, parts[2], self):
                    return self._result("waiting")
                invoke = win._pattern(item, "Invoke")

                def verified():
                    return _count_visible(win, parts[2], self) == 1

                dispatch = invoke.Invoke
            # Unlike a stateful checkbox or field, a button must actually be
            # invoked before a newly visible result can attest to the press.
            if verified():
                if op == "press":
                    return self._result("waiting")
            elif not self._commit(win, item, dispatch):
                return self._result("waiting")

            evidence = _Readback(self) if self.sent else None

            def readback():
                if op == "press":
                    return _count_visible(win, parts[2], evidence) == 1
                return (
                    not item.CurrentIsPassword
                    and not item.CurrentIsOffscreen
                    and (item.CurrentName or "").strip() == label
                    and verified()
                )

            ok = evidence.confirm(win, readback) if evidence else self._wait_for(win, readback)
            return self._result("verified" if ok else "unknown")

    def _result(self, status, **details):
        return {"status": status, "sent": self.sent, **details}

    def _export(self, parts):
        from PySide6.QtCore import QStandardPaths

        documents = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        if not documents:
            return self._result("waiting")
        path = office_tools.create(parts, Path(documents) / "MiniSkydive", self)
        if not path:
            return self._result("takeover")
        self.sent = True
        return self._result("verified", artifact=path.name)

    async def _track(self, parts, frame, size):
        if not frame or not self._bind() or frame.display_bounds is None:
            return self._result("takeover")
        x, y = round(parts[1] * frame.width / size[0]), round(parts[2] * frame.height / size[1])
        original = map_windows_coords(x, y, frame=frame, primary_bounds=frame.display_bounds)
        if self.desktop.point(*original) != self.anchor[0]:
            return self._result("takeover")
        template = await asyncio.to_thread(Template, frame, x, y)
        count, prior, absent = 0, None, 0
        deadline = time.monotonic() + 12.0
        while not self.lost() and time.monotonic() < deadline:
            image = await asyncio.to_thread(self.vision.capture)
            point = await asyncio.to_thread(template.find, image)
            if prior is not None:
                if not template.departed(image, prior):
                    absent = 0
                    await asyncio.sleep(0.025)
                    continue
                absent += 1
                if absent < 2:
                    await asyncio.sleep(0.02)
                    continue
                count += 1
                if count == parts[3]:
                    return self._result("verified", count=count)
                prior, absent = None, 0
            if not point:
                await asyncio.sleep(0.025)
                continue
            # Require the same target in two current frames, not just the model's old screenshot.
            fresh = await asyncio.to_thread(self.vision.capture)
            if (
                await asyncio.to_thread(template.find, fresh) != point
                or not 0 <= time.time() - fresh.ts <= 0.20
                or fresh.ts <= image.ts
            ):
                continue
            px, py = map_windows_coords(*point, frame=fresh, primary_bounds=fresh.display_bounds)
            if self.desktop.point(px, py) != self.anchor[0] or self.lost():
                return self._result("takeover")
            click = ActionCommand(
                "click", {"x": point[0], "y": point[1], "button": "left"}, f"click {point[0]} {point[1]}"
            )
            self.sent = True
            with self.injecting():
                reply = await self.owner.executor.execute(click, fresh)
                state = self.desktop.state()
                if not reply.ok or self.is_set() or not state or state[:2] != self.anchor[:2]:
                    return self._result("unknown")
                self.anchor = state
                self.activity.reset(state)
            prior = point
        return self._result(
            "takeover" if self.lost() else "partial" if count else "unknown" if self.sent else "missing"
        )

    async def execute(self, item, frames):
        parts, size = item.get("flow"), item.get("size")
        self.sent = False
        if (
            self.closed
            or self.is_set()
            or self.revoked
            or (self.stop_on_takeover and self.before_launch_frame(item.get("frame_seq")))
            or item.get("flow_task") != self.task_id
            or item.get("mode") != "drive"
            or not isinstance(size, list)
            or len(size) != 2
            or any(type(n) is not int or n < 1 for n in size)
            or not allowed(parts, self.goal, size)
        ):
            return self._result("waiting")
        op = parts[0]
        key = (op, str(parts[1]) if len(parts) > 1 else "")
        if key in self.writes or self.processed >= 24:
            return self._result("waiting")
        if not self.prepare_frame(frames, item.get("frame_seq"), named=op not in ("track", "export")):
            return self._result("refresh")
        self.processed += 1
        try:
            if op == "track":
                if type(item.get("frame_seq")) is not int:
                    return self._result("missing")
                reference = frames.observed(item["frame_seq"])
                if not reference or not reference.jpeg_bytes:
                    return self._result("missing")
                result = await self._track(parts, reference, size)
            elif op == "export":
                result = await asyncio.to_thread(self._export, parts)
            else:
                result = await asyncio.to_thread(self._named, parts)
        except Exception:  # noqa: BLE001 - COM, vision and document providers have independent failure types
            result = self._result("unknown" if self.sent else "takeover" if self.lost() else "missing")
        if (
            not self.sent
            and not self.stop.is_set()
            and self.owner.flow is self
            and result["status"] != "verified"
            and (
                getattr(self.owner, "typing_task", None)
                or getattr(self.owner, "voice_hold", False)
                or getattr(self.owner, "manual_hold", False)
            )
        ):
            # The user spoke during an uncommitted lookup. The server owns
            # resume/cancel. Never mark a dispatched operation as resumable.
            return self._result("held")
        if not self.stop_on_takeover and not self.is_set() and result["status"] == "takeover":
            if not self.sent:
                return self._result("refresh")
            result = self._result("unknown")
        if self.sent or (op not in ("read", "wait") and result["status"] == "verified"):
            self.writes.add(key)
        if result["status"] not in ("verified", "missing"):
            self.closed = True
        return result
