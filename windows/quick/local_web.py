"""Exact, user-typed website commands. Pages are data, never a source of instructions."""

import os
import re
import time
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

if __package__:
    from . import local_apps, vision_uia
else:
    import local_apps
    import vision_uia


@dataclass(frozen=True)
class Route:
    url: str
    pick_video: bool = False


_SITES = {
    "b站": ("https://www.bilibili.com/", "https://search.bilibili.com/all?keyword="),
    "百度": ("https://www.baidu.com/", "https://www.baidu.com/s?wd="),
    "必应": ("https://www.bing.com/", "https://www.bing.com/search?q="),
    "谷歌": ("https://www.google.com/", "https://www.google.com/search?q="),
    "github": ("https://github.com/", "https://github.com/search?q="),
    "知乎": ("https://www.zhihu.com/", "https://www.zhihu.com/search?type=content&q="),
}
_ALIASES = {"bilibili": "b站", "哔哩哔哩": "b站", "哔站": "b站", "bing": "必应", "google": "谷歌"}
_RANK = "https://www.bilibili.com/v/popular/rank/all"
_POPULAR = "https://www.bilibili.com/v/popular/all/"
_BROWSERS = {"msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "vivaldi.exe"}
_SITE = "|".join(map(re.escape, (*_SITES, *_ALIASES))) + r"|b\s+站"
_SITE_LOOKUP = re.compile(
    rf"(?:(?:请)?(?:帮我|给我)?(?:搜索一下|搜索|搜一下|搜|找一下|查找)\s*|"
    rf"(?:please\s+)?(?:search(?:\s+for)?|find)\s+)(?P<site>{_SITE})(?:网站|网页版|官网)?",
    re.IGNORECASE,
)
_SEP = r"[\s，,、]*(?:然后|接着|并且|并|再|后)?[\s，,、]*"
_START = re.compile(
    rf"^(?:请)?(?:帮我|给我)?(?:"
    rf"(?P<browser>(?:打开|启动|用|在)(?:默认)?浏览器){_SEP}(?:打开|访问|进入|去|搜一下|搜索|搜)?"
    rf"|(?P<verb>打开|访问|进入|去|上|在|用|到))\s*(?P<site>{_SITE})(?:网站|网页版|官网)?(?P<tail>.*)$",
    re.IGNORECASE,
)
_PICK = re.compile(
    r"(?:帮我|给我)?(?:随便|随机)?(?:找|选|挑|打开|看|播放|推荐|放|点开)(?:一下)?(?:一?个|一条|一部)"
    r"(?:好看|精彩|有趣|好玩|热门|很火|有意思|高分|不错|有趣又好看)?的?(?:热门)?视频"
    r"(?:给我看|看看|来看|播放|并播放|并打开|看一下)?"
)
_UNSUPPORTED = re.compile(
    r"不要|不用|别打开|取消|登录|密码|验证码|付款|支付|下单|购买|删除|发送|发给|私信|点赞|投币|收藏|关注|下载|运行脚本"
)
_COMPOUND = re.compile(
    r"然后|并且|接着|之后|打开|点击|再|播放|第[一二三0-9]|帮我|总结|回车|截图|找个|并|复制"
)
_VIDEO = re.compile(r"/video/(BV[a-zA-Z0-9]{10})/?")


def parse(text):
    """Never accept a URL, a shell expression, negation or a partial instruction."""
    if not text or len(text) > 180 or not text.isprintable() or _UNSUPPORTED.search(text):
        return None
    text = text.strip().rstrip("。！!")
    # A standalone, known site name is a destination. Never drop a trailing
    # query or a follow-up action, or guess a search provider for other text.
    if target := _SITE_LOOKUP.fullmatch(text):
        name = target["site"].replace(" ", "").casefold()
        site = _ALIASES.get(name, name)
        return Route(_SITES[site][0]) if site in _SITES else None
    match = _START.fullmatch(text)
    if not match:
        return None
    alias = match["site"].replace(" ", "").casefold()
    site = _ALIASES.get(alias, alias)
    if site not in _SITES:
        return None
    tail = match["tail"].strip()
    if not tail:
        if match["verb"] in ("在", "用"):
            return None
        return Route(_SITES[site][0])
    tail = re.sub(r"^" + _SEP, "", tail, count=1)
    if site == "b站":
        if _PICK.fullmatch(tail):
            return Route(_RANK, pick_video=True)
        if re.fullmatch(r"(?:的|打开|看看|看)?(?:全站)?(?:排行榜|热门榜|视频排行榜)", tail):
            return Route(_RANK)
        if re.fullmatch(r"(?:的|打开|看看|看)?(?:热门视频|热门|综合热门)", tail):
            return Route(_POPULAR)
    query = re.fullmatch(
        r'(?:里|上)?(?:搜索一下|搜索|搜一下|搜|查找)\s*(?:「([^」]{1,80})」|“([^”]{1,80})”|"([^"]{1,80})"|([\w +#.-]{1,50}))',
        tail,
    )
    if not query or (query[4] and _COMPOUND.search(query[4])):
        return None
    term = next(part.strip() for part in query.groups() if part)
    if not term or "://" in term or "\\" in term:
        return None
    return Route(_SITES[site][1] + quote(term, safe=""))


def _page(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme != "https" or parts.netloc != "www.bilibili.com" or not url.isascii():
        return ""
    return parts.path.rstrip("/")


def _is_ranking(url):
    return _page(url) == "/v/popular/rank/all"


def _video_id(url):
    m = _VIDEO.fullmatch(_page(url))
    return m[1] if m else None


def _choose(win, doc, cancel):
    """Return a *canonical* URL only. Ignore scripts, query strings and arbitrary redirects."""
    for url, name in win.visible_links(doc, cancel):
        video_id = _video_id(url)
        if video_id and name and name.isprintable():
            return video_id, name[:100]
    return None


def _browse(windows, cancel, progress, launch, zh):
    deadline = time.monotonic() + 5.0
    target = None
    selected = None
    while not cancel.is_set() and time.monotonic() < deadline:
        hwnd = windows.user.GetForegroundWindow()
        if target and target != hwnd:
            break
        pick = None
        if hwnd and windows.executable(hwnd) in _BROWSERS:
            try:
                with vision_uia.Window(hwnd) as win:
                    if selected:
                        expected, title = selected
                        if win.document(lambda u, want=expected: _video_id(u) == want, cancel) is not None:
                            return "done", ("已打开视频页 · " if zh else "Opened video · ") + title
                    else:
                        doc = win.document(_is_ranking, cancel)
                        if doc is not None:
                            target = hwnd
                            pick = _choose(win, doc, cancel)
                            if pick and (
                                not win.still_at(doc, _is_ranking, cancel) or time.monotonic() >= deadline
                            ):
                                break
                        elif target:
                            break
            except RuntimeError:
                if target:
                    break
            if pick and target and not selected:
                progress("LocalVideo")
                if cancel.is_set() or windows.user.GetForegroundWindow() != target:
                    break
                # Never launch a second time even if the browser rejects or delays navigation.
                selected = pick
                launch("https://www.bilibili.com/video/" + selected[0] + "/")
                deadline = time.monotonic() + 2.5
        cancel.wait(0.12)
    if selected:
        return "dispatched", (
            "已交给浏览器，未确认视频页 · " if zh else "Video page not confirmed · "
        ) + selected[1]
    return "partial", (
        "已请求打开 B 站排行榜，未确认视频链接，已停止。"
        if zh
        else "Requested the Bilibili chart. Stopped without a verified video link."
    )


def run(route, cancel, progress, zh):
    if cancel.is_set():
        return "stopped", ""
    launch = os.startfile
    launch(route.url)
    if not route.pick_video:
        return "dispatched", ""
    progress("LocalLinks")
    return _browse(local_apps.Windows(), cancel, progress, launch, zh)
