"""Read-only observations for the paused Windows loop. Never infer success from pixels."""

from __future__ import annotations

import io
import re
from typing import Literal

from PIL import Image, ImageChops

from ..types import ActionCommand, ActionResult, ScreenFrame

_REPEAT = re.compile(
    r"重复|双击|连[续点击]|多[次点]|再[点按击]|[两二三四五六七八九十\d]+\s*(?:下|次|遍)|"
    r"\b(?:repeat|double|triple|twice|again|multiple|times|repeatedly|keep clicking)\b",
    re.IGNORECASE,
)


def single_click(goal: str, command: ActionCommand) -> tuple[int, int] | None:
    if command.verb != "click" or command.args.get("button", "left") != "left" or _REPEAT.search(goal):
        return None
    x, y = command.args.get("x"), command.args.get("y")
    if isinstance(x, int) and isinstance(y, int):
        return x, y
    return None


def same_display(a: ScreenFrame, b: ScreenFrame) -> bool:
    return (
        a.width == b.width
        and a.height == b.height
        and a.display_id == b.display_id
        and a.display_bounds == b.display_bounds
    )


def selection_evidence(
    before: ScreenFrame,
    frames: list[ScreenFrame],
    results: list[ActionResult],
    targets: tuple[str, ...],
    known_change: str = "unknown",
) -> str:
    """Check the observations before asking a separate reader what each screen actually selected."""
    if not 0 < len(results) <= len(targets) or len(frames) != len(results):
        return "missing"
    for i, (result, frame) in enumerate(zip(results, frames, strict=True)):
        if (
            not result.ok or result.error or not same_display(before, frame)
            or frame.ts <= max(result.finished_at, before.ts)
        ):
            return "missing"
        cmd = result.command
        if i:
            if cmd.verb != "nav" or cmd.args.get("text") != targets[i]:
                return "missing"
        else:
            point = single_click("", cmd)
            if point is None:
                return "other"
            change = known_change if known_change != "unknown" else click_change(before, frame, point)
            if change != "changed":
                return "other" if change == "replaced" else "missing"
        before = frame
    return "ready"


def blank_content(frame: ScreenFrame) -> bool | None:
    """Ignore browser chrome and the taskbar. Very uniform light/dark centers only."""
    try:
        with Image.open(io.BytesIO(frame.jpeg_bytes)) as src:
            src.draft("L", (160, 90))
            w, h = src.size
            if w < 64 or h < 36:
                return None
            center = src.crop((w // 10, h // 6, w * 9 // 10, h * 5 // 6)).convert("L")
            lo, hi = center.getextrema()
            return (lo >= 236 or hi <= 22) and hi - lo <= 6
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def loading_transition(before: ScreenFrame, after: ScreenFrame) -> bool:
    return same_display(before, after) and blank_content(after) is True and blank_content(before) is False


def _difference(a: Image.Image, b: Image.Image) -> float:
    diff = ImageChops.difference(a, b)
    r, g, blue = diff.split()
    hist = ImageChops.lighter(ImageChops.lighter(r, g), blue).histogram()
    return sum(hist[20:]) / (a.width * a.height)


def click_change(
    before: ScreenFrame, after: ScreenFrame, point: tuple[int, int]
) -> Literal["unchanged", "replaced", "changed", "unknown"]:
    """Compare the precise landing area and the wider view before adding any crosshair."""
    w, h = before.width, before.height
    x, y = point
    if not same_display(before, after) or not (0 <= x < w and 0 <= y < h):
        return "unknown"
    radius = max(12, min(w, h) // 24)

    def region(r):
        return max(0, x - r), max(0, y - r), min(w, x + r), min(h, y + r)

    try:
        with Image.open(io.BytesIO(before.jpeg_bytes)) as a, Image.open(io.BytesIO(after.jpeg_bytes)) as b:
            if a.size != (w, h) or b.size != a.size:
                return "unknown"
            target = region(radius)
            local = _difference(a.crop(target).convert("RGB"), b.crop(target).convert("RGB"))
            if local <= 0.002:
                # Video/ads elsewhere on the screen should not disguise a missed click.
                nearby = region(2 * radius)
                surroundings = _difference(a.crop(nearby).convert("RGB"), b.crop(nearby).convert("RGB"))
                return "unchanged" if surroundings <= 0.005 else "changed"
            # Small changes include selections and toggles. Don't treat these as a new target.
            if 0.002 < local < 0.45:
                return "changed"
            overview = (96, 54)
            global_change = _difference(
                a.resize(overview, Image.Resampling.BOX).convert("RGB"),
                b.resize(overview, Image.Resampling.BOX).convert("RGB"),
            )
            if local >= 0.45 and global_change >= 0.2:
                return "replaced"
            return "changed"
    except (OSError, ValueError, Image.DecompressionBombError):
        return "unknown"
