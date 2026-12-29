"""Complete, typed Windows workflows. Parse every step before acting on any of them."""

import ctypes as ct
import io
import re
import time
from ctypes import wintypes as wt
from dataclasses import dataclass

if __package__:
    from . import local_apps, vision_ocr, vision_uia
else:
    import local_apps
    import vision_ocr
    import vision_uia


@dataclass(frozen=True)
class Step:
    command: tuple[local_apps.App, bool]
    actions: tuple[tuple[str, str], ...]


_APPS = "|".join(re.escape(k) for k in sorted(local_apps._BY_NAME, key=len, reverse=True))
_BEGIN = re.compile(
    rf"(?:(?:请)?(?:帮我)?(?P<verb>打开|启动|切换到|切到|把|将|在|查看|读取|检查|最大化|还原)\s*)"
    rf"(?P<app>{_APPS}|[a-z]{{2,32}})(?:的?窗口|中|里)?(?P<tail>.*)",
    re.IGNORECASE,
)
_JOIN = re.compile(r"^[\s，,、;；]*(?:然后|接着|之后|并且|并|后)?[\s，,、]*再?\s*")
_SIZE = re.compile(
    r"(?:(?:把|将)?窗口)?(?:调整到|移到|放在|放到|靠|占据)?(?:屏幕)?(最大化|还原|左半屏|右半屏|左侧|右侧)"
)
_CALC = re.compile(
    r"(?:计算一下|计算|算一下|算出|算)\s*([0-9]{1,8}\s*(?:[-+*/×÷]|乘以|除以|加上?|减去?)\s*[0-9]{1,8})(?![0-9])"
)
_LABEL = re.compile(
    r'(查找文字|找到文字|检查是否有|看看有没有|查找|搜索|等到出现|等待出现)\s*(?:「([^」]{1,60})」|“([^”]{1,60})”|"([^"]{1,60})"|([a-zA-Z0-9\u4e00-\u9fff_.-]{1,32}))'
)
_READ = re.compile(
    r"(?:读取|识别|读出|提取)(?:当前)?(?:窗口|屏幕|可见)?(?:上的|中的|上|里的|的)?(?:所有)?(?:文字|文本)"
)
_SENSITIVE = re.compile(r"发送|转账|支付|购买|删除|密码|验证码|确认付款|登录到|不要|取消|先别|别打开")


def parse(text):
    """Return a bounded sequence or None. No partial matching of ambiguous commands."""
    if not text or len(text) > 240 or not text.isprintable() or _SENSITIVE.search(text):
        return None
    rest = text.strip().rstrip("。！!")
    plan = []
    while rest and len(plan) < 3:
        start = _BEGIN.fullmatch(rest)
        if not start:
            return None
        verb, name, rest = start.groups()
        app = local_apps.by_name(name)
        if app is None:
            return None
        switch = verb not in ("打开", "启动")
        if verb in ("最大化", "还原", "读取"):
            rest = verb + rest
        actions = []
        while rest and len(actions) < 4:
            tail = _JOIN.sub("", rest, count=1)
            if _BEGIN.fullmatch(tail) and tail.startswith(
                ("打开", "启动", "切换到", "切到", "把", "将", "在")
            ):
                rest = tail
                break
            if m := _SIZE.match(tail):
                resize = m[1].replace("左侧", "左半屏").replace("右侧", "右半屏")
                actions.append(("layout", resize))
            elif (m := _CALC.match(tail)) and app.system == "calc.exe":
                expression = (
                    m[1].replace("×", "*").replace("÷", "/").replace("乘以", "*").replace("除以", "/")
                )
                expression = re.sub("加上?", "+", re.sub("减去?", "-", expression))
                if "/" in expression and int(expression.split("/")[1]) == 0:
                    return None
                actions.append(("calculate", expression))
            elif m := _READ.match(tail):
                actions.append(("read", ""))
            elif m := _LABEL.match(tail):
                label = next(v for v in m.groups()[1:] if v)
                if not label.strip() or (
                    m[5]
                    and re.search(
                        r"然后|并|接着|再|之后|点击|打开|发|说|回复|打电话|登陆|登录|按下|关闭|回车", label
                    )
                ):
                    return None
                action = {"搜索": "search", "等到出现": "wait", "等待出现": "wait"}.get(m[1], "find")
                if action == "search" and app.processes[0] not in (
                    "weixin.exe",
                    "feishu.exe",
                    "qq.exe",
                    "dingtalk.exe",
                ):
                    return None
                actions.append((action, label))
            else:
                return None
            rest = tail[m.end() :].strip()
        if not actions and (not plan and not rest or verb not in ("打开", "启动", "切换到", "切到")):
            return None
        plan.append(Step((app, switch), tuple(actions)))
    return tuple(plan) if not rest and plan else None


class MonitorInfo(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("monitor", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD)]


