"""Exact, single-purpose Windows commands. No generated text is accepted here."""

import ctypes as ct
import os
import re
import time
from ctypes import wintypes as wt
from dataclasses import dataclass
from enum import IntEnum
from functools import lru_cache
from pathlib import Path

if __package__:
    from . import aliases
else:
    import aliases


@dataclass(frozen=True)
class App:
    names: tuple[str, ...]
    processes: tuple[str, ...]
    system: str = ""


class Mode(IntEnum):
    OPEN = 0
    SWITCH = 1
    MAIN = 2


WECHAT = App(("微信", "WeChat", "Weixin", "WX"), ("weixin.exe", "wechat.exe"))
BROWSER = App(
    ("浏览器", "默认浏览器", "网页浏览器", "browser", "default browser", "web browser"),
    ("msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "vivaldi.exe", "opera.exe"),
)
APPS = (
    WECHAT,
    App(("飞书", "Feishu", "Lark"), ("feishu.exe", "lark.exe")),
    App(("QQ", "腾讯QQ"), ("qq.exe",)),
    App(("钉钉", "DingTalk"), ("dingtalk.exe", "dingtalklauncher.exe")),
    App(("谷歌浏览器", "Chrome", "Google Chrome"), ("chrome.exe",)),
    App(("Edge", "Microsoft Edge", "微软浏览器", "Edge浏览器"), ("msedge.exe",)),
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
    BROWSER,
)
_BY_NAME = {name.casefold(): app for app in APPS for name in app.names}

# Only the user's explicit opening clause can identify a destination after
# clicking a launcher. Text on screen, message bodies and model hints cannot.
_CLICK_OPEN = re.compile(
    r"^(?:(?:请|麻烦)(?:你)?)?(?:帮我|给我)?(?:先)?\s*(?:使?用鼠标(?:左键)?\s*)?"
    r"(?:打开|启动|切换到|切到|切回|点击|单击|双击|点开)(?:一下)?\s*"
    r"(?:(?:任务栏|桌面|托盘)(?:上|里|中)?的?)?\s*"
    r"|^(?:please\s+)?(?:use (?:the )?mouse to )?(?:open|launch|switch to|click|double[- ]click)\s+(?:the\s+)?",
    re.IGNORECASE,
)
_CLICK_NAME = re.compile(
    r"(?P<app>" + "|".join(re.escape(n) for n in sorted(_BY_NAME, key=len, reverse=True)) + r")"
    r"(?:的?(?:图标|主窗口|窗口)|\s+icon)?"
    r"(?=$|[，,。!！、；;]|\.(?:\s|$)|然后|并且|接着|再|并|给|向|搜索|查找|发给|\s+(?:and|then)\b)",
    re.IGNORECASE,
)


def mouse_open_target(goal):
    """Name a destination for verification only. This never starts an application."""
    if not goal or len(goal) > 1024 or not goal.isprintable():
        return None
    text = goal.strip()
    prefix = _CLICK_OPEN.match(text)
    if prefix and (matched := _CLICK_NAME.match(text, prefix.end())):
        return _BY_NAME.get(matched["app"].casefold())
    return None


@lru_cache(maxsize=1)
def app_spellings():
    """Only cache the built-in app names. Never cache user input or window titles."""
    names = {}
    for app in APPS:
        for spelling in aliases.spellings(app.names[0]):
            if spelling.isascii() and spelling.isalnum() and len(spelling) >= 2:
                names.setdefault(spelling, set()).add(app)
    return {name: next(iter(apps)) for name, apps in names.items() if len(apps) == 1}


def by_name(text):
    name = text.casefold()
    if name in _BY_NAME:
        return _BY_NAME[name]
    if name.isascii() and name.isalnum() and 2 <= len(name) <= 32:
        return app_spellings().get(name)
    return None


_COMMAND = re.compile(
    r"(?:(?:请)?(?:帮我|给我)?(打开|启动|切换到|切到|切回)(?:一下)?\s*|"
    r"(?:please\s+)?(open|launch|switch to)\s+(?:the\s+)?)([^\r\n]+?)\s*[。.!！]?",
    re.IGNORECASE,
)
_RUNNING = re.compile(r"^(?:已(?:经)?打开|正在运行|后台运行|后台|最小化)的\s*")
_SIGNED_IN = r"(?:已(?:经)?登[录陆](?:了|成功)?|登[录陆]着)"
_MAIN = re.compile(
    rf"(?:{_SIGNED_IN}的\s*(.+?)|(.+?)(?:的?主窗口|的?主界面|[，,]?\s*{_SIGNED_IN}的(?:那个)?))"
)
_OTHER_WINDOW = re.compile(
    r"(?:请)?(?:帮我)?(?:打开|切换到|切到|换到|换成|换|是|我要|要)?\s*"
    r"(?:(?P<app>[^，。！？\n]{1,24}?)的?)?(?:另一个|另外一个|下一个)窗口的?[。！!]?"
)


@dataclass(frozen=True)
class RecentWindow:
    app: App
    hwnd: int
    when: float


def remember(app):
    try:
        windows = Windows()
        hwnd = windows.user.GetForegroundWindow()
        return RecentWindow(app, hwnd, time.monotonic()) if windows.matches(hwnd, app) else None
    except OSError:
        return None


def other_window(text, recent):
    """Only resolve a relative request against a just-confirmed local window."""
    if not recent or time.monotonic() - recent.when > 120:
        return None
    match = _OTHER_WINDOW.fullmatch(text.strip())
    if not match:
        return None
    if match["app"] and by_name(match["app"]) != recent.app:
        return None
    return recent


def match(text):
    """Never infer intent from a substring, prefix, shell command, path or URL."""
    if not text or len(text) > 96 or not text.isprintable():
        return None
    m = _COMMAND.fullmatch(text.strip())
    if not m:
        return None
    target = m[3].strip()
    if main := _MAIN.fullmatch(target):
        name = (main[1] or main[2]).strip().removesuffix("窗口")
        return (WECHAT, Mode.MAIN) if by_name(name) == WECHAT else None
    switch = (m[1] or m[2]).casefold() in ("切换到", "切到", "切回", "switch to")
    if running := _RUNNING.match(target):
        switch = True
        target = target[running.end() :]
    app = by_name(re.sub(r"(?:的?窗口| window)$", "", target, flags=re.IGNORECASE).strip())
    if not app:
        return None
    return app, Mode.SWITCH if switch else Mode.OPEN


def browser_target():
    """Ask Windows for the HTTPS handler executable, never run its command line."""
    query = ct.WinDLL("shlwapi").AssocQueryStringW
    query.argtypes = [wt.DWORD, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.LPWSTR, ct.POINTER(wt.DWORD)]
    buf = ct.create_unicode_buffer(32768)
    size = wt.DWORD(len(buf))
    # ASSOCF_IS_PROTOCOL, ASSOCSTR_EXECUTABLE
    if query(0x1000, 2, "https", "open", buf, ct.byref(size)) != 0:
        return None
    path = Path(buf.value)
    if (
        not path.is_absolute()
        or str(path).startswith("\\\\")
        or path.name.casefold() not in BROWSER.processes
        or not path.is_file()
    ):
        return None
    return path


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


class _Placement(ct.Structure):
    _fields_ = [
        ("length", wt.UINT),
        ("flags", wt.UINT),
        ("showCmd", wt.UINT),
        ("min", wt.POINT),
        ("max", wt.POINT),
        ("normal", wt.RECT),
    ]


@dataclass(frozen=True)
class MainCandidate:
    hwnd: int
    pid: int
    cls: str
    width: int
    height: int


def choose_main(candidates, tray_pids):
    """A login window can share the same Qt class, caption and exe as the main window."""
    matches = [
        item
        for item in candidates
        if item.cls == "WeChatMainWndForPC"
        or (
            re.fullmatch(r"Qt\d+QWindowIcon", item.cls)
            and item.pid in tray_pids
            and item.width >= 540
            and item.height >= 380
        )
    ]
    return matches[0] if len(matches) == 1 else None


class Windows:
    """Identify top-level app windows using Win32 metadata, not desktop screenshots."""

    def __init__(self):
        self.user = user = ct.WinDLL("user32")
        self.kernel = kernel = ct.WinDLL("kernel32")
        self.callback = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        user.EnumWindows.argtypes = [self.callback, wt.LPARAM]
        user.EnumChildWindows.argtypes = [wt.HWND, self.callback, wt.LPARAM]
        user.GetForegroundWindow.restype = wt.HWND
        user.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
        user.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ct.c_int]
        user.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ct.c_int]
        user.GetWindowPlacement.argtypes = [wt.HWND, ct.POINTER(_Placement)]
        user.GetWindow.argtypes = [wt.HWND, wt.UINT]
        user.GetWindow.restype = wt.HWND
        user.GetWindowLongW.argtypes = [wt.HWND, ct.c_int]
        user.IsWindowEnabled.argtypes = [wt.HWND]
        user.ShowWindowAsync.argtypes = [wt.HWND, ct.c_int]
        for fn in (user.GetWindowTextLengthW, user.IsWindowVisible, user.IsIconic, user.SetForegroundWindow):
            fn.argtypes = [wt.HWND]
        kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel.OpenProcess.restype = wt.HANDLE
        kernel.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD)]
        kernel.CloseHandle.argtypes = [wt.HANDLE]

    def pid(self, hwnd):
        pid = wt.DWORD()
        self.user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        return pid.value

    def executable(self, hwnd):
        pid = self.pid(hwnd)
        if not pid or pid == os.getpid():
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

    def standalone(self, hwnd):
        # Skip owned dialogs, tool windows, notification surfaces and disabled owners.
        return (
            self.user.IsWindowEnabled(hwnd)
            and not self.user.GetWindow(hwnd, 4)
            and not self.user.GetWindowLongW(hwnd, -20) & 0x08000080
        )

    def class_name(self, hwnd):
        buf = ct.create_unicode_buffer(128)
        self.user.GetClassNameW(hwnd, buf, len(buf))
        return buf.value

    def is_launcher(self, identity):
        """Windows shell surfaces, excluding ordinary Explorer folder windows."""
        hwnd, pid = identity
        return (
            self.class_name(hwnd) in (
                "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
                "TopLevelWindowForOverflowXamlIsland", "Progman", "WorkerW",
            )
            and self.pid(hwnd) == pid and self.executable(hwnd) == "explorer.exe"
        )

    def opened_main(self, identity, app):
        """A shell click may activate the main app, never an arbitrary dialog or chat."""
        hwnd, pid = identity
        if not self.matches(hwnd, app) or not self.standalone(hwnd) or self.user.IsIconic(hwnd):
            return False
        if app == WECHAT:
            main = self.wechat_main()
            if not main or (main.hwnd, main.pid) != identity:
                return False
        return self.pid(hwnd) == pid

    def wechat_main(self):
        candidates, tray_pids = [], set()

        @self.callback
        def visit(hwnd, _):
            cls = self.class_name(hwnd)
            tray = cls.endswith("WxTrayIconMessageWindowClass")
            if not (tray or cls == "WeChatMainWndForPC" or re.fullmatch(r"Qt\d+QWindowIcon", cls)):
                return True
            if self.executable(hwnd) not in WECHAT.processes:
                return True
            pid = self.pid(hwnd)
            if tray:
                tray_pids.add(pid)
            elif self.standalone(hwnd):
                caption = ct.create_unicode_buffer(32)
                self.user.GetWindowTextW(hwnd, caption, len(caption))
                if caption.value.casefold() not in ("微信", "wechat", "weixin"):
                    return True
                placement = _Placement(length=ct.sizeof(_Placement))
                if not self.user.GetWindowPlacement(hwnd, ct.byref(placement)):
                    return True
                r = placement.normal  # Restored size, even when minimized to the taskbar.
                dpi = self.user.GetDpiForWindow(wt.HWND(hwnd)) or 96
                candidates.append(
                    MainCandidate(
                        hwnd,
                        pid,
                        cls,
                        round((r.right - r.left) * 96 / dpi),
                        round((r.bottom - r.top) * 96 / dpi),
                    )
                )
            return True

        if not self.user.EnumWindows(visit, 0):
            return None
        return choose_main(candidates, tray_pids)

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
        if exe in BROWSER.processes:
            expected = "MozillaWindowClass" if exe == "firefox.exe" else "Chrome_WidgetWin_1"
            return self.standalone(hwnd) and self.class_name(hwnd) == expected
        if exe == "explorer.exe":  # Exclude the Windows desktop and taskbar.
            return self.class_name(hwnd) in ("CabinetWClass", "ExploreWClass")
        return True

    def find(self, app):
        if app == WECHAT and (main := self.wechat_main()):
            return main.hwnd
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

    def alternative(self, recent):
        if not self.matches(recent.hwnd, recent.app):
            return None
        found = None

        @self.callback
        def visit(hwnd, _):
            nonlocal found
            if hwnd == recent.hwnd or not self.matches(hwnd, recent.app):
                return True
            # Exclude owned dialogs, tool windows and notification surfaces.
            if not self.standalone(hwnd):
                return True
            found = hwnd
            return False

        self.user.EnumWindows(visit, 0)
        return found

    def focus(self, hwnd):
        if self.user.IsIconic(hwnd) or not self.user.IsWindowVisible(hwnd):
            self.user.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
        self.user.SetForegroundWindow(hwnd)

    def in_front(self, app):
        hwnd = self.user.GetForegroundWindow()
        return self.matches(hwnd, app) and not self.user.IsIconic(hwnd)


