"""Speculative vision for a local Agent-Venus. No speculative desktop inputs."""

import asyncio
import io
import re
import time
from dataclasses import dataclass
from hashlib import sha256
from urllib.parse import urlsplit

from .live_intent import (
    adjustment,
    assignments,
    bind_options,
    clear_goal,
    comparison,
    next_target,
    read_choices,
    requested_steps,
    size_target,
    table_target,
    target,
)


def _signature(frame):
    return (frame.display_id, frame.display_bounds, frame.width, frame.height, sha256(frame.jpeg_bytes).digest())


def read_labels(text, frame):
    labels = []
    for line in text.strip().splitlines():
        entry = re.fullmatch(r"(\d{1,5})\s+(\d{1,5})\s+([^\r\n]{1,64})", line.strip())
        if not entry or len(labels) >= 64:
            return ()
        x, y = map(int, entry.group(1, 2))
        if not 0 < x < frame.width or not 0 < y < frame.height:
            return ()
        labels.append((x, y, entry[3]))
    return tuple(labels)


@dataclass
class LivePreview:
    turn: int
    started: float
    signature: tuple = ()
    labels: tuple = ()
    clause: str = ""
    candidate: tuple = ()
    choices: tuple = ()

    def option_points(self, goal):
        points = []
        for option in bind_options(goal, self.choices):
            if not option.selected:
                candidates = [(x, y) for x, y, name in self.labels if name == option.name]
                if len(candidates) != 1 or candidates[0] in points:
                    return ()
                points.append(candidates[0])
        return tuple(points)

    def counter(self, goal):
        request = adjustment(goal)
        return CounterReadback(*request) if request else None

    def last_selection(self, goal, count):
        if assignments(goal):
            return count == len(self.option_points(goal))
        return count == requested_steps(goal) and not adjustment(goal)

    def first_click(self, goal, frame):
        if (frame is None or not self.signature or time.monotonic() - self.started > 16
                or _signature(frame) != self.signature):
            return None
        if assignments(goal):
            points = self.option_points(goal)
            return points[0] if points else None
        if clear_goal(goal) != goal:
            return None
        if self.candidate and self.clause and self.clause == comparison(goal):
            return self.candidate
        return size_target(goal, self.labels) or target(goal, self.labels, frame.width, frame.height)

    def next_click(self, goal, frame, previous, receipts):
        """Advance only within a stable panel, after exactly one successful input per prior step."""
        from PIL import Image, ImageChops

        if not previous or len(receipts) != len(previous) or len(previous) >= 4 or frame is None:
            return None
        if self.signature[:4] != _signature(frame)[:4] or time.monotonic() - self.started > 16:
            return None
        if assignments(goal):
            points = self.option_points(goal)
            if len(previous) >= len(points) or points[:len(previous)] != tuple((x, y) for x, y, _ in previous):
                return None
            point = points[len(previous)]
        else:
            point = next_target(goal, len(previous), self.labels, frame.width, frame.height)
        if not point or any(abs(point[0]-x) < 160 and abs(point[1]-y) < 115 for x, y, _ in previous):
            return None
        for (x, y, _), step in zip(previous, receipts, strict=True):
            actions = step["actions"]
            if (len(actions) != 1 or not actions[0]["ok"] or actions[0].get("error")
                    or actions[0]["raw"].strip() != f"click {x} {y}"):
                return None
        x, y, before = previous[-1]
        if frame.ts <= before.ts or before.jpeg_bytes == frame.jpeg_bytes:
            return None
        try:
            with Image.open(io.BytesIO(before.jpeg_bytes)) as a, Image.open(io.BytesIO(frame.jpeg_bytes)) as b:
                if a.size != b.size or a.size != (frame.width, frame.height):
                    return None
                delta = ImageChops.difference(a.convert("RGB"), b.convert("RGB"))
                area = delta.getbbox()
                if not area or not (x-143 <= area[0] < area[2] <= x+143 and y-106 <= area[1] < area[3] <= y+106):
                    return None
                if area[2]-area[0] < 24 or area[3]-area[1] < 16 or not (area[0] < x < area[2] and area[1] < y < area[3]):
                    return None
        except (OSError, ValueError):
            return None
        return point


def local_venus(cfg):
    try:
        addr = urlsplit(cfg.base_url)
        return (
            cfg.model.lower() == "agent-venus-35ba3b"
            and addr.scheme in ("http", "https")
            and addr.hostname in ("127.0.0.1", "::1", "localhost")
            and not addr.username and not addr.password and not addr.query and not addr.fragment
            and addr.path.rstrip("/") in ("", "/v1")
        )
    except (ValueError, TypeError, AttributeError):
        return False


