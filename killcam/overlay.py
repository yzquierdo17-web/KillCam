"""What is being captured: an on-screen REC badge (excluded from the recording) and live preview frames."""
from __future__ import annotations

from PySide6.QtCore import Qt, QRect, QTimer
from PySide6.QtGui import QGuiApplication, QPainter, QColor, QFont, QPixmap
from PySide6.QtWidgets import QWidget

from . import engine

WDA_EXCLUDEFROMCAPTURE = 0x11          # Windows 10 2004+: window is invisible to screen capture


def screen_for(monitor_rect):
    """The QScreen that shows a monitor given in physical pixels (x, y, w, h)."""
    screens = QGuiApplication.screens()
    if not monitor_rect:
        return QGuiApplication.primaryScreen()
    x, y, w, h = monitor_rect
    best, dist = None, 1e18
    for s in screens:
        g, r = s.geometry(), s.devicePixelRatio()
        d = abs(g.x() * r - x) + abs(g.y() * r - y) + abs(g.width() * r - w) + abs(g.height() * r - h)
        d2 = abs(g.x() - x) + abs(g.y() - y) + abs(g.width() * r - w) + abs(g.height() * r - h)
        d = min(d, d2)
        if d < dist:
            best, dist = s, d
    return best or QGuiApplication.primaryScreen()


def grab_preview(monitor_rect, crop=None, width: int = 480) -> QPixmap | None:
    """A small snapshot of what the recorder sees (that monitor, cropped to the game window if windowed)."""
    s = screen_for(monitor_rect)
    if s is None:
        return None
    pm = s.grabWindow(0)
    if pm.isNull():
        return None
    if crop and monitor_rect:
        mw, mh = monitor_rect[2], monitor_rect[3]
        x, y, w, h = crop
        sx, sy = pm.width() / max(mw, 1), pm.height() / max(mh, 1)
        pm = pm.copy(QRect(int(x * sx), int(y * sy), int(w * sx), int(h * sy)))
    return pm.scaledToWidth(width, Qt.SmoothTransformation)


class RecBadge(QWidget):
    """Small always-on-top 'REC 12:34' badge on the game's monitor. Clicks pass through it and it is
    excluded from screen capture, so it never shows up in your videos."""

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.text, self.kind = "", "rec"
        self.resize(150, 34)
        self._blink = True
        self._t = QTimer(self, interval=600, timeout=self._tick)
        self._flash = QTimer(self, singleShot=True, timeout=self._end_flash)
        self._flashing = False
        self._excluded = False

    def _exclude(self):
        if self._excluded or not engine.IS_WIN:
            return
        try:
            import ctypes
            ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), WDA_EXCLUDEFROMCAPTURE)
            self._excluded = True
        except Exception:
            pass

    def place(self, monitor_rect):
        s = screen_for(monitor_rect)
        if s:
            g = s.geometry()
            self.move(g.right() - self.width() - 24, g.top() + 24)

    def show_rec(self, elapsed: float, monitor_rect=None):
        if self._flashing:
            return
        e = int(elapsed)
        self.text = f"REC  {e // 3600}:{e % 3600 // 60:02d}:{e % 60:02d}" if e >= 3600 else f"REC  {e // 60:02d}:{e % 60:02d}"
        self.kind = "rec"
        self._show(monitor_rect)

    def flash(self, text: str, monitor_rect=None, ms: int = 2200):
        self.text, self.kind = text, "ok"
        self._flashing = True
        self._show(monitor_rect)
        self._flash.start(ms)

    def _end_flash(self):
        self._flashing = False
        self.hide()

    def _show(self, monitor_rect):
        fm = self.fontMetrics()
        self.resize(max(120, fm.horizontalAdvance(self.text) + 60), 34)
        if not self.isVisible():
            self.place(monitor_rect)
            self.show()
            self._exclude()
            self._t.start()
        self.update()

    def stop(self):
        if not self._flashing:
            self.hide()
        self._t.stop()

    def _tick(self):
        self._blink = not self._blink
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(12, 13, 18, 200)); p.setPen(Qt.NoPen)
        p.drawRoundedRect(self.rect(), 17, 17)
        dot = QColor("#FF4655") if self.kind == "rec" else QColor("#51CF66")
        if self.kind != "rec" or self._blink:
            p.setBrush(dot); p.drawEllipse(14, 11, 12, 12)
        f = QFont("Segoe UI", 10); f.setBold(True); p.setFont(f)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(self.rect().adjusted(34, 0, -12, 0), Qt.AlignVCenter | Qt.AlignLeft, self.text)
