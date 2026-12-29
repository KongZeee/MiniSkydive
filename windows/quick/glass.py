"""An HWND with a native compositor backdrop. There is no Tk ink surface or readback."""

import ctypes as ct
import logging
from ctypes import wintypes as wt

import ui_glass as native
from PySide6.QtCore import QEvent, QObject, QTimer, Slot

user = ct.WinDLL("user32")
hwnd = wt.HWND
log = logging.getLogger("quick")


class Glass(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.fx = {}
        self.scheduled = set()
        self.engine = None
        self.failed = False
        self.light = False
        self.full = True
        self.timer = QTimer(self, interval=48)
        self.timer.timeout.connect(self.refresh)
        self.roots = []

    def register(self, window):
        self.roots.append(window)
        window.installEventFilter(self)
        if window.isVisible():
            self.schedule(window)

    def apply(self, scheme):
        self.light = scheme == "light"
        self.full = scheme == "glass"
        for w in self.roots:
            if w.isVisible():
                self.remove(w)
                self.schedule(w)

    def exclude(self, w):
        # Do this on all app surfaces, including captions / the input-transparent overlay.
        user.SetWindowDisplayAffinity(hwnd(int(w.winId())), 0x11)

    def eventFilter(self, w, e):
        if e.type() in (
            QEvent.Show,
            QEvent.Move,
            QEvent.Resize,
            QEvent.WindowActivate,
            QEvent.ScreenChangeInternal,
        ):
            if e.type() == QEvent.Show:
                self.exclude(w)
            if w.isVisible() and w.objectName() in ("dock", "reply", "panel"):
                self.schedule(w)
        elif e.type() in (QEvent.Hide, QEvent.Close):
            self.remove(w)
        return False

    def schedule(self, w):
        if w in self.scheduled:
            return
        self.scheduled.add(w)
        QTimer.singleShot(0, lambda: self.sync(w))

    def sync(self, w):
        self.scheduled.discard(w)
        if self.failed or not w.isVisible() or user.IsIconic(hwnd(int(w.winId()))):
            self.remove(w)
            return
        name = w.objectName()
        if name not in ("dock", "panel", "reply"):
            return
        if not self.engine and not native._enabled():
            return
        owner = int(w.winId())
        rc = wt.RECT()
        if not user.GetWindowRect(hwnd(owner), ct.byref(rc)):
            return
        width, height = rc.right - rc.left, rc.bottom - rc.top
        if min(width, height) < 4:
            return
        dpr = w.devicePixelRatio()
        try:
            if not self.engine:
                self.engine = native._Engine()
            if w not in self.fx:
                radius = height / 2 if name == "dock" else round((22 if name == "panel" else 17) * dpr)
                layer = native._Surface(
                    self.engine, owner, radius, round(19 * dpr), refract=self.full and name == "dock"
                )
                self.fx[w] = layer
                user.SetWindowDisplayAffinity(hwnd(layer.hwnd), 0x11)
                if layer.lens:
                    layer.lens.tint("#0B1628", 0.12)
                if not self.timer.isActive() and self.full:
                    self.timer.start()
                log.info("Windows Composition attached to %s", name)
            self.fx[w].sync(rc.left, rc.top, width, height)
        except (OSError, AttributeError, ValueError, RuntimeError) as exc:
            self.remove(w)
            self.failed = True
            log.warning("Backdrop fallback %s", str(exc)[:150])

    def refresh(self):
        for w, layer in list(self.fx.items()):
            if layer.lens:
                try:
                    layer.refresh()
                except OSError:
                    self.remove(w)

    @Slot(float, float)
    def tilt(self, x, y):
        for layer in self.fx.values():
            if layer.lens:
                try:
                    layer.lens.tilt(x, y)
                    layer.refresh()
                except OSError:
                    pass

    def remove(self, w):
        layer = self.fx.pop(w, None)
        if layer:
            try:
                layer.close()
            except OSError:
                pass
        if not self.fx:
            self.timer.stop()

    def close(self):
        self.timer.stop()
        for w in self.roots:
            w.removeEventFilter(self)
            self.remove(w)
        if self.engine:
            self.engine.refs.close()
            self.engine = None
        self.failed = True
