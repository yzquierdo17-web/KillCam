"""Pro timeline: text, video (filmstrip + keyframes + slow-mo zones), overlays, game audio
(waveform), music (beat grid) and caption tracks. Trim handles, drag-to-reorder, snapping, zoom."""
from __future__ import annotations

import math
import os

import numpy as np
from PySide6.QtCore import Qt, Signal, QRectF, QPointF
from PySide6.QtGui import QPainter, QColor, QPen, QFont, QPainterPath, QPolygonF, QLinearGradient
from PySide6.QtWidgets import QWidget, QScrollBar, QVBoxLayout, QHBoxLayout, QSlider

from .engine import Project, probe
from .theme import C, fmt_short

HEADER = 96
RULER = 30
ROWS = [("T1", "Titles", 22, "text_trk"), ("V1", "Video", 72, "video"), ("O1", "Overlays", 24, "overlay"),
        ("A1", "Game audio", 42, "audio"), ("M1", "Music", 28, "music"), ("C1", "Captions", 22, "caption")]
EDGE = 7
SNAP_PX = 9


class TimelineCanvas(QWidget):
    playheadMoved = Signal(float)
    selected = Signal(int)
    overlaySelected = Signal(int)
    editBegan = Signal()
    edited = Signal(str)
    clipActivated = Signal(int)
    contextRequested = Signal(int, object)
    viewChanged = Signal()

    def __init__(self, project: Project, assets, parent=None):
        super().__init__(parent)
        self.project = project
        self.assets = assets
        self.pps = 40.0
        self.scroll = 0.0
        self.playhead = 0.0
        self.sel = -1
        self.ov_sel = -1
        self.snap = True
        self.beats: list[float] = []
        self._drag = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(RULER + sum(r[2] for r in ROWS) + 2 * len(ROWS) + 8)
        assets.changed.connect(self.update)

    # ---------- geometry
    def offsets(self) -> list[float]:
        o, out = 0.0, []
        for c in self.project.clips:
            out.append(o); o += c.length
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

    def row_at(self, y: float):
        for k, *_ in ROWS:
            r = self.row_rect(k)
            if r.top() <= y <= r.bottom():
                return k
        return None

    def clip_rect(self, i: int, offs=None) -> QRectF:
        offs = offs or self.offsets()
        r = self.row_rect("V1")
        return QRectF(self.t2x(offs[i]), r.top(), self.project.clips[i].length * self.pps, r.height())

    def ov_rect(self, j: int) -> QRectF:
        o = self.project.overlays[j]
        r = self.row_rect("O1")
        return QRectF(self.t2x(o.start), r.top() + 2, max(6, (o.end - o.start) * self.pps), r.height() - 4)

    def _edge_hit(self, r: QRectF, x: float):
        if x - r.left() <= EDGE and r.width() > EDGE * 3:
            return "left"
        if r.right() - x <= EDGE and r.width() > EDGE * 3:
            return "right"
        return "body"

    def hit(self, x: float, y: float):
        row = self.row_at(y)
        if row == "O1":
            for j in range(len(self.project.overlays)):
                r = self.ov_rect(j)
                if r.left() - 1 <= x <= r.right() + 1:
                    return "ov", j, self._edge_hit(r, x)
            return None, None, None
        if row in ("V1", "A1", "T1"):
            offs = self.offsets()
            for i in range(len(self.project.clips)):
                r = self.clip_rect(i, offs)
                if r.left() - 1 <= x <= r.right() + 1:
                    return "clip", i, (self._edge_hit(r, x) if row == "V1" else "body")
        return None, None, None

    def snap_points(self) -> list[float]:
        pts = self.offsets() + [self.seq_length(), self.playhead] + self.beats
        for o in self.project.overlays:
            pts += [o.start, o.end]
        return pts

    def snapped(self, t: float, exclude=()) -> float:
        if not self.snap:
            return t
        best, bd = t, SNAP_PX / self.pps
        for p in self.snap_points():
            if any(abs(p - e) < 1e-6 for e in exclude):
                continue
            if abs(p - t) < bd:
                best, bd = p, abs(p - t)
        return best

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
    def _font(self, size=7.5, bold=False):
        f = QFont(self.font()); f.setPointSizeF(size); f.setBold(bold); return f

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), C["bg1"])
        offs = self.offsets()

        for key, name, h, col in ROWS:
            r = self.row_rect(key)
            p.fillRect(QRectF(HEADER, r.top(), W - HEADER, r.height()), QColor(255, 255, 255, 5))
            hr = QRectF(6, r.top(), HEADER - 12, r.height())
            p.setPen(Qt.NoPen); p.setBrush(C["bg2"]); p.drawRoundedRect(hr, 6, 6)
            p.setBrush(C[col]); p.drawRoundedRect(QRectF(6, r.top() + 4, 3, r.height() - 8), 1.5, 1.5)
            p.setPen(C["text"]); p.setFont(self._font(8, True))
            if h > 34:
                p.drawText(QRectF(16, r.top() + 6, 40, 16), Qt.AlignVCenter, key)
                p.setFont(self._font(7.5)); p.setPen(C["muted"])
                p.drawText(QRectF(16, r.top() + 22, HEADER - 24, 16), Qt.AlignVCenter, name)
            else:
                p.drawText(QRectF(16, r.top(), 26, r.height()), Qt.AlignVCenter, key)
                p.setFont(self._font(7)); p.setPen(C["muted"])
                p.drawText(QRectF(40, r.top(), HEADER - 48, r.height()), Qt.AlignVCenter, name)

        p.setClipRect(QRectF(HEADER, 0, W - HEADER, H))
        self._paint_ruler(p, W)
        drag = self._drag or {}

        for i, c in enumerate(self.project.clips):
            r = self.clip_rect(i, offs)
            if r.right() < HEADER or r.left() > W:
                continue
            ghost = drag.get("mode") == "move" and drag.get("moved") and drag.get("i") == i
            self._paint_video(p, i, c, r, ghost)
            ar = self.row_rect("A1")
            self._paint_audio(p, c, QRectF(r.left(), ar.top(), r.width(), ar.height()), ghost)
            if c.text.text.strip():
                tr = self.row_rect("T1")
                t0 = min(c.text.start, c.length)
                t1 = c.length if c.text.duration <= 0 else min(c.length, t0 + c.text.duration)
                rr = QRectF(r.left() + t0 * self.pps, tr.top() + 2, max(4, (t1 - t0) * self.pps), tr.height() - 4)
                self._pill(p, rr, C["text_trk"], "T  " + c.text.text.strip(), i == self.sel)

        if self.project.transition != "None" and len(self.project.clips) > 1:
            vr = self.row_rect("V1")
            for i in range(1, len(self.project.clips)):
                x, cy = self.t2x(offs[i]), vr.top() + 9
                d = QPolygonF([QPointF(x, cy - 7), QPointF(x + 7, cy), QPointF(x, cy + 7), QPointF(x - 7, cy)])
                p.setPen(QPen(QColor("white"), 1.2)); p.setBrush(C["accent"]); p.drawPolygon(d)

        for j, o in enumerate(self.project.overlays):
            self._pill(p, self.ov_rect(j), C["overlay"],
                       ("▣  " if o.is_video else "◈  ") + (o.name or os.path.basename(o.path)), j == self.ov_sel)

        mr = self.row_rect("M1")
        if self.project.music_path and self.project.clips:
            rr = QRectF(self.t2x(0), mr.top() + 2, self.seq_length() * self.pps, mr.height() - 4)
            self._pill(p, rr, C["music"], "♪  " + os.path.basename(self.project.music_path), False)
            p.setPen(QPen(QColor(255, 255, 255, 150), 1.2))
            for k, b in enumerate(self.beats):
                x = self.t2x(b)
                if HEADER <= x <= W and rr.left() <= x <= rr.right():
                    h = 9 if k % 4 == 0 else 5
                    p.drawLine(QPointF(x, mr.bottom() - 3 - h), QPointF(x, mr.bottom() - 3))

        if self.project.captions.enabled and self.project.transcripts:
            cr = self.row_rect("C1")
            for ls, le, words in self.project.caption_lines(offs):
                rr = QRectF(self.t2x(ls), cr.top() + 2, max(3, (le - ls) * self.pps - 1), cr.height() - 4)
                if rr.right() < HEADER or rr.left() > W:
                    continue
                self._pill(p, rr, C["caption"], " ".join(w[2] for w in words), False, small=True)

        if drag.get("mode") == "move" and drag.get("moved"):
            x = self.t2x(offs[drag["target"]] if drag["target"] < len(offs) else self.seq_length())
            p.setPen(QPen(C["accent"], 3)); p.drawLine(QPointF(x, RULER), QPointF(x, H))
            gx = drag["x"] - drag["grab"]
            gr = QRectF(gx, self.row_rect("V1").top() - 6, self.project.clips[drag["i"]].length * self.pps,
                        self.row_rect("V1").height())
            p.setPen(QPen(QColor("white"), 1.5)); p.setBrush(QColor(255, 70, 85, 90))
            p.drawRoundedRect(gr, 6, 6)
        if drag.get("snap_x") is not None:
            p.setPen(QPen(C["gold"], 1, Qt.DashLine))
            p.drawLine(QPointF(drag["snap_x"], RULER), QPointF(drag["snap_x"], H))

        x = self.t2x(self.playhead)
        p.setPen(QPen(C["playhead"], 1.6)); p.drawLine(QPointF(x, RULER - 8), QPointF(x, H))
        head = QPolygonF([QPointF(x - 7, 4), QPointF(x + 7, 4), QPointF(x + 7, RULER - 12),
                          QPointF(x, RULER - 4), QPointF(x - 7, RULER - 12)])
        p.setPen(Qt.NoPen); p.setBrush(C["playhead"]); p.drawPolygon(head)

        p.setClipping(False)
        if not self.project.clips:
            p.setPen(C["muted"]); p.setFont(self._font(9.5))
            p.drawText(QRectF(HEADER, RULER, W - HEADER, H - RULER), Qt.AlignCenter,
                       "Your timeline is empty\nUse  ✨ AI Director,  ⚡ Highlights,  or mark In/Out in the Source monitor and press A")

    def _paint_ruler(self, p: QPainter, W: int):
        p.fillRect(QRectF(HEADER, 0, W - HEADER, RULER), C["bg0"])
        steps = [0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600]
        major = next((s for s in steps if s * self.pps >= 90), 600)
        minor = major / 5
        t = math.floor(self.scroll / minor) * minor
        end = self.x2t(W)
        p.setFont(self._font(7.5))
        while t <= end:
            x = self.t2x(t)
            is_major = abs(t / major - round(t / major)) < 1e-6
            p.setPen(QPen(C["muted"] if is_major else C["line"], 1))
            p.drawLine(QPointF(x, RULER - (12 if is_major else 6)), QPointF(x, RULER))
            if is_major:
                p.drawText(QPointF(x + 4, 13), fmt_short(t))
            t += minor

    def _pill(self, p, r: QRectF, col: QColor, text: str, sel: bool, small=False):
        p.setPen(QPen(QColor("white"), 1.5) if sel else Qt.NoPen)
        c = QColor(col); c.setAlpha(215); p.setBrush(c)
        p.drawRoundedRect(r, 5, 5)
        if r.width() > 14:
            p.setPen(QColor("white")); p.setFont(self._font(7 if small else 7.5, True))
            p.drawText(r.adjusted(6, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft,
                       p.fontMetrics().elidedText(text, Qt.ElideRight, int(r.width() - 10)))

    def _paint_video(self, p: QPainter, i, c, r: QRectF, ghost: bool):
        path = QPainterPath(); path.addRoundedRect(r.adjusted(1, 1, -1, -1), 7, 7)
        p.save(); p.setClipPath(path, Qt.IntersectClip)
        p.fillRect(r, C["video"].darker(170))
        if r.width() > 20:
            tile_h = r.height() - 18
            tile_w = tile_h * 16 / 9
            n = max(1, int(math.ceil(r.width() / tile_w)))
            for k in range(n):
                x = r.left() + k * tile_w
                if x > self.width() or x + tile_w < HEADER:
                    continue
                src, _ = c.local_to_src(min((k + 0.5) * tile_w / self.pps, c.length))
                pm = self.assets.thumb(c.path, min(src, c.end - 0.1), 160)
                if pm and not pm.isNull():
                    p.drawPixmap(QRectF(x, r.top() + 18, tile_w, tile_h), pm, QRectF(pm.rect()))
        if c.ramp:
            acc = 0.0
            for s0, s1, sp in c.segments():
                d = (s1 - s0) / sp
                if sp < c.speed * 0.99:
                    a = min(1.0, (c.speed - sp) / max(0.01, c.speed))
                    p.fillRect(QRectF(r.left() + acc * self.pps, r.top() + 18, d * self.pps, r.height() - 18),
                               QColor(255, 200, 74, int(80 * a)))
                acc += d
        bar = QRectF(r.left(), r.top(), r.width(), 18)
        g = QLinearGradient(bar.topLeft(), bar.topRight())
        base = C["accent"] if i == self.sel else C["video"]
        g.setColorAt(0, base); g.setColorAt(1, base.darker(125))
        p.fillRect(bar, g)
        p.setPen(QColor("white")); p.setFont(self._font(7.5, True))
        tags = []
        if c.speed != 1: tags.append(f"{c.speed:g}×")
        if c.ramp: tags.append("slow-mo")
        if c.color != "None": tags.append(c.color)
        if c.keyframes: tags.append("motion")
        elif c.zoom > 1.001: tags.append(f"zoom {c.zoom:.1f}")
        name = (c.label or f"Clip {i + 1}") + ("  ·  " + " · ".join(tags) if tags else "")
        p.drawText(bar.adjusted(8, 0, -6, 0), Qt.AlignVCenter,
                   p.fontMetrics().elidedText(name, Qt.ElideRight, int(bar.width() - 14)))
        for d, left in ((c.fade_in, True), (c.fade_out, False)):
            if d > 0:
                w = d * self.pps
                tri = QPolygonF([QPointF(r.left(), r.top() + 18), QPointF(r.left() + w, r.top() + 18),
                                 QPointF(r.left(), r.bottom())] if left else
                                [QPointF(r.right(), r.top() + 18), QPointF(r.right() - w, r.top() + 18),
                                 QPointF(r.right(), r.bottom())])
                p.setPen(Qt.NoPen); p.setBrush(QColor(0, 0, 0, 120)); p.drawPolygon(tri)
        for k in c.keyframes:
            x, y = r.left() + k["t"] * self.pps, r.bottom() - 8
            d = QPolygonF([QPointF(x, y - 5), QPointF(x + 5, y), QPointF(x, y + 5), QPointF(x - 5, y)])
            p.setPen(QPen(QColor("black"), 1)); p.setBrush(C["gold"]); p.drawPolygon(d)
        if ghost:
            p.fillRect(r, QColor(11, 12, 16, 170))
        p.restore()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("white") if i == self.sel else QColor(255, 255, 255, 35), 2 if i == self.sel else 1))
        p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 7, 7)
        if i == self.sel:
            p.setPen(Qt.NoPen); p.setBrush(QColor("white"))
            p.drawRoundedRect(QRectF(r.left() + 1.5, r.top() + 24, 4, r.height() - 32), 2, 2)
            p.drawRoundedRect(QRectF(r.right() - 5.5, r.top() + 24, 4, r.height() - 32), 2, 2)

    def _paint_audio(self, p: QPainter, c, r: QRectF, ghost: bool):
        path = QPainterPath(); path.addRoundedRect(r.adjusted(1, 1, -1, -1), 6, 6)
        p.save(); p.setClipPath(path, Qt.IntersectClip)
        p.fillRect(r, QColor(C["audio"]).darker(260 if not c.mute else 420))
        wf = None if c.mute else self.assets.wave(c.path)
        if wf is not None and len(wf) and r.width() > 2:
            x0 = max(r.left(), HEADER); x1 = min(r.right(), self.width())
            npx = int(x1 - x0)
            if npx > 1:
                vals = np.empty(npx, dtype=np.float32)
                for k in range(npx):
                    ts, sp = c.local_to_src((k + x0 - r.left()) / self.pps)
                    i0 = int(ts * 50); step = max(1, int(sp * 50 / self.pps))
                    seg = wf[i0:i0 + step]
                    vals[k] = seg.max() if seg.size else 0.0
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
            p.fillRect(r, QColor(11, 12, 16, 170))
        p.restore()

    # ---------- interaction
    def mousePressEvent(self, e):
        x, y = e.position().x(), e.position().y()
        if x < HEADER or e.button() == Qt.RightButton:
            return
        if y < RULER or e.button() == Qt.MiddleButton:
            self._drag = {"mode": "scrub"}; self._scrub(x); return
        kind, i, part = self.hit(x, y)
        if kind is None:
            self._drag = {"mode": "scrub"}; self._scrub(x); return
        if kind == "ov":
            self.ov_sel = i; self.overlaySelected.emit(i)
            o = self.project.overlays[i]
            self._drag = {"mode": "ov_" + part, "i": i, "x0": x, "start": o.start, "end": o.end, "began": False}
            self.update(); return
        self.sel = i; self.ov_sel = -1
        self.selected.emit(i)
        c = self.project.clips[i]
        if part in ("left", "right"):
            self._drag = {"mode": part, "i": i, "x0": x, "start": c.start, "end": c.end, "began": False}
        else:
            r = self.clip_rect(i)
            self._drag = {"mode": "move", "i": i, "x0": x, "x": x, "grab": x - r.left(), "moved": False, "target": i}
        self.update()

    def mouseMoveEvent(self, e):
        x, y = e.position().x(), e.position().y()
        d = self._drag
        if not d:
            kind, i, part = self.hit(x, y)
            self.setCursor(Qt.SizeHorCursor if part in ("left", "right") else
                           Qt.OpenHandCursor if part == "body" else Qt.ArrowCursor)
            return
        d["snap_x"] = None
        if d["mode"] == "scrub":
            self._scrub(x)
        elif d["mode"] in ("left", "right"):
            c = self.project.clips[d["i"]]
            if not d["began"]:
                self.editBegan.emit(); d["began"] = True
            dur = probe(c.path).duration
            if d["mode"] == "left":
                c.start = float(np.clip(d["start"] + (x - d["x0"]) / self.pps * c.segments()[0][2], 0, c.end - 0.2))
            else:
                c.end = float(np.clip(d["end"] + (x - d["x0"]) / self.pps * c.segments()[-1][2], c.start + 0.2, dur))
                edge = self.offsets()[d["i"]] + c.length
                snapped = self.snapped(edge, exclude=[edge])
                if snapped != edge:
                    c.end = float(np.clip(c.end + (snapped - edge) * c.segments()[-1][2], c.start + 0.2, dur))
                    d["snap_x"] = self.t2x(snapped)
            self.selected.emit(d["i"]); self.update()
        elif d["mode"] == "move":
            d["x"] = x
            if abs(x - d["x0"]) > 6:
                d["moved"] = True; self.setCursor(Qt.ClosedHandCursor)
            t = self.x2t(x)
            offs = self.offsets() + [self.seq_length()]
            mids = [(offs[k] + offs[k + 1]) / 2 for k in range(len(self.project.clips))]
            d["target"] = sum(1 for m in mids if t > m)
            self.update()
        elif d["mode"].startswith("ov_"):
            o = self.project.overlays[d["i"]]
            if not d["began"]:
                self.editBegan.emit(); d["began"] = True
            dt = (x - d["x0"]) / self.pps
            if d["mode"] == "ov_body":
                L = d["end"] - d["start"]
                s = max(0.0, d["start"] + dt)
                s2 = self.snapped(s, exclude=[o.start])
                e2 = self.snapped(s + L, exclude=[o.end])
                if s2 != s:
                    s = s2; d["snap_x"] = self.t2x(s)
                elif e2 != s + L:
                    s = max(0.0, e2 - L); d["snap_x"] = self.t2x(e2)
                o.start, o.end = s, s + L
            elif d["mode"] == "ov_left":
                o.start = min(o.end - 0.2, max(0.0, self.snapped(d["start"] + dt, exclude=[d["start"]])))
            else:
                o.end = max(o.start + 0.2, self.snapped(d["end"] + dt, exclude=[d["end"]]))
            self.overlaySelected.emit(d["i"]); self.update()

    def mouseReleaseEvent(self, e):
        d, self._drag = self._drag, None
        self.setCursor(Qt.ArrowCursor)
        if not d:
            return
        if d["mode"] in ("left", "right") and d.get("began"):
            self.edited.emit("Trim clip")
        elif d["mode"].startswith("ov_") and d.get("began"):
            self.edited.emit("Move overlay")
        elif d["mode"] == "move" and d["moved"]:
            i, tgt = d["i"], d["target"]
            if tgt not in (i, i + 1):
                clips = self.project.clips
                c = clips.pop(i)
                tgt = tgt - 1 if tgt > i else tgt
                clips.insert(tgt, c)
                self.sel = tgt; self.selected.emit(tgt)
                self.edited.emit("Move clip")
        self.update()

    def contextMenuEvent(self, e):
        kind, i, _ = self.hit(e.pos().x(), e.pos().y())
        if kind == "clip":
            self.contextRequested.emit(i, e.globalPos())

    def mouseDoubleClickEvent(self, e):
        kind, i, _ = self.hit(e.position().x(), e.position().y())
        if kind == "clip":
            self.clipActivated.emit(i)

    def _scrub(self, x):
        t = min(self.x2t(x), max(self.seq_length(), 0))
        if self.snap:
            for p_ in self.offsets() + [self.seq_length()]:
                if abs(p_ - t) * self.pps < 6:
                    t = p_
        self.playhead = t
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
    """Canvas + scrollbar; zoom slider lives in the main window's timeline toolbar."""

    def __init__(self, project, assets, parent=None):
        super().__init__(parent)
        self.canvas = TimelineCanvas(project, assets, self)
        self.bar = QScrollBar(Qt.Horizontal)
        self.zoom = QSlider(Qt.Horizontal); self.zoom.setRange(0, 1000); self.zoom.setFixedWidth(130)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(2)
        lay.addWidget(self.canvas, 1)
        bot = QHBoxLayout(); bot.setContentsMargins(HEADER, 0, 8, 4)
        bot.addWidget(self.bar, 1)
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
