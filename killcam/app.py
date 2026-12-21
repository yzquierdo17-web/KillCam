"""Killcam - pro gameplay video editor (Windows desktop, PySide6)."""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys

from PySide6.QtCore import Qt, QThread, Signal, QSize, QTimer, QUrl
from PySide6.QtGui import QAction, QKeySequence, QIcon, QShortcut, QColor, QDesktopServices, QPixmap, QPainter
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QListWidget, QListWidgetItem,
    QLabel, QFileDialog, QComboBox, QDoubleSpinBox, QSpinBox, QLineEdit, QCheckBox, QProgressBar, QMessageBox,
    QSplitter, QTabWidget, QFormLayout, QSlider, QColorDialog, QDialog, QRadioButton, QToolBar, QToolButton,
    QAbstractItemView, QScrollArea, QFrame, QMenu, QGridLayout, QSizePolicy,
)

from . import engine
from .assets import AssetCache
from .engine import Clip, Project, TextStyle, PRESETS, COLOR_GRADES, TEXT_POSITIONS, TEXT_ANIMS, FONTS, ENCODERS
from .monitor import Monitor
from .theme import STYLE, ACCENT, fmt_short, fmt_tc
from .timeline import Timeline

APP = "Killcam"
VERSION = "2.0"
VIDEO_EXT = (".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".ts", ".m4v")
VIDEO_FILTER = "Videos (*.mp4 *.mkv *.mov *.avi *.webm *.flv *.ts *.m4v);;All files (*)"
AUDIO_FILTER = "Audio (*.mp3 *.wav *.m4a *.aac *.ogg *.flac)"
AUTOSAVE = os.path.join(engine.app_data_dir(), "autosave.killcam")
SETTINGS = os.path.join(engine.app_data_dir(), "settings.json")

TRANSITIONS = {"None": "None", "Fade": "fade", "Dip to black": "fadeblack", "Flash": "fadewhite",
               "Dissolve": "dissolve", "Slide left": "slideleft", "Slide up": "slideup",
               "Wipe": "wipeleft", "Smooth wipe": "smoothleft", "Circle open": "circleopen",
               "Radial": "radial", "Pixelize": "pixelize", "Zoom in": "zoomin", "Squeeze": "squeezeh"}
QUALITY = [("Maximum", 16), ("High", 19), ("Balanced", 22), ("Small file", 26)]


def open_folder(path):
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    if engine.IS_WIN:
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)], stdin=subprocess.DEVNULL) if os.path.isfile(path) \
            else os.startfile(folder)  # type: ignore[attr-defined]
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))


def panel(title: str | None = None) -> tuple[QWidget, QVBoxLayout]:
    w = QWidget(); w.setObjectName("panel")
    lay = QVBoxLayout(w); lay.setContentsMargins(10, 10, 10, 10); lay.setSpacing(8)
    if title:
        l = QLabel(title); l.setObjectName("h1"); lay.addWidget(l)
    return w, lay


# ============================================================ workers
class Worker(QThread):
    progress = Signal(float, float)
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


# ============================================================ history
class History:
    """Snapshot undo/redo of the whole project (projects are small JSON)."""

    def __init__(self, project: Project):
        self.project = project
        self.states = [json.dumps(project.to_dict())]
        self.labels = ["Open"]
        self.idx = 0
        self.saved_idx = 0

    def commit(self, label: str) -> bool:
        s = json.dumps(self.project.to_dict())
        if s == self.states[self.idx]:
            return False
        del self.states[self.idx + 1:]; del self.labels[self.idx + 1:]
        self.states.append(s); self.labels.append(label)
        if len(self.states) > 200:
            self.states.pop(0); self.labels.pop(0); self.saved_idx -= 1
        self.idx = len(self.states) - 1
        return True

    def _restore(self):
        p = Project.from_dict(json.loads(self.states[self.idx]))
        self.project.__dict__.update(p.__dict__)          # keep the same object everyone references

    def undo(self):
        if self.idx > 0:
            lab = self.labels[self.idx]; self.idx -= 1; self._restore(); return lab
        return None

    def redo(self):
        if self.idx < len(self.states) - 1:
            self.idx += 1; self._restore(); return self.labels[self.idx]
        return None

    def reset(self):
        self.states = [json.dumps(self.project.to_dict())]; self.labels = ["Open"]
        self.idx = self.saved_idx = 0

    @property
    def dirty(self):
        return self.idx != self.saved_idx


# ============================================================ colour button
class ColorButton(QPushButton):
    changed = Signal(str)

    def __init__(self, color="#FFFFFF"):
        super().__init__()
        self.setFixedSize(34, 26)
        self.set_color(color)
        self.clicked.connect(self._pick)

    def set_color(self, c):
        self.color = c
        self.setStyleSheet(f"background:{c}; border:1px solid #555; border-radius:5px;")

    def _pick(self):
        c = QColorDialog.getColor(QColor(self.color), self, "Text colour")
        if c.isValid():
            self.set_color(c.name().upper()); self.changed.emit(self.color)


