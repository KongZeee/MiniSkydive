"""Optional on-device Windows OCR. Coordinates refer to the supplied image, in pixels."""

import io
import math
import re
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from PIL import Image

# One WinRT engine rejects overlapping RecognizeAsync calls. Keep it warm on a
# single worker, separate from Qt's UI apartment. The thread starts on first use.
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Quick OCR")
_han_gap = re.compile(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])")


@lru_cache(maxsize=1)
def _engine():
    from winrt.windows.media.ocr import OcrEngine

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        for lang in OcrEngine.available_recognizer_languages:
            engine = OcrEngine.try_create_from_language(lang)
            if engine is not None:
                break
    if engine is None:
        raise RuntimeError("No Windows OCR language is installed")
    return engine, OcrEngine.max_image_dimension


def _lines(result, width, height):
    # WinRT reports rectangles on a deskewed canvas. Even a small detected
    # rotation moves labels near a screen edge by several character heights.
    angle = math.radians(result.text_angle or 0)
    cos, sin = math.cos(angle), math.sin(angle)
    cx, cy = width / 2, height / 2
    for line in result.lines:
        # Chinese OCR inserts a separator between most characters.
        text = _han_gap.sub("", line.text.strip())
        boxes = [word.bounding_rect for word in line.words]
        if not text or not boxes:
            continue
        points = [
            (cx + cos * (x - cx) - sin * (y - cy), cy + sin * (x - cx) + cos * (y - cy))
            for r in boxes
            for x in (r.x, r.x + r.width)
            for y in (r.y, r.y + r.height)
        ]
        left = max(0, math.floor(min(x for x, _ in points)))
        top = max(0, math.floor(min(y for _, y in points)))
        right = min(width, math.ceil(max(x for x, _ in points)))
        bottom = min(height, math.ceil(max(y for _, y in points)))
        if left < right and top < bottom:
            yield text, left, top, right, bottom


def _read(jpeg):
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import Buffer

    engine, limit = _engine()
    with Image.open(io.BytesIO(jpeg)) as image:
        width, height = image.size
        if max(width, height) > limit:
            raise RuntimeError("Image exceeds the Windows OCR size limit")
        image.draft("L", image.size)
        pixels = image.convert("L").tobytes()

    bitmap = SoftwareBitmap(BitmapPixelFormat.GRAY8, width, height)
    try:
        buffer = Buffer(len(pixels))
        buffer.length = len(pixels)
        memoryview(buffer)[:] = pixels
        bitmap.copy_from_buffer(buffer)
        result = engine.recognize_async(bitmap).get()
        return list(_lines(result, width, height))
    finally:
        bitmap.close()


def recognize(jpeg: bytes) -> list[tuple[str, int, int, int, int]]:
    """Read complete text lines. Right and bottom bounds are exclusive. Call off the GUI thread."""
    job = _worker.submit(_read, jpeg)
    try:
        return job.result(timeout=4)
    except TimeoutError as exc:
        job.cancel()
        raise RuntimeError("Windows OCR timed out") from exc
    except ImportError as exc:
        raise RuntimeError("Windows OCR bindings are not installed") from exc
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError("Windows OCR could not read the supplied image") from exc
