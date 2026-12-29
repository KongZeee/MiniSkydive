"""Windows-only UI helpers. Register one chord without inspecting other keys."""

import ctypes as ct
import threading
from ctypes import wintypes as wt

user = ct.WinDLL("user32")
kernel = ct.WinDLL("kernel32")
user.FindWindowW.restype = wt.HWND
user.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
WM_HOTKEY, WM_QUIT = 0x312, 0x12
HOTKEY_ID = 0x534B


class ToggleShortcut:
    """Own the hotkey in its own message queue, outside the render/event path."""

    def __init__(self, signal):
        self.signal = signal
        self.ready = threading.Event()
        self.label = ""
        self.thread_id = 0
        self.thread = threading.Thread(target=self._run, name="Show MiniSkydive", daemon=True)
        self.thread.start()
        self.ready.wait(0.5)

    def _run(self):
        self.thread_id = kernel.GetCurrentThreadId()
        msg = wt.MSG()
        user.PeekMessageW(ct.byref(msg), None, 0, 0, 0)
        for vk, label in [(ord("M"), "Ctrl+Alt+M"), (0x78, "Ctrl+Alt+F9")]:
            if user.RegisterHotKey(None, HOTKEY_ID, 0x4003, vk):  # NOREPEAT | CTRL | ALT
                self.label = label
                break
        self.ready.set()
        if not self.label:
            return
        try:
            while user.GetMessageW(ct.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    self.signal.emit("toggle_ui", None)
        finally:
            user.UnregisterHotKey(None, HOTKEY_ID)

    def close(self):
        if self.thread.is_alive():
            user.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
            self.thread.join(0.5)


def offset_for_original(dock):
    """If the classic Tk bar is still on screen, don't put the Quick bar on top."""
    old = user.FindWindowW("TkTopLevel", "MiniSkydive")
    if not old or not user.IsWindowVisible(wt.HWND(old)):
        return
    other, bar = wt.RECT(), wt.RECT()
    if (
        user.GetWindowRect(wt.HWND(old), ct.byref(other))
        and user.GetWindowRect(wt.HWND(int(dock.winId())), ct.byref(bar))
        and other.top < bar.bottom
        and bar.top < other.bottom
        and other.left < bar.right
        and bar.left < other.right
    ):
        dock.setY(
            max(
                dock.screen().availableGeometry().top(),
                dock.y() - round((bar.bottom - other.top) / dock.devicePixelRatio()) - 14,
            )
        )
