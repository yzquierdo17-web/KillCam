"""Clips gallery — the Moments-style home screen.

A full-width grid of every capture (highlight clips, sessions, replays) grouped by game. Hovering a card
scrubs through it instantly (pre-rendered frame strip), cards lift with a smooth animation, and clicking
opens a viewer with instant trim, quick share and "edit in Killcam".
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

from PySide6.QtCore import (Qt, QSize, QRect, QRectF, QTimer, QUrl, Signal, QObject, QEasingCurve,
                            QPropertyAnimation, QPoint, QEvent)
from PySide6.QtGui import QPainter, QColor, QPixmap, QFont, QPainterPath, QPen, QLinearGradient
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QAbstractItemView, QStyledItemDelegate, QStackedWidget, QSlider, QMenu,
                               QMessageBox, QProgressBar, QGraphicsOpacityEffect, QSizePolicy, QLineEdit)

from . import engine, icons
from .theme import ACCENT, MUTED, BG1, BG2, BG3, TEXT, GOLD, fmt_short
from .widgets import Chips, text_button, icon_button, muted

FRAMES = 12                    # frames in each hover-scrub strip
KIND_STYLE = {                 # badge text colour, background
    "win": ("🏆", "#FFD43B", "rgba(255,212,59,0.18)"),
    "multi": ("🔥", "#FF922B", "rgba(255,146,43,0.18)"),
    "streak": ("💀", "#FF6B6B", "rgba(255,107,107,0.18)"),
    "shot": ("🎯", "#74C0FC", "rgba(116,192,252,0.18)"),
    "kill": ("✚", "#E9ECEF", "rgba(233,236,239,0.14)"),
    "gunfight": ("💥", "#FFA94D", "rgba(255,169,77,0.16)"),
    "session": ("🎮", "#B197FC", "rgba(177,151,252,0.16)"),
    "replay": ("⟲", "#8CE99A", "rgba(140,233,154,0.16)"),
    "share": ("↗", "#63E6BE", "rgba(99,230,190,0.16)"),
    "final": ("🎬", "#E599F7", "rgba(229,153,247,0.16)"),
    "bookmark": ("★", "#FFD43B", "rgba(255,212,59,0.16)"),
    "trim": ("✂", "#FFD8A8", "rgba(255,216,168,0.16)"),
}


def mmss(t: float) -> str:
    t = int(round(t or 0))
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


@dataclass
class Entry:
    path: str
    kind: str                  # clip | session | replay
    game: str
    mtime: float
    label: str = ""
    moment: str = ""           # win/multi/streak/shot/kill/gunfight for clips
    duration: float = 0.0
    session: str = ""          # parent session for clips
    fav: bool = False
    frames: list = field(default_factory=list)   # frame files for hover scrub


def scan(root: str) -> list[Entry]:
    """Every capture under the Killcam folder."""
    from . import moments as M
    out: list[Entry] = []
    if not os.path.isdir(root):
        return out
    for dirpath, dirs, files in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        parts = [] if rel == "." else rel.split(os.sep)
        hl = parts and parts[-1].endswith(" - Highlights")
        game = (parts[0] if parts and not parts[0].endswith(" - Highlights") else "")
        for f in files:
            if not f.lower().endswith((".mp4", ".mkv", ".mov", ".webm")) or f.endswith(".part.mp4"):
                continue
            p = os.path.join(dirpath, f)
            try:
                mt = os.path.getmtime(p)
            except OSError:
                continue
            name = os.path.splitext(f)[0]
            if hl:
                session = os.path.join(os.path.dirname(dirpath), parts[-1][:-len(" - Highlights")])
                label = re.sub(r"^\d+\s+", "", name)
                kind = "kill"
                sess = None
                for ext in (".mp4", ".mkv"):
                    sess = M.load_session(session + ext) or sess
                for m in (sess or {}).get("moments", []):
                    if label.startswith(m["label"]):
                        kind = m["kind"]; break
                else:
                    low = label.lower()
                    kind = ("bookmark" if "bookmark" in low else "final" if "killcam" in low else
                            "win" if "victory" in low else "multi" if "kill" in low and any(
                        w in low for w in ("double", "triple", "quad", "multi")) else "streak" if "streak" in low
                        else "shot" if "shot" in low else "gunfight" if "gunfight" in low else "kill")
                out.append(Entry(p, "clip", game, mt, label, kind, session=session))
            elif re.search(r"\((Discord|YouTube|Shorts)[^)]*\)$", name):
                out.append(Entry(p, "share", game, mt, "Shared · " + re.search(r"\(([^)]*)\)$", name).group(1)))
            elif re.search(r"\(trim [^)]*\)$", name):
                out.append(Entry(p, "trim", game, mt, "Trimmed"))
            elif name.startswith("Replay"):
                out.append(Entry(p, "replay", game, mt, "Instant Replay"))
            else:
                out.append(Entry(p, "session", game, mt, "Full session" if "Session" in name else "Recording"))
    out.sort(key=lambda e: -e.mtime)
    return out


def frame_strip(path: str, duration: float, n: int = FRAMES, width: int = 384) -> list[str]:
    """Small JPEGs spread across the video for hover scrubbing (cached; fast keyframe seeks)."""
    files = []
    for i in range(n):
        t = duration * (i + 0.5) / n if duration > 0 else 0
        f = os.path.join(engine.CACHE_DIR, f"gs_{engine._cache_key(path, i, n, width)}.jpg")
        if not os.path.exists(f):
            engine._run([engine.FFMPEG, "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
                         "-vf", f"scale={width}:-2", "-q:v", "5", f])
        if os.path.exists(f):
            files.append(f)
    return files


class _Loader(QObject):
    """Background worker: durations, then frame strips (newest first)."""
    ready = Signal(str)

    def __init__(self):
        super().__init__()
        self._q: list[Entry] = []
        self._lock = threading.Lock()
        self._ev = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def submit(self, entries: list[Entry]):
        with self._lock:
            self._q = list(entries)
        self._ev.set()

    def _run(self):
        while True:
            self._ev.wait()
            with self._lock:
                if not self._q:
                    self._ev.clear(); continue
                e = self._q.pop(0)
            try:
                if not e.duration:
                    e.duration = engine.media_duration(e.path)
                if not e.frames:
                    e.frames = frame_strip(e.path, e.duration)
                self.ready.emit(e.path)
            except Exception:
                pass


# ------------------------------------------------------------------ card painting
class CardDelegate(QStyledItemDelegate):
    def __init__(self, gallery: "Gallery"):
        super().__init__(gallery)
        self.g = gallery
        self._pix: dict[str, QPixmap] = {}

    def pixmap(self, f: str) -> Optional[QPixmap]:
        pm = self._pix.get(f)
        if pm is None and f and os.path.exists(f):
            pm = QPixmap(f)
            if len(self._pix) > 1500:
                self._pix.clear()
            self._pix[f] = pm
        return pm

    def sizeHint(self, option, index):
        return self.g.card_size()

    def paint(self, p: QPainter, option, index):
        e: Entry = index.data(Qt.UserRole)
        if e is None:
            return
        row = index.row()
        lift = self.g.hover_amount.get(row, 0.0)
        p.save()
        p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(option.rect).adjusted(6, 6 - 4 * lift, -6, -6 - 4 * lift)
        # shadow + card
        if lift > 0.01:
            p.setPen(Qt.NoPen)
            for k in range(6):
                p.setBrush(QColor(0, 0, 0, int(18 * lift)))
                p.drawRoundedRect(r.adjusted(-k, -k + 6, k, k + 6), 14 + k, 14 + k)
        p.setPen(QPen(QColor(255, 70, 85, int(190 * lift)) if lift > 0.01 else QColor(38, 41, 52), 1.5))
        p.setBrush(QColor(BG2).lighter(100 + int(12 * lift)))
        p.drawRoundedRect(r, 14, 14)
        # thumbnail (hover = scrub)
        tw = r.width() - 16
        th = tw * 9 / 16
        tr = QRectF(r.x() + 8, r.y() + 8, tw, th)
        clip = QPainterPath(); clip.addRoundedRect(tr, 10, 10)
        p.setClipPath(clip)
        p.fillRect(tr, QColor("#07080B"))
        frac = self.g.hover_frac if self.g.hover_row == row else None
        fi = (min(len(e.frames) - 1, int(frac * len(e.frames))) if frac is not None else len(e.frames) // 3) \
            if e.frames else -1
        pm = self.pixmap(e.frames[fi]) if fi >= 0 else None
        if pm and not pm.isNull():
            s = pm.size().scaled(tr.size().toSize(), Qt.KeepAspectRatioByExpanding)
            src = QRectF(0, 0, pm.width(), pm.height())
            dst = QRectF(tr.center().x() - s.width() / 2, tr.center().y() - s.height() / 2, s.width(), s.height())
            p.drawPixmap(dst, pm, src)
        else:
            p.setPen(QColor(MUTED)); p.drawText(tr, Qt.AlignCenter, "…")
        # bottom gradient + scrub bar
        g = QLinearGradient(tr.bottomLeft() - QPoint(0, 40), tr.bottomLeft())
        g.setColorAt(0, QColor(0, 0, 0, 0)); g.setColorAt(1, QColor(0, 0, 0, 170))
        p.fillRect(QRectF(tr.x(), tr.bottom() - 40, tr.width(), 40), g)
        if frac is not None:
            p.fillRect(QRectF(tr.x(), tr.bottom() - 3, tr.width() * frac, 3), QColor(ACCENT))
        p.setClipping(False)
        # duration pill
        f = QFont("Segoe UI", 8); f.setBold(True); p.setFont(f)
        dur = mmss(e.duration) if e.duration else ""
        if dur:
            w = p.fontMetrics().horizontalAdvance(dur) + 14
            pr = QRectF(tr.right() - w - 8, tr.bottom() - 26, w, 19)
            p.setPen(Qt.NoPen); p.setBrush(QColor(0, 0, 0, 170)); p.drawRoundedRect(pr, 9, 9)
            p.setPen(QColor("#FFFFFF")); p.drawText(pr, Qt.AlignCenter, dur)
        # kind badge
        key = e.moment if e.kind == "clip" else e.kind
        ic, col, bg = KIND_STYLE.get(key, KIND_STYLE["kill"])
        text = f"{ic}  {e.label.upper()}" if e.kind == "clip" else f"{ic}  {e.label.upper()}"
        w = p.fontMetrics().horizontalAdvance(text) + 18
        br = QRectF(tr.x() + 8, tr.y() + 8, min(w, tr.width() - 16), 22)
        p.setPen(Qt.NoPen); p.setBrush(QColor(12, 13, 18, 215)); p.drawRoundedRect(br, 11, 11)
        p.setPen(QColor(col)); p.drawText(br, Qt.AlignCenter, text)
        # favourite star (top-right); always shown when starred, on hover otherwise
        if e.fav or lift > 0.05:
            sc = QRectF(tr.right() - 38, tr.y() + 6, 30, 30)
            p.setPen(Qt.NoPen); p.setBrush(QColor(12, 13, 18, 200)); p.drawEllipse(sc)
            fs = QFont("Segoe UI Symbol", 13); p.setFont(fs)
            p.setPen(QColor("#FFD43B") if e.fav else QColor(255, 255, 255, int(200 * lift)))
            p.drawText(sc, Qt.AlignCenter, "★" if e.fav else "☆")
            p.setFont(f)
        # play glyph on hover
        if lift > 0.05 and frac is None:
            c = tr.center()
            p.setPen(Qt.NoPen); p.setBrush(QColor(255, 255, 255, int(220 * lift)))
            p.drawEllipse(c, 20, 20)
        # title + meta
        f2 = QFont("Segoe UI", 10); f2.setBold(True); p.setFont(f2); p.setPen(QColor(TEXT))
        title = e.label if e.kind == "clip" else os.path.splitext(os.path.basename(e.path))[0]
        tl = QRectF(r.x() + 12, tr.bottom() + 8, r.width() - 24, 20)
        p.drawText(tl, Qt.AlignLeft | Qt.AlignVCenter, p.fontMetrics().elidedText(title, Qt.ElideRight, int(tl.width())))
        f3 = QFont("Segoe UI", 8); p.setFont(f3); p.setPen(QColor(MUTED))
        when = time.strftime("%b %d · %I:%M %p", time.localtime(e.mtime)).replace(" 0", " ")
        meta = " · ".join(x for x in (e.game or "", when) if x)
        ml = QRectF(r.x() + 12, tl.bottom() + 2, r.width() - 24, 18)
        p.drawText(ml, Qt.AlignLeft | Qt.AlignVCenter, p.fontMetrics().elidedText(meta, Qt.ElideRight, int(ml.width())))
        p.restore()


def star_rect(item_rect) -> QRectF:
    r = QRectF(item_rect).adjusted(6, 6, -6, -6)
    tw = r.width() - 16
    return QRectF(r.x() + 8 + tw - 38, r.y() + 8 + 6, 30, 30)


class CardList(QListWidget):
    def mousePressEvent(self, ev):
        idx = self.indexAt(ev.position().toPoint())
        if idx.isValid() and ev.button() == Qt.LeftButton and \
                star_rect(self.visualRect(idx)).adjusted(-4, -8, 4, 4).contains(ev.position()):
            self.g.toggle_fav(idx.data(Qt.UserRole))
            ev.accept(); return
        super().mousePressEvent(ev)

    def __init__(self, gallery):
        super().__init__()
        self.g = gallery
        self.setViewMode(QListWidget.IconMode)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(24)
        self.setMouseTracking(True)
        self.setFrameShape(QListWidget.NoFrame)
        self.setStyleSheet("QListWidget{background:transparent;outline:0;} QListWidget::item{background:transparent;}"
                           "QListWidget::item:selected{background:transparent;}")
        self.setSpacing(4)

    def mouseMoveEvent(self, ev):
        idx = self.indexAt(ev.position().toPoint())
        if idx.isValid():
            rect = self.visualRect(idx).adjusted(14, 14, -14, 0)
            frac = (ev.position().x() - rect.x()) / max(1, rect.width())
            th = rect.width() * 9 / 16
            inside = rect.y() <= ev.position().y() <= rect.y() + th
            self.g.set_hover(idx.row(), min(0.999, max(0.0, frac)) if inside else None)
        else:
            self.g.set_hover(-1, None)
        super().mouseMoveEvent(ev)

    def leaveEvent(self, ev):
        self.g.set_hover(-1, None)
        super().leaveEvent(ev)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.g.relayout()


# ------------------------------------------------------------------ viewer
class Viewer(QWidget):
    """Big player for one capture with instant trim, share and edit."""
    back = Signal()

    def __init__(self, gallery: "Gallery"):
        super().__init__()
        from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
        from PySide6.QtMultimediaWidgets import QVideoWidget
        self.g = gallery
        self.entry: Optional[Entry] = None
        self.a, self.b = 0.0, 0.0
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(text_button("Clips", "prev", self._back))
        self.title = QLabel(""); self.title.setObjectName("h1"); top.addSpacing(8); top.addWidget(self.title)
        self.sub = muted("", False); top.addSpacing(8); top.addWidget(self.sub); top.addStretch()
        self.b_share = text_button("Quick share", "export", self._share)
        top.addWidget(text_button("Edit in Killcam", "film", self._edit, "accent"))
        top.addWidget(self.b_share)
        self.b_fav = text_button("Favorite", "check", lambda: self.entry and self.g.toggle_fav(self.entry))
        top.addWidget(self.b_fav)
        top.addWidget(icon_button("folder", "Show in folder", lambda: self.entry and self.g.win.reveal(self.entry.path)))
        top.addWidget(icon_button("trash", "Delete", self._delete))
        lay.addLayout(top)
        self.video = QVideoWidget(); self.video.setStyleSheet("background:#000;border-radius:12px;")
        self.video.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lay.addWidget(self.video, 1)
        self.player = QMediaPlayer(self); self.audio = QAudioOutput(self); self.audio.setVolume(0.8)
        self.player.setAudioOutput(self.audio); self.player.setVideoOutput(self.video)
        self.player.positionChanged.connect(self._pos); self.player.durationChanged.connect(self._dur)
        bar = QHBoxLayout(); bar.setSpacing(8)
        self.b_play = icon_button("pause", "Play / pause (Space)", self._toggle)
        bar.addWidget(self.b_play)
        self.tc = QLabel("0:00 / 0:00"); self.tc.setStyleSheet("font-family:Consolas,monospace;color:#C9CBD3;")
        self.slider = QSlider(Qt.Horizontal); self.slider.setRange(0, 1000)
        self.slider.sliderMoved.connect(lambda v: self.player.setPosition(int(v / 1000 * self.player.duration())))
        bar.addWidget(self.slider, 1); bar.addWidget(self.tc)
        bar.addSpacing(10)
        bar.addWidget(text_button("Start", "frame_back", self._mark_a))
        bar.addWidget(text_button("End", "frame_fwd", self._mark_b))
        self.trim_lbl = muted("", False); bar.addWidget(self.trim_lbl)
        self.b_trim = text_button("Save trim", "scissors", self._save_trim); self.b_trim.setEnabled(False)
        bar.addWidget(self.b_trim)
        lay.addLayout(bar)

    def open(self, e: Entry):
        self.entry = e
        self.a, self.b = 0.0, 0.0
        self.trim_lbl.setText(""); self.b_trim.setEnabled(False)
        self.title.setText(e.label if e.kind == "clip" else os.path.splitext(os.path.basename(e.path))[0])
        self.sub.setText(" · ".join(x for x in (e.game, time.strftime("%b %d, %I:%M %p", time.localtime(e.mtime))) if x))
        self.sync_fav()
        self.player.setSource(QUrl.fromLocalFile(engine.preview_path(e.path)))
        self.player.play()
        self.b_play.setIcon(icons.icon("pause", "#ECEDF2"))

    def sync_fav(self):
        if self.entry:
            self.b_fav.setText("★ Favorited" if self.entry.fav else "☆ Favorite")

    def stop(self):
        self.player.stop()
        self.player.setSource(QUrl())

    def _back(self):
        self.stop(); self.back.emit()

    def _toggle(self):
        from PySide6.QtMultimedia import QMediaPlayer
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause(); self.b_play.setIcon(icons.icon("play", "#ECEDF2"))
        else:
            self.player.play(); self.b_play.setIcon(icons.icon("pause", "#ECEDF2"))

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Space:
            self._toggle(); return
        if ev.key() == Qt.Key_Escape:
            self._back(); return
        super().keyPressEvent(ev)

    def _pos(self, ms):
        d = max(1, self.player.duration())
        if not self.slider.isSliderDown():
            self.slider.setValue(int(ms / d * 1000))
        self.tc.setText(f"{mmss(ms / 1000)} / {mmss(d / 1000)}")

    def _dur(self, ms):
        if self.entry and not self.b:
            self.b = ms / 1000

    def _mark_a(self):
        self.a = self.player.position() / 1000; self._trim_text()

    def _mark_b(self):
        self.b = self.player.position() / 1000; self._trim_text()

    def _trim_text(self):
        ok = self.b - self.a > 0.5
        self.trim_lbl.setText(f"{mmss(self.a)} → {mmss(self.b)}" if ok else "Set an end after the start")
        self.b_trim.setEnabled(ok)

    def _save_trim(self):
        e = self.entry
        if not e:
            return
        from . import moments as M
        base, ext = os.path.splitext(e.path)
        out = f"{base} (trim {int(self.a)}-{int(self.b)}s).mp4"
        try:
            M.export_clip(e.path, self.a, self.b, out)
            self.g.win.toast(f"Saved {os.path.basename(out)}", "ok", 3500)
            self.g.reload()
        except Exception as ex:
            self.g.win.toast(f"Trim failed: {str(ex)[:200]}", "error", 6000)

    def _edit(self):
        e = self.entry
        if not e:
            return
        self.stop()
        self.g.edit(e, (self.a, self.b) if self.b - self.a > 0.5 else None)

    def _share(self):
        e = self.entry
        if e:
            self.g.share_menu(e, self.b_share)

    def _delete(self):
        e = self.entry
        if e and self.g.delete(e):
            self._back()


# ------------------------------------------------------------------ gallery page
class Gallery(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.entries: list[Entry] = []
        self.by_path: dict[str, Entry] = {}
        self.hover_row, self.hover_frac = -1, None
        self.hover_amount: dict[int, float] = {}
        self._hover_target = -1
        self._anim = QTimer(self, interval=16, timeout=self._animate)
        self.loader = _Loader(); self.loader.ready.connect(self._entry_ready)

        self.stack = QStackedWidget()
        outer = QVBoxLayout(self); outer.setContentsMargins(4, 4, 4, 4); outer.addWidget(self.stack)

        page = QWidget(); lay = QVBoxLayout(page); lay.setContentsMargins(6, 4, 6, 0); lay.setSpacing(10)
        head = QHBoxLayout()
        t = QLabel("Clips"); t.setStyleSheet("font-size:22pt;font-weight:800;")
        head.addWidget(t); head.addSpacing(12)
        self.count_lbl = muted("", False); head.addWidget(self.count_lbl); head.addStretch()
        self.search = QLineEdit(); self.search.setPlaceholderText("Search clips…"); self.search.setFixedWidth(220)
        self.search.textChanged.connect(lambda _: self._fill())
        head.addWidget(self.search)
        head.addWidget(text_button("Today's montage", "sparkles", self.todays_montage, "accent"))
        head.addWidget(text_button("Open folder", "folder", lambda: self.win.reveal(self.root())))
        head.addWidget(icon_button("replay", "Refresh", self.reload))
        lay.addLayout(head)
        fil = QHBoxLayout()
        self.kind_chips = Chips([("All", "all"), ("★ Favorites", "fav"), ("🔥 Highlights", "clip"),
                                 ("🎮 Sessions", "session"), ("⟲ Replays", "replay"), ("↗ Shared", "share")], "all")
        self.kind_chips.changed.connect(lambda _: self._fill())
        fil.addWidget(self.kind_chips)
        self.game_box = QHBoxLayout(); fil.addLayout(self.game_box); fil.addStretch()
        self.game_chips = None
        lay.addLayout(fil)
        self.banner = QWidget(); bl = QHBoxLayout(self.banner); bl.setContentsMargins(12, 8, 12, 8)
        self.banner.setStyleSheet("background:rgba(177,151,252,0.12);border-radius:10px;")
        self.banner_lbl = QLabel(""); self.banner_prog = QProgressBar(); self.banner_prog.setFixedWidth(220)
        bl.addWidget(QLabel("✨")); bl.addWidget(self.banner_lbl, 1); bl.addWidget(self.banner_prog)
        self.banner.hide(); lay.addWidget(self.banner)
        self.list = CardList(self)
        self.list.setItemDelegate(CardDelegate(self))
        self.list.itemClicked.connect(lambda it: self.open(it.data(Qt.UserRole)))
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context)
        lay.addWidget(self.list, 1)
        self.empty = QLabel("No captures yet.\n\nPress Alt+F9 in-game to record, Alt+F10 to save an Instant Replay,\n"
                            "or turn on Auto-record in Record — your best plays will appear here.")
        self.empty.setAlignment(Qt.AlignCenter); self.empty.setStyleSheet(f"color:{MUTED};font-size:12pt;")
        lay.addWidget(self.empty, 1); self.empty.hide()
        self.stack.addWidget(page)
        self.viewer = Viewer(self); self.viewer.back.connect(lambda: self._show(0))
        self.stack.addWidget(self.viewer)

    # ---- data
    def root(self):
        return self.win.panels["record"].cfg.out_folder()

    def _libfile(self):
        return os.path.join(self.root(), ".killcam-library.json")

    def favorites(self) -> set:
        import json
        try:
            with open(self._libfile(), encoding="utf-8") as f:
                rel = json.load(f).get("favorites", [])
            return {os.path.normpath(os.path.join(self.root(), r)) for r in rel}
        except Exception:
            return set()

    def _save_favs(self, favs: set):
        import json
        data = {"favorites": sorted(os.path.relpath(p, self.root()) for p in favs if os.path.exists(p))}
        try:
            with open(self._libfile(), "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
        except OSError as ex:
            self.win.toast(f"Couldn't save favourites: {ex}", "error")

    def toggle_fav(self, e: Entry):
        if not e:
            return
        favs = self.favorites()
        p = os.path.normpath(e.path)
        e.fav = p not in favs
        (favs.add if e.fav else favs.discard)(p)
        self._save_favs(favs)
        self.list.viewport().update()
        if self.stack.currentIndex() == 1:
            self.viewer.sync_fav()
        if (self.kind_chips.value() or "all") == "fav" and not e.fav:
            self._fill()

    def reload(self):
        self.entries = scan(self.root())
        old = self.by_path
        for e in self.entries:                  # keep durations/frames already loaded
            o = old.get(e.path)
            if o and abs(o.mtime - e.mtime) < 1:
                e.duration, e.frames = o.duration, o.frames
        self.by_path = {e.path: e for e in self.entries}
        favs = self.favorites()
        for e in self.entries:
            e.fav = os.path.normpath(e.path) in favs
        games = sorted({e.game for e in self.entries if e.game})
        if self.game_chips:
            self.game_chips.setParent(None)
        cur = self.game_chips.value() if self.game_chips else "all"
        self.game_chips = Chips([("All games", "all")] + [(g, g) for g in games], cur if cur in games else "all")
        self.game_chips.changed.connect(lambda _: self._fill())
        self.game_box.addWidget(self.game_chips)
        self.game_chips.setVisible(len(games) > 0)
        self._fill()
        self.loader.submit([e for e in self.entries if not e.frames])

    def _visible(self) -> list[Entry]:
        k = self.kind_chips.value() or "all"
        g = self.game_chips.value() if self.game_chips else "all"
        q = self.search.text().strip().lower()
        return [e for e in self.entries if (k == "all" or e.kind == k or (k == "share" and e.kind == "trim")
                                            or (k == "fav" and e.fav)) and (g in (None, "all") or e.game == g)
                and (not q or q in (e.label + " " + os.path.basename(e.path) + " " + e.game).lower())]

    def _fill(self):
        vis = self._visible()
        self.list.clear()
        for e in vis:
            it = QListWidgetItem(); it.setData(Qt.UserRole, e); it.setSizeHint(self.card_size())
            self.list.addItem(it)
        clips = sum(1 for e in self.entries if e.kind == "clip")
        self.count_lbl.setText(f"{clips} highlights · {len(self.entries) - clips} recordings")
        self.list.setVisible(bool(vis)); self.empty.setVisible(not vis)
        self.hover_amount.clear()

    def _entry_ready(self, path):
        for i in range(self.list.count()):
            e = self.list.item(i).data(Qt.UserRole)
            if e.path == path:
                self.list.update(self.list.visualRect(self.list.indexFromItem(self.list.item(i))))
                break

    # ---- layout
    def card_size(self) -> QSize:
        w = max(300, self.list.viewport().width() if hasattr(self, "list") else 900)
        cols = max(1, int(w // 300))
        cw = int((w - 12) / cols) - 8
        return QSize(cw, int((cw - 28) * 9 / 16) + 72)

    def relayout(self):
        s = self.card_size()
        self.list.setGridSize(QSize(s.width() + 8, s.height() + 8))
        for i in range(self.list.count()):
            self.list.item(i).setSizeHint(s)

    # ---- hover animation
    def set_hover(self, row, frac):
        changed = row != self.hover_row or frac != self.hover_frac
        self.hover_row, self.hover_frac = row, frac
        self._hover_target = row
        if row >= 0:
            self.hover_amount.setdefault(row, 0.0)
        if changed:
            self.list.viewport().update()
        if not self._anim.isActive():
            self._anim.start()

    def _animate(self):
        done = True
        for row in list(self.hover_amount):
            tgt = 1.0 if row == self._hover_target else 0.0
            v = self.hover_amount[row]
            v += (tgt - v) * 0.28
            if abs(tgt - v) < 0.01:
                v = tgt
            else:
                done = False
            if v == 0.0 and tgt == 0.0:
                del self.hover_amount[row]
            else:
                self.hover_amount[row] = v
        self.list.viewport().update()
        if done:
            self._anim.stop()

    # ---- actions
    def _show(self, i):
        self.stack.setCurrentIndex(i)
        fade(self.stack.currentWidget(), 160)
        if i == 0:
            self.list.setFocus()

    def open(self, e: Entry):
        if e:
            self.viewer.open(e); self._show(1); self.viewer.setFocus()

    def edit(self, e: Entry, rng=None):
        self.win.add_media(e.path, open_it=False)
        dur = e.duration or engine.media_duration(e.path)
        a, b = rng or (0.0, dur)
        from .engine import Clip
        self.win.set_mode("editor")
        self.win.add_clips([Clip(e.path, round(a, 2), round(b, 2), label=e.label if e.kind == "clip" else "")],
                           f"Add {e.label or 'clip'}")
        self.win.timeline.canvas.zoom_to_fit()

    def share_menu(self, e: Entry, anchor):
        m = QMenu(self)
        sess = None
        if e.kind == "session":
            from . import moments as M
            sess = M.load_session(e.path)
        self._share_items(m, e, sess)
        m.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))

    def _share_items(self, m: QMenu, e: Entry, sess=None):
        m.addAction(icons.icon("copy"), "Copy video — paste into Discord (Ctrl+V)", lambda: self.win.copy_file(e.path))
        if self.win.settings.get("discord_webhook"):
            m.addAction(icons.icon("send"), "Post to my Discord channel", lambda: self.win.post_discord(e.path))
        m.addSeparator()
        for lab, preset, mb in [("Discord · under 10 MB", "x720", 10), ("Discord Nitro · 50 MB", "yt1080", 50),
                                ("TikTok / Shorts / Reels · 9:16", "vert_blur", 0), ("YouTube 1080p60", "yt1080", 0)]:
            m.addAction(lab, lambda p=preset, mb=mb, lab=lab: self.win.quick_share(e.path, p, mb, lab, sess))
        m.addSeparator()
        v = m.addAction("Include voice chat"); v.setCheckable(True)
        v.setChecked(self.win.settings.get("share_voice", True))
        v.toggled.connect(lambda on: (self.win.settings.__setitem__("share_voice", on), self.win._save_settings()))
        b = m.addAction("Add my branding"); b.setCheckable(True)
        b.setChecked(self.win.settings.get("brand_on", False))
        b.toggled.connect(lambda on: (self.win.settings.__setitem__("brand_on", on), self.win._save_settings()))

    def delete(self, e: Entry) -> bool:
        if QMessageBox.question(self, "Delete", f"Permanently delete {os.path.basename(e.path)}? This can't be undone.") \
                != QMessageBox.Yes:
            return False
        if any(c.path == e.path for c in self.win.project.clips):
            self.win.toast("That file is used on the timeline", "warn"); return False
        from . import moments as M
        try:
            os.remove(e.path)
            if e.kind == "session":
                sc = M.sidecar_path(e.path)
                if os.path.exists(sc):
                    os.remove(sc)
                hl = os.path.splitext(e.path)[0] + " - Highlights"
                if os.path.isdir(hl):
                    shutil.rmtree(hl, ignore_errors=True)
            self.win.toast(f"Deleted {os.path.basename(e.path)}", "info")
        except OSError as ex:
            self.win.toast(f"Couldn't delete: {ex}", "error"); return False
        self.reload()
        return True

    def todays_montage(self):
        """Best plays of the day, cut to the beat (if music is set in Audio), opened in the editor."""
        import datetime
        today = datetime.date.today()
        is_today = lambda e: datetime.date.fromtimestamp(e.mtime) == today
        clips = [e for e in self.entries if e.kind == "clip" and is_today(e)]
        src = clips or [e for e in self.entries if e.kind in ("session", "replay") and is_today(e)]
        if not src:
            self.win.toast("Nothing captured today yet — play a match first", "warn"); return
        favs = [e for e in src if e.fav]
        src = sorted(favs + [e for e in src if not e.fav], key=lambda e: e.mtime)[:30]
        self.win.make_montage([e.path for e in src], f"Today's montage — {today:%b %d}")

    def _context(self, pos):
        it = self.list.itemAt(pos)
        if not it:
            return
        e: Entry = it.data(Qt.UserRole)
        m = QMenu(self)
        m.addAction(icons.icon("play"), "Open", lambda: self.open(e))
        m.addAction("★ Remove from favorites" if e.fav else "☆ Add to favorites", lambda: self.toggle_fav(e))
        m.addAction(icons.icon("film"), "Edit in Killcam", lambda: self.edit(e))
        if e.kind == "session":
            m.addAction(icons.icon("sparkles"), "Find best moments", lambda: self.win.process_session(e.path, e.game))
        sh = m.addMenu(icons.icon("export"), "Share")
        self._share_items(sh, e, None)
        m.addAction(icons.icon("folder"), "Show in folder", lambda: self.win.reveal(e.path))
        m.addSeparator()
        m.addAction(icons.icon("trash"), "Delete", lambda: self.delete(e))
        m.exec(self.list.viewport().mapToGlobal(pos))

    # ---- progress (moment scans, quick share)
    def set_progress(self, f: Optional[float], msg: str = ""):
        self.banner.setVisible(f is not None)
        if f is not None:
            self.banner_prog.setValue(int(f * 100)); self.banner_lbl.setText(msg or "Working…")


def fade(w: QWidget, ms: int = 180):
    """Fade a page in. The effect is removed afterwards so it costs nothing once shown."""
    if w is None:
        return
    eff = QGraphicsOpacityEffect(w); w.setGraphicsEffect(eff)
    a = QPropertyAnimation(eff, b"opacity", w); a.setDuration(ms)
    a.setStartValue(0.0); a.setEndValue(1.0); a.setEasingCurve(QEasingCurve.OutCubic)
    a.finished.connect(lambda: w.setGraphicsEffect(None))
    a.start(QPropertyAnimation.DeleteWhenStopped)
