"""Local OCR geometry, unavailable bindings and an optional generated-image smoke test."""

import builtins
import io
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw, ImageFont

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from windows.quick import vision_ocr as ocr


def _line(text, *boxes):
    words = [
        SimpleNamespace(bounding_rect=SimpleNamespace(x=x, y=y, width=w, height=h)) for x, y, w, h in boxes
    ]
    return SimpleNamespace(text=text, words=words)


def test_text_bounds_clipping_and_empty_results():
    result = SimpleNamespace(
        text_angle=None,
        lines=[
            _line("打 开 微 信", (-2, 10.1, 40, 18), (40, 12, 32.5, 19)),
            _line("Open Menu", (48, 65, 51, 18.5)),
            _line("outside", (50, 91, 60, 20)),
            _line(" "),
            _line("no box"),
        ],
    )
    assert list(ocr._lines(result, 95, 80)) == [
        ("打开微信", 0, 10, 73, 31),
        ("Open Menu", 48, 65, 95, 80),
    ]


def test_boxes_return_to_original_screen_after_deskew():
    # A 1.3-degree correction on a 720p image shifts these pixels by ~13 rows.
    result = SimpleNamespace(text_angle=1.3, lines=[_line("Open", (12, 71, 124, 19))])
    [(text, left, top, right, bottom)] = ocr._lines(result, 1280, 720)
    assert text == "Open" and (left, top, right, bottom) == (18, 56, 143, 79)


def test_missing_ocr_is_an_explicit_recoverable_error(monkeypatch):
    original = builtins.__import__

    def disabled(name, *args, **kwargs):
        if name.startswith("winrt."):
            raise ModuleNotFoundError(name)
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", disabled)
    with pytest.raises(RuntimeError, match="not installed"):
        ocr.recognize(b"no image submitted")


@pytest.mark.skipif(sys.platform != "win32", reason="optional Windows OCR")
def test_native_ocr_on_generated_image_from_multiple_threads():
    pytest.importorskip("winrt.windows.media.ocr")
    from winrt.windows.media.ocr import OcrEngine

    if not OcrEngine.available_recognizer_languages:
        pytest.skip("No Windows OCR language pack")
    try:
        font = ImageFont.truetype("msyh.ttc", 34)
    except OSError:
        pytest.skip("Microsoft YaHei is not installed")
    image = Image.new("RGB", (835, 231), "white")
    draw = ImageDraw.Draw(image)
    draw.text((18, 6), "打开微信", font=font, fill="black")
    draw.text((18, 70), "Open Menu", font=font, fill="black")
    stream = io.BytesIO()
    image.save(stream, "JPEG", quality=88)
    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(ocr.recognize, [stream.getvalue()] * 3))
    assert rows[0] and rows[0] == rows[1] == rows[2]
    assert any(
        15 <= left <= 28 and 65 <= top <= 90 and 180 <= right <= 230 and 90 < bottom < 120
        for _, left, top, right, bottom in rows[0]
    )
    with pytest.raises(RuntimeError):
        ocr.recognize(b"not a JPEG")