# ============================================================ inspector
class Inspector(QWidget):
    changed = Signal(str)            # label for undo

    def __init__(self, parent=None):
        super().__init__(parent)
        self.clip: Clip | None = None
        self._loading = False
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        self.head = QLabel("No clip selected"); self.head.setObjectName("h1")
        self.sub = QLabel("Select a clip on the timeline to edit it."); self.sub.setObjectName("muted")
        self.sub.setWordWrap(True)
        lay.addWidget(self.head); lay.addWidget(self.sub)
        self.tabs = QTabWidget(); lay.addWidget(self.tabs, 1)

        def form():
            w = QWidget(); f = QFormLayout(w); f.setLabelAlignment(Qt.AlignLeft)
            f.setVerticalSpacing(10); f.setContentsMargins(2, 12, 2, 2)
            sa = QScrollArea(); sa.setWidget(w); sa.setWidgetResizable(True); sa.setFrameShape(QFrame.NoFrame)
            return sa, f

        def dspin(lo, hi, step=0.1, dec=2, suffix=" s"):
            s = QDoubleSpinBox(); s.setRange(lo, hi); s.setSingleStep(step); s.setDecimals(dec); s.setSuffix(suffix)
            return s

        # --- Clip
        t, f = form()
        self.label = QLineEdit(); self.label.setPlaceholderText("Clip name, e.g. Triple kill")
        self.start = dspin(0, 1e6, 0.1, 2); self.end = dspin(0, 1e6, 0.1, 2)
        self.length = QLabel("–"); self.length.setObjectName("muted")
        self.speed = QComboBox()
        for lab, v in [("0.25×  super slow-mo", .25), ("0.5×  slow-mo", .5), ("0.75×", .75), ("1×  normal", 1.0),
                       ("1.25×", 1.25), ("1.5×", 1.5), ("2×  fast", 2.0), ("4×  speed ramp", 4.0)]:
            self.speed.addItem(lab, v)
        f.addRow("Name", self.label); f.addRow("Source in", self.start); f.addRow("Source out", self.end)
        f.addRow("Length", self.length); f.addRow("Speed", self.speed)
        self.tabs.addTab(t, "Clip")

        # --- Look
        t, f = form()
        self.color = QComboBox(); self.color.addItems(list(COLOR_GRADES))
        self.zoom = QSlider(Qt.Horizontal); self.zoom.setRange(100, 250)
        self.zoom_lbl = QLabel("1.00×"); self.zoom_lbl.setFixedWidth(42)
        zr = QHBoxLayout(); zr.addWidget(self.zoom); zr.addWidget(self.zoom_lbl)
        self.zx = QSlider(Qt.Horizontal); self.zx.setRange(0, 100)
        self.zy = QSlider(Qt.Horizontal); self.zy.setRange(0, 100)
        self.fade_in = dspin(0, 5); self.fade_out = dspin(0, 5)
        f.addRow("Color grade", self.color); f.addRow("Punch-in zoom", zr)
        f.addRow("Zoom focus ↔", self.zx); f.addRow("Zoom focus ↕", self.zy)
        f.addRow("Fade in", self.fade_in); f.addRow("Fade out", self.fade_out)
        hint = QLabel("Tip: zoom 1.3–1.6× on the crosshair makes kills hit harder.")
        hint.setObjectName("muted"); hint.setWordWrap(True); f.addRow(hint)
        self.tabs.addTab(t, "Look")

        # --- Text
        t, f = form()
        self.text = QLineEdit(); self.text.setPlaceholderText("e.g. TRIPLE KILL")
        self.font_ = QComboBox(); self.font_.addItems(list(FONTS))
        self.tsize = QSlider(Qt.Horizontal); self.tsize.setRange(3, 20)
        self.tcolor = ColorButton(); self.tout = ColorButton("#000000")
        sw = QHBoxLayout(); sw.addWidget(self.tcolor); sw.addWidget(QLabel("outline")); sw.addWidget(self.tout)
        for c in ("#FFFFFF", ACCENT, "#FFD43B", "#51CF66", "#4DABF7"):
            b = QPushButton(); b.setFixedSize(20, 20)
            b.setStyleSheet(f"background:{c}; border-radius:10px; border:1px solid #444;")
            b.clicked.connect(lambda _=False, c=c: (self.tcolor.set_color(c), self._emit("Text colour")))
            sw.addWidget(b)
        sw.addStretch()
        self.tbox = QCheckBox("Background box")
        self.tpos = QComboBox(); self.tpos.addItems(list(TEXT_POSITIONS))
        self.tanim = QComboBox(); self.tanim.addItems(TEXT_ANIMS)
        self.tstart = dspin(0, 600); self.tdur = dspin(0, 600); self.tdur.setSpecialValueText("Whole clip")
        f.addRow("Text", self.text); f.addRow("Font", self.font_); f.addRow("Size", self.tsize)
        f.addRow("Colour", sw); f.addRow("", self.tbox); f.addRow("Position", self.tpos)
        f.addRow("Animation", self.tanim); f.addRow("Starts at", self.tstart); f.addRow("Duration", self.tdur)
        self.tabs.addTab(t, "Text")

        # --- Audio
        t, f = form()
        self.vol = QSlider(Qt.Horizontal); self.vol.setRange(0, 200)
        self.vol_lbl = QLabel("100%"); self.vol_lbl.setFixedWidth(42)
        vr = QHBoxLayout(); vr.addWidget(self.vol); vr.addWidget(self.vol_lbl)
        self.mute = QCheckBox("Mute game audio for this clip")
        f.addRow("Volume", vr); f.addRow("", self.mute)
        n = QLabel("Fades on the Look tab also fade the audio. Music and loudness are set in Export.")
        n.setObjectName("muted"); n.setWordWrap(True); f.addRow(n)
        self.tabs.addTab(t, "Audio")

        for w in (self.start, self.end, self.fade_in, self.fade_out, self.tstart, self.tdur):
            w.valueChanged.connect(lambda *_: self._emit("Edit clip"))
        for w in (self.speed, self.color, self.font_, self.tpos, self.tanim):
            w.currentIndexChanged.connect(lambda *_: self._emit("Edit clip"))
        for w in (self.zoom, self.zx, self.zy, self.tsize, self.vol):
            w.valueChanged.connect(lambda *_: self._emit("Adjust"))
        for w in (self.text, self.label):
            w.textChanged.connect(lambda *_: self._emit("Edit text"))
        for w in (self.tbox, self.mute):
            w.toggled.connect(lambda *_: self._emit("Edit clip"))
        self.tcolor.changed.connect(lambda *_: self._emit("Text colour"))
        self.tout.changed.connect(lambda *_: self._emit("Text colour"))
        self.set_clip(None, -1)

    def set_clip(self, c: Clip | None, idx: int):
        self.clip = c
        self.tabs.setEnabled(c is not None)
        if not c:
            self.head.setText("No clip selected"); self.sub.setVisible(True)
            return
        self.sub.setVisible(False)
        self.head.setText(f"Clip {idx + 1}" + (f"  ·  {c.label}" if c.label else ""))
        self._loading = True
        try:
            dur = engine.probe(c.path).duration
            self.start.setMaximum(dur); self.end.setMaximum(dur)
            self.label.setText(c.label); self.start.setValue(c.start); self.end.setValue(c.end)
            i = self.speed.findData(c.speed); self.speed.setCurrentIndex(i if i >= 0 else 3)
            self.color.setCurrentText(c.color); self.zoom.setValue(int(c.zoom * 100))
            self.zx.setValue(int(c.zoom_x * 100)); self.zy.setValue(int(c.zoom_y * 100))
            self.fade_in.setValue(c.fade_in); self.fade_out.setValue(c.fade_out)
            ts = c.text
            self.text.setText(ts.text); self.font_.setCurrentText(ts.font); self.tsize.setValue(int(ts.size))
            self.tcolor.set_color(ts.color); self.tout.set_color(ts.outline); self.tbox.setChecked(ts.box)
            self.tpos.setCurrentText(ts.position); self.tanim.setCurrentText(ts.anim)
            self.tstart.setValue(ts.start); self.tdur.setValue(ts.duration)
            self.vol.setValue(int(c.volume * 100)); self.mute.setChecked(c.mute)
            self._labels()
        finally:
            self._loading = False

    def _labels(self):
        c = self.clip
        self.length.setText(f"{fmt_short(c.length)}  ({c.length:.2f} s on timeline)")
        self.zoom_lbl.setText(f"{self.zoom.value() / 100:.2f}×"); self.vol_lbl.setText(f"{self.vol.value()}%")

    def _emit(self, label):
        if self._loading or not self.clip:
            return
        c = self.clip
        s, e = self.start.value(), self.end.value()
        if e > s + 0.1:
            c.start, c.end = s, e
        c.label = self.label.text(); c.speed = self.speed.currentData()
        c.color = self.color.currentText(); c.zoom = self.zoom.value() / 100
        c.zoom_x = self.zx.value() / 100; c.zoom_y = self.zy.value() / 100
        c.fade_in = self.fade_in.value(); c.fade_out = self.fade_out.value()
        c.text = TextStyle(self.text.text(), self.font_.currentText(), float(self.tsize.value()),
                           self.tcolor.color, self.tout.color, self.tbox.isChecked(), self.tpos.currentText(),
                           self.tanim.currentText(), self.tstart.value(), self.tdur.value())
        c.volume = self.vol.value() / 100; c.mute = self.mute.isChecked()
        self._labels()
        self.changed.emit(label)


