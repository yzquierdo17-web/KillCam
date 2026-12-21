"""Source / Program monitor with live text, zoom and aspect-ratio preview."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal, QRectF, QSizeF, QUrl, QPointF, QTimer
from PySide6.QtGui import QPainter, QColor, QFont, QPen, QPainterPath, QBrush, QLinearGradient
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import (QGraphicsView, QGraphicsScene, QGraphicsRectItem, QGraphicsItem, QWidget,
                               QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QSlider, QButtonGroup)

from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QGraphicsPixmapItem

from . import icons, engine
from .engine import PRESETS, Project, TextStyle, FONTS
from .theme import C, fmt_tc
from PySide6.QtCore import QSize

_QT_FONT = {"Impact": "Impact", "Bahnschrift": "Bahnschrift", "Arial Black": "Arial Black",
            "Segoe UI Bold": "Segoe UI", "Arial Bold": "Arial"}


class TextOverlay(QGraphicsItem):
    """Outlined title text, drawn the way the exporter renders it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.style: TextStyle | None = None
        self.canvas = QRectF(0, 0, 1920, 1080)
        self.scale_anim = 1.0
        self.setZValue(10)

    def boundingRect(self):
        return self.canvas

    def set(self, style: TextStyle | None, canvas: QRectF):
        self.prepareGeometryChange()
        self.style, self.canvas = style, canvas
        self.update()

    def paint(self, p: QPainter, *_):
        s = self.style
        if not s or not s.text.strip():
            return
        W, H = self.canvas.width(), self.canvas.height()
        size = max(6.0, min(W, H) * s.size / 100 * self.scale_anim)
        f = QFont(_QT_FONT.get(s.font, "Arial")); f.setPixelSize(int(size))
        if s.font != "Impact":
            f.setBold(True)
        path = QPainterPath(); path.addText(0, 0, f, s.text.strip())
        br = path.boundingRect()
        tw, th = br.width(), br.height()
        x = (W - tw) / 2
        if s.position == "Top":
            y = H * 0.08
        elif s.position == "Center":
            y = (H - th) / 2
        elif s.position == "Lower third":
            x, y = W * 0.06, H * 0.78 - th
        else:
            y = H * 0.88 - th
        path.translate(self.canvas.left() + x - br.left(), self.canvas.top() + y - br.top())
        p.setRenderHint(QPainter.Antialiasing)
        if s.box:
            p.setPen(Qt.NoPen); p.setBrush(QColor(0, 0, 0, 140))
            p.drawRoundedRect(path.boundingRect().adjusted(-size / 3, -size / 3, size / 3, size / 3), 4, 4)
        p.setPen(Qt.NoPen); p.setBrush(QColor(0, 0, 0, 110))
        p.drawPath(path.translated(size * 0.05, size * 0.05))
        p.setPen(QPen(QColor(s.outline), max(2.0, size / 12) * 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush); p.drawPath(path)
        p.setPen(Qt.NoPen); p.setBrush(QColor(s.color)); p.drawPath(path)


class CaptionOverlay(QGraphicsItem):
    """Live preview of TikTok-style captions with the current word highlighted."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.canvas = QRectF(0, 0, 1920, 1080)
        self.words, self.k, self.cap = None, 0, None
        self.setZValue(12)

    def boundingRect(self):
        return self.canvas

    def set(self, words, k, cap, canvas):
        self.prepareGeometryChange()
        self.words, self.k, self.cap, self.canvas = words, k, cap, canvas
        self.update()

    def paint(self, p: QPainter, *_):
        if not self.words or not self.cap:
            return
        cap = self.cap
        W, H = self.canvas.width(), self.canvas.height()
        size = max(6.0, min(W, H) * cap.size / 100 * 1.05)
        f = QFont(_QT_FONT.get(cap.font, "Arial")); f.setPixelSize(int(size))
        if cap.font != "Impact":
            f.setBold(True)
        toks = [(w[2].upper() if cap.uppercase else w[2]) for w in self.words]
        paths, x = [], 0.0
        space = size * 0.28
        for j, t in enumerate(toks):
            path = QPainterPath(); path.addText(x, 0, f, t)
            paths.append(path); x = path.boundingRect().right() + space
        total = x - space
        y0 = self.canvas.top() + H * cap.position
        dx = self.canvas.left() + (W - total) / 2
        p.setRenderHint(QPainter.Antialiasing)
        if cap.box:
            r = QRectF(dx - size * 0.35, y0 - size * 0.85, total + size * 0.7, size * 1.25)
            p.setPen(Qt.NoPen); p.setBrush(QColor(0, 0, 0, 160)); p.drawRoundedRect(r, 6, 6)
        for j, path in enumerate(paths):
            pp = path.translated(dx, y0 - size * 0.1)
            if j == self.k and cap.pop:
                c = pp.boundingRect().center()
                from PySide6.QtGui import QTransform
                pp = QTransform().translate(c.x(), c.y()).scale(1.08, 1.08).translate(-c.x(), -c.y()).map(pp)
            if not cap.box:
                p.setPen(QPen(QColor(cap.outline), max(2.0, size / 10) * 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush); p.drawPath(pp)
            p.setPen(Qt.NoPen); p.setBrush(QColor(cap.highlight if j == self.k else cap.color)); p.drawPath(pp)


class GuideOverlay(QGraphicsItem):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.canvas = QRectF()
        self.show_safe = True
        self.setZValue(20)

    def boundingRect(self):
        return self.canvas

    def set(self, canvas):
        self.prepareGeometryChange(); self.canvas = canvas; self.update()

    def paint(self, p, *_):
        if not self.show_safe:
            return
        r = self.canvas
        p.setPen(QPen(QColor(255, 255, 255, 70), 1, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r.adjusted(r.width() * 0.05, r.height() * 0.05, -r.width() * 0.05, -r.height() * 0.05))
        if r.height() > r.width():     # vertical: show where TikTok/Shorts UI covers the video
            p.fillRect(QRectF(r.left(), r.bottom() - r.height() * 0.17, r.width(), r.height() * 0.17),
                       QColor(255, 70, 85, 28))
            p.fillRect(QRectF(r.right() - r.width() * 0.14, r.top() + r.height() * 0.45,
                              r.width() * 0.14, r.height() * 0.38), QColor(255, 70, 85, 28))


class MonitorView(QGraphicsView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QGraphicsView.NoFrame)
        self.setBackgroundBrush(QColor("#08090B"))
        self.setMinimumSize(480, 270)

        self.frame = QGraphicsRectItem()
        self.frame.setFlag(QGraphicsItem.ItemClipsChildrenToShape)
        self.frame.setPen(Qt.NoPen); self.frame.setBrush(QColor("black"))
        self.scene().addItem(self.frame)
        self.bg = QGraphicsRectItem(self.frame); self.bg.setPen(Qt.NoPen)
        self.disp = QGraphicsRectItem(self.frame)
        self.disp.setFlag(QGraphicsItem.ItemClipsChildrenToShape); self.disp.setPen(Qt.NoPen)
        self.video = QGraphicsVideoItem(self.disp)
        self.video.setAspectRatioMode(Qt.IgnoreAspectRatio)
        self.text = TextOverlay(self.frame)
        self.caption = CaptionOverlay(self.frame)
        self.guide = GuideOverlay(self.frame)
        self.ov_items: dict[int, QGraphicsPixmapItem] = {}
        self._ov_pm: dict[str, QPixmap] = {}

        self.src_aspect = 16 / 9
        self.canvas_aspect = 16 / 9
        self.fit = "pad"
        self.zoom, self.zx, self.zy = 1.0, 0.5, 0.5
        self.text_style: TextStyle | None = None
        self.video.nativeSizeChanged.connect(self._native)

    def _native(self, s: QSizeF):
        if s.width() > 0 and s.height() > 0:
            self.src_aspect = s.width() / s.height()
            self.relayout()

    def configure(self, canvas_aspect=None, fit=None, zoom=None, zx=0.5, zy=0.5, text="keep", guides=None):
        if canvas_aspect is not None: self.canvas_aspect = canvas_aspect
        if fit is not None: self.fit = fit
        if zoom is not None: self.zoom, self.zx, self.zy = zoom, zx, zy
        if text != "keep": self.text_style = text
        if guides is not None: self.guide.show_safe = guides
        self.relayout()

    def relayout(self):
        vw, vh = self.viewport().width(), self.viewport().height()
        self.scene().setSceneRect(0, 0, vw, vh)
        pad = 10
        aw, ah = vw - 2 * pad, vh - 2 * pad
        if aw / ah > self.canvas_aspect:
            ch, cw = ah, ah * self.canvas_aspect
        else:
            cw, ch = aw, aw / self.canvas_aspect
        canvas = QRectF((vw - cw) / 2, (vh - ch) / 2, cw, ch)
        self.frame.setRect(canvas)
        # where the video sits inside the canvas
        if self.fit == "crop":                      # fill
            if self.src_aspect > self.canvas_aspect:
                dh, dw = ch, ch * self.src_aspect
            else:
                dw, dh = cw, cw / self.src_aspect
        else:                                       # fit (pad / blur)
            if self.src_aspect > self.canvas_aspect:
                dw, dh = cw, cw / self.src_aspect
            else:
                dh, dw = ch, ch * self.src_aspect
        disp = QRectF(canvas.center().x() - dw / 2, canvas.center().y() - dh / 2, dw, dh)
        self.disp.setRect(disp)
        if self.fit == "blur":
            g = QLinearGradient(canvas.topLeft(), canvas.bottomLeft())
            g.setColorAt(0, QColor("#1b1d26")); g.setColorAt(0.5, QColor("#2a2d3a")); g.setColorAt(1, QColor("#1b1d26"))
            self.bg.setBrush(QBrush(g))
        else:
            self.bg.setBrush(QColor("black"))
        self.bg.setRect(canvas)
        z = max(1.0, self.zoom)
        zr = QRectF(disp.left() - dw * (z - 1) * self.zx, disp.top() - dh * (z - 1) * self.zy, dw * z, dh * z)
        self.video.setPos(zr.topLeft()); self.video.setSize(zr.size())
        self.text.set(self.text_style, canvas)
        self.caption.canvas = canvas
        self.guide.set(canvas)

    def show_overlays(self, project, t):
        canvas = self.frame.rect()
        live = set()
        for j, o in enumerate(project.overlays):
            if not (o.start <= t < o.end) or not os.path.exists(o.path):
                continue
            key = o.path if not o.is_video else f"{o.path}@{round(o.src_start + t - o.start)}"
            pm = self._ov_pm.get(key)
            if pm is None:
                pm = QPixmap(o.path) if not o.is_video else QPixmap(engine.thumbnail(o.path, o.src_start + t - o.start, 480))
                self._ov_pm[key] = pm
            if pm.isNull():
                continue
            it = self.ov_items.get(j)
            if it is None:
                it = QGraphicsPixmapItem(self.frame); it.setZValue(8); it.setTransformationMode(Qt.SmoothTransformation)
                self.ov_items[j] = it
            w = canvas.width() * o.scale
            sc = w / pm.width()
            it.setPixmap(pm); it.setScale(sc); it.setOpacity(o.opacity)
            it.setPos(canvas.left() + canvas.width() * o.x - w / 2, canvas.top() + canvas.height() * o.y - pm.height() * sc / 2)
            it.setVisible(True); live.add(j)
        for j, it in list(self.ov_items.items()):
            if j not in live:
                it.setVisible(False)

    def resizeEvent(self, e):
        super().resizeEvent(e); self.relayout()


class SourceBar(QWidget):
    """Scrub bar for the source monitor with In/Out range and highlight markers."""
    seek = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(26)
        self.duration = 0.0
        self.pos = 0.0
        self.mark_in = self.mark_out = None
        self.markers: list[tuple[float, float]] = []    # (time, score)
        self.setMouseTracking(True)

    def _x(self, t):
        return 8 + (self.width() - 16) * (t / self.duration if self.duration else 0)

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        mid = self.height() / 2
        p.setPen(Qt.NoPen); p.setBrush(C["line"])
        p.drawRoundedRect(QRectF(8, mid - 3, self.width() - 16, 6), 3, 3)
        if self.duration:
            p.setBrush(C["accent"])
            p.drawRoundedRect(QRectF(8, mid - 3, self._x(self.pos) - 8, 6), 3, 3)
            a = self.mark_in if self.mark_in is not None else None
            b = self.mark_out if self.mark_out is not None else None
            if a is not None or b is not None:
                xa = self._x(a or 0); xb = self._x(b if b is not None else self.duration)
                p.setBrush(QColor(255, 255, 255, 60)); p.drawRect(QRectF(xa, 2, xb - xa, self.height() - 4))
                p.setPen(QPen(QColor("white"), 2))
                if a is not None: p.drawLine(QPointF(xa, 2), QPointF(xa, self.height() - 2))
                if b is not None: p.drawLine(QPointF(xb, 2), QPointF(xb, self.height() - 2))
            for t, s in self.markers:
                x = self._x(t)
                p.setPen(Qt.NoPen); p.setBrush(QColor(255, 200, 60))
                h = 4 + 6 * s
                p.drawPolygon([QPointF(x - 4, 0), QPointF(x + 4, 0), QPointF(x, h)])
            p.setPen(Qt.NoPen); p.setBrush(QColor("white"))
            p.drawEllipse(QPointF(self._x(self.pos), mid), 6, 6)

    def mousePressEvent(self, e):
        self._go(e.position().x())

    def mouseMoveEvent(self, e):
        if e.buttons():
            self._go(e.position().x())

    def _go(self, x):
        if self.duration:
            t = max(0.0, min(self.duration, (x - 8) / (self.width() - 16) * self.duration))
            self.pos = t; self.update(); self.seek.emit(t)


class Monitor(QWidget):
    """One viewer, two modes: SOURCE (raw recording) and PROGRAM (the edit)."""
    programTime = Signal(float)
    marksChanged = Signal()
    modeChanged = Signal(str)

    def __init__(self, project: Project, parent=None):
        super().__init__(parent)
        self.project = project
        self.mode = "program"
        self.src_path = ""
        self.src_duration = 0.0
        self.mark_in = self.mark_out = None
        self.seq_t = 0.0
        self.cur = -1                      # current clip index in program mode
        self._pending_seek = None
        self._playing_program = False

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self); self.audio.setVolume(0.8)
        self.player.setAudioOutput(self.audio)
        self.view = MonitorView()
        self.player.setVideoOutput(self.view.video)

        # ---- header: mode switch
        top = QHBoxLayout(); top.setContentsMargins(8, 6, 8, 0)
        self.btn_src = QPushButton("Source"); self.btn_prog = QPushButton("Timeline")
        grp = QButtonGroup(self)
        for b in (self.btn_src, self.btn_prog):
            b.setCheckable(True); grp.addButton(b); top.addWidget(b)
        self.btn_prog.setChecked(True)
        self.btn_src.clicked.connect(lambda: self.set_mode("source"))
        self.btn_prog.clicked.connect(lambda: self.set_mode("program"))
        self.title = QLabel(""); self.title.setObjectName("muted")
        top.addSpacing(10); top.addWidget(self.title); top.addStretch()
        self.btn_guides = QPushButton("Safe areas"); self.btn_guides.setCheckable(True); self.btn_guides.setChecked(True)
        self.btn_guides.toggled.connect(lambda v: self.view.configure(guides=v))
        top.addWidget(self.btn_guides)

        # ---- transport
        self.bar = SourceBar(); self.bar.seek.connect(self._bar_seek)
        tr = QHBoxLayout(); tr.setContentsMargins(8, 0, 8, 6)
        self.tc = QLabel("00:00:00:00"); self.tc.setObjectName("timecode")
        self.dur_lbl = QLabel(" / 00:00:00:00"); self.dur_lbl.setObjectName("muted")
        tr.addWidget(self.tc); tr.addWidget(self.dur_lbl); tr.addStretch()

        def tb(ic, tip, fn, name="ghost"):
            b = QPushButton(); b.setObjectName(name); b.setToolTip(tip); b.clicked.connect(fn)
            b.setIcon(icons.icon(ic, "#000000" if name == "play" else "#E8E9EF")); b.setIconSize(QSize(20, 20))
            b.setCursor(Qt.PointingHandCursor); return b
        tr.addWidget(tb("prev", "Go to start (Home)", self.go_start))
        tr.addWidget(tb("back5", "Back 5 s (J)", lambda: self.step(-5)))
        tr.addWidget(tb("frame_back", "Previous frame (←)", lambda: self.step(-1 / 60)))
        self.play_btn = tb("play", "Play / pause (Space)", self.toggle, "play"); tr.addWidget(self.play_btn)
        tr.addWidget(tb("frame_fwd", "Next frame (→)", lambda: self.step(1 / 60)))
        tr.addWidget(tb("fwd5", "Forward 5 s (L)", lambda: self.step(5)))
        tr.addWidget(tb("next", "Go to end (End)", self.go_end))
        tr.addStretch()
        self.btn_in = QPushButton("⟦ In"); self.btn_in.setToolTip("Mark In (I)"); self.btn_in.clicked.connect(self.set_in)
        self.btn_out = QPushButton("Out ⟧"); self.btn_out.setToolTip("Mark Out (O)"); self.btn_out.clicked.connect(self.set_out)
        self.btn_add = QPushButton("＋ Add to timeline"); self.btn_add.setObjectName("accent")
        self.btn_add.setToolTip("Add the In→Out range to the timeline (A)")
        for b in (self.btn_in, self.btn_out, self.btn_add):
            tr.addWidget(b)
        self.vol = QSlider(Qt.Horizontal); self.vol.setRange(0, 100); self.vol.setValue(80); self.vol.setFixedWidth(80)
        self.vol.valueChanged.connect(lambda v: self.audio.setVolume(v / 100))
        vl = QLabel(); vl.setPixmap(icons.pixmap("volume", 16, "#8B8E9C")); tr.addWidget(vl); tr.addWidget(self.vol)

        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(4)
        lay.addLayout(top); lay.addWidget(self.view, 1); lay.addWidget(self.bar); lay.addLayout(tr)

        self.player.positionChanged.connect(self._on_pos)
        self.player.mediaStatusChanged.connect(self._on_status)
        self.player.playbackStateChanged.connect(
            lambda s: self.play_btn.setIcon(icons.icon("pause" if s == QMediaPlayer.PlayingState else "play", "#000000")))
        self.set_mode("program")

    # ------------------------------------------------ common
    def set_mode(self, mode: str):
        self.player.pause()
        self.mode = mode
        self.btn_src.setChecked(mode == "source"); self.btn_prog.setChecked(mode == "program")
        for b in (self.btn_in, self.btn_out, self.btn_add):
            b.setVisible(mode == "source")
        self.bar.setVisible(mode == "source")
        if mode == "source":
            self.view.configure(canvas_aspect=self.view.src_aspect if self.src_path else 16 / 9, fit="pad",
                                zoom=1.0, text=None, guides=False)
            self.view.caption.set(None, 0, None, self.view.frame.rect())
            for it in self.view.ov_items.values():
                it.setVisible(False)
            self.title.setText(os.path.basename(self.src_path) if self.src_path else "No source loaded")
            if self.src_path:
                self._load(self.src_path, self.bar.pos)
        else:
            self.refresh_program()
            self.view.configure(guides=self.btn_guides.isChecked())
            self.seek_program(self.seq_t)
        self.modeChanged.emit(mode)

    def refresh_program(self):
        pre = PRESETS[self.project.preset]
        W, H = engine.preset_size(self.project)
        self.view.configure(canvas_aspect=W / H, fit=pre.fit)
        self.title.setText(f"{pre.label}  ·  {W}×{H}  ·  {self.project.fps} fps")
        self.dur_lbl.setText(" / " + fmt_tc(self.seq_length(), self.project.fps))
        if self.mode == "program":
            self._apply_clip_look(self.cur)

    def reload_if_showing(self, path):
        """A proxy just finished: switch the player to it, keeping the position."""
        cur = self.player.source().toLocalFile()
        if cur and os.path.normcase(os.path.abspath(cur)) == os.path.normcase(os.path.abspath(path)):
            playing = self.player.playbackState() == QMediaPlayer.PlayingState
            pos = self.player.position() / 1000
            self.player.setSource(QUrl.fromLocalFile(engine.preview_path(path)))
            self._pending_seek = int(pos * 1000)
            if playing:
                self.player.play()

    def _load(self, path, pos_s):
        path = engine.preview_path(path)          # light proxy when available; exports use the original
        if os.path.normcase(self.player.source().toLocalFile()) != os.path.normcase(path):
            self.player.setSource(QUrl.fromLocalFile(path))
            self._pending_seek = int(pos_s * 1000)
        else:
            self.player.setPosition(int(pos_s * 1000))

    def _on_status(self, st):
        if st in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia) and self._pending_seek is not None:
            ms, self._pending_seek = self._pending_seek, None
            self.player.setPosition(ms)
            if self._playing_program:
                self.player.play()
        if st == QMediaPlayer.EndOfMedia and self.mode == "program" and self._playing_program:
            self._next_clip()

    def toggle(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause(); self._playing_program = False
            return
        if self.mode == "source":
            if self.src_path:
                self.player.setPlaybackRate(1.0); self.player.play()
        else:
            if not self.project.clips:
                return
            if self.seq_t >= self.seq_length() - 0.05:
                self.seq_t = 0.0
            self._playing_program = True
            self.seek_program(self.seq_t, play=True)

    def step(self, dt):
        if self.mode == "source":
            self._bar_seek(max(0.0, min(self.src_duration, self.player.position() / 1000 + dt)))
        else:
            self.seek_program(max(0.0, min(self.seq_length(), self.seq_t + dt)))

    def go_start(self):
        self.step(-1e9)

    def go_end(self):
        self.step(1e9)

    def _on_pos(self, ms):
        t = ms / 1000
        if self.mode == "source":
            self.bar.pos = t; self.bar.update()
            self.tc.setText(fmt_tc(t))
            return
        if not (0 <= self.cur < len(self.project.clips)) or self._pending_seek is not None:
            return
        c = self.project.clips[self.cur]
        if os.path.normcase(self.player.source().toLocalFile()) != os.path.normcase(engine.preview_path(c.path)):
            return
        local = min(c.src_to_local(max(t, c.start)), c.length)
        self.seq_t = self.offsets()[self.cur] + local
        self.tc.setText(fmt_tc(self.seq_t, self.project.fps))
        if c.ramp:
            _, sp = c.local_to_src(local)
            if abs(self.player.playbackRate() - sp) > 0.01:
                self.player.setPlaybackRate(sp)
        if c.keyframes:
            z, x, y = c.zoom_at(local)
            self.view.configure(zoom=z, zx=x, zy=y)
        self._update_text(local, c)
        self._update_extras()
        self.programTime.emit(self.seq_t)
        if self._playing_program and t >= c.end - 0.02:
            self._next_clip()

    # ------------------------------------------------ source mode
    def open_source(self, path: str, duration: float, pos: float = 0.0, markers=None):
        self.src_path, self.src_duration = path, duration
        self.mark_in = self.mark_out = None
        self.bar.duration, self.bar.pos = duration, pos
        self.bar.mark_in = self.bar.mark_out = None
        self.bar.markers = markers or []
        self.dur_lbl.setText(" / " + fmt_tc(duration))
        self.set_mode("source")
        self._load(path, pos)

    def set_markers(self, markers):
        self.bar.markers = markers; self.bar.update()

    def _bar_seek(self, t):
        if self.src_path:
            self.player.setPosition(int(t * 1000))
            self.bar.pos = t; self.bar.update(); self.tc.setText(fmt_tc(t))

    def set_in(self):
        if self.mode == "source" and self.src_path:
            self.mark_in = self.player.position() / 1000
            if self.mark_out is not None and self.mark_out <= self.mark_in:
                self.mark_out = None
            self.bar.mark_in, self.bar.mark_out = self.mark_in, self.mark_out
            self.bar.update(); self.marksChanged.emit()

    def set_out(self):
        if self.mode == "source" and self.src_path:
            self.mark_out = self.player.position() / 1000
            if self.mark_in is not None and self.mark_in >= self.mark_out:
                self.mark_in = None
            self.bar.mark_in, self.bar.mark_out = self.mark_in, self.mark_out
            self.bar.update(); self.marksChanged.emit()

    def source_range(self):
        if not self.src_path:
            return None
        a = self.mark_in if self.mark_in is not None else self.player.position() / 1000
        b = self.mark_out if self.mark_out is not None else min(self.src_duration, a + 8)
        return (a, b) if b > a + 0.1 else None

    def clear_marks(self):
        self.mark_in = self.mark_out = None
        self.bar.mark_in = self.bar.mark_out = None; self.bar.update()

    # ------------------------------------------------ program mode
    def offsets(self):
        o, out = 0.0, []
        for c in self.project.clips:
            out.append(o); o += c.length
        return out

    def seq_length(self):
        return sum(c.length for c in self.project.clips)

    def locate(self, t):
        offs = self.offsets()
        for i, c in enumerate(self.project.clips):
            if t < offs[i] + c.length or i == len(self.project.clips) - 1:
                return i, max(0.0, min(c.length, t - offs[i]))
        return -1, 0.0

    def seek_program(self, t, play=False):
        if self.mode != "program":
            self.set_mode("program")
        self.seq_t = t
        self.tc.setText(fmt_tc(t, self.project.fps))
        if not self.project.clips:
            self.player.stop(); self.cur = -1
            self.view.configure(text=None, zoom=1.0)
            return
        i, local = self.locate(t)
        c = self.project.clips[i]
        self.cur = i
        self._apply_clip_look(i, local)
        self._update_text(local, c)
        self._update_extras()
        src, sp = c.local_to_src(local)
        self.player.setPlaybackRate(sp)
        self._load(c.path, src)
        if play and self._pending_seek is None:
            self.player.play()

    def _next_clip(self):
        nxt = self.cur + 1
        if nxt >= len(self.project.clips):
            self.player.pause(); self._playing_program = False
            self.seq_t = self.seq_length()
            self.programTime.emit(self.seq_t)
            return
        self.seek_program(self.offsets()[nxt] + 1e-3, play=True)

    def _update_extras(self):
        from . import captions as _cap
        cap = self.project.captions
        hit = _cap.line_at(self.project, self.seq_t, self.offsets()) if cap.enabled and self.project.transcripts else None
        self.view.caption.set(hit[0] if hit else None, hit[1] if hit else 0, cap, self.view.frame.rect())
        self.view.show_overlays(self.project, self.seq_t)

    def _apply_clip_look(self, i, local=0.0):
        if self.mode != "program":
            return
        if 0 <= i < len(self.project.clips):
            c = self.project.clips[i]
            z, x, y = c.zoom_at(local)
            self.view.configure(zoom=z, zx=x, zy=y)
        else:
            self.view.configure(zoom=1.0, text=None)

    def _update_text(self, local, c):
        ts = c.text
        t0 = ts.start
        t1 = c.length if ts.duration <= 0 else t0 + ts.duration
        visible = ts.text.strip() and t0 <= local <= t1
        if ts.anim == "Pop" and visible:
            rt = local - t0
            self.view.text.scale_anim = 0.4 + rt / 0.12 * 0.75 if rt < 0.12 else (1.15 - (rt - 0.12) / 0.1 * 0.15 if rt < 0.22 else 1.0)
        else:
            self.view.text.scale_anim = 1.0
        style = ts if visible else None
        if style is not self.view.text_style or ts.anim == "Pop":
            self.view.configure(text=style)
