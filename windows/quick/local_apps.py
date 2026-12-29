"""Exact, single-purpose Windows commands. No generated text is accepted here."""

import ctypes as ct
import os
import re
import time
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class App:
    names: tuple[str, ...]
    processes: tuple[str, ...]
    system: str = ""


APPS = (
    App(("微信", "WeChat", "Weixin"), ("weixin.exe", "wechat.exe")),
    App(("飞书", "Feishu", "Lark"), ("feishu.exe", "lark.exe")),
    App(("QQ", "腾讯QQ"), ("qq.exe",)),
    App(("钉钉", "DingTalk"), ("dingtalk.exe", "dingtalklauncher.exe")),
    App(("谷歌浏览器", "Chrome", "Google Chrome"), ("chrome.exe",)),
    App(("Edge", "Microsoft Edge", "微软浏览器"), ("msedge.exe",)),
    App(("火狐", "Firefox", "Mozilla Firefox"), ("firefox.exe",)),
    App(("计算器", "Calculator", "calc"), ("calculatorapp.exe", "calculator.exe", "calc.exe"), "calc.exe"),
    App(("记事本", "Notepad"), ("notepad.exe",), "notepad.exe"),
    App(("画图", "Paint"), ("mspaint.exe",), "mspaint.exe"),
    App(("设置", "系统设置", "Windows 设置", "Settings"), ("systemsettings.exe",), "ms-settings:"),
    App(
        ("文件资源管理器", "资源管理器", "文件管理器", "File Explorer", "Explorer"),
        ("explorer.exe",),
        "explorer.exe",
    ),
)
_BY_NAME = {name.casefold(): app for app in APPS for name in app.names}
_COMMAND = re.compile(
    r"(?:(?:请)?(?:帮我)?(打开|启动|切换到|切到)\s*|(?:please\s+)?(open|launch|switch to)\s+)([^\r\n]+?)\s*[。.!！]?",
    re.IGNORECASE,
)


def match(text):
    """Never infer intent from a substring, prefix, shell command, path or URL."""
    m = _COMMAND.fullmatch(text.strip())
    if not m:
        return None
    app = _BY_NAME.get(m[3].casefold())
    if not app:
        return None
    return app, (m[1] or m[2]).casefold() in ("切换到", "切到", "switch to")


def resolve(app):
    """Only launch fixed system entries or verified executables, never shortcut arguments."""
    if app.system:
        if app.system == "ms-settings:":
            return app.system
        base = Path(os.environ["SystemRoot"])
        target = base / app.system if app.system == "explorer.exe" else base / "System32" / app.system
        return str(target) if target.is_file() else None

    from PySide6.QtCore import QFileInfo

    names = {s.casefold() for s in app.names}
    for folder in ("APPDATA", "PROGRAMDATA"):
        if not os.environ.get(folder):
            continue
        root = Path(os.environ[folder]) / "Microsoft/Windows/Start Menu/Programs"
        for link in root.rglob("*.lnk"):
            if link.stem.casefold() not in names:
                continue
            target = Path(QFileInfo(str(link)).symLinkTarget())
            if (
                target.is_absolute()
                and not str(target).startswith("\\\\")
                and target.name.casefold() in app.processes
                and target.is_file()
            ):
                return str(target)
    return None


class Windows:
    """Identify top-level app windows by executable. Never read their contents."""

    def __init__(self):
        self.user = user = ct.WinDLL("user32")
        self.kernel = kernel = ct.WinDLL("kernel32")
        self.callback = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        user.EnumWindows.argtypes = [self.callback, wt.LPARAM]
        user.EnumChildWindows.argtypes = [wt.HWND, self.callback, wt.LPARAM]
        user.GetForegroundWindow.restype = wt.HWND
        user.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
        user.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ct.c_int]
        user.ShowWindowAsync.argtypes = [wt.HWND, ct.c_int]
        for fn in (user.GetWindowTextLengthW, user.IsWindowVisible, user.IsIconic, user.SetForegroundWindow):
            fn.argtypes = [wt.HWND]
        kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel.OpenProcess.restype = wt.HANDLE
        kernel.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD)]
        kernel.CloseHandle.argtypes = [wt.HANDLE]

    def executable(self, hwnd):
        pid = wt.DWORD()
        self.user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        if not pid.value or pid.value == os.getpid():
            return ""
        handle = self.kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            buf = ct.create_unicode_buffer(1024)
            size = wt.DWORD(len(buf))
            if not self.kernel.QueryFullProcessImageNameW(handle, 0, buf, ct.byref(size)):
                return ""
            return Path(buf.value).name.casefold()
        finally:
            self.kernel.CloseHandle(handle)

    def matches(self, hwnd, app):
        if not hwnd or not self.user.IsWindowVisible(hwnd) or not self.user.GetWindowTextLengthW(hwnd):
            return False
        exe = self.executable(hwnd)
        if exe == "applicationframehost.exe":
            # For packaged apps the top-level window is shared infrastructure.
            # Match the visible child process, but activate the top-level window.
            found = False

            @self.callback
            def visit(child, _):
                nonlocal found
                found = self.user.IsWindowVisible(child) and self.executable(child) in app.processes
                return not found

            self.user.EnumChildWindows(hwnd, visit, 0)
            return bool(found)
        if exe not in app.processes:
            return False
        if exe == "explorer.exe":  # Exclude the Windows desktop and taskbar.
            buf = ct.create_unicode_buffer(128)
            self.user.GetClassNameW(hwnd, buf, len(buf))
            return buf.value in ("CabinetWClass", "ExploreWClass")
        return True

    def find(self, app):
        found = None

        @self.callback
        def visit(hwnd, _):
            nonlocal found
            if self.matches(hwnd, app):
                found = hwnd
                return False
            return True

        self.user.EnumWindows(visit, 0)
        return found

    def focus(self, hwnd):
        if self.user.IsIconic(hwnd):
            self.user.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
        self.user.SetForegroundWindow(hwnd)

    def in_front(self, app):
        hwnd = self.user.GetForegroundWindow()
        return self.matches(hwnd, app) and not self.user.IsIconic(hwnd)


def run(command, cancelled):
    """Run off the Qt thread. A successful launch request alone never counts as confirmation."""
    app, switch_only = command
    windows = Windows()
    hwnd = windows.find(app)
    if cancelled.is_set():
        return "stopped"
    if hwnd:
        windows.focus(hwnd)
    elif switch_only:
        return "not_running"
    else:
        target = resolve(app)
        if not target:
            return "missing"
        if cancelled.is_set():
            return "stopped"
        os.startfile(target)
    end = time.monotonic() + (0.8 if hwnd else 3.0)
    while not cancelled.is_set():
        if windows.in_front(app):
            return "done"
        if time.monotonic() >= end:
            return "unconfirmed"
        cancelled.wait(0.025)
    return "stopped"
