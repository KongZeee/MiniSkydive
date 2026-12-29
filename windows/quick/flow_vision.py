"""Per-request local observation. A replaceable frame, one OCR job, no frame upload or disk cache."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

from PIL import Image, ImageChops

from skydive_agent.actions.windows_executor import map_windows_coords
from skydive_agent.agent.quick_observe import same_display

# A stuck provider cannot build a backlog of work as the user changes their mind.
_OCR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="quick-reading")
_OCR_SLOT = threading.BoundedSemaphore(1)


def _read(frame):
    if __package__:
        from . import vision_ocr
    else:
        import vision_ocr

    return tuple(vision_ocr.recognize(frame.jpeg_bytes))


class Observer:
    def __init__(self, capture, cancelled, *, read=_read, interval=0.16, enabled=lambda: True):
        self.capture, self.cancelled, self.read = capture, cancelled, read
        self.interval = interval
        self.enabled = enabled
        self.wake = threading.Event()
        self.lock = threading.Lock()
        self.seq = 0
        self.frame = self.result = None
        self.thread = None
        self.samples = self.hits = 0

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._watch, name="quick-observe", daemon=True)
            self.thread.start()

    def invalidate(self):
        with self.lock:
            self.seq += 1
            self.frame = self.result = None
        self.wake.set()

    def _watch(self):
        # A paused task can outlive a model request. Task end and disconnect
        # revoke the run, and enabled() blocks capture for the whole pause.
        while not self.cancelled.is_set():
            self.wake.clear()
            if not self.enabled():
                self.wake.wait(0.15)
                continue
            seq = self.seq
            try:
                image = self.capture()
                if self.cancelled.is_set():
                    break
                if not self.enabled():
                    continue
                with self.lock:
                    if seq != self.seq:
                        continue
                    if (
                        self.frame is not None
                        and same_display(self.frame, image)
                        and self.frame.jpeg_bytes == image.jpeg_bytes
                    ):
                        self.frame = image
                    else:
                        self.seq += 1
                        self.frame, self.result = image, None
                    self.samples += 1
                    if self.result is None and _OCR_SLOT.acquire(blocking=False):
                        try:
                            self.result = _OCR.submit(self.read, image)
                            self.result.add_done_callback(lambda _: _OCR_SLOT.release())
                        except RuntimeError:
                            _OCR_SLOT.release()
                            return
            except Exception:  # noqa: BLE001 - capture services are optional, never keep stale evidence
                with self.lock:
                    self.frame = self.result = None
            self.wake.wait(self.interval if self.samples < 14 else max(0.35, self.interval))
        self.invalidate()

    def lines(self, fresh):
        """A speculative result is usable only for the identical just-recaptured image."""
        with self.lock:
            ref, result = self.frame, self.result
            if (
                self.cancelled.is_set()
                or ref is None
                or not result
                or not result.done()
                or not same_display(ref, fresh)
                or ref.jpeg_bytes != fresh.jpeg_bytes
            ):
                return ()
            try:
                value = result.result()
            except Exception:  # noqa: BLE001 - an unavailable OCR service is not evidence
                return ()
            self.hits += 1
            return value

    def target_current(self, source, x, y):
        """An unrelated animation must not invalidate a click. Check just its neighbourhood."""
        if not source or not (0 <= x < source.width and 0 <= y < source.height):
            return False
        with self.lock:
            fresh = self.frame
        if not fresh or not 0 <= time.time() - fresh.ts <= 0.065:
            fresh = self.capture()
        if self.cancelled.is_set() or not self.enabled() or not same_display(source, fresh):
            return False
        if fresh.jpeg_bytes == source.jpeg_bytes:
            return True
        region = (max(0, x - 19), max(0, y - 15), min(source.width, x + 20), min(source.height, y + 16))
        with Image.open(BytesIO(source.jpeg_bytes)) as before, Image.open(BytesIO(fresh.jpeg_bytes)) as after:
            old, new = before.crop(region).convert("RGB"), after.crop(region).convert("RGB")
            hist = ImageChops.difference(old, new).histogram()
        # Ignore codec noise and sub-pixel shifts, but veto a new label or an
        # item that vacated the proposed location while the model was responding.
        significant = sum(n for i, n in enumerate(hist) if i % 256 >= 42)
        return significant < old.width * old.height * 3 * 0.12


class Template:
    """Track a textured patch by appearance, never by a predefined shape, colour or app."""

    def __init__(self, frame, x, y):
        import cv2
        import numpy as np

        self.ref = frame
        self.cv, self.np = cv2, np
        self.radius = min(32, x, y, frame.width - x - 1, frame.height - y - 1)
        if self.radius < 13:
            raise ValueError("Too close to display edge")
        a = self._decode(frame)
        r = self.radius
        self.patch = a[y - r : y + r + 1, x - r : x + r + 1].copy()
        if self.patch.std(axis=(0, 1)).max() < 18:
            raise ValueError("Target lacks contrast")
        point = self.find(frame)
        if not point or abs(point[0] - x) > 3 or abs(point[1] - y) > 3:
            raise ValueError("No unique target")

    def _decode(self, frame):
        arr = self.cv.imdecode(self.np.frombuffer(frame.jpeg_bytes, dtype=self.np.uint8), self.cv.IMREAD_COLOR)
        if arr is None or arr.shape[:2] != (frame.height, frame.width) or not same_display(self.ref, frame):
            raise ValueError("Display changed")
        return arr

    def find(self, frame):
        cv = self.cv
        img = self._decode(frame)
        r = self.radius
        # Coarse scan, then score a small full-resolution neighbourhood, including colour.
        reduced = cv.resize(img, None, fx=0.5, fy=0.5, interpolation=cv.INTER_AREA)
        small = cv.resize(self.patch, None, fx=0.5, fy=0.5, interpolation=cv.INTER_AREA)
        scores = cv.matchTemplate(reduced, small, cv.TM_CCOEFF_NORMED)
        _, high, _, (i, j) = cv.minMaxLoc(scores)
        if high < 0.87:
            return None
        scores[max(0, j - r // 2) : j + r // 2 + 1, max(0, i - r // 2) : i + r // 2 + 1] = -1
        if cv.minMaxLoc(scores)[1] > high - 0.09:
            raise ValueError("Ambiguous matches")
        x0, y0 = max(0, i * 2 - 5), max(0, j * 2 - 5)
        area = img[y0 : j * 2 + 2 * r + 6, x0 : i * 2 + 2 * r + 6]
        _, high, _, (dx, dy) = cv.minMaxLoc(cv.matchTemplate(area, self.patch, cv.TM_CCOEFF_NORMED))
        crop = area[dy : dy + 2 * r + 1, dx : dx + 2 * r + 1]
        if high < 0.92 or self.np.mean(cv.absdiff(crop, self.patch)) > 14:
            return None
        return x0 + dx + r, y0 + dy + r

    def departed(self, frame, point):
        x, y = point
        r = self.radius
        crop = self._decode(frame)[y - r : y + r + 1, x - r : x + r + 1]
        # Mean absolute error over a large patch misses small moving icons
        # surrounded by blank space. Normalized correlation weights the
        # textured pixels and is insensitive to uniform brightness changes.
        score = self.cv.matchTemplate(crop, self.patch, self.cv.TM_CCOEFF_NORMED)[0, 0]
        return bool(score < 0.44)


def wait_label(observer, text, deadline, cancel):
    """Use local OCR only as positive read-only evidence. Never click its coordinates."""
    while not cancel.is_set() and time.monotonic() < deadline:
        fresh = observer.capture()
        lines = observer.lines(fresh)
        matches = [line for line in lines if line[0] == text]
        if len(matches) == 1 and fresh.display_bounds:
            _, left, top, right, bottom = matches[0]
            px, py = map_windows_coords(
                (left + right) // 2,
                (top + bottom) // 2,
                frame=fresh,
                primary_bounds=fresh.display_bounds,
            )
            return not cancel.lost() and cancel.desktop.point(px, py) == cancel.anchor[0]
        if not lines and observer.thread is None:
            break
        cancel.wait(0.055)
    return False
