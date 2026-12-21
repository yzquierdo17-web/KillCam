"""Right-side inspector: Clip, Look, Motion (keyframes + speed ramp), Text, Audio."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTabWidget, QFormLayout, QScrollArea, QFrame,
                               QLineEdit, QDoubleSpinBox, QComboBox, QCheckBox, QListWidget, QListWidgetItem, QPushButton)

from . import engine, icons
from .engine import Clip, TextStyle, COLOR_GRADES, TEXT_POSITIONS, TEXT_ANIMS, FONTS
from .theme import fmt_short, ACCENT
from .widgets import section, muted, text_button, ColorButton, SliderRow


def _form():
    w = QWidget(); f = QFormLayout(w); f.setLabelAlignment(Qt.AlignLeft)
    f.setVerticalSpacing(10); f.setContentsMargins(2, 12, 6, 2)
    sa = QScrollArea(); sa.setWidget(w); sa.setWidgetResizable(True); sa.setFrameShape(QFrame.NoFrame)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    return sa, f


def _dspin(lo, hi, step=0.1, dec=2, suffix=" s"):
    s = QDoubleSpinBox(); s.setRange(lo, hi); s.setSingleStep(step); s.setDecimals(dec); s.setSuffix(suffix)
    return s


class Inspector(QWidget):
    changed = Signal(str)

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.clip: Clip | None = None
        self.idx = -1
        self._loading = False
        lay = QVBoxLayout(self); lay.setContentsMargins(12, 12, 8, 6); lay.setSpacing(4)
        self.head = QLabel("Inspector"); self.head.setObjectName("h1")
        self.sub = muted("Select a clip on the timeline to edit it.")
        lay.addWidget(self.head); lay.addWidget(self.sub)
        self.tabs = QTabWidget(); lay.addWidget(self.tabs, 1)

        # ---- Clip
        t, f = _form()
        self.label = QLineEdit(); self.label.setPlaceholderText("e.g. Triple kill")
        self.start = _dspin(0, 1e6); self.end = _dspin(0, 1e6)
        self.length = muted("–", False)
        self.speed = QComboBox()
        for lab, v in [("0.25×  super slow", .25), ("0.5×  slow-mo", .5), ("0.75×", .75), ("1×  normal", 1.0),
                       ("1.25×", 1.25), ("1.5×", 1.5), ("2×  fast", 2.0), ("4×  speed run", 4.0)]:
            self.speed.addItem(lab, v)
        f.addRow("Name", self.label); f.addRow("Source in", self.start); f.addRow("Source out", self.end)
        f.addRow("On timeline", self.length); f.addRow("Base speed", self.speed)
        self.tabs.addTab(t, "Clip")

        # ---- Look
        t, f = _form()
        self.color = QComboBox(); self.color.addItems(list(COLOR_GRADES))
        self.zoom = SliderRow(1.0, 2.5, 0.01, 1.0, "{:.2f}×")
        self.zx = SliderRow(0, 1, 0.01, 0.5, "{:.0%}"); self.zy = SliderRow(0, 1, 0.01, 0.5, "{:.0%}")
        self.fade_in = _dspin(0, 5); self.fade_out = _dspin(0, 5)
        self.static_note = muted("This clip uses Motion keyframes — static zoom is off.")
        f.addRow("Color grade", self.color); f.addRow("Punch-in zoom", self.zoom)
        f.addRow("Focus ↔", self.zx); f.addRow("Focus ↕", self.zy); f.addRow(self.static_note)
        f.addRow("Fade in", self.fade_in); f.addRow("Fade out", self.fade_out)
        self.tabs.addTab(t, "Look")

        # ---- Motion
        t, f = _form()
        f.addRow(section("Zoom & pan keyframes"))
        pr = QHBoxLayout()
        pr.addWidget(text_button("Punch-in", "zoom_in", self.preset_punch))
        pr.addWidget(text_button("Push-in", "fit", self.preset_push))
        pr.addWidget(text_button("Clear", "close", self.clear_kf))
        f.addRow(pr)
        self.kf = QListWidget(); self.kf.setFixedHeight(110); self.kf.currentRowChanged.connect(self._kf_sel)
        f.addRow(self.kf)
        kr = QHBoxLayout()
        kr.addWidget(text_button("Add at playhead", "keyframe", self.add_kf)); kr.addWidget(text_button("Delete", "trash", self.del_kf))
        f.addRow(kr)
        self.kt = _dspin(0, 1e4, 0.05); self.kz = SliderRow(1.0, 3.0, 0.01, 1.0, "{:.2f}×")
        self.kx = SliderRow(0, 1, 0.01, 0.5, "{:.0%}"); self.ky = SliderRow(0, 1, 0.01, 0.5, "{:.0%}")
        f.addRow("Time", self.kt); f.addRow("Zoom", self.kz); f.addRow("Focus ↔", self.kx); f.addRow("Focus ↕", self.ky)
        f.addRow(section("Speed ramp (slow-mo)"))
        self.ramp_on = QCheckBox("Slow-mo ramp")
        self.ramp_at = text_button("Center on playhead", "slowmo", self.ramp_here)
        rr = QHBoxLayout(); rr.addWidget(self.ramp_on); rr.addStretch(); rr.addWidget(self.ramp_at); f.addRow(rr)
        self.rs = SliderRow(0.15, 0.9, 0.01, 0.35, "{:.2f}×")
        self.rh = _dspin(0.1, 10, 0.1); self.re = _dspin(0, 3, 0.05)
        f.addRow("Slow speed", self.rs); f.addRow("Hold", self.rh); f.addRow("Ease", self.re)
        f.addRow(muted("The ramp eases down into slow-mo, holds, then eases back up — audio follows."))
        self.tabs.addTab(t, "Motion")

        # ---- Text
        t, f = _form()
        self.text = QLineEdit(); self.text.setPlaceholderText("e.g. TRIPLE KILL")
        self.font_ = QComboBox(); self.font_.addItems(list(FONTS))
        self.tsize = SliderRow(3, 20, 0.5, 8, "{:.1f}")
        self.tcolor = ColorButton(); self.tout = ColorButton("#000000")
        sw = QHBoxLayout(); sw.addWidget(self.tcolor); sw.addWidget(muted("outline", False)); sw.addWidget(self.tout)
        for c in ("#FFFFFF", ACCENT, "#FFD43B", "#51CF66", "#4DABF7"):
            b = QPushButton(); b.setFixedSize(20, 20); b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(f"background:{c}; border-radius:10px; border:1px solid #444; padding:0;")
            b.clicked.connect(lambda _=False, c=c: (self.tcolor.set_color(c), self._emit("Text colour")))
            sw.addWidget(b)
        sw.addStretch()
        self.tbox = QCheckBox("Background box")
        self.tpos = QComboBox(); self.tpos.addItems(list(TEXT_POSITIONS))
        self.tanim = QComboBox(); self.tanim.addItems(TEXT_ANIMS)
        self.tstart = _dspin(0, 600); self.tdur = _dspin(0, 600); self.tdur.setSpecialValueText("Whole clip")
        tp = text_button("Start at playhead", "text", self.text_here)
        f.addRow("Text", self.text); f.addRow("Font", self.font_); f.addRow("Size", self.tsize)
        f.addRow("Colour", sw); f.addRow("", self.tbox); f.addRow("Position", self.tpos)
        f.addRow("Animation", self.tanim); f.addRow("Starts at", self.tstart); f.addRow("Duration", self.tdur); f.addRow(tp)
        self.tabs.addTab(t, "Text")

        # ---- Audio
        t, f = _form()
        self.vol = SliderRow(0, 2, 0.01, 1.0, "{:.0%}")
        self.mute = QCheckBox("Mute game audio")
        self.vvol = SliderRow(0, 2, 0.01, 1.0, "{:.0%}")
        self.vvol.setToolTip("Discord / voice chat level — only for Killcam recordings with a Voice chat track")
        f.addRow("Volume", self.vol); f.addRow("Voice chat", self.vvol); f.addRow("", self.mute)
        f.addRow(muted("Fades on the Look tab fade the audio too. Music lives in the Audio panel."))
        self.tabs.addTab(t, "Audio")

        for w in (self.start, self.end, self.fade_in, self.fade_out, self.tstart, self.tdur, self.rh, self.re, self.kt):
            w.valueChanged.connect(lambda *_: self._emit("Edit clip"))
        for w in (self.speed, self.color, self.font_, self.tpos, self.tanim):
            w.currentIndexChanged.connect(lambda *_: self._emit("Edit clip"))
        for w in (self.zoom, self.zx, self.zy, self.tsize, self.vol, self.vvol, self.rs, self.kz, self.kx, self.ky):
            w.valueChanged.connect(lambda *_: self._emit("Adjust"))
        for w in (self.text, self.label):
            w.textChanged.connect(lambda *_: self._emit("Edit text"))
        for w in (self.tbox, self.mute, self.ramp_on):
            w.toggled.connect(lambda *_: self._emit("Edit clip"))
        self.tcolor.changed.connect(lambda *_: self._emit("Text colour"))
        self.tout.changed.connect(lambda *_: self._emit("Text colour"))
        self.set_clip(None, -1)

    # ------------------------------------------------ load
    def set_clip(self, c: Clip | None, idx: int):
        self.clip, self.idx = c, idx
        self.tabs.setEnabled(c is not None)
        if not c:
            self.head.setText("Inspector"); self.sub.setVisible(True); return
        self.sub.setVisible(False)
        self.head.setText(f"Clip {idx + 1}" + (f"  ·  {c.label}" if c.label else ""))
        self._loading = True
        try:
            dur = engine.probe(c.path).duration
            self.start.setMaximum(dur); self.end.setMaximum(dur)
            self.label.setText(c.label); self.start.setValue(c.start); self.end.setValue(c.end)
            i = self.speed.findData(c.speed); self.speed.setCurrentIndex(i if i >= 0 else 3)
            self.color.setCurrentText(c.color); self.zoom.setValue(c.zoom); self.zx.setValue(c.zoom_x); self.zy.setValue(c.zoom_y)
            for w in (self.zoom, self.zx, self.zy):
                w.setEnabled(not c.keyframes)
            self.static_note.setVisible(bool(c.keyframes))
            self.fade_in.setValue(c.fade_in); self.fade_out.setValue(c.fade_out)
            ts = c.text
            self.text.setText(ts.text); self.font_.setCurrentText(ts.font); self.tsize.setValue(ts.size)
            self.tcolor.set_color(ts.color); self.tout.set_color(ts.outline); self.tbox.setChecked(ts.box)
            self.tpos.setCurrentText(ts.position); self.tanim.setCurrentText(ts.anim)
            self.tstart.setValue(ts.start); self.tdur.setValue(ts.duration)
            self.vol.setValue(c.volume); self.mute.setChecked(c.mute); self.vvol.setValue(c.voice_volume)
            r = c.ramp or {}
            self.ramp_on.setChecked(bool(r)); self.rs.setValue(r.get("speed", 0.35))
            self.rh.setValue(r.get("hold", 0.8)); self.re.setValue(r.get("ease", 0.35))
            for w in (self.rs, self.rh, self.re):
                w.setEnabled(bool(r))
            self._fill_kf()
            self.length.setText(f"{fmt_short(c.length)}  ({c.length:.2f}s)")
        finally:
            self._loading = False

    def _fill_kf(self, keep=None):
        c = self.clip
        row = self.kf.currentRow() if keep is None else keep
        self.kf.blockSignals(True); self.kf.clear()
        for k in c.keyframes:
            self.kf.addItem(QListWidgetItem(icons.icon("keyframe", "#FFC84A"),
                                            f"{k['t']:.2f}s   ·   {k['zoom']:.2f}×   ·   {k['x']:.0%}, {k['y']:.0%}"))
        self.kf.blockSignals(False)
        if c.keyframes:
            self.kf.setCurrentRow(min(max(row, 0), len(c.keyframes) - 1))
        self._kf_sel(self.kf.currentRow())

    def _kf_sel(self, j):
        c = self.clip
        ok = c is not None and 0 <= j < len(c.keyframes)
        for w in (self.kt, self.kz, self.kx, self.ky):
            w.setEnabled(ok)
        if ok:
            was = self._loading; self._loading = True
            k = c.keyframes[j]
            self.kt.setMaximum(max(0.01, c.length)); self.kt.setValue(k["t"]); self.kz.setValue(k["zoom"])
            self.kx.setValue(k["x"]); self.ky.setValue(k["y"])
            self._loading = was
            self.win.seek_clip_local(self.idx, k["t"])

    # ------------------------------------------------ edit
    def _emit(self, label):
        if self._loading or not self.clip:
            return
        c = self.clip
        s, e = self.start.value(), self.end.value()
        if e > s + 0.1:
            c.start, c.end = s, e
        c.label = self.label.text(); c.speed = self.speed.currentData()
        c.color = self.color.currentText(); c.zoom = self.zoom.value(); c.zoom_x = self.zx.value(); c.zoom_y = self.zy.value()
        c.fade_in = self.fade_in.value(); c.fade_out = self.fade_out.value()
        c.text = TextStyle(self.text.text(), self.font_.currentText(), self.tsize.value(), self.tcolor.color,
                           self.tout.color, self.tbox.isChecked(), self.tpos.currentText(), self.tanim.currentText(),
                           self.tstart.value(), self.tdur.value())
        c.volume = self.vol.value(); c.mute = self.mute.isChecked(); c.voice_volume = self.vvol.value()
        if self.ramp_on.isChecked():
            at = c.ramp.get("at") if c.ramp else None
            if at is None or not (c.start < at < c.end):
                at = self._src_at_playhead() or (c.start + c.end) / 2
            c.ramp = {"at": at, "speed": self.rs.value(), "hold": self.rh.value(), "ease": self.re.value()}
        else:
            c.ramp = {}
        for w in (self.rs, self.rh, self.re):
            w.setEnabled(self.ramp_on.isChecked())
        j = self.kf.currentRow()
        if 0 <= j < len(c.keyframes) and self.kt.isEnabled():
            c.keyframes[j] = {"t": min(self.kt.value(), c.length), "zoom": self.kz.value(), "x": self.kx.value(), "y": self.ky.value()}
            c.keyframes.sort(key=lambda k: k["t"])
            self._loading = True; self._fill_kf(keep=j); self._loading = False
        self.length.setText(f"{fmt_short(c.length)}  ({c.length:.2f}s)")
        self.changed.emit(label)

    def _local(self):
        return self.win.local_playhead(self.idx)

    def _src_at_playhead(self):
        loc = self._local()
        return self.clip.local_to_src(loc)[0] if loc is not None else None

    def _set_kf(self, kf, label):
        self.clip.keyframes = kf
        self._loading = True; self.set_clip(self.clip, self.idx); self._loading = False
        self.changed.emit(label); self.win.commit(label)

    def add_kf(self):
        c = self.clip
        if not c:
            return
        t = self._local()
        t = c.length / 2 if t is None else t
        z, x, y = c.zoom_at(t)
        if not c.keyframes:
            kf = [{"t": 0.0, "zoom": c.zoom, "x": c.zoom_x, "y": c.zoom_y}] if t > 0.05 else []
            kf.append({"t": t, "zoom": max(z, 1.25), "x": x, "y": y})
        else:
            kf = [k for k in c.keyframes if abs(k["t"] - t) > 0.02] + [{"t": t, "zoom": z, "x": x, "y": y}]
        self._set_kf(sorted(kf, key=lambda k: k["t"]), "Add keyframe")
        self.tabs.setCurrentIndex(2)

    def del_kf(self):
        j = self.kf.currentRow()
        if self.clip and 0 <= j < len(self.clip.keyframes):
            kf = list(self.clip.keyframes); kf.pop(j)
            self._set_kf(kf, "Delete keyframe")

    def clear_kf(self):
        if self.clip:
            self._set_kf([], "Clear motion")

    def preset_punch(self):
        c = self.clip
        if not c:
            return
        pk = self._local(); pk = c.length * 0.5 if pk is None else pk
        L = c.length
        self._set_kf([{"t": 0.0, "zoom": 1.0, "x": 0.5, "y": 0.5},
                      {"t": max(0.0, pk - 0.2), "zoom": 1.0, "x": 0.5, "y": 0.5},
                      {"t": min(L, pk), "zoom": 1.35, "x": 0.5, "y": 0.47},
                      {"t": min(L, pk + 0.8), "zoom": 1.12, "x": 0.5, "y": 0.5},
                      {"t": L, "zoom": 1.05, "x": 0.5, "y": 0.5}], "Punch-in")

    def preset_push(self):
        if self.clip:
            self._set_kf([{"t": 0.0, "zoom": 1.0, "x": 0.5, "y": 0.5},
                          {"t": self.clip.length, "zoom": 1.15, "x": 0.5, "y": 0.5}], "Push-in")

    def ramp_here(self):
        c = self.clip
        src = self._src_at_playhead() if c else None
        if c is None or src is None:
            self.win.toast("Move the playhead onto this clip first", "warn"); return
        c.ramp = {"at": src, "speed": self.rs.value(), "hold": self.rh.value(), "ease": self.re.value()}
        self._loading = True; self.set_clip(c, self.idx); self._loading = False
        self.changed.emit("Speed ramp"); self.win.commit("Speed ramp")

    def text_here(self):
        loc = self._local()
        if loc is not None:
            self.tstart.setValue(round(loc, 2))