# ============================================================ export dialog
class ExportDialog(QDialog):
    def __init__(self, project: Project, parent=None, last_dir=""):
        super().__init__(parent)
        self.setWindowTitle("Export")
        self.setMinimumWidth(560)
        self.project = project
        self.worker = None
        self.out_path = ""
        lay = QVBoxLayout(self); lay.setContentsMargins(20, 18, 20, 18); lay.setSpacing(12)
        h = QLabel("Export video"); h.setStyleSheet("font-size:15pt; font-weight:700;")
        lay.addWidget(h)
        self.summary = QLabel(); self.summary.setObjectName("muted"); lay.addWidget(self.summary)

        f = QFormLayout(); f.setVerticalSpacing(10)
        self.path = QLineEdit(os.path.join(last_dir or os.path.expanduser("~/Videos"), "killcam_edit.mp4"))
        b = QPushButton("Browse…"); b.clicked.connect(self._browse)
        pr = QHBoxLayout(); pr.addWidget(self.path, 1); pr.addWidget(b)
        f.addRow("Save to", pr)
        self.single = QRadioButton("Full edit as one video"); self.single.setChecked(True)
        self.each = QRadioButton("Each clip as its own video (great for Shorts batches)")
        mv = QVBoxLayout(); mv.addWidget(self.single); mv.addWidget(self.each)
        f.addRow("Output", mv)
        self.preset = QComboBox()
        for k, p in PRESETS.items():
            self.preset.addItem(p.label, k)
        self.preset.setCurrentIndex(self.preset.findData(project.preset))
        self.fps = QComboBox(); self.fps.addItems(["30", "60", "120"]); self.fps.setCurrentText(str(project.fps))
        self.enc = QComboBox(); self.enc.addItem("Detecting hardware encoders…", project.encoder); self.enc.setEnabled(False)
        self.qual = QComboBox()
        for lab, q in QUALITY:
            self.qual.addItem(lab, q)
        self.qual.setCurrentIndex(min(range(len(QUALITY)), key=lambda i: abs(QUALITY[i][1] - project.quality)))
        f.addRow("Format", self.preset); f.addRow("Frame rate", self.fps)
        f.addRow("Encoder", self.enc); f.addRow("Quality", self.qual)

        self.loud = QCheckBox("Normalize loudness to −14 LUFS (YouTube / TikTok standard)")
        self.loud.setChecked(project.loudness)
        f.addRow("Audio", self.loud)
        self.music = QLineEdit(project.music_path); self.music.setPlaceholderText("No background music")
        mb = QPushButton("Choose…"); mb.clicked.connect(self._music)
        mc = QPushButton("✕"); mc.setFixedWidth(30); mc.clicked.connect(lambda: self.music.clear())
        mr = QHBoxLayout(); mr.addWidget(self.music, 1); mr.addWidget(mb); mr.addWidget(mc)
        f.addRow("Music", mr)
        self.mvol = QSlider(Qt.Horizontal); self.mvol.setRange(0, 100); self.mvol.setValue(int(project.music_volume * 100))
        self.duck = QCheckBox("Auto-duck music when the game gets loud"); self.duck.setChecked(project.music_duck)
        f.addRow("Music volume", self.mvol); f.addRow("", self.duck)
        lay.addLayout(f)

        self.bar = QProgressBar(); self.bar.setRange(0, 1000); self.bar.setTextVisible(False); self.bar.setVisible(False)
        self.status = QLabel(""); self.status.setObjectName("muted")
        lay.addWidget(self.bar); lay.addWidget(self.status)
        br = QHBoxLayout(); br.addStretch()
        self.reveal = QPushButton("Show in folder"); self.reveal.setVisible(False)
        self.reveal.clicked.connect(lambda: open_folder(self.out_path))
        self.close_btn = QPushButton("Close"); self.close_btn.clicked.connect(self._close)
        self.go = QPushButton("Export"); self.go.setObjectName("accent"); self.go.clicked.connect(self._start)
        br.addWidget(self.reveal); br.addWidget(self.close_btn); br.addWidget(self.go)
        lay.addLayout(br)
        self.preset.currentIndexChanged.connect(self._summary); self._summary()

        self._det = Worker(lambda w: engine.detect_encoders())
        self._det.done.connect(self._encoders)
        self._det.start()

    def _encoders(self, encs):
        self.enc.clear()
        for e in encs:
            self.enc.addItem(ENCODERS[e], e)
        gpu = next((e for e in encs if not e.startswith("lib") and e.startswith("h264")), None)
        want = self.project.encoder if self.project.encoder in encs else (gpu or "libx264")
        self.enc.setCurrentIndex(max(0, self.enc.findData(want)))
        self.enc.setEnabled(True)

    def _summary(self):
        p = PRESETS[self.preset.currentData()]
        self.summary.setText(f"{len(self.project.clips)} clips  ·  {fmt_short(self.project.total_length())} long  ·  "
                             f"{p.width}×{p.height}")

    def _browse(self):
        p, _ = QFileDialog.getSaveFileName(self, "Export to", self.path.text(), "MP4 video (*.mp4)")
        if p:
            self.path.setText(p if p.lower().endswith(".mp4") else p + ".mp4")

    def _music(self):
        p, _ = QFileDialog.getOpenFileName(self, "Background music", "", AUDIO_FILTER)
        if p:
            self.music.setText(p)

    def apply(self):
        p = self.project
        p.preset = self.preset.currentData(); p.fps = int(self.fps.currentText())
        p.encoder = self.enc.currentData() or "libx264"; p.quality = self.qual.currentData()
        p.loudness = self.loud.isChecked(); p.music_path = self.music.text().strip()
        p.music_volume = self.mvol.value() / 100; p.music_duck = self.duck.isChecked()

    def _start(self):
        self.apply()
        pre = PRESETS[self.project.preset]
        if pre.max_seconds and self.single.isChecked() and self.project.total_length() > pre.max_seconds:
            if QMessageBox.question(self, APP, f"This edit is {fmt_short(self.project.total_length())} long — "
                                    f"Shorts/TikTok/Reels usually cap at {int(pre.max_seconds)} s. Export anyway?"
                                    ) != QMessageBox.Yes:
                return
        out = self.path.text().strip()
        if not out:
            return
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        snapshot = copy.deepcopy(self.project)
        each = self.each.isChecked()
        self.out_path = os.path.dirname(os.path.abspath(out)) if each else out

        def job(w: Worker):
            prog = lambda f, eta: w.progress.emit(f, eta)
            cancel = lambda: w.cancel
            if each:
                base = os.path.splitext(os.path.basename(out))[0]
                return engine.export_clips_separately(snapshot, os.path.dirname(os.path.abspath(out)), base,
                                                      prog, cancel)
            engine.run_export(snapshot, out, prog, cancel)
            return [out]

        self.worker = Worker(job)
        self.worker.progress.connect(self._progress)
        self.worker.done.connect(self._done)
        self.worker.failed.connect(self._failed)
        self.go.setEnabled(False); self.close_btn.setText("Cancel"); self.reveal.setVisible(False)
        self.bar.setVisible(True); self.bar.setValue(0); self.status.setText("Starting…")
        self.worker.start()

    def _progress(self, f, eta):
        self.bar.setValue(int(f * 1000))
        e = f"  ·  about {int(eta // 60)}m {int(eta % 60)}s left" if eta and eta > 0 else ""
        self.status.setText(f"Rendering {f * 100:.0f}%{e}")

    def _done(self, outs):
        self.worker = None
        self.bar.setValue(1000); self.go.setEnabled(True); self.close_btn.setText("Close")
        self.status.setText(f"✓ Done — {len(outs)} file(s) exported." if len(outs) > 1 else f"✓ Done — {outs[0]}")
        self.reveal.setVisible(True)

    def _failed(self, msg):
        self.worker = None
        self.go.setEnabled(True); self.close_btn.setText("Close"); self.bar.setVisible(False)
        self.status.setText("Cancelled." if "cancelled" in msg.lower() else "Export failed.")
        if "cancelled" not in msg.lower():
            QMessageBox.warning(self, APP, msg[-2000:])

    def _close(self):
        if self.worker:
            self.worker.cancel = True
        else:
            self.apply(); self.accept()

    def closeEvent(self, e):
        if self.worker:
            self.worker.cancel = True; self.worker.wait(3000)
        self.apply()
        super().closeEvent(e)


