"""Pro timeline: ruler, filmstrip video track, waveform audio track, text and
music tracks, trim handles, drag-to-reorder, zoom and a scrubbable playhead."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import Qt, Signal, QRectF, QPointF
from PySide6.QtGui import QPainter, QColor, QPen, QFont, QPainterPath, QPolygonF, QLinearGradient
from PySide6.QtWidgets import QWidget, QScrollBar, QVBoxLayout, QHBoxLayout, QSlider, QLabel

from .engine import Project, probe
from .theme import C, fmt_short

HEADER = 92        # track label column
RULER = 30
ROWS = [("T1", "Text", 24, "text_trk"), ("V1", "Video", 70, "video"),
        ("A1", "Game audio", 46, "audio"), ("M1", "Music", 26, "music")]
EDGE = 7           # px grab zone for trim handles


class TimelineCanvas(QWidget):
    playheadMoved = Signal(float)          # timeline seconds (user scrub)
    selected = Signal(int)
    editBegan = Signal()
    edited = Signal(str)                   # description, for undo
    clipActivated = Signal(int)            # double click
    viewChanged = Signal()

    def __init__(self, project: Project, assets, parent=None):
        super().__init__(parent)
        self.project = project
        self.assets = assets
        self.pps = 40.0                    # pixels per second
        self.scroll = 0.0                  # seconds at left edge
        self.playhead = 0.0
        self.sel = -1
        self._drag = None                  # dict describing active drag
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(RULER + sum(r[2] for r in ROWS) + 24)
        assets.changed.connect(self.update)

    # ---------- geometry
    def offsets(self) -> list[float]:
        o, out = 0.0, []
        for c in self.project.clips:
            out.append(o)
            o += c.length
        return out

    def seq_length(self) -> float:
        return sum(c.length for c in self.project.clips)

    def t2x(self, t: float) -> float:
        return HEADER + (t - self.scroll) * self.pps

    def x2t(self, x: float) -> float:
        return max(0.0, (x - HEADER) / self.pps + self.scroll)

    def row_rect(self, key: str) -> QRectF:
        y = RULER + 4
        for k, _, h, _ in ROWS:
            if k == key:
                return QRectF(HEADER, y, self.width() - HEADER, h)
            y += h + 2
        return QRectF()

    def clip_rect(self, i: int, offs=None) -> QRectF:
        offs = offs or self.offsets()
        r = self.row_rect("V1")
        c = self.project.clips[i]
        return QRectF(self.t2x(offs[i]), r.top(), c.length * self.pps, r.height())

    def clip_at(self, x: float, y: float):
        if not (RULER < y < self.height()):
            return None, None
        offs = self.offsets()
        for i, c in enumerate(self.project.clips):
            r = self.clip_rect(i, offs)
            if r.left() - 1 <= x <= r.right() + 1:
                if x - r.left() <= EDGE and r.width() > EDGE * 3:
                    return i, "left"
                if r.right() - x <= EDGE and r.width() > EDGE * 3:
                    return i, "right"
                return i, "body"
        return None, None

    def zoom_to_fit(self):
        L = max(self.seq_length(), 5.0)
        self.pps = max(2.0, (self.width() - HEADER - 40) / L)
        self.scroll = 0.0
        self.viewChanged.emit(); self.update()

    def set_zoom(self, pps: float, anchor_x: float | None = None):
        anchor_x = anchor_x if anchor_x is not None else self.t2x(self.playhead)
        t_anchor = self.x2t(anchor_x)
        self.pps = float(np.clip(pps, 1.5, 600))
        self.scroll = max(0.0, t_anchor - (anchor_x - HEADER) / self.pps)
        self.viewChanged.emit(); self.update()

    def set_playhead(self, t: float, follow=True):
        self.playhead = max(0.0, t)
        if follow:
            x = self.t2x(self.playhead)
            if x > self.width() - 40 or x < HEADER:
                self.scroll = max(0.0, self.playhead - (self.width() - HEADER) * 0.15 / self.pps)
                self.viewChanged.emit()
        self.update()

    # ---------- painting
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), C["bg1"])
        offs = self.offsets()

        # track backgrounds + headers
        for key, name, h, col in ROWS:
            r = self.row_rect(key)
            p.fillRect(QRectF(HEADER, r.top(), W - HEADER, r.height()), QColor(255, 255, 255, 6))
            p.fillRect(QRectF(0, r.top(), HEADER - 4, r.height()), C["bg2"])
            p.fillRect(QRectF(0, r.top(), 3, r.height()), C[col])
            p.setPen(C["text"]); f = QFont(self.font()); f.setBold(True); f.setPointSizeF(8.5); p.setFont(f)
            if h > 30:
                p.drawText(QRectF(10, r.top() + 6, 40, 16), Qt.AlignVCenter, key)
                f.setBold(False); f.setPointSizeF(7.5); p.setFont(f); p.setPen(C["muted"])
                p.drawText(QRectF(10, r.top() + 22, HEADER - 14, 16), Qt.AlignVCenter, name)
            else:
                p.drawText(QRectF(10, r.top(), 40, r.height()), Qt.AlignVCenter, key)

        p.setClipRect(QRectF(HEADER, 0, W - HEADER, H))
        self._paint_ruler(p, W)

        drag = self._drag or {}
        for i, c in enumerate(self.project.clips):
            r = self.clip_rect(i, offs)
            if r.right() < HEADER or r.left() > W:
                continue
            ghost = drag.get("mode") == "move" and drag.get("moved") and drag.get("i") == i
            self._paint_video(p, i, c, r, ghost)
            self._paint_audio(p, c, QRectF(r.left(), self.row_rect("A1").top(), r.width(),
                                           self.row_rect("A1").height()), ghost)
            if c.text.text.strip():
                tr = self.row_rect("T1")
                t0 = min(c.text.start, c.length)
                t1 = c.length if c.text.duration <= 0 else min(c.length, t0 + c.text.duration)
                rr = QRectF(r.left() + t0 * self.pps, tr.top() + 2, max(4, (t1 - t0) * self.pps), tr.height() - 4)
                self._pill(p, rr, C["text_trk"], c.text.text.strip(), i == self.sel)

        # transitions
        if self.project.transition != "None" and len(self.project.clips) > 1:
            vr = self.row_rect("V1")
            for i in range(1, len(self.project.clips)):
                x = self.t2x(offs[i])
                d = QPolygonF([QPointF(x, vr.center().y() - 9), QPointF(x + 9, vr.center().y()),
                               QPointF(x, vr.center().y() + 9), QPointF(x - 9, vr.center().y())])
                p.setPen(QPen(QColor("white"), 1.2)); p.setBrush(C["accent"])
                p.drawPolygon(d)

        # music
        if self.project.music_path and self.project.clips:
            mr = self.row_rect("M1")
            rr = QRectF(self.t2x(0), mr.top() + 2, self.seq_length() * self.pps, mr.height() - 4)
            import os
            self._pill(p, rr, C["music"], "♪  " + os.path.basename(self.project.music_path), False)

        # drag insertion marker
        if drag.get("mode") == "move" and drag.get("moved"):
            x = self.t2x(offs[drag["target"]] if drag["target"] < len(offs) else self.seq_length())
            p.setPen(QPen(C["accent"], 3)); p.drawLine(QPointF(x, RULER), QPointF(x, H))
            gx = drag["x"] - drag["grab"]
            gr = QRectF(gx, self.row_rect("V1").top() - 6, self.project.clips[drag["i"]].length * self.pps,
                        self.row_rect("V1").height())
            p.setPen(QPen(QColor("white"), 1.5)); p.setBrush(QColor(255, 70, 85, 90))
            p.drawRoundedRect(gr, 6, 6)

        # playhead
        x = self.t2x(self.playhead)
        p.setPen(QPen(C["playhead"], 1.6)); p.drawLine(QPointF(x, RULER - 8), QPointF(x, H))
        head = QPolygonF([QPointF(x - 7, 4), QPointF(x + 7, 4), QPointF(x + 7, RULER - 12),
                          QPointF(x, RULER - 4), QPointF(x - 7, RULER - 12)])
        p.setPen(Qt.NoPen); p.setBrush(C["playhead"]); p.drawPolygon(head)

        p.setClipping(False)
        if not self.project.clips:
            p.setPen(C["muted"])
            p.drawText(QRectF(HEADER, RULER, W - HEADER, H - RULER), Qt.AlignCenter,
                       "Drop clips here — use ⚡ Highlights, or mark In/Out in the Source monitor and press A")

    def _paint_ruler(self, p: QPainter, W: int):
        p.fillRect(QRectF(HEADER, 0, W - HEADER, RULER), C["bg0"])
        steps = [0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600]
        major = next((s for s in steps if s * self.pps >= 90), 600)
        minor = major / 5
        t = math.floor(self.scroll / minor) * minor
        end = self.x2t(W)
        f = QFont(self.font()); f.setPointSizeF(7.5); p.setFont(f)
        while t <= end:
            x = self.t2x(t)
            is_major = abs(t / major - round(t / major)) < 1e-6
            p.setPen(QPen(C["muted"] if is_major else C["line"], 1))
            p.drawLine(QPointF(x, RULER - (12 if is_major else 6)), QPointF(x, RULER))
            if is_major:
                p.drawText(QPointF(x + 4, 13), fmt_short(t))
            t += minor

    def _pill(self, p, r: QRectF, col: QColor, text: str, sel: bool):
        p.setPen(QPen(QColor("white"), 1.5) if sel else Qt.NoPen)
        c = QColor(col); c.setAlpha(210); p.setBrush(c)
        p.drawRoundedRect(r, 4, 4)
        p.setPen(QColor("white"))
        f = QFont(self.font()); f.setPointSizeF(7.5); f.setBold(True); p.setFont(f)
        p.drawText(r.adjusted(6, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft,
                   p.fontMetrics().elidedText(text, Qt.ElideRight, int(r.width() - 10)))

    def _paint_video(self, p: QPainter, i, c, r: QRectF, ghost: bool):
        path = QPainterPath(); path.addRoundedRect(r.adjusted(1, 1, -1, -1), 6, 6)
        p.save(); p.setClipPath(path, Qt.IntersectClip)
        p.fillRect(r, C["video"].darker(160))
        if r.width() > 20:            # filmstrip
            tile_h = r.height() - 18
            tile_w = tile_h * 16 / 9
            n = max(1, int(math.ceil(r.width() / tile_w)))
            for k in range(n):
                x = r.left() + k * tile_w
                if x > self.width() or x + tile_w < HEADER:
                    continue
                t_src = c.start + min((k + 0.5) * tile_w / self.pps, c.length) * c.speed
                pm = self.assets.thumb(c.path, min(t_src, c.end - 0.1), 160)
                if pm and not pm.isNull():
                    p.drawPixmap(QRectF(x, r.top() + 18, tile_w, tile_h), pm, QRectF(pm.rect()))
        bar = QRectF(r.left(), r.top(), r.width(), 18)
        p.fillRect(bar, QColor(C["video"]).darker(110) if i != self.sel else C["accent"])
        p.setPen(QColor("white")); f = QFont(self.font()); f.setPointSizeF(7.5); f.setBold(True); p.setFont(f)
        tags = []
        if c.speed != 1: tags.append(f"{c.speed:g}×")
        if c.color != "None": tags.append(c.color)
        if c.zoom > 1.001: tags.append(f"zoom {c.zoom:.1f}")
        name = (c.label or f"Clip {i + 1}") + ("  ·  " + " · ".join(tags) if tags else "")
        p.drawText(bar.adjusted(7, 0, -6, 0), Qt.AlignVCenter,
                   p.fontMetrics().elidedText(name, Qt.ElideRight, int(bar.width() - 12)))
        # fades
        for d, left in ((c.fade_in, True), (c.fade_out, False)):
            if d > 0:
                w = d * self.pps
                tri = QPolygonF([QPointF(r.left(), r.top() + 18), QPointF(r.left() + w, r.top() + 18),
                                 QPointF(r.left(), r.bottom())] if left else
                                [QPointF(r.right(), r.top() + 18), QPointF(r.right() - w, r.top() + 18),
                                 QPointF(r.right(), r.bottom())])
                p.setPen(Qt.NoPen); p.setBrush(QColor(0, 0, 0, 120)); p.drawPolygon(tri)
        if ghost:
            p.fillRect(r, QColor(14, 15, 19, 170))
        p.restore()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("white") if i == self.sel else QColor(255, 255, 255, 40), 2 if i == self.sel else 1))
        p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 6, 6)
        if i == self.sel:   # trim handles
            p.setPen(Qt.NoPen); p.setBrush(QColor("white"))
            p.drawRoundedRect(QRectF(r.left() + 1, r.top() + 22, 4, r.height() - 30), 2, 2)
            p.drawRoundedRect(QRectF(r.right() - 5, r.top() + 22, 4, r.height() - 30), 2, 2)

    def _paint_audio(self, p: QPainter, c, r: QRectF, ghost: bool):
        path = QPainterPath(); path.addRoundedRect(r.adjusted(1, 1, -1, -1), 5, 5)
        p.save(); p.setClipPath(path, Qt.IntersectClip)
        base = QColor(C["audio"]).darker(250 if not c.mute else 400)
        p.fillRect(r, base)
        wf = None if c.mute else self.assets.wave(c.path)
        if wf is not None and len(wf) and r.width() > 2:
            x0 = max(r.left(), HEADER); x1 = min(r.right(), self.width())
            npx = int(x1 - x0)
            if npx > 1:
                ts = c.start + ((np.arange(npx) + (x0 - r.left())) / self.pps) * c.speed
                idx = np.clip((ts * 50).astype(int), 0, len(wf) - 1)
                step = max(1, int(c.speed * 50 / self.pps))
                if step > 1:
                    vals = np.array([wf[k:k + step].max() if k < len(wf) else 0 for k in idx])
                else:
                    vals = wf[idx]
                vals = np.clip(vals * min(c.volume, 2.0), 0, 1)
                mid, amp = r.center().y(), r.height() / 2 - 3
                poly = QPolygonF([QPointF(x0 + k, mid - v * amp) for k, v in enumerate(vals)] +
                                 [QPointF(x0 + k, mid + v * amp) for k, v in reversed(list(enumerate(vals)))])
                g = QLinearGradient(0, r.top(), 0, r.bottom())
                g.setColorAt(0, QColor("#63E6BE")); g.setColorAt(0.5, C["audio"]); g.setColorAt(1, QColor("#63E6BE"))
                p.setPen(Qt.NoPen); p.setBrush(g); p.drawPolygon(poly)
        if c.mute:
            p.setPen(C["muted"]); p.drawText(r, Qt.AlignCenter, "muted")
        if ghost:
            p.fillRect(r, QColor(14, 15, 19, 170))
        p.restore()

    # ---------- interaction
    def mousePressEvent(self, e):
        x, y = e.position().x(), e.position().y()
        if x < HEADER:
            return
        if y < RULER or e.button() == Qt.MiddleButton:
            self._drag = {"mode": "scrub"}
            self._scrub(x)
            return
        i, part = self.clip_at(x, y)
        if i is None:
            self._drag = {"mode": "scrub"}
            self._scrub(x)
            return
        self.sel = i
        self.selected.emit(i)
        c = self.project.clips[i]
        if part in ("left", "right"):
            self._drag = {"mode": part, "i": i, "x0": x, "start": c.start, "end": c.end, "began": False}
        else:
            r = self.clip_rect(i)
            self._drag = {"mode": "move", "i": i, "x0": x, "x": x, "grab": x - r.left(),
                          "moved": False, "target": i}
        self.update()

    def mouseMoveEvent(self, e):
        x, y = e.position().x(), e.position().y()
        d = self._drag
        if not d:
            i, part = self.clip_at(x, y)
            self.setCursor(Qt.SizeHorCursor if part in ("left", "right") else
                           Qt.OpenHandCursor if part == "body" else Qt.ArrowCursor)
            return
        if d["mode"] == "scrub":
            self._scrub(x)
        elif d["mode"] in ("left", "right"):
            c = self.project.clips[d["i"]]
            if not d["began"]:
                self.editBegan.emit(); d["began"] = True
            dt = (x - d["x0"]) / self.pps * c.speed
            dur = probe(c.path).duration
            if d["mode"] == "left":
                c.start = float(np.clip(d["start"] + dt, 0, c.end - 0.2))
            else:
                c.end = float(np.clip(d["end"] + dt, c.start + 0.2, dur))
            self.selected.emit(d["i"])
            self.update()
        elif d["mode"] == "move":
            d["x"] = x
            if abs(x - d["x0"]) > 6:
                d["moved"] = True
                self.setCursor(Qt.ClosedHandCursor)
            t = self.x2t(x)
            offs = self.offsets() + [self.seq_length()]
            mids = [(offs[k] + offs[k + 1]) / 2 for k in range(len(self.project.clips))]
            d["target"] = sum(1 for m in mids if t > m)
            self.update()

    def mouseReleaseEvent(self, e):
        d, self._drag = self._drag, None
        self.setCursor(Qt.ArrowCursor)
        if not d:
            return
        if d["mode"] in ("left", "right") and d["began"]:
            self.edited.emit("Trim clip")
        elif d["mode"] == "move" and d["moved"]:
            i, tgt = d["i"], d["target"]
            if tgt not in (i, i + 1):
                clips = self.project.clips
                c = clips.pop(i)
                tgt = tgt - 1 if tgt > i else tgt
                clips.insert(tgt, c)
                self.sel = tgt
                self.selected.emit(tgt)
                self.edited.emit("Move clip")
        self.update()

    def mouseDoubleClickEvent(self, e):
        i, _ = self.clip_at(e.position().x(), e.position().y())
        if i is not None:
            self.clipActivated.emit(i)

    def _scrub(self, x):
        self.playhead = min(self.x2t(x), max(self.seq_length(), 0))
        self.playheadMoved.emit(self.playhead)
        self.update()

    def wheelEvent(self, e):
        dy = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.ControlModifier:
            self.set_zoom(self.pps * (1.18 if dy > 0 else 1 / 1.18), e.position().x())
        else:
            self.scroll = max(0.0, self.scroll - dy / 120 * 60 / self.pps)
            self.viewChanged.emit(); self.update()


class Timeline(QWidget):
    """Canvas + scrollbar + zoom controls."""

    def __init__(self, project, assets, parent=None):
        super().__init__(parent)
        self.canvas = TimelineCanvas(project, assets, self)
        self.bar = QScrollBar(Qt.Horizontal)
        self.zoom = QSlider(Qt.Horizontal); self.zoom.setRange(0, 1000); self.zoom.setFixedWidth(160)
        self.info = QLabel(); self.info.setObjectName("muted")
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(4)
        lay.addWidget(self.canvas, 1)
        bot = QHBoxLayout(); bot.setContentsMargins(8, 0, 8, 4)
        bot.addWidget(self.info); bot.addWidget(self.bar, 1)
        z = QLabel("🔍"); bot.addWidget(z); bot.addWidget(self.zoom)
        lay.addLayout(bot)
        self.bar.valueChanged.connect(self._bar_moved)
        self.zoom.valueChanged.connect(self._zoom_moved)
        self.canvas.viewChanged.connect(self._sync)
        self._syncing = False

    def _sync(self):
        self._syncing = True
        c = self.canvas
        L = max(c.seq_length() + 10, (c.width() - HEADER) / c.pps)
        page = (c.width() - HEADER) / c.pps
        self.bar.setRange(0, int(max(0, L - page) * 10)); self.bar.setPageStep(int(page * 10))
        self.bar.setValue(int(c.scroll * 10))
        self.zoom.setValue(int(math.log(c.pps / 1.5) / math.log(400) * 1000))
        self._syncing = False

    def _bar_moved(self, v):
        if not self._syncing:
            self.canvas.scroll = v / 10; self.canvas.update()

    def _zoom_moved(self, v):
        if not self._syncing:
            self.canvas.set_zoom(1.5 * 400 ** (v / 1000))

    def resizeEvent(self, e):
        super().resizeEvent(e); self._sync()
