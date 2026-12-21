"""Export, Settings and Start dialogs."""
from __future__ import annotations

import copy
import os

from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QFormLayout,
                               QRadioButton, QComboBox, QCheckBox, QProgressBar, QMessageBox, QFileDialog, QListWidget,
                               QListWidgetItem, QWidget)

from . import engine, ai, captions, icons
from .engine import PRESETS, ENCODERS
from .theme import fmt_short, ACCENT, MUTED
from .widgets import Worker, muted, section, text_button

QUALITY = [("Maximum", 16), ("High", 19), ("Balanced", 22), ("Small file", 26)]


class ExportDialog(QDialog):
    def __init__(self, project, parent=None, last_dir=""):
        super().__init__(parent)
        self.setWindowTitle("Export"); self.setMinimumWidth(620)
        self.project = project
        self.worker = None
        self.out_path = ""
        lay = QVBoxLayout(self); lay.setContentsMargins(22, 20, 22, 20); lay.setSpacing(12)
        h = QLabel("Export video"); h.setStyleSheet("font-size:16pt; font-weight:800;"); lay.addWidget(h)
        self.summary = muted(""); lay.addWidget(self.summary)
        f = QFormLayout(); f.setVerticalSpacing(10)
        base = os.path.join(last_dir or os.path.join(os.path.expanduser("~"), "Videos"), "killcam_edit")
        self.path = QLineEdit(f"{base}.{engine.output_ext(project)}")
        pr = QHBoxLayout(); pr.addWidget(self.path, 1); pr.addWidget(text_button("Browse…", "folder", self._browse))
        f.addRow("Save to", pr)
        self.single = QRadioButton("Full edit as one file"); self.single.setChecked(True)
        self.each = QRadioButton("Each clip as its own file (a batch of Shorts)")
        mv = QVBoxLayout(); mv.addWidget(self.single); mv.addWidget(self.each); f.addRow("Output", mv)
        self.preset = QComboBox()
        for k, p in PRESETS.items():
            self.preset.addItem(p.label, k)
        self.preset.setCurrentIndex(self.preset.findData(project.preset))
        self.fps = QComboBox(); self.fps.addItems(["24", "30", "60", "120"]); self.fps.setCurrentText(str(project.fps))
        f.addRow("Size", self.preset); f.addRow("Frame rate", self.fps)
        lay.addLayout(f)

        lay.addWidget(section("Format"))
        g = QFormLayout(); g.setVerticalSpacing(10)
        self.cont = QComboBox()
        for k, (lab, ext, _) in engine.CONTAINERS.items():
            self.cont.addItem(f"{lab}  (.{ext})", k)
        self.cont.setCurrentIndex(max(0, self.cont.findData(project.container)))
        self.codec = QComboBox()
        self.gpu = QCheckBox("Use GPU encoder when available (much faster)"); self.gpu.setChecked(project.use_gpu)
        self.qual = QComboBox()
        for lab, q in QUALITY:
            self.qual.addItem(lab, q)
        self.qual.setCurrentIndex(min(range(len(QUALITY)), key=lambda i: abs(QUALITY[i][1] - project.quality)))
        self.size = QComboBox()
        for mb, lab in engine.TARGET_SIZES.items():
            self.size.addItem(lab, mb)
        self.size.setCurrentIndex(max(0, self.size.findData(project.target_mb)))
        self.gif_w = QComboBox()
        for w_ in (320, 480, 640, 720, 960):
            self.gif_w.addItem(f"{w_} px wide", w_)
        self.gif_w.setCurrentIndex(max(0, self.gif_w.findData(project.gif_width)))
        self.gif_fps = QComboBox()
        for x in (10, 12, 15, 20, 25, 30):
            self.gif_fps.addItem(f"{x} fps", x)
        self.gif_fps.setCurrentIndex(max(0, self.gif_fps.findData(project.gif_fps)))
        self.loud = QCheckBox("Normalize loudness to −14 LUFS"); self.loud.setChecked(project.loudness)
        self.enc_lbl = muted("", False)
        g.addRow("Container", self.cont); g.addRow("Codec", self.codec); g.addRow("", self.gpu)
        g.addRow("Quality", self.qual); g.addRow("File size", self.size)
        g.addRow("GIF size", self.gif_w); g.addRow("GIF frame rate", self.gif_fps)
        g.addRow("Audio", self.loud); g.addRow("Encoder", self.enc_lbl)
        self._grow = g
        lay.addLayout(g)
        extras = []
        if project.music_path:
            extras.append(f"♪ {os.path.basename(project.music_path)}" + (" · beat pulse" if project.beat_pulse else ""))
        if project.captions.enabled and project.transcripts:
            extras.append(f"captions ({project.captions.style})")
        if project.overlays:
            extras.append(f"{len(project.overlays)} overlay(s)")
        lay.addWidget(muted("Includes: " + (", ".join(extras) if extras else "video + game audio")))
        self.bar = QProgressBar(); self.bar.setRange(0, 1000); self.bar.setVisible(False); lay.addWidget(self.bar)
        self.status = muted(""); lay.addWidget(self.status)
        br = QHBoxLayout(); br.addStretch()
        self.reveal = text_button("Show in folder", "folder", lambda: self.parent().reveal(self.out_path)); self.reveal.setVisible(False)
        self.close_btn = QPushButton("Close"); self.close_btn.clicked.connect(self._close)
        self.go = text_button("Export", "export", self._start, "accent")
        br.addWidget(self.reveal); br.addWidget(self.close_btn); br.addWidget(self.go)
        lay.addLayout(br)
        self._avail = None
        for w in (self.preset, self.cont, self.codec, self.size):
            w.currentIndexChanged.connect(self._sync)
        self.gpu.toggled.connect(self._sync)
        self._fill_codecs(); self._sync()
        self._det = Worker(lambda w: (engine.detect_encoders(), engine.available_codecs()))
        self._det.done.connect(self._detected); self._det.start()

    def _detected(self, r):
        self._avail = r
        self._fill_codecs(); self._sync()

    def _fill_codecs(self):
        cont = self.cont.currentData()
        want = self.codec.currentData() or self.project.vcodec
        allowed = engine.CONTAINERS[cont][2]
        self.codec.blockSignals(True); self.codec.clear()
        for k in allowed:
            if self._avail is None or k in self._avail[1]:
                self.codec.addItem(engine.VCODECS[k][0], k)
        self.codec.setCurrentIndex(max(0, self.codec.findData(want)))
        self.codec.blockSignals(False)

    def _row(self, w, visible):
        self._grow.setRowVisible(w, visible)

    def _sync(self, *_):
        if self.sender() is self.cont:
            self._fill_codecs()
            p = self.path.text()
            self.path.setText(os.path.splitext(p)[0] + "." + engine.CONTAINERS[self.cont.currentData()][1])
        gif = self.cont.currentData() == "gif"
        for w, vis in ((self.codec, not gif), (self.gpu, not gif), (self.qual, not gif and not self.size.currentData()),
                       (self.size, not gif), (self.gif_w, gif), (self.gif_fps, gif), (self.loud, not gif)):
            self._row(w, vis)
        pre = self.preset.currentData()
        self.project.preset = pre
        W, H = engine.preset_size(self.project)
        self.summary.setText(f"{len(self.project.clips)} clips  ·  {fmt_short(self.project.total_length())}  ·  {W}×{H}")
        if gif:
            self.enc_lbl.setText("Palette-optimised GIF (no audio)")
        elif self._avail is not None and self.codec.currentData():
            enc = engine.choose_encoder(self.codec.currentData(), self.gpu.isChecked())
            self.enc_lbl.setText(engine.ENCODERS.get(enc, enc))
        else:
            self.enc_lbl.setText("Detecting…")

    def _browse(self):
        ext = engine.CONTAINERS[self.cont.currentData()][1]
        p, _ = QFileDialog.getSaveFileName(self, "Export to", self.path.text(), f"{ext.upper()} (*.{ext})")
        if p:
            self.path.setText(p if p.lower().endswith("." + ext) else p + "." + ext)

    def apply(self):
        p = self.project
        p.preset = self.preset.currentData(); p.fps = int(self.fps.currentText())
        p.container = self.cont.currentData(); p.vcodec = self.codec.currentData() or p.vcodec
        p.use_gpu = self.gpu.isChecked(); p.quality = self.qual.currentData(); p.target_mb = self.size.currentData()
        p.gif_width = self.gif_w.currentData(); p.gif_fps = self.gif_fps.currentData(); p.loudness = self.loud.isChecked()

    def _start(self):
        self.apply()
        pre = PRESETS[self.project.preset]
        if pre.max_seconds and self.single.isChecked() and self.project.total_length() > pre.max_seconds:
            if QMessageBox.question(self, "Killcam", f"This edit is {fmt_short(self.project.total_length())} — Shorts/TikTok/"
                                    f"Reels usually cap at {int(pre.max_seconds)} s. Export anyway?") != QMessageBox.Yes:
                return
        if self.project.container == "gif" and self.project.total_length() > 30:
            if QMessageBox.question(self, "Killcam", "GIFs longer than 30 s get very large. Export anyway?") != QMessageBox.Yes:
                return
        out = self.path.text().strip()
        if not out:
            return
        ext = "." + engine.output_ext(self.project)
        if not out.lower().endswith(ext):
            out = os.path.splitext(out)[0] + ext; self.path.setText(out)
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        snap = copy.deepcopy(self.project)
        each = self.each.isChecked()
        self.out_path = os.path.dirname(os.path.abspath(out)) if each else out

        def job(w):
            prog = lambda f, eta: w.progress.emit(f, str(eta))
            if each:
                return engine.export_clips_separately(snap, os.path.dirname(os.path.abspath(out)),
                                                      os.path.splitext(os.path.basename(out))[0], prog, lambda: w.cancel)
            engine.run_export(snap, out, prog, lambda: w.cancel)
            return [out]
        self.worker = Worker(job)
        self.worker.progress.connect(self._progress); self.worker.done.connect(self._done); self.worker.failed.connect(self._failed)
        self.go.setEnabled(False); self.close_btn.setText("Cancel"); self.reveal.setVisible(False)
        self.bar.setVisible(True); self.bar.setValue(0); self.status.setText("Starting…")
        self.worker.start()

    def _progress(self, f, eta):
        self.bar.setValue(int(f * 1000))
        eta = float(eta)
        e = f"  ·  about {int(eta // 60)}m {int(eta % 60)}s left" if eta > 0 else ""
        self.status.setText(f"Rendering {f * 100:.0f}%{e}")

    def _done(self, outs):
        self.worker = None
        self.bar.setValue(1000); self.go.setEnabled(True); self.close_btn.setText("Close")
        size = sum(os.path.getsize(o) for o in outs if os.path.exists(o)) / 1e6
        self.status.setText(f"✓ Done — {len(outs)} files, {size:.1f} MB" if len(outs) > 1 else f"✓ Done — {outs[0]}  ({size:.1f} MB)")
        self.reveal.setVisible(True)
        if self.parent():
            self.parent().toast("Export finished", "ok")

    def _failed(self, msg):
        self.worker = None
        self.go.setEnabled(True); self.close_btn.setText("Close"); self.bar.setVisible(False)
        cancelled = "cancelled" in msg.lower()
        self.status.setText("Cancelled." if cancelled else "Export failed.")
        if not cancelled:
            QMessageBox.warning(self, "Killcam", msg[-2000:])

    def _close(self):
        if self.worker:
            self.worker.cancel = True
        else:
            self.apply(); self.accept()

    def closeEvent(self, e):
        if self.worker:
            self.worker.cancel = True; self.worker.wait(3000)
        self.apply(); super().closeEvent(e)


