"""Start an explicit first destination while the model backend connects.

Only the foreground check crosses the boundary. No title, PID or URL read
from another application is added to the user's text.
"""

import re
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from skydive_agent.agent.quick_plan import suitable

if __package__:
    from . import guarded_ui, local_apps, local_web, vision_uia
else:
    import guarded_ui
    import local_apps
    import local_web
    import vision_uia


_FIRST = re.compile(
    r"^(?:请)?(?:帮我|给我)?(?:先)?((?:打开|启动|切到|切换到|切回|进入|访问)\s*[\w +.-]{1,48}?)"
    r"\s*(?:[,，。]\s*(?:然后|接着|之后|再|并且|并)?|然后|接着|之后|再|并且|并)\s*(.+)$"
    r"|^((?:open|launch|switch to)\s+[\w +.-]{1,48}?)\s*,?\s+(?:and then|then|and)\s+(.+)$",
    re.IGNORECASE,
)
_EXCEPTIONS = re.compile(
    r"如果|要是|假如|先别|别|不[用要能可得想]|无须|无需|除非|是否|或者|还是|否则|之前|以前|而非|"
    r"能否|可以吗|等到|秒后|分钟后|只[在有]|改成|换成|不是|别的|？|\?|"
    r"\b(?:if|unless|or|except|instead|before|only|without|after|whether|stop|when|until)\b",
    re.IGNORECASE,
)
_NEXT = re.compile(
    r"(?:帮我|给我|请|再|在|把|将|去|看|查|找|寻找|挑|搜|选|切|进|浏览|访问|读|显示|跳到|打开|点|"
    r"识别|播放|总结|整理|筛选|统计|对比|列出|分析|告诉我|滚动|翻|收藏|输入|填|调|复制|新建|"
    r"(?:find|show|open|select|click|check|look|read|search|summarize|choose|play|go|list|scroll|tell)\b)",
    re.IGNORECASE,
)


def parse(text, *, websites):
    """Require an unconditional explicit first clause and an actual remaining instruction."""
    if not 5 <= len(text) <= 300 or not text.isprintable() or not suitable(text) or _EXCEPTIONS.search(text):
        return None
    match = _FIRST.fullmatch(text.strip())
    if not match:
        return None
    first, rest = (match[1], match[2]) if match[1] else (match[3], match[4])
    if not _NEXT.match(rest) or len(rest.strip("。！!. ")) < 3:
        return None
    if cmd := local_apps.match(first):
        labels = guarded_ui.selections(rest, explicit=True)
        return Opening(command=cmd, labels=labels)
    # Do not pre-submit search terms or choose content for a compound goal.
    if (
        websites
        and (route := local_web.parse(first))
        and not route.pick_video
        and route.url in {site[0] for site in local_web._SITES.values()}
    ):
        return Opening(route=route)
    return None


def same_homepage(url, expected):
    try:
        parts, home = urlsplit(url), urlsplit(expected)
        return (
            parts.scheme == "https"
            and parts.netloc.casefold() == home.netloc.casefold()
            and parts.path.rstrip("/") == home.path.rstrip("/")
        )
    except (ValueError, AttributeError):
        return False


@dataclass
class Opening:
    command: tuple | None = None
    route: local_web.Route | None = None
    labels: tuple | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    anchor: tuple | None = None
    expiry: float = 0.0
    stop_on_takeover: bool = True

    def run(self):
        if self.cancel.is_set():
            return False
        desktop = guarded_ui.Desktop()
        if self.command:
            if local_apps.run(self.command, self.cancel) != "done":
                return False
            anchor = desktop.state()
            if not anchor or not local_apps.Windows().matches(anchor[0], self.command[0]):
                return False
        elif self.route:
            state, _ = local_web.run(self.route, self.cancel, lambda _: None, True)
            if state != "dispatched":
                return False
            anchor = self._confirm_page(desktop)
        else:
            return False
        if self.cancel.is_set() or not guarded_ui.same_window(anchor, desktop.state(), self.stop_on_takeover):
            return False
        self.anchor = anchor
        self.expiry = time.monotonic() + 10
        return True

    def _confirm_page(self, desktop):
        windows = local_apps.Windows()
        until = time.monotonic() + 2.5
        owner = None
        while not self.cancel.wait(0.06) and time.monotonic() < until:
            state = desktop.state()
            if owner and not guarded_ui.same_window(owner, state, self.stop_on_takeover):
                break
            if not state or windows.executable(state[0]) not in local_web._BROWSERS:
                continue
            owner = state
            try:
                with vision_uia.Window(state[0]) as window:
                    if (
                        window.document(lambda url: same_homepage(url, self.route.url), self.cancel)
                        is not None
                    ):
                        return state
            except RuntimeError:
                continue
        return None

    def current(self):
        # A verified opening handed to the model always gets a fresh baseline.
        # A local chain of labels, however, still belongs to its named window.
        return bool(
            self.anchor
            and not self.cancel.is_set()
            and time.monotonic() < self.expiry
            and (
                (not self.stop_on_takeover and not self.labels)
                or guarded_ui.same_window(self.anchor, guarded_ui.Desktop().state(), self.stop_on_takeover)
            )
        )

    def select(self, dock, cancel, progress, zh):
        """Keep all named navigation local after a verified application launch."""
        self.cancel = cancel
        if not self.labels or not self.command or not self.run():
            return "unconfirmed", ""
        desktop = guarded_ui.Desktop()
        active = desktop.describe(self.anchor[0])
        if not active or active.value != self.anchor[:2] or not self.current():
            return "unverified", ""
        plan = guarded_ui.Continuation(active.name, self.labels, active.value)
        return guarded_ui.run(plan, dock, cancel, progress, zh, stop_on_takeover=self.stop_on_takeover)
