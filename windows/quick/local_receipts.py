"""Short-lived descriptions of local Quick actions, independent of task titles and UI output."""

import re
import time
from collections import deque

if __package__:
    from . import local_apps, local_start, local_web
else:
    import local_apps
    import local_start
    import local_web


def describe(command=None, plan=None, other=None, route=None, selections=None, options=None, named=None):
    """Build from the parsed intent only. No window titles, OCR, URLs or search terms."""
    if named:
        # Only a short literal label explicitly supplied by the user, never a resolved UIA name.
        label = named.label if re.fullmatch(r"[\u3400-\u9fffA-Za-z ]{1,24}", named.label) else "目标"
        return "单击" + label, "clicked"
    if options:
        return "选择界面选项", "completed"
    if selections:
        if isinstance(selections, local_start.Opening) and selections.command:
            return "打开" + selections.command[0].names[0] + "并选择控件", "completed"
        return "选择窗口控件", "completed"
    if route:
        for name, (home, search) in local_web._SITES.items():
            if route.url.startswith(home) or route.url.startswith(search):
                if route.pick_video:
                    return "打开" + name + "视频页", "completed"
                return ("搜索" if route.url.startswith(search) else "打开") + name, "completed"
        return "打开网页", "completed"
    if other:
        return "切换到" + other.app.names[0] + "的另一个窗口", "foreground"
    if plan:
        verbs = {"layout": "调整窗口", "read": "读取文字", "find": "查找文字", "wait": "等待文字",
                 "calculate": "计算", "search": "填写搜索框未按回车"}
        steps = []
        for step in plan:
            actions = [verbs[kind] for kind, _ in step.actions]
            steps.append(step.command[0].names[0] + " " + " ".join(actions or ["打开"]))
        return "，".join(steps)[:96], "completed"
    app, mode = command
    verb = "打开" if mode == local_apps.Mode.OPEN else "切换到"
    return verb + app.names[0] + ("主窗口" if mode == local_apps.Mode.MAIN else ""), "foreground"


class RecentActions:
    """Owned by the Qt thread. A queued network message may still be withdrawn."""

    def __init__(self):
        self.items = deque(maxlen=4)

    def clear(self):
        self.items.clear()

    def record(self, description, result):
        if not description or result in ("choose", "named_defer", "stopped"):
            return
        action, success = description
        status = success if result == "done" else result if result in ("partial", "dispatched") else "unconfirmed"
        self.items.append((time.monotonic(), action, status))

    def snapshot(self):
        cutoff = time.monotonic() - 120
        while self.items and self.items[0][0] < cutoff:
            self.items.popleft()
        return [{"action": action, "status": status} for _, action, status in self.items]