class SettingsDialog(QDialog):
    def __init__(self, settings: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings"); self.setMinimumWidth(560)
        self.settings = settings
        lay = QVBoxLayout(self); lay.setContentsMargins(22, 20, 22, 20); lay.setSpacing(12)
        h = QLabel("Settings"); h.setStyleSheet("font-size:16pt; font-weight:800;"); lay.addWidget(h)
        lay.addWidget(section("Claude AI assistant"))
        lay.addWidget(muted("Get a key at console.anthropic.com → API Keys. Usage is billed by Anthropic; "
                            "a typical edit request costs a few cents. The key is stored only on this PC."))
        f = QFormLayout(); f.setVerticalSpacing(10)
        self.key = QLineEdit(settings.get("api_key", "")); self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("sk-ant-…")
        show = QPushButton("Show"); show.setCheckable(True)
        show.toggled.connect(lambda v: self.key.setEchoMode(QLineEdit.Normal if v else QLineEdit.Password))
        kr = QHBoxLayout(); kr.addWidget(self.key, 1); kr.addWidget(show)
        f.addRow("API key", kr)
        self.model = QComboBox()
        for k, d in ai.MODELS.items():
            self.model.addItem(d, k)
        self.model.setCurrentIndex(max(0, self.model.findData(settings.get("ai_model", ai.DEFAULT_MODEL))))
        f.addRow("Model", self.model)
        self.test_lbl = muted("", False)
        tr = QHBoxLayout(); tr.addWidget(text_button("Test key", "check", self.test)); tr.addWidget(self.test_lbl, 1)
        f.addRow("", tr)
        lay.addLayout(f)
        lay.addWidget(section("Captions"))
        g = QFormLayout()
        self.wm = QComboBox()
        for k, d in captions.MODELS.items():
            self.wm.addItem(f"{k.title()} — {d}", k)
        self.wm.setCurrentIndex(max(0, self.wm.findData(settings.get("whisper_model", "base"))))
        g.addRow("Speech model", self.wm)
        lay.addLayout(g)
        lay.addWidget(section("Performance"))
        h = QFormLayout()
        self.proxy = QComboBox()
        for lab, k in [("Auto — for 1440p+, HEVC/AV1 and high-bitrate videos", "auto"),
                       ("Always — smoothest editing", "always"), ("Off — play originals", "off")]:
            self.proxy.addItem(lab, k)
        self.proxy.setCurrentIndex(max(0, self.proxy.findData(settings.get("proxy_mode", "auto"))))
        self.proxy.setToolTip("Light 720p preview copies make playback and scrubbing smooth. "
                              "Exports always use your full-quality originals.")
        h.addRow("Preview proxies", self.proxy)
        gpu = engine.gpu_name()
        self.hw = QCheckBox(f"Hardware acceleration — {gpu}" if gpu else "Hardware acceleration (no GPU encoder found)")
        self.hw.setChecked(settings.get("hw_accel", True))
        self.hw.setToolTip("Uses your graphics card to record, export, decode previews and scan for moments. "
                           "Much faster and lighter on your CPU while you game.")
        h.addRow("", self.hw)
        self.renc = QComboBox()
        self.renc.addItem("Auto — best GPU encoder", "auto")
        for e in engine.detect_encoders():
            if e.startswith("h264") or e.startswith("hevc") or e.startswith("av1_"):
                if e in ("libx264",) or not e.startswith("lib"):
                    self.renc.addItem(engine.ENCODERS.get(e, e), e)
        self.renc.addItem(engine.ENCODERS.get("libx264", "CPU (x264)"), "libx264")
        self.renc.setCurrentIndex(max(0, self.renc.findData(settings.get("rec", {}).get("encoder", "auto"))))
        self.renc.setEnabled(self.hw.isChecked())
        self.hw.toggled.connect(self.renc.setEnabled)
        h.addRow("Recording encoder", self.renc)
        lay.addLayout(h)
        lay.addWidget(muted(f"Models and caches live in {engine.app_data_dir()}"))
        br = QHBoxLayout(); br.addStretch()
        c = QPushButton("Cancel"); c.clicked.connect(self.reject)
        ok = text_button("Save", "check", self._save, "accent")
        br.addWidget(c); br.addWidget(ok); lay.addLayout(br)
        self._w = None

    def test(self):
        k = self.key.text().strip()
        if not k:
            self.test_lbl.setText("Enter a key first"); return
        self.test_lbl.setText("Testing…")
        self._w = Worker(lambda w: ai.test_key(k, self.model.currentData()))
        self._w.done.connect(lambda r: self.test_lbl.setText("✓ Key works"))
        self._w.failed.connect(lambda e: self.test_lbl.setText("✗ " + ("Invalid key" if "401" in e or "auth" in e.lower() else e[:80])))
        self._w.start()

    def _save(self):
        self.settings["api_key"] = self.key.text().strip()
        self.settings["ai_model"] = self.model.currentData()
        self.settings["whisper_model"] = self.wm.currentData()
        self.settings["proxy_mode"] = self.proxy.currentData()
        self.settings["hw_accel"] = self.hw.isChecked()
        self.settings.setdefault("rec", {})["encoder"] = self.renc.currentData() if self.hw.isChecked() else "libx264"
        self.accept()


class StartDialog(QDialog):
    """Welcome screen: new / open / recent / auto-edit."""

    def __init__(self, recent: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Welcome to Killcam"); self.setMinimumSize(760, 460)
        self.choice, self.path = None, None
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)
        left = QWidget(); left.setStyleSheet("background:qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #2A0F16, stop:1 #0B0C10);")
        ll = QVBoxLayout(left); ll.setContentsMargins(28, 30, 28, 28); ll.setSpacing(10)
        logo = QLabel(); logo.setPixmap(icons.pixmap("bolt", 40, ACCENT)); ll.addWidget(logo)
        t = QLabel("KILLCAM"); t.setStyleSheet(f"font-size:26pt; font-weight:900; color:{ACCENT}; letter-spacing:2px;")
        ll.addWidget(t)
        ll.addWidget(muted("Pro gameplay editing with an AI director."))
        ll.addSpacing(16)
        for lab, ic, key, obj in [("New project", "plus", "new", "accent"), ("Auto-edit my gameplay", "sparkles", "auto", None),
                                  ("Open project…", "folder", "open", None)]:
            b = text_button(lab, ic, lambda _=False, k=key: self._pick(k), obj); b.setMinimumHeight(40); ll.addWidget(b)
        ll.addStretch()
        try:
            from ._version import VERSION as _v
        except Exception:
            _v = "dev"
        ll.addWidget(muted(f"v{_v}"))
        right = QWidget(); rl = QVBoxLayout(right); rl.setContentsMargins(26, 30, 26, 26)
        rl.addWidget(section("Recent projects"))
        self.list = QListWidget()
        for p in recent:
            if os.path.exists(p):
                it = QListWidgetItem(icons.icon("film"), f"{os.path.basename(p)}\n{os.path.dirname(p)}")
                it.setData(Qt.UserRole, p); self.list.addItem(it)
        if not self.list.count():
            it = QListWidgetItem("No recent projects yet"); it.setFlags(Qt.NoItemFlags); self.list.addItem(it)
        self.list.itemDoubleClicked.connect(lambda it: it.data(Qt.UserRole) and self._pick("recent", it.data(Qt.UserRole)))
        rl.addWidget(self.list, 1)
        tips = muted("Tip: drag gameplay files anywhere onto the editor to import them.")
        rl.addWidget(tips)
        lay.addWidget(left, 5); lay.addWidget(right, 6)

    def _pick(self, k, path=None):
        self.choice, self.path = k, path
        self.accept()
