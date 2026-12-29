"""Windows Composition behind Qt Quick. No Tk pixel readback in this client."""

import ctypes as ct
import logging
from ctypes import wintypes as wt

import ui_glass as native
import ui_i18n
import ui_theme as theme
from PIL import Image
from PySide6.QtCore import QEvent, QObject, QTimer, Slot
from PySide6.QtGui import QImage
from PySide6.QtQuick import QQuickImageProvider

user = ct.WinDLL("user32")
hwnd = wt.HWND
log = logging.getLogger("quick")


class QtForeground:
    """The transparent QQuickWindow already provides the foreground plane.

    The original compositor enables five-sample frost whenever it has an ink
    plane. Qt owns its geometry and lifetime, so no extra HWND or blit is needed.
    """

    def __init__(self, owner):
        self.hwnd = owner

    def sync(self, x, y, w, h):
        pass

    def close(self):
        pass


class RimProvider(QQuickImageProvider):
    """Create reusable material and ink textures at the window pixel density."""

    def __init__(self):
        super().__init__(QQuickImageProvider.Image)

    def requestImage(self, name, size, requested_size):
        kind, sw, sh, sdpr = name.split("/")
        scale = float(sdpr)
        if kind in ("label", "icon"):
            rim = self.ink(kind, sw, sh, scale)
        else:
            w, h = max(1, round(float(sw) * scale)), max(1, round(float(sh) * scale))
            rim = self.material(kind, w, h, scale)
        w, h = rim.size
        # Preserve the original glyph coverage and tight contact shadow.
        rim.putalpha(native._ink_alpha(rim))
        size.setWidth(w)
        size.setHeight(h)
        return QImage(rim.tobytes(), w, h, 4 * w, QImage.Format_RGBA8888_Premultiplied).copy()

    @staticmethod
    def ink(kind, key, lang, scale):
        # Only static, translated UI strings enter the image cache. User text
        # continues to live in a native Qt Quick text input, including IME.
        palette = theme.PALETTES["glass"]
        if kind == "icon":
            item = theme.render_icon(key, round(17 * scale), palette["secondary"])
        else:
            status = key.startswith("st_")
            text = ui_i18n.tr(lang, key)
            px = (12 if text.isascii() else 13) if status else 15
            color = {
                "st_paused": "secondary",
                "st_hearing": "cyan_text",
                "st_listening": "emerald",
                "st_working": "action",
                "st_connecting": "amber",
            }.get(key, "muted")
            item = theme.typography(
                text, round(px * scale), palette[color], bold=status, appearance="glass"
            )
        pad = round(4 * scale)
        result = Image.new("RGBA", (item.width + 2 * pad, item.height + 2 * pad), "#000000")
        result.alpha_composite(item, (pad, pad))
        return result

    @staticmethod
    def material(kind, w, h, scale):
        hot = kind == "focus"
        palette = theme.PALETTES["glass"]
        if kind in ("top", "bottom"):
            # Make the two Gaussian light pools once and translate them in QML.

            tile = Image.new("RGBA", (w, h * 3), "#000000")
            if kind == "top":
                rim = theme.reflection(tile, w / 2, scale, amount=1 / 0.19).crop((0, 0, w, h))
            else:
                rim = theme.reflection(tile, w / 2 + 32 * scale, scale, amount=1 / 0.12).crop(
                    (0, h * 2, w, h * 3)
                )
        else:
            rim = theme.glass(
                w,
                h,
                h / 2,
                palette["bar_bg"],
                scale=scale,
                strength=(1.36 if hot else 1.1) * 0.42,
                tint=palette["sky"] if hot else None,
            )
        return rim


class Glass(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.fx = {}
        self.scheduled = set()
        self.engine = None
        self.failed = False
        self.light = False
        self.full = True
        self.timer = QTimer(self, interval=32)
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
                    self.engine,
                    owner,
                    radius,
                    round((24 if name == "dock" else 22) * dpr),
                    refract=self.full and name in ("dock", "reply"),
                )
                self.fx[w] = layer
                user.SetWindowDisplayAffinity(hwnd(layer.hwnd), 0x11)
                if self.full:
                    layer.ink = QtForeground(owner)
                if layer.lens:
                    layer.lens.tint(theme.PALETTES["glass"]["bar_bg"], 0.055)
                if not self.timer.isActive() and self.full:
                    self.timer.start()
                log.info("Windows Composition attached to %s", name)
            layer = self.fx[w]
            layer.sync(rc.left, rc.top, width, height)
            if w.property("clearMaterial") != layer.frost_enabled:
                w.setProperty("clearMaterial", layer.frost_enabled)
        except (OSError, AttributeError, ValueError, RuntimeError) as exc:
            self.remove(w)
            self.failed = True
            log.warning("Backdrop fallback %s", str(exc)[:150])

    def refresh(self):
        for w, layer in list(self.fx.items()):
            if layer.lens or layer.frost_enabled:
                try:
                    layer.refresh()
                except OSError:
                    self.remove(w)

    @Slot(float, float)
    def tilt(self, x, y):
        for w, layer in self.fx.items():
            if w.objectName() == "dock" and layer.lens:
                try:
                    scale = w.devicePixelRatio()
                    layer.lens.tilt(x * scale, y * scale)
                    layer.refresh()
                except OSError:
                    pass

    def remove(self, w):
        layer = self.fx.pop(w, None)
        if layer:
            if w.property("clearMaterial"):
                w.setProperty("clearMaterial", False)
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
