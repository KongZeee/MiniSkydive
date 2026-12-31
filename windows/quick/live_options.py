"""Capture and verify foreground radio choices without sharing UIA objects between threads."""

import ctypes
import os
import re
import time
from dataclasses import dataclass, replace

from skydive_agent.agent.live_intent import option_plan

if __package__:
    from . import guarded_ui, vision_uia
else:
    import guarded_ui
    import vision_uia


@dataclass(frozen=True)
class Option:
    group: str
    name: str
    selected: bool
    rect: tuple[int, int, int, int]


@dataclass(frozen=True)
class Snapshot:
    identity: tuple[int, int]
    options: tuple[Option, ...]
    headings: tuple[str, ...] = ()


def _tones(word):
    if not re.fullmatch(r"[\u4e00-\u9fff]{2,12}", word):
        return ()
    try:
        from pypinyin import Style, lazy_pinyin
    except ImportError:
        return ()
    return tuple(lazy_pinyin(word, style=Style.TONE3, neutral_tone_with_five=True))


def native_plan(text, scene):
    """A homophone may explain one unchanged field. Never use one to choose a different value."""
    options = scene.options
    exact = option_plan(text, options, scene.headings)
    if exact[1] or not 4 <= len(text) <= 100 or not 1 <= len(options) <= 64:
        return exact
    possible = []
    for i, option in enumerate(options):
        name = option.name
        if not option.selected or name in text or not 2 <= len(name) <= 12:
            continue
        # Try only an ASR hypothesis differing by a single Han character, with the
        # same tones and syllable boundaries. Ordinary full-goal checks still apply.
        for start in range(len(text) - len(name) + 1):
            word = text[start:start+len(name)]
            if sum(a != b for a, b in zip(word, name, strict=True)) != 1:
                continue
            sounds = _tones(word)
            if not sounds or sounds != _tones(name):
                continue
            if any(o is not option and o.group == option.group and sounds == _tones(o.name) for o in options):
                continue
            alias = replace(option, name=word)
            goal, matches = option_plan(text, (*options[:i], alias, *options[i+1:]), scene.headings)
            if alias in matches:
                possible.append((goal, tuple(option if o is alias else o for o in matches)))
                if len(possible) > 1:
                    return "", ()
    return possible[0] if possible else ("", ())


def _foreground(desktop):
    return desktop.identity(desktop.user.GetForegroundWindow())


def _inside(rect, group):
    return group[0] <= rect[0] and group[1] <= rect[1] and rect[2] <= group[2] and rect[3] <= group[3]


def _read(win, desktop, identity):
    """Win32 group boxes and their choices may be siblings in the accessibility tree."""
    if _foreground(desktop) != identity:
        raise RuntimeError("Foreground changed")
    groups, radios = [], []
    for role, label, rect, selected, item in win.radio_controls(identity[1]):
        if role == "group":
            groups.append((label, rect))
        elif role == "radio":
            radios.append((label, rect, selected, item))
        if len(groups) + len(radios) > 96:
            raise RuntimeError("Too many controls")
    choices, items = [], []
    for name, rect, selected, item in radios:
        enclosing = [(g, r) for g, r in groups if _inside(rect, r)]
        # Prefer the unique innermost named group. Overlapping panels are ambiguous.
        inner = [g for g, r in enclosing if all(_inside(r, other) for _, other in enclosing)]
        if len(inner) != 1:
            raise RuntimeError("Missing or ambiguous group")
        choices.append(Option(inner[0], name, selected, rect))
        items.append(item)
    if not choices or len({(o.group, o.name) for o in choices}) != len(choices):
        raise RuntimeError("Missing or duplicate radio options")
    for group in {o.group for o in choices}:
        options = [o for o in choices if o.group == group]
        if len(options) < 2 or sum(o.selected for o in options) != 1 or sum(g == group for g, _ in groups) != 1:
            raise RuntimeError("Ambiguous radio group")
    if _foreground(desktop) != identity:
        raise RuntimeError("Foreground changed")
    return tuple(choices), items


def snapshot():
    """Read-only. The caller owns expiry and speech-turn scoping."""
    try:
        desktop = guarded_ui.Desktop()
        identity = _foreground(desktop)
        if not identity or identity[1] == os.getpid():
            return None
        with vision_uia.Window(identity[0]) as win:
            return Snapshot(identity, _read(win, desktop, identity)[0], win.option_headings())
    except (RuntimeError, OSError, ValueError, ctypes.ArgumentError, AttributeError):
        return None


def _apply(win, desktop, snap, selections, cancel):
    if cancel.is_set() or snap.headings != win.option_headings():
        return False
    expected = snap.options
    for target in selections:
        if cancel.is_set():
            return False
        options, items = _read(win, desktop, snap.identity)
        if options != expected:
            return False
        if target.selected:
            continue
        left, top, right, bottom = target.rect
        if desktop.point((left + right) // 2, (top + bottom) // 2) != snap.identity[0]:
            return False
        win.select_radio(items[options.index(target)], snap.identity[1], cancel)
        expected = tuple(
            replace(o, selected=o.name == target.name) if o.group == target.group else o
            for o in options
        )
        # Some providers post the selection asynchronously. Only retry the observation.
        until = time.monotonic() + .25
        while True:
            if cancel.is_set():
                return False
            observed = _read(win, desktop, snap.identity)[0]
            if observed == expected:
                break
            if observed != options or time.monotonic() >= until or cancel.wait(.015):
                return False
    return not cancel.is_set()


def apply(snapshot, selections, cancel):
    """Apply a bounded, pre-resolved set of choices. Never retry an uncertain input."""
    if (
        not isinstance(snapshot, Snapshot) or not isinstance(selections, tuple) or not 1 <= len(selections) <= 4
        or any(not any(target is option for option in snapshot.options) for target in selections)
        or len({target.group for target in selections}) != len(selections)
    ):
        return "unverified", ""
    try:
        desktop = guarded_ui.Desktop()
        if cancel.is_set() or _foreground(desktop) != snapshot.identity:
            return "unverified", ""
        with vision_uia.Window(snapshot.identity[0]) as win:
            if _apply(win, desktop, snapshot, selections, cancel):
                return "done", "，".join(f"{o.group}：{o.name}" for o in selections)
    except (RuntimeError, OSError, ValueError, ctypes.ArgumentError, AttributeError):
        pass
    return "unverified", ""
