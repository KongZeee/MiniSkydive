"""Resolve names on demand, using only candidates supplied by the current desktop."""

import re
import unicodedata
from dataclasses import dataclass


def _key(value):
    value = unicodedata.normalize("NFKC", value).casefold()
    value = re.sub(r"\s*[(\[]\s*(?:&[a-z]|\d+\+?|(?:ctrl|alt|shift)\+[^)\]]+)\s*[)\]]\s*$", "", value)
    return "".join(c for c in value if c.isalnum() or c in "#+")


_GROUPS = (
    ("设置", "设定", "偏好", "偏好设置", "首选项", "首选设置", "settings", "preferences", "prefs"),
    ("通用", "常规", "一般", "general"),
    ("首页", "主页", "主页面", "home", "homepage"),
    ("最近", "近期", "最近使用", "recent", "recents"),
    ("历史", "历史记录", "浏览历史", "history"),
    ("收藏", "收藏夹", "favorites", "favourites"),
    ("书签", "bookmarks"),
    ("搜索", "查找", "search", "find"),
    ("通知", "通知中心", "notifications"),
    ("外观", "个性化", "appearance"),
    ("快捷键", "键盘快捷键", "热键", "keyboard shortcuts", "shortcuts", "hotkeys"),
    ("仪表盘", "概览", "总览", "dashboard", "overview"),
    ("文档", "文稿", "documents", "docs"),
    ("项目", "projects"),
    ("地图", "地图视图", "map", "maps"),
    ("哔哩哔哩", "B站", "哔站", "bilibili"),
    ("VS Code", "Visual Studio Code"),
    ("帮助", "帮助中心", "help"),
    ("关于", "about"),
)
_EQUIVALENT = {_key(alias): group[0] for group in _GROUPS for alias in group}


def equivalent(query, name):
    """For state changes, allow exact spellings and explicit synonyms only."""
    left, right = _key(query), _key(name)
    return bool(left and (left == right or (left in _EQUIVALENT and _EQUIVALENT[left] == _EQUIVALENT.get(right))))


_HAN = re.compile(r"[\u3400-\u9fff]")
_SEPARATOR = re.compile(r"\s+[-–—]\s+|[|｜·—›»_]")


@dataclass(frozen=True)
class Candidate:
    name: str
    value: object
    aliases: tuple[str, ...] = ()


def spellings(value):
    """Compute initials lazily. No titles, transcripts or identifiers are saved."""
    if _HAN.search(value):
        try:
            from pypinyin import lazy_pinyin
        except ImportError:
            return set()
        words = lazy_pinyin(value, errors=lambda s: re.findall(r"[a-z0-9]+", s.lower()))
    else:
        words = re.findall(r"[A-Z]+(?=[A-Z][a-z]|\b)|[A-Z]?[a-z]+|[0-9]+", value)
    return {"".join(words).casefold(), "".join(w[0] for w in words if w).casefold()}


def _grade(query, text):
    key = _key(text)
    if not key:
        return 0
    if query == key:
        return 5
    if query in _EQUIVALENT and _EQUIVALENT[query] == _EQUIVALENT.get(key):
        return 4
    if len(query) >= 2 and query.isascii() and query.isalnum() and query in spellings(text):
        return 3
    # Avoid accidental matches in unrelated Latin words such as "art" in "start".
    chinese = bool(_HAN.search(query))
    if (
        query in key
        and len(query) >= (2 if chinese else 3)
        and (chinese or any(w.startswith(query) for w in re.findall("[a-z0-9]+", text.casefold())))
    ):
        return 2
    return 0


def resolve(query, candidates):
    """Keep every tie at the best level. The caller must never pick the first of a tie."""
    key = _key(query)
    if not key or len(key) > 96:
        return []
    found, best = [], 1
    for item in candidates:
        if not item.name or not item.name.isprintable() or len(item.name) > 256:
            continue
        if item.name == query:
            grade = 6
        else:
            names = {item.name, *item.aliases, *_SEPARATOR.split(item.name)}
            grade = max(_grade(key, text) for text in names)
        if grade > best:
            found, best = [], grade
        if grade == best:
            found.append(item)
    return found