def switch_other(recent, cancelled):
    windows = Windows()
    hwnd = windows.alternative(recent)
    if not hwnd or hwnd == recent.hwnd:
        return "no_other"
    if cancelled.is_set() or not windows.matches(hwnd, recent.app):
        return "stopped"
    windows.focus(hwnd)
    end = time.monotonic() + 0.8
    while not cancelled.is_set():
        if windows.user.GetForegroundWindow() == hwnd and windows.in_front(recent.app):
            return "done"
        if time.monotonic() >= end:
            return "unconfirmed"
        cancelled.wait(0.02)
    return "stopped"


def run(command, cancelled):
    """Run off the Qt thread. A successful launch request alone never counts as confirmation."""
    app, mode = command
    windows = Windows()
    target = None
    if app == BROWSER:
        target = browser_target()
        if not target:
            return "browser_missing"
        # Bind both activation and confirmation to this user's actual default.
        app = App(BROWSER.names, (target.name.casefold(),))
    main = None
    if mode == Mode.MAIN:
        main = windows.wechat_main() if app == WECHAT else None
        if (
            not main
            or windows.pid(main.hwnd) != main.pid
            or windows.executable(main.hwnd) not in app.processes
        ):
            return "no_main"
        hwnd = main.hwnd
    else:
        hwnd = windows.find(app)
    if cancelled.is_set():
        return "stopped"
    if hwnd:
        windows.focus(hwnd)
    elif mode:
        return "not_running"
    else:
        target = str(target) if target else resolve(app)
        if not target:
            return "missing"
        if cancelled.is_set():
            return "stopped"
        os.startfile(target)
    end = time.monotonic() + (0.8 if hwnd else 3.0)
    while not cancelled.is_set():
        if windows.in_front(app) and (
            not main
            or (windows.user.GetForegroundWindow() == main.hwnd and windows.pid(main.hwnd) == main.pid)
        ):
            return "done"
        if time.monotonic() >= end:
            return "unconfirmed"
        cancelled.wait(0.025)
    return "stopped"