@dataclass
class CounterReadback:
    """Anchor a relative change to the original number, never to the model's last estimate."""

    label: str
    delta: int
    follow: str
    initial: int | None = None
    controls: tuple = ()
    presses: int = 0
    verified: bool = False
    previous: object = None

    @staticmethod
    def _point(raw, frame):
        if not (match := re.fullmatch(r"\s*(\d{1,5})(?:\s*[,，]\s*|\s+)(\d{1,5})\s*", raw)):
            return None
        x, y = map(int, match.groups())
        return (x, y) if 0 < x < frame.width and 0 < y < frame.height else None

    def read(self, text, frame):
        parts = [item.strip() for item in text.split("|")]
        if len(parts) != 5 or parts[0] != self.label or not re.fullmatch(r"\d{1,6}", parts[1]):
            return None
        coords = tuple(self._point(part, frame) for part in parts[2:])
        if None in coords:
            return None
        minus, plus, value = coords
        if not (minus[0]+12 < value[0] < plus[0]-12 and abs(minus[1]-value[1]) <= 32
                and abs(plus[1]-value[1]) <= 32):
            return None
        number = int(parts[1])
        if self.initial is None:
            if number + self.delta < 0:
                return None
            self.initial, self.controls = number, coords
        elif any(abs(a-x) > 12 or abs(b-y) > 12 for (a, b), (x, y) in zip(coords, self.controls, strict=True)):
            return None
        if number != self.initial + self.presses * (1 if self.delta > 0 else -1):
            return None
        if self.presses == abs(self.delta):
            self.verified = True
            return None
        self.presses += 1
        return plus if self.delta > 0 else minus

    async def advance(self, llm, frame):
        from .quick_observe import same_display

        if self.verified or frame is None or (self.previous is not None and (
            frame.ts <= self.previous.ts or not same_display(self.previous, frame)
            or frame.jpeg_bytes == self.previous.jpeg_bytes
        )):
            return None
        self.previous = frame
        try:
            text = await asyncio.wait_for(llm.inspect_live_frame(frame, "counter"), 5)
            point = self.read(text, frame)
            if not self.verified or not self.follow:
                return point
            labels = read_labels(await asyncio.wait_for(llm.inspect_live_frame(frame), 5), frame)
            return target("选择" + self.follow, labels, frame.width, frame.height)
        except Exception:  # noqa: BLE001 - no input on an unavailable readback
            return None


