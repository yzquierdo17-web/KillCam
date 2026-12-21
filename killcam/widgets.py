"""Reusable polished widgets: toasts, section headers, chips, colour buttons, labelled sliders."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QPropertyAnimation, QEasingCurve, Signal, QPoint, QThread
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QWidget, QLabel, QHBoxLayout, QVBoxLayout, QPushButton, QGraphicsOpacityEffect,
                               QSlider, QColorDialog, QButtonGroup, QFrame, QSizePolicy, QToolButton)

from . import icons
from .theme import ACCENT, MUTED, BG2, LINE


class Worker(QThread):
    progress = Signal(float, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn, self.cancel = fn, False

    def run(self):
        try:
            self.done.emit(self.fn(self))
        except Exception as e:  # noqa
            self.failed.emit(str(e))


def section(text: str) -> QLabel:
    l = QLabel(text.upper()); l.setObjectName("section"); return l


def muted(text: str, wrap=True) -> QLabel:
    l = QLabel(text); l.setObjectName("muted"); l.setWordWrap(wrap); return l


def hline() -> QFrame:
    f = QFrame(); f.setFixedHeight(1); f.setStyleSheet(f"background:{LINE};"); return f


def icon_button(name: str, tip: str, fn=None, checkable=False, size=18, obj="ghost") -> QToolButton:
    from PySide6.QtCore import QSize
    b = QToolButton(); b.setObjectName(obj); b.setIcon(icons.icon(name, active="#FFFFFF"))
    b.setIconSize(QSize(size, size))
    b.setToolTip(tip); b.setCheckable(checkable); b.setCursor(Qt.PointingHandCursor)
    if fn:
        b.clicked.connect(fn)
    return b


def text_button(text: str, icon_name: str | None = None, fn=None, obj: str | None = None) -> QPushButton:
    b = QPushButton(text)
    if icon_name:
        b.setIcon(icons.icon(icon_name, "#FFFFFF" if obj == "accent" else "#E8E9EF"))
    if obj:
        b.setObjectName(obj)
    b.setCursor(Qt.PointingHandCursor)
    if fn:
        b.clicked.connect(fn)
    return b


class Chips(QWidget):
    """Segmented single-choice chips."""
    changed = Signal(object)

    def __init__(self, options: list[tuple[str, object]], value=None):
        super().__init__()
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(6)
        self.group = QButtonGroup(self); self.group.setExclusive(True)
        self.values = {}
        for label, v in options:
            b = QPushButton(label); b.setObjectName("chip"); b.setCheckable(True); b.setCursor(Qt.PointingHandCursor)
            self.group.addButton(b); lay.addWidget(b); self.values[b] = v
            if v == value:
                b.setChecked(True)
        lay.addStretch()
        self.group.buttonClicked.connect(lambda b: self.changed.emit(self.values[b]))

    def value(self):
        b = self.group.checkedButton()
        return self.values.get(b) if b else None

    def set_value(self, v):
        for b, x in self.values.items():
            if x == v:
                b.setChecked(True)


class ColorButton(QPushButton):
    changed = Signal(str)

    def __init__(self, color="#FFFFFF", title="Colour"):
        super().__init__()
        self.title = title
        self.setFixedSize(30, 24); self.setCursor(Qt.PointingHandCursor)
        self.set_color(color)
        self.clicked.connect(self._pick)

    def set_color(self, c):
        self.color = c
        self.setStyleSheet(f"background:{c}; border:2px solid #3A3D4A; border-radius:6px; padding:0;")

    def _pick(self):
        c = QColorDialog.getColor(QColor(self.color), self, self.title)
        if c.isValid():
            self.set_color(c.name().upper()); self.changed.emit(self.color)


class SliderRow(QWidget):
    """Slider with a live value label; works in float units."""
    valueChanged = Signal(float)

    def __init__(self, lo: float, hi: float, step: float, value: float, fmt="{:.2f}"):
        super().__init__()
        self.lo, self.step, self.fmt = lo, step, fmt
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        self.s = QSlider(Qt.Horizontal); self.s.setRange(0, int(round((hi - lo) / step)))
        self.l = QLabel(); self.l.setFixedWidth(48); self.l.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.l.setObjectName("muted")
        lay.addWidget(self.s, 1); lay.addWidget(self.l)
        self.s.valueChanged.connect(self._ch)
        self.setValue(value)

    def _ch(self, v):
        x = self.lo + v * self.step
        self.l.setText(self.fmt.format(x)); self.valueChanged.emit(x)

    def value(self) -> float:
        return self.lo + self.s.value() * self.step

    def setValue(self, x: float):
        self.s.blockSignals(True); self.s.setValue(int(round((x - self.lo) / self.step))); self.s.blockSignals(False)
        self.l.setText(self.fmt.format(self.value()))


class Toast(QWidget):
    """Slide-in notification in the window's bottom-right corner."""
    COLORS = {"info": "#4DABF7", "ok": "#51CF66", "warn": "#FFC84A", "error": ACCENT, "ai": "#B197FC"}
    ICONS = {"info": "info", "ok": "check", "warn": "warn", "error": "warn", "ai": "sparkles"}

    def __init__(self, parent: QWidget, text: str, kind: str = "info", ms: int = 3500):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)
        col = self.COLORS.get(kind, "#4DABF7")
        self.setStyleSheet(f"Toast {{ background:#1F2129; border:1px solid #33363F; border-left:4px solid {col};"
                           f" border-radius:10px; }}")
        lay = QHBoxLayout(self); lay.setContentsMargins(12, 10, 14, 10); lay.setSpacing(10)
        ic = QLabel(); ic.setPixmap(icons.pixmap(self.ICONS.get(kind, "info"), 18, col)); lay.addWidget(ic)
        lb = QLabel(text); lb.setWordWrap(True); lb.setMaximumWidth(360); lay.addWidget(lb)
        self.adjustSize()
        self.eff = QGraphicsOpacityEffect(self); self.setGraphicsEffect(self.eff)
        self.anim = QPropertyAnimation(self.eff, b"opacity", self); self.anim.setDuration(220)
        self.anim.setStartValue(0.0); self.anim.setEndValue(1.0); self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.show(); self.raise_(); self.anim.start()
        QTimer.singleShot(ms, self._fade)

    def _fade(self):
        self.anim.setDirection(QPropertyAnimation.Backward)
        self.anim.finished.connect(self._gone)
        self.anim.start()

    def _gone(self):
        host = self.parentWidget()
        self.deleteLater()
        if host and hasattr(host, "_toasts"):
            host._toasts = [t for t in host._toasts if t is not self]
            QTimer.singleShot(0, getattr(host, "_layout_toasts", lambda: None))


class ToastHost:
    """Mixin for QMainWindow: self.toast(text, kind)."""

    def toast(self, text: str, kind: str = "info", ms: int = 3500):
        if not hasattr(self, "_toasts"):
            self._toasts = []
        t = Toast(self, text, kind, ms)
        self._toasts.append(t)
        self._layout_toasts()

    def _layout_toasts(self):
        y = self.height() - 40
        for t in reversed(getattr(self, "_toasts", [])):
            try:
                t.adjustSize()
                y -= t.height() + 8
                t.move(self.width() - t.width() - 24, y)
            except RuntimeError:
                pass