def _guard(windows, hwnd, app, cancel):
    if cancel.is_set() or windows.user.GetForegroundWindow() != hwnd or not windows.matches(hwnd, app):
        raise RuntimeError("Focus changed")


def _layout(windows, hwnd, app, cancel, kind):
    user = windows.user
    h = wt.HWND(hwnd)
    user.MonitorFromWindow.restype = wt.HANDLE
    info = MonitorInfo()
    info.size = ct.sizeof(info)
    monitor = wt.HANDLE(user.MonitorFromWindow(h, 2))
    if not user.GetMonitorInfoW(monitor, ct.byref(info)):
        raise RuntimeError("No monitor")
    area = info.work
    split = kind in ("左半屏", "右半屏")
    zoom = kind == "最大化"
    _guard(windows, hwnd, app, cancel)
    if bool(user.IsZoomed(h)) != zoom:
        user.ShowWindowAsync(h, 3 if zoom else 9)
    until = time.perf_counter() + 0.9
    placed = False
    while time.perf_counter() < until:
        _guard(windows, hwnd, app, cancel)
        if bool(user.IsZoomed(h)) == zoom:
            if not split:
                return
            mid = (area.left + area.right) // 2
            left, right = (area.left, mid) if kind == "左半屏" else (mid, area.right)
            if not placed:
                # Preserve stacking order and focus. Do not block on another app's UI thread.
                if not user.SetWindowPos(
                    h, None, left, area.top, right - left, area.bottom - area.top, 0x4014
                ):
                    raise RuntimeError("Position request rejected")
                placed = True
            rect = wt.RECT()
            if (
                user.GetWindowRect(h, ct.byref(rect))
                and max(
                    abs(rect.left - left),
                    abs(rect.top - area.top),
                    abs(rect.right - right),
                    abs(rect.bottom - area.bottom),
                )
                <= 16
            ):
                return
        cancel.wait(0.02)
    raise RuntimeError("Window placement not confirmed")


def _read(hwnd):
    # Capture only the requested window. Never fall back to an unrestricted desktop grab.
    from PIL import ImageGrab

    with ImageGrab.grab(window=hwnd) as image:
        image.thumbnail((2048, 2048))
        stream = io.BytesIO()
        image.convert("RGB").save(stream, format="JPEG", quality=90)
        return [line[0] for line in vision_ocr.recognize(stream.getvalue())]


def _inspect(windows, hwnd, app, cancel, kind, label, zh):
    deadline = time.perf_counter() + (4 if kind == "wait" else 0)
    while True:
        _guard(windows, hwnd, app, cancel)
        try:
            lines = _read(hwnd)
        except (RuntimeError, OSError, TypeError):
            lines = []
        _guard(windows, hwnd, app, cancel)
        match = next((s for s in lines if label.casefold() in s.casefold()), None)
        if not match:
            try:
                with vision_uia.Window(hwnd) as win:
                    labels = win.names()
            except RuntimeError:
                labels = []
            if not lines:
                lines = labels
            match = next((s for s in labels if label.casefold() in s.casefold()), None)
        _guard(windows, hwnd, app, cancel)
        if kind == "read" and lines:
            return "\n".join(lines)[:3000]
        if match:
            return ("找到文字 · " if zh else "Found · ") + match[:160]
        if time.perf_counter() >= deadline:
            if kind == "find" and lines:
                return f"未识别到「{label}」" if zh else f"No match for “{label}”"
            raise RuntimeError("No readable result")
        cancel.wait(0.22)


def run(plan, cancel, progress, zh):
    windows = local_apps.Windows()
    output = []
    for step in plan:
        if cancel.is_set():
            return "stopped", ""
        progress("Local")
        state = local_apps.run(step.command, cancel)
        if state != "done":
            return state, ""
        hwnd = windows.user.GetForegroundWindow()
        app = step.command[0]
        for kind, arg in step.actions:
            _guard(windows, hwnd, app, cancel)
            progress("LocalVision" if kind in ("read", "find", "wait") else "LocalAction")
            if kind == "layout":
                _layout(windows, hwnd, app, cancel, arg)
            elif kind in ("read", "find", "wait"):
                output.append(_inspect(windows, hwnd, app, cancel, kind, arg, zh))
            elif kind == "search":
                with vision_uia.Window(hwnd) as win:
                    win.search(arg, cancel)
                output.append(
                    "已填入搜索框，未按回车。" if zh else "Filled the search box without pressing Enter."
                )
            elif kind == "calculate":
                with vision_uia.Window(hwnd) as win:
                    for attempt in range(4):
                        try:
                            result = win.calculate(arg, cancel)
                            break
                        except RuntimeError as exc:
                            # Only retry discovery when no calculator input has been sent.
                            if (
                                str(exc) != "Standard Calculator not ready"
                                or attempt == 3
                                or cancel.wait(0.06)
                            ):
                                raise
                output.append(f"{arg} = {result}")
            else:
                raise RuntimeError("Unknown local action")
    return "done", "\n".join(output)