# ============================================================ highlight list item
class HighlightRow(QWidget):
    def __init__(self, h: engine.Highlight, pm: QPixmap | None):
        super().__init__()
        lay = QHBoxLayout(self); lay.setContentsMargins(4, 2, 4, 2)
        img = QLabel(); img.setFixedSize(96, 54)
        if pm:
            img.setPixmap(pm.scaled(96, 54, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
        img.setStyleSheet("border-radius:4px; background:#000;")
        lay.addWidget(img)
        col = QVBoxLayout(); col.setSpacing(2)
        t = QLabel(f"<b>{h.label}</b>  <span style='color:#8A8D9A'>@ {fmt_short(h.time)}</span>")
        bar = QProgressBar(); bar.setRange(0, 100); bar.setValue(int(h.score * 100)); bar.setTextVisible(False)
        bar.setFixedHeight(6)
        sc = QLabel(f"Intensity {int(h.score * 100)}  ·  {h.end - h.start:.1f} s"); sc.setObjectName("muted")
        col.addWidget(t); col.addWidget(bar); col.addWidget(sc)
        lay.addLayout(col, 1)


# ============================================================ main window
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.resize(1600, 960)
        self.project = Project()
        self.history = History(self.project)
        self.project_path = ""
        self.media: dict[str, engine.MediaInfo] = {}
        self.highlights: dict[str, list[engine.Highlight]] = {}
        self.assets = AssetCache(self)
        self.settings = self._load_settings()
        self.workers: list = []
        self._commit_timer = QTimer(self, singleShot=True, interval=450)
        self._commit_timer.timeout.connect(lambda: self._commit(self._pending_label))
        self._pending_label = "Edit"

        self._build()
        self._shortcuts()
        self.setAcceptDrops(True)
        self._autosave_timer = QTimer(self, interval=30000); self._autosave_timer.timeout.connect(self._autosave)
        self._autosave_timer.start()
        self._refresh_all()
        QTimer.singleShot(400, self._offer_recovery)

    # ------------------------------------------------ layout
    def _build(self):
        tb = QToolBar(); tb.setMovable(False); tb.setIconSize(QSize(18, 18)); self.addToolBar(tb)
        logo = QLabel(f"  <span style='color:{ACCENT}; font-weight:800; font-size:14pt'>KILLCAM</span>  ")
        tb.addWidget(logo)

        def act(text, tip, fn, key=None):
            a = QAction(text, self); a.setToolTip(tip + (f"  ({key})" if key else "")); a.triggered.connect(fn)
            tb.addAction(a); return a
        self.a_undo = act("↶ Undo", "Undo", self.undo, "Ctrl+Z")
        self.a_redo = act("↷ Redo", "Redo", self.redo, "Ctrl+Shift+Z")
        tb.addSeparator()
        act("＋ Import", "Import gameplay videos", self.import_videos, "Ctrl+I")
        act("✂ Split", "Split clip at playhead", self.split_at_playhead, "S")
        act("⧉ Duplicate", "Duplicate selected clip", self.duplicate_clip, "Ctrl+D")
        act("🗑 Delete", "Delete selected clip", self.delete_clip, "Del")
        tb.addSeparator()
        tb.addWidget(QLabel(" Transition "))
        self.trans = QComboBox(); self.trans.addItems(list(TRANSITIONS)); tb.addWidget(self.trans)
        self.tdur = QDoubleSpinBox(); self.tdur.setRange(0.1, 2.0); self.tdur.setSingleStep(0.05)
        self.tdur.setSuffix(" s"); tb.addWidget(self.tdur)
        tb.addWidget(QLabel("   Format "))
        self.fmt = QComboBox(); self.fmt.setMinimumContentsLength(22)
        self.fmt.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        for k, p in PRESETS.items():
            self.fmt.addItem(p.label, k)
        tb.addWidget(self.fmt)
        spacer = QWidget(); spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        ex = QPushButton("⬆  Export"); ex.setObjectName("accent"); ex.clicked.connect(self.export)
        tb.addWidget(ex)
        self.trans.currentTextChanged.connect(self._project_settings_changed)
        self.tdur.valueChanged.connect(self._project_settings_changed)
        self.fmt.currentIndexChanged.connect(self._project_settings_changed)

        # left: media + highlights
        left, ll = panel()
        self.left_tabs = QTabWidget(); ll.addWidget(self.left_tabs)
        mw = QWidget(); ml = QVBoxLayout(mw); ml.setContentsMargins(0, 8, 0, 0)
        ib = QPushButton("＋  Import gameplay"); ib.clicked.connect(self.import_videos); ml.addWidget(ib)
        self.bin = QListWidget(); self.bin.setIconSize(QSize(112, 63)); self.bin.setSpacing(2)
        self.bin.itemDoubleClicked.connect(lambda it: self.open_in_source(it.data(Qt.UserRole)))
        self.bin.setContextMenuPolicy(Qt.CustomContextMenu)
        self.bin.customContextMenuRequested.connect(self._bin_menu)
        ml.addWidget(self.bin, 1)
        tip = QLabel("Double-click to open in the Source monitor. Drag files from Explorer onto the window.")
        tip.setObjectName("muted"); tip.setWordWrap(True); ml.addWidget(tip)
        self.left_tabs.addTab(mw, "Media")

        hw = QWidget(); hl = QVBoxLayout(hw); hl.setContentsMargins(0, 8, 0, 0)
        f = QFormLayout(); f.setVerticalSpacing(8)
        self.h_count = QSpinBox(); self.h_count.setRange(1, 60); self.h_count.setValue(10)
        self.h_before = QDoubleSpinBox(); self.h_before.setRange(0.5, 30); self.h_before.setValue(4.0); self.h_before.setSuffix(" s")
        self.h_after = QDoubleSpinBox(); self.h_after.setRange(0.5, 30); self.h_after.setValue(2.5); self.h_after.setSuffix(" s")
        self.h_sens = QSlider(Qt.Horizontal); self.h_sens.setRange(3, 30); self.h_sens.setValue(10)
        self.h_motion = QCheckBox("Also analyse on-screen motion (slower)")
        f.addRow("Max moments", self.h_count); f.addRow("Lead-in", self.h_before)
        f.addRow("Follow-through", self.h_after); f.addRow("Sensitivity", self.h_sens); f.addRow(self.h_motion)
        hl.addLayout(f)
        self.h_scan = QPushButton("⚡  Find highlights"); self.h_scan.setObjectName("accent")
        self.h_scan.clicked.connect(self.scan_highlights); hl.addWidget(self.h_scan)
        self.h_prog = QProgressBar(); self.h_prog.setRange(0, 100); self.h_prog.setVisible(False); hl.addWidget(self.h_prog)
        self.h_list = QListWidget(); self.h_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.h_list.itemDoubleClicked.connect(self._preview_highlight)
        hl.addWidget(self.h_list, 1)
        hb = QHBoxLayout()
        b1 = QPushButton("Add selected"); b1.clicked.connect(lambda: self.add_highlights(False))
        b2 = QPushButton("Add all"); b2.clicked.connect(lambda: self.add_highlights(True))
        hb.addWidget(b1); hb.addWidget(b2); hl.addLayout(hb)
        self.left_tabs.addTab(hw, "⚡ Highlights")

        # centre: monitor
        mon, monl = panel(); monl.setContentsMargins(4, 4, 4, 4)
        self.monitor = Monitor(self.project)
        monl.addWidget(self.monitor)
        self.monitor.btn_add.clicked.connect(self.add_source_range)
        self.monitor.programTime.connect(lambda t: self.timeline.canvas.set_playhead(t))

        # right: inspector
        right, rl = panel()
        self.inspector = Inspector(); rl.addWidget(self.inspector)
        self.inspector.changed.connect(self._inspector_changed)

        top = QSplitter(Qt.Horizontal)
        top.addWidget(left); top.addWidget(mon); top.addWidget(right)
        top.setSizes([330, 920, 350]); top.setChildrenCollapsible(False)

        # bottom: timeline
        tlw, tll = panel(); tll.setContentsMargins(0, 6, 0, 0)
        self.timeline = Timeline(self.project, self.assets)
        tll.addWidget(self.timeline)
        c = self.timeline.canvas
        c.playheadMoved.connect(self.monitor.seek_program)
        c.selected.connect(self._select)
        c.editBegan.connect(lambda: None)
        c.edited.connect(lambda lab: (self._commit(lab), self._refresh_all(keep_sel=True)))
        c.clipActivated.connect(self._open_clip_source)

        root = QSplitter(Qt.Vertical)
        root.addWidget(top); root.addWidget(tlw); root.setSizes([640, 290]); root.setChildrenCollapsible(False)
        wrap = QWidget(); wl = QVBoxLayout(wrap); wl.setContentsMargins(8, 0, 8, 4); wl.addWidget(root)
        self.setCentralWidget(wrap)
        self.status = self.statusBar()

        m = self.menuBar().addMenu("&File")
        for text, key, fn in [("New project", "Ctrl+N", self.new_project), ("Open project…", "Ctrl+O", self.open_project),
                              ("Save", "Ctrl+S", self.save_project), ("Save as…", "Ctrl+Shift+S", lambda: self.save_project(True)),
                              ("Import videos…", "Ctrl+I", self.import_videos), ("Export…", "Ctrl+E", self.export),
                              ("Quit", "Ctrl+Q", self.close)]:
            a = QAction(text, self); a.setShortcut(QKeySequence(key)); a.triggered.connect(fn); m.addAction(a)
        e = self.menuBar().addMenu("&Edit")
        for text, key, fn in [("Undo", "Ctrl+Z", self.undo), ("Redo", "Ctrl+Shift+Z", self.redo),
                              ("Redo ", "Ctrl+Y", self.redo), ("Duplicate clip", "Ctrl+D", self.duplicate_clip)]:
            a = QAction(text, self); a.setShortcut(QKeySequence(key)); a.triggered.connect(fn); e.addAction(a)
        v = self.menuBar().addMenu("&View")
        for text, key, fn in [("Zoom timeline in", "=", lambda: self._tl_zoom(1.4)),
                              ("Zoom timeline out", "-", lambda: self._tl_zoom(1 / 1.4)),
                              ("Fit timeline", "Shift+Z", self.timeline.canvas.zoom_to_fit),
                              ("Source monitor", "Shift+1", lambda: self.monitor.set_mode("source")),
                              ("Timeline monitor", "Shift+2", lambda: self.monitor.set_mode("program"))]:
            a = QAction(text, self); a.setShortcut(QKeySequence(key)); a.triggered.connect(fn); v.addAction(a)
        h = self.menuBar().addMenu("&Help")
        a = QAction("Keyboard shortcuts", self); a.setShortcut("F1"); a.triggered.connect(self.show_shortcuts); h.addAction(a)

    def _shortcuts(self):
        mon = self.monitor
        for key, fn in [(Qt.Key_Space, mon.toggle), (Qt.Key_K, mon.toggle), (Qt.Key_I, mon.set_in),
                        (Qt.Key_O, mon.set_out), (Qt.Key_A, self.add_source_range), (Qt.Key_S, self.split_at_playhead),
                        (Qt.Key_Delete, self.delete_clip), (Qt.Key_Backspace, self.delete_clip),
                        (Qt.Key_J, lambda: mon.step(-5)), (Qt.Key_L, lambda: mon.step(5)),
                        (Qt.Key_Left, lambda: mon.step(-1 / 60)), (Qt.Key_Right, lambda: mon.step(1 / 60)),
                        (Qt.Key_Home, mon.go_start), (Qt.Key_End, mon.go_end),
                        (Qt.Key_Q, lambda: self.trim_to_playhead("start")),
                        (Qt.Key_W, lambda: self.trim_to_playhead("end")),
                        (Qt.Key_Up, lambda: self._jump_clip(-1)), (Qt.Key_Down, lambda: self._jump_clip(1))]:
            s = QShortcut(QKeySequence(key), self); s.activated.connect(fn)

    # ------------------------------------------------ state sync
    def _refresh_all(self, keep_sel=True):
        p = self.project
        for w, v in ((self.trans, next((k for k, x in TRANSITIONS.items() if x == p.transition), "Fade")),):
            w.blockSignals(True); w.setCurrentText(v); w.blockSignals(False)
        self.tdur.blockSignals(True); self.tdur.setValue(p.transition_dur); self.tdur.blockSignals(False)
        self.fmt.blockSignals(True); self.fmt.setCurrentIndex(max(0, self.fmt.findData(p.preset))); self.fmt.blockSignals(False)
        c = self.timeline.canvas
        if not keep_sel or c.sel >= len(p.clips):
            c.sel = min(c.sel, len(p.clips) - 1)
        self.inspector.set_clip(p.clips[c.sel] if 0 <= c.sel < len(p.clips) else None, c.sel)
        self.timeline._sync(); c.update()
        self.monitor.refresh_program()
        self._update_status()

    def _update_status(self):
        p = self.project
        name = os.path.basename(self.project_path) if self.project_path else "Untitled"
        self.setWindowTitle(f"{name}{' •' if self.history.dirty else ''}  —  {APP} {VERSION}")
        self.timeline.info.setText(f"{len(p.clips)} clips  ·  {fmt_short(p.total_length())}")
        self.a_undo.setEnabled(self.history.idx > 0)
        self.a_redo.setEnabled(self.history.idx < len(self.history.states) - 1)

    def _commit(self, label):
        self._commit_timer.stop()
        if self.history.commit(label):
            self._update_status()

    def _inspector_changed(self, label):
        self._pending_label = label
        self._commit_timer.start()
        self.timeline.canvas.update()
        self.timeline.info.setText(f"{len(self.project.clips)} clips  ·  {fmt_short(self.project.total_length())}")
        if self.monitor.mode == "program" and self.monitor.player.playbackState() != self.monitor.player.PlaybackState.PlayingState:
            self.monitor.seek_program(self.monitor.seq_t)

    def _project_settings_changed(self, *_):
        p = self.project
        p.transition = TRANSITIONS[self.trans.currentText()]
        p.transition_dur = self.tdur.value()
        p.preset = self.fmt.currentData()
        self._commit("Project settings")
        self.monitor.refresh_program(); self.timeline.canvas.update(); self._update_status()

    def _select(self, i):
        self.inspector.set_clip(self.project.clips[i] if 0 <= i < len(self.project.clips) else None, i)

    # ------------------------------------------------ media
    def import_videos(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Import gameplay", self.settings.get("last_dir", ""), VIDEO_FILTER)
        for p in paths:
            self.add_media(p)
        if paths:
            self.settings["last_dir"] = os.path.dirname(paths[0]); self._save_settings()

    def add_media(self, path, open_it=True) -> bool:
        path = os.path.abspath(path)
        if path in self.media:
            return True
        try:
            info = engine.probe(path)
        except Exception as e:
            QMessageBox.warning(self, APP, f"Can't open {os.path.basename(path)}\n\n{e}")
            return False
        self.media[path] = info
        pm = self.assets.thumb_sync(path, min(5.0, info.duration / 2), 224)
        it = QListWidgetItem(QIcon(pm), f"{os.path.basename(path)}\n{fmt_short(info.duration)}  ·  "
                                        f"{info.width}×{info.height}  ·  {info.fps:g} fps")
        it.setData(Qt.UserRole, path); it.setToolTip(path)
        self.bin.addItem(it)
        self.assets.wave(path)                         # warm the waveform cache
        if open_it and self.bin.count() == 1:
            self.bin.setCurrentItem(it)
            self.open_in_source(path)
        self.status.showMessage(f"Imported {os.path.basename(path)}", 3000)
        return True

    def open_in_source(self, path, t=0.0):
        info = self.media.get(path) or engine.probe(path)
        marks = [(h.time, h.score) for h in self.highlights.get(path, [])]
        self.monitor.open_source(path, info.duration, t, marks)

    def _open_clip_source(self, i):
        c = self.project.clips[i]
        self.add_media(c.path, open_it=False)
        self.open_in_source(c.path, c.start)

    def _bin_menu(self, pos):
        it = self.bin.itemAt(pos)
        if not it:
            return
        path = it.data(Qt.UserRole)
        m = QMenu(self)
        m.addAction("Open in Source monitor", lambda: self.open_in_source(path))
        m.addAction("Add whole video to timeline", lambda: self._add_clips([Clip(path, 0, self.media[path].duration)], "Add video"))
        m.addAction("⚡ Find highlights", lambda: (self.bin.setCurrentItem(it), self.scan_highlights()))
        m.addSeparator()
        m.addAction("Show in folder", lambda: open_folder(path))
        m.addAction("Remove from project", lambda: self._remove_media(it))
        m.exec(self.bin.mapToGlobal(pos))

    def _remove_media(self, it):
        path = it.data(Qt.UserRole)
        if any(c.path == path for c in self.project.clips):
            QMessageBox.information(self, APP, "This video is used on the timeline. Remove those clips first.")
            return
        self.bin.takeItem(self.bin.row(it)); self.media.pop(path, None)

    # ------------------------------------------------ highlights
    def scan_highlights(self):
        it = self.bin.currentItem()
        if not it:
            QMessageBox.information(self, APP, "Import a gameplay video and select it in Media first.")
            return
        path = it.data(Qt.UserRole)
        self.left_tabs.setCurrentIndex(1)
        args = dict(max_count=self.h_count.value(), before=self.h_before.value(), after=self.h_after.value(),
                    sensitivity=self.h_sens.value() / 10, use_motion=self.h_motion.isChecked())
        w = Worker(lambda w: engine.find_highlights(path, on_progress=lambda f: w.progress.emit(f, -1), **args))
        w.progress.connect(lambda f, _: self.h_prog.setValue(int(f * 100)))
        w.done.connect(lambda hs: self._highlights_done(path, hs))
        w.failed.connect(lambda e: (QMessageBox.warning(self, APP, e), self._scan_ui(False)))
        self.workers.append(w)
        self._scan_ui(True, os.path.basename(path))
        w.start()

    def _scan_ui(self, busy, name=""):
        self.h_scan.setEnabled(not busy)
        self.h_scan.setText(f"Scanning {name}…" if busy else "⚡  Find highlights")
        self.h_prog.setVisible(busy); self.h_prog.setValue(5)

    def _highlights_done(self, path, hs):
        self._scan_ui(False)
        self.highlights[path] = hs
        self.h_list.clear()
        for h in hs:
            it = QListWidgetItem(); it.setData(Qt.UserRole, (path, h))
            row = HighlightRow(h, self.assets.thumb_sync(path, h.time, 192))
            it.setSizeHint(row.sizeHint() + QSize(0, 8))
            self.h_list.addItem(it); self.h_list.setItemWidget(it, row)
        if self.monitor.src_path == path:
            self.monitor.set_markers([(h.time, h.score) for h in hs])
        self.status.showMessage(f"Found {len(hs)} highlight moments" if hs else
                                "No standout moments — try raising Sensitivity", 6000)

    def _preview_highlight(self, it):
        path, h = it.data(Qt.UserRole)
        self.open_in_source(path, h.start)
        self.monitor.mark_in, self.monitor.mark_out = h.start, h.end
        self.monitor.bar.mark_in, self.monitor.bar.mark_out = h.start, h.end
        self.monitor.player.play()

    def add_highlights(self, all_=False):
        items = [self.h_list.item(i) for i in range(self.h_list.count())] if all_ else self.h_list.selectedItems()
        clips = []
        for it in sorted(items, key=lambda x: x.data(Qt.UserRole)[1].time):
            path, h = it.data(Qt.UserRole)
            clips.append(Clip(path, round(h.start, 2), round(h.end, 2), label=h.label))
        if clips:
            self._add_clips(clips, f"Add {len(clips)} highlight(s)")
            self.timeline.canvas.zoom_to_fit()

    # ------------------------------------------------ timeline edits
    def _add_clips(self, clips, label):
        c = self.timeline.canvas
        pos = c.sel + 1 if 0 <= c.sel < len(self.project.clips) else len(self.project.clips)
        for k, clip in enumerate(clips):
            self.project.clips.insert(pos + k, clip)
        c.sel = pos + len(clips) - 1
        self._commit(label); self._refresh_all()
        self.status.showMessage(label, 2500)

    def add_source_range(self):
        r = self.monitor.source_range()
        if self.monitor.mode != "source" or not r:
            self.status.showMessage("Open a video in the Source monitor and mark In (I) / Out (O) first", 4000)
            return
        self._add_clips([Clip(self.monitor.src_path, round(r[0], 3), round(r[1], 3))], "Add clip")
        self.monitor.clear_marks()

    def _sel(self):
        i = self.timeline.canvas.sel
        return (i, self.project.clips[i]) if 0 <= i < len(self.project.clips) else (i, None)

    def split_at_playhead(self):
        if not self.project.clips:
            return
        t = self.timeline.canvas.playhead
        i, local = self.monitor.locate(t)
        c = self.project.clips[i]
        src = c.start + local * c.speed
        if not (c.start + 0.1 < src < c.end - 0.1):
            self.status.showMessage("Move the playhead inside a clip to split it", 3000); return
        a, b = c.split(src)
        self.project.clips[i:i + 1] = [a, b]
        self.timeline.canvas.sel = i + 1
        self._commit("Split"); self._refresh_all()

    def trim_to_playhead(self, side):
        if not self.project.clips:
            return
        i, local = self.monitor.locate(self.timeline.canvas.playhead)
        c = self.project.clips[i]
        src = c.start + local * c.speed
        if side == "start" and src < c.end - 0.2:
            c.start = src
        elif side == "end" and src > c.start + 0.2:
            c.end = src
        else:
            return
        self.timeline.canvas.sel = i
        self._commit("Trim to playhead"); self._refresh_all()
        self.monitor.seek_program(self.monitor.offsets()[i] + (0 if side == "start" else c.length - 0.05))

    def delete_clip(self):
        i, c = self._sel()
        if not c:
            return
        self.project.clips.pop(i)
        self.timeline.canvas.sel = min(i, len(self.project.clips) - 1)
        self._commit("Delete clip"); self._refresh_all()

    def duplicate_clip(self):
        i, c = self._sel()
        if c:
            self.project.clips.insert(i + 1, copy.deepcopy(c))
            self.timeline.canvas.sel = i + 1
            self._commit("Duplicate clip"); self._refresh_all()

    def _jump_clip(self, d):
        offs = self.monitor.offsets() + [self.monitor.seq_length()]
        t = self.timeline.canvas.playhead
        cands = [o for o in offs if (o > t + 0.01 if d > 0 else o < t - 0.01)]
        if cands:
            self.monitor.seek_program(min(cands) if d > 0 else max(cands))

    def _tl_zoom(self, k):
        c = self.timeline.canvas; c.set_zoom(c.pps * k)

    def undo(self):
        lab = self.history.undo()
        if lab:
            self._refresh_all(); self.status.showMessage(f"Undo: {lab}", 2500)

    def redo(self):
        lab = self.history.redo()
        if lab:
            self._refresh_all(); self.status.showMessage(f"Redo: {lab}", 2500)

    # ------------------------------------------------ export
    def export(self):
        if not self.project.clips:
            QMessageBox.information(self, APP, "The timeline is empty — add some clips first.")
            return
        self.monitor.player.pause()
        d = ExportDialog(self.project, self, self.settings.get("export_dir", ""))
        d.exec()
        if d.out_path:
            self.settings["export_dir"] = d.out_path if os.path.isdir(d.out_path) else os.path.dirname(d.out_path)
            self._save_settings()
        self._commit("Export settings"); self._refresh_all()

    # ------------------------------------------------ files
    def _confirm_discard(self) -> bool:
        if not self.history.dirty:
            return True
        r = QMessageBox.question(self, APP, "Save changes to the current project?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save_project()
        return r == QMessageBox.Discard

    def new_project(self):
        if not self._confirm_discard():
            return
        self._load_project(Project(), "")

    def _load_project(self, proj: Project, path: str):
        self.project.__dict__.update(proj.__dict__)
        self.project_path = path
        for c in self.project.clips:
            if os.path.exists(c.path):
                self.add_media(c.path, open_it=False)
        missing = sorted({c.path for c in self.project.clips if not os.path.exists(c.path)})
        if missing:
            QMessageBox.warning(self, APP, "These videos are missing:\n\n" + "\n".join(missing))
        self.history.reset()
        self.timeline.canvas.sel = 0 if self.project.clips else -1
        self._refresh_all(); self.timeline.canvas.zoom_to_fit(); self.monitor.seek_program(0)

    def open_project(self):
        if not self._confirm_discard():
            return
        p, _ = QFileDialog.getOpenFileName(self, "Open project", self.settings.get("last_dir", ""), "Killcam project (*.killcam)")
        if p:
            try:
                self._load_project(Project.load(p), p)
            except Exception as e:
                QMessageBox.warning(self, APP, f"Couldn't open project:\n{e}")

    def save_project(self, as_new=False) -> bool:
        if as_new or not self.project_path:
            p, _ = QFileDialog.getSaveFileName(self, "Save project", os.path.join(self.settings.get("last_dir", ""),
                                               "my_edit.killcam"), "Killcam project (*.killcam)")
            if not p:
                return False
            self.project_path = p
        self.project.save(self.project_path)
        self.history.saved_idx = self.history.idx
        self._update_status()
        self.status.showMessage(f"Saved {self.project_path}", 3000)
        return True

    def _autosave(self):
        if self.history.dirty and self.project.clips:
            try:
                self.project.save(AUTOSAVE)
            except OSError:
                pass

    def _offer_recovery(self):
        if os.path.exists(AUTOSAVE) and not self.project.clips:
            r = QMessageBox.question(self, APP, "Killcam didn't close cleanly last time.\nRecover your unsaved edit?")
            if r == QMessageBox.Yes:
                try:
                    self._load_project(Project.load(AUTOSAVE), "")
                    self.history.saved_idx = -1; self._update_status()
                except Exception:
                    pass
            try:
                os.remove(AUTOSAVE)
            except OSError:
                pass

    def _load_settings(self):
        try:
            with open(SETTINGS, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_settings(self):
        try:
            with open(SETTINGS, "w", encoding="utf-8") as f:
                json.dump(self.settings, f)
        except OSError:
            pass

    def closeEvent(self, e):
        if not self._confirm_discard():
            e.ignore(); return
        try:
            os.remove(AUTOSAVE)
        except OSError:
            pass
        e.accept()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if p.lower().endswith(".killcam"):
                if self._confirm_discard():
                    self._load_project(Project.load(p), p)
            elif p.lower().endswith(VIDEO_EXT):
                self.add_media(p)

    def show_shortcuts(self):
        QMessageBox.information(self, "Keyboard shortcuts", """
<table cellpadding=3>
<tr><td><b>Space / K</b></td><td>Play / pause</td></tr>
<tr><td><b>J / L</b></td><td>Back / forward 5 s</td></tr>
<tr><td><b>← / →</b></td><td>Step one frame</td></tr>
<tr><td><b>↑ / ↓</b></td><td>Jump to previous / next cut</td></tr>
<tr><td><b>Home / End</b></td><td>Start / end</td></tr>
<tr><td><b>I / O</b></td><td>Mark In / Out (Source)</td></tr>
<tr><td><b>A</b></td><td>Add marked range to timeline</td></tr>
<tr><td><b>S</b></td><td>Split at playhead</td></tr>
<tr><td><b>Q / W</b></td><td>Trim clip start / end to playhead</td></tr>
<tr><td><b>Del</b></td><td>Delete clip</td></tr>
<tr><td><b>Ctrl+D</b></td><td>Duplicate clip</td></tr>
<tr><td><b>Ctrl+Z / Ctrl+Shift+Z</b></td><td>Undo / redo</td></tr>
<tr><td><b>= / − / Shift+Z</b></td><td>Zoom timeline in / out / fit</td></tr>
<tr><td><b>Ctrl+wheel</b></td><td>Zoom timeline at cursor</td></tr>
<tr><td><b>Shift+1 / Shift+2</b></td><td>Source / Timeline monitor</td></tr>
<tr><td><b>Ctrl+E</b></td><td>Export</td></tr>
</table>""")


def selftest() -> int:
    """Headless check used by the CI build: FFmpeg found + a real export works."""
    import tempfile
    d = tempfile.mkdtemp()
    src, out = os.path.join(d, "in.mp4"), os.path.join(d, "out.mp4")
    r = engine._run([engine.FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4",
                     "-f", "lavfi", "-i", "sine=f=440:d=4", "-shortest", "-c:v", "libx264", "-c:a", "aac", src])
    if r.returncode != 0:
        print("FFmpeg failed:", r.stderr.decode(errors="ignore")); return 1
    p = Project(clips=[Clip(src, 0, 2, text=TextStyle("SELFTEST")), Clip(src, 2, 4, color="Vibrant", zoom=1.3)],
                preset="vert_blur", fps=30)
    engine.run_export(p, out)
    info = engine.probe(out)
    print(f"ffmpeg={engine.FFMPEG}\nencoders={engine.detect_encoders()}\nout={info}")
    ok = info.width == 1080 and info.height == 1920 and abs(info.duration - p.total_length()) < 0.2
    msg = f"ffmpeg={engine.FFMPEG}\nencoders={engine.detect_encoders()}\nout={info}\nSELFTEST {'PASS' if ok else 'FAIL'}\n"
    log = os.environ.get("KILLCAM_SELFTEST_LOG")
    if log:
        with open(log, "w", encoding="utf-8") as f:
            f.write(msg)
    print("SELFTEST", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def resource(name: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "packaging", name)


def main():
    if "--selftest" in sys.argv:
        try:
            return selftest()
        except Exception:
            import traceback
            log = os.environ.get("KILLCAM_SELFTEST_LOG")
            if log:
                with open(log, "w", encoding="utf-8") as f:
                    f.write("SELFTEST ERROR\n" + traceback.format_exc())
            return 2
    if engine.IS_WIN:
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Killcam.Editor")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setWindowIcon(QIcon(resource("killcam.ico")))
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    if not (os.path.isfile(engine.FFMPEG) or engine.shutil.which(engine.FFMPEG)):
        QMessageBox.critical(None, APP, "FFmpeg wasn't found.\n\nRun setup.ps1 once, or install FFmpeg and add it to PATH.")
        return 1
    w = MainWindow()
    w.show()
    for a in sys.argv[1:]:
        if a.startswith("--"):
            continue
        if a.lower().endswith(".killcam"):
            w._load_project(Project.load(a), a)
        elif os.path.isfile(a):
            w.add_media(a)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
