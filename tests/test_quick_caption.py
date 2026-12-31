"""Exercise the real Windows caption overlay without starting the desktop agent."""

import os
import subprocess
import sys
import time
from importlib.machinery import PathFinder
from pathlib import Path

QUICK = Path(__file__).resolve().parents[1] / "windows" / "quick"


def test_quick_caption():
    import pytest

    if sys.platform != "win32":
        pytest.skip("Windows Qt Quick overlay")
    qt = PathFinder.find_spec(
        "PySide6", [str(QUICK.parent / "quick-packages"), *sys.path]
    )
    if qt is None or not qt.origin:
        pytest.skip("PySide6 is not installed")

    # Qt selects a process-wide platform and scene graph on first use. Keep both
    # isolated from other tests, including in the packaged Python environment.
    subprocess.run(
        [sys.executable, "-I", "-B", __file__, str(Path(qt.origin).parents[1])],
        env=dict(
            os.environ,
            QT_QPA_PLATFORM="offscreen",
            QT_SCALE_FACTOR="1",
            QT_QUICK_BACKEND="software",
            QSG_RENDER_LOOP="basic",
            QML_DISABLE_DISK_CACHE="1",
        ),
        check=True,
        timeout=30,
    )


def _exercise_overlay():
    from PySide6.QtCore import QRectF, Qt, QUrl
    from PySide6.QtGui import QFontDatabase, QGuiApplication, QImage
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtTest import QSignalSpy, QTest

    app = QGuiApplication([])
    app.setQuitOnLastWindowClosed(False)
    # On Windows the offscreen platform can start with an empty font database.
    font = Path(os.environ["WINDIR"]) / "Fonts" / "msyh.ttc"
    if font.is_file():
        assert QFontDatabase.addApplicationFont(str(font)) >= 0
    engine = QQmlApplicationEngine()
    engine.loadData(
        b"""
        import QtQuick
        Marks {
            id: surface
            width: 2560; height: 1440
            ui: QtObject {
                property string family: "Microsoft YaHei UI"
                property bool cn: true
                property int width: 400
                property int height: 50
                property int x: surface.x + (surface.width - width) / 2
                property int y: surface.y + surface.height - height
            }
        }
        """,
        QUrl.fromLocalFile(str(QUICK / "CaptionTest.qml")),
    )
    (window,) = engine.rootObjects()
    live = window.findChild(QQuickItem, "liveCaption")
    plate = window.findChild(QQuickItem, "captionPlate")
    words = window.findChild(QQuickItem, "captionText")
    assert live and plate and words
    # The offscreen plugin can mark its first window active even for tools.
    assert window.flags() & Qt.WindowTransparentForInput
    assert window.flags() & Qt.WindowDoesNotAcceptFocus

    def wait_for(condition):
        deadline = time.monotonic() + 5
        while not condition():
            if time.monotonic() >= deadline:
                return False
            QTest.qWait(20)
        return True

    def rendered(text):
        return (
            window.isVisible()
            and words.isVisible()
            and words.opacity() > 0
            and live.property("message") == words.property("text") == text
        )

    def label_texts():
        # Repeater delegates live under the visual parent, outside findChildren.
        return [
            item.findChild(QQuickItem, "labelText").property("text")
            for item in window.contentItem().childItems()
            if item.property("label")
        ]

    window.caption("明白，", True, 0, "")
    assert wait_for(lambda: rendered("明白，"))
    origin = plate.mapRectToScene(plate.boundingRect()).topLeft()
    window.caption("明白，刚才那段", True, 0, "")
    window.caption("明白，刚才那段录上了。", True, 0, "")
    assert wait_for(lambda: rendered("明白，刚才那段录上了。"))
    final = "明白，刚才那段没录上。\n要我帮你重新开始录制吗？"
    window.caption(final, False, 0, "")
    assert wait_for(lambda: rendered(final))
    assert not words.hasActiveFocus()
    bounds = plate.mapRectToScene(plate.boundingRect())
    assert bounds.topLeft() == origin and words.property("lineCount") == 2
    if font.is_file():
        assert bounds == QRectF(975, 863, 256, 85)
    pixels = (
        window.grabWindow().copy(bounds.toRect()).convertToFormat(QImage.Format_Alpha8)
    )
    assert not pixels.isNull() and any(pixels.constBits())

    window.ink({"shape": "label", "params": {"text": "录制", "nx": 0.2, "ny": 0.1}})
    assert wait_for(lambda: label_texts() == ["录制"])
    window.ink(
        {
            "shape": "label",
            "params": {"text": "暂停", "nx": 0.6, "ny": 0.1},
            "ttl_ms": 1000,
        }
    )
    assert wait_for(lambda: label_texts() == ["录制", "暂停"])
    assert wait_for(lambda: label_texts() == ["录制"])
    assert rendered(final)
    window.dismissCaption()
    assert wait_for(lambda: not window.property("hasCaption"))
    assert window.isVisible() and label_texts() == ["录制"]
    window.clearAll()
    assert wait_for(lambda: not window.isVisible() and not label_texts())

    window.caption("被打断的回答还没有全部显示出来", False, 0, "")
    window.caption("排队中的下一条也应取消", True, 0, "")
    window.clearAll()
    assert wait_for(lambda: not window.isVisible() and not live.property("message"))
    # Pending reveal callbacks must never resurrect a cancelled reply.
    assert not QSignalSpy(window.visibleChanged).wait(750)
    assert not live.property("message")

    long_reply = "这段文字应按窗口宽度自动换行，不能超出屏幕。" * 20
    window.aim(window.width() - 1, window.height() - 1)
    window.caption(long_reply, False, 0, "")
    assert wait_for(lambda: rendered(long_reply) and words.property("lineCount") > 1)
    bounds = plate.mapRectToScene(plate.boundingRect())
    screen = QRectF(0, 0, window.width(), window.height())
    assert bounds.isValid() and screen.contains(bounds)
    window.dismissCaption()
    assert wait_for(lambda: not window.isVisible())

    window.caption("临时提示", False, 800, "")
    assert wait_for(lambda: rendered("临时提示"))
    assert wait_for(lambda: not window.isVisible() and not live.property("message"))


if __name__ == "__main__":
    sys.path.insert(0, sys.argv[1])
    _exercise_overlay()