class LiveVision:
    """One connection warmer and at most one replaceable read-only frame per speech turn."""

    def __init__(self, runtime, capture, publish=None):
        self.runtime = runtime
        self.capture = capture
        self.publish = publish
        self.warm = self.preview = None
        self.closed = False
        self.current = self.cached = self.lookup = None
        self.frame = self.query = None
        self.expiry = None

    async def _keep_warm(self):
        first = True
        while not self.closed and local_venus(self.runtime.cfg.llm):
            if first or self.runtime.is_idle:
                try:
                    if first:
                        await self.runtime._check_model_limit()
                        self.runtime._server_len_checked = True
                    else:
                        await self.runtime.llm.detect_max_model_len()
                except Exception:  # noqa: BLE001, S110 - optional discovery must not affect a live task
                    pass
            first = False
            await asyncio.sleep(32)

    async def _observe(self):
        try:
            # Give very brief clicks/noise a chance to subside, then overlap
            # vision encoding with the audio still arriving from the user.
            await asyncio.sleep(.12)
            if not self.runtime.is_idle:
                return
            frame = await self.capture(0)
            if frame is not None and not self.closed and self.runtime.is_idle and local_venus(self.runtime.cfg.llm):
                await asyncio.wait_for(self.runtime.llm.warm_live_frame(frame), 4)
        except Exception:  # noqa: BLE001, S110 - always take a new authoritative frame at dispatch
            pass

    async def _index(self, item):
        try:
            await asyncio.sleep(.1)
            frame = await self.capture(0)
            if (frame is None or self.current is not item or self.closed
                    or not local_venus(self.runtime.cfg.llm)):
                return
            item.signature = _signature(frame)
            self.frame = frame
            # Reuse only observations, never previous actions or intentions.
            if self.cached and self.cached.signature == item.signature:
                item.labels = self.cached.labels
            elif self.runtime.is_idle:
                text = await asyncio.wait_for(self.runtime.llm.inspect_live_frame(frame), 5)
                if self.current is not item:
                    return
                item.labels = read_labels(text, frame)
                if item.labels:
                    self.cached = item
                    if self.expiry:
                        self.expiry.cancel()
                    self.expiry = asyncio.get_running_loop().call_later(16, self._expire)
            if self.query and self.current is item:
                self.partial(item.turn, self.query)
        except Exception:  # noqa: BLE001 - observation failure falls back to ordinary inference
            return

    def _expire(self):
        self.cached = self.expiry = None

    def _discard_turn(self, turn):
        if self.current and self.current.turn == turn:
            self.current = self.frame = None

    def partial(self, turn, text):
        item = self.current
        if (item is None or turn != item.turn or self.closed or not self.runtime.is_idle
                or not local_venus(self.runtime.cfg.llm)
                or not isinstance(text, str) or len(text) > 100 or not text):
            return
        # A field request describes the same screen-wide grouping for every
        # clause. Do not send the ASR fragment to the vision service.
        options = text == "options" and self.publish is not None
        if not options and comparison(text) != text:
            return
        if self.query == text and self.lookup is not None:
            return
        if self.lookup is not None:
            self.lookup.cancel()
            self.lookup = None
        self.query = text
        if self.frame is None or not item.labels or size_target(text, item.labels):
            return
        job = self._options(item, self.frame) if options else self._compare(item, self.frame, text)
        self.lookup = asyncio.create_task(job)

    async def _options(self, item, frame):
        try:
            raw = await asyncio.wait_for(self.runtime.llm.inspect_live_frame(frame, "options"), 4)
            choices = read_choices(raw.strip().splitlines(), [name for _, _, name in item.labels])
            if (choices and self.current is item and not self.closed and self.query == "options"
                    and local_venus(self.runtime.cfg.llm)):
                item.choices = choices
                await self.publish(item.turn, raw.strip().splitlines())
        except Exception:  # noqa: BLE001 - an incomplete read cannot authorize an early selection
            return

    async def _compare(self, item, frame, clause):
        try:
            text = await asyncio.wait_for(self.runtime.llm.inspect_live_frame(frame, clause), 4)
            point = table_target(clause, item.labels, text)
            if point and self.current is item and not self.closed and self.query == clause:
                item.clause, item.candidate = clause, point
        except Exception:  # noqa: BLE001 - leave the decision to the normal planner
            return

    def take(self, turn, text):
        if (type(turn) is int and self.current and self.current.turn == turn
                and local_venus(self.runtime.cfg.llm) and (clear_goal(text) == text or self.current.option_points(text))):
            item, self.current = self.current, None
            self.frame = None
            return item
        return None

    def update(self, connected, speaking, observe, *, fast=False, turn=0):
        self.query = None
        if self.lookup is not None:
            self.lookup.cancel()
            self.lookup = None
        self.frame = None
        if self.preview is not None:
            self.preview.cancel()
            self.preview = None
        if self.closed or not connected or not local_venus(self.runtime.cfg.llm):
            self.current = self.cached = None
            if self.expiry:
                self.expiry.cancel()
                self.expiry = None
            if self.warm is not None:
                self.warm.cancel()
                self.warm = None
            return
        if self.warm is None or self.warm.done():
            self.warm = asyncio.create_task(self._keep_warm())
        if speaking:
            self.current = None
            if (observe and fast and type(turn) is int and turn > 0
                    and hasattr(self.runtime.llm, "inspect_live_frame")):
                self.current = LivePreview(turn, time.monotonic())
                self.preview = asyncio.create_task(self._index(self.current))
                return
        elif self.current is not None:
            # The client may still be waiting for the old task's cancellation
            # acknowledgement or uploading the final baseline on its text queue.
            asyncio.get_running_loop().call_later(5, self._discard_turn, self.current.turn)
        # During a correction the active task already has a warm vision
        # connection. A second inference here can queue behind its request.
        if speaking and observe and self.runtime.is_idle and hasattr(self.runtime.llm, "warm_live_frame"):
            self.preview = asyncio.create_task(self._observe())

    async def close(self):
        self.closed = True
        self.current = self.cached = self.frame = None
        if self.expiry:
            self.expiry.cancel()
        jobs = [t for t in (self.preview, self.warm, self.lookup) if t is not None]
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
