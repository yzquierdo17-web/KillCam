"""Left-side panels: Media, Highlights, AI Director, Captions, Audio, Overlays."""
from __future__ import annotations

import html
import os

from PySide6.QtCore import Qt, QSize, Signal, QTimer
from PySide6.QtGui import QIcon, QPixmap, QTextCursor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QListWidget, QListWidgetItem,
                               QSpinBox, QDoubleSpinBox, QCheckBox, QComboBox, QProgressBar, QFormLayout, QScrollArea,
                               QFrame, QTextBrowser, QPlainTextEdit, QAbstractItemView, QMenu, QFileDialog, QGridLayout,
                               QLineEdit, QSizePolicy)

from . import engine, beats, autoedit, captions, ai, icons
from .engine import Clip, Overlay, PRESETS, CAPTION_STYLES, FONTS
from .theme import fmt_short, ACCENT, MUTED
from .widgets import section, muted, hline, text_button, icon_button, Chips, ColorButton, SliderRow, Worker

AUDIO_FILTER = "Audio (*.mp3 *.wav *.m4a *.aac *.ogg *.flac)"
IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.webp *.gif)"
VIDEO_FILTER = "Videos (*.mp4 *.mkv *.mov *.webm *.avi)"


def scroll(widget: QWidget) -> QScrollArea:
    sa = QScrollArea(); sa.setWidget(widget); sa.setWidgetResizable(True); sa.setFrameShape(QFrame.NoFrame)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    return sa


class Panel(QWidget):
    title = ""
    subtitle = ""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.body = QWidget()
        self.lay = QVBoxLayout(self.body); self.lay.setContentsMargins(2, 0, 6, 8); self.lay.setSpacing(10)
        outer = QVBoxLayout(self); outer.setContentsMargins(12, 12, 6, 6); outer.setSpacing(6)
        h = QLabel(self.title); h.setObjectName("h1"); outer.addWidget(h)
        if self.subtitle:
            outer.addWidget(muted(self.subtitle))
        outer.addSpacing(4)
        outer.addWidget(scroll(self.body), 1)

    @property
    def p(self):
        return self.win.project

    def refresh(self):
        pass


# ============================================================ Media
class MediaPanel(Panel):
    title, subtitle = "Media", "Your gameplay recordings. Drag files onto the window or import."

    def __init__(self, win):
        super().__init__(win)
        row = QHBoxLayout()
        row.addWidget(text_button("Import", "import", win.import_videos, "accent"))
        row.addWidget(text_button("Auto-edit all", "sparkles", lambda: win.show_panel("ai")))
        self.lay.addLayout(row)
        self.list = QListWidget(); self.list.setViewMode(QListWidget.IconMode); self.list.setIconSize(QSize(132, 74))
        self.list.setGridSize(QSize(146, 120)); self.list.setResizeMode(QListWidget.Adjust); self.list.setMovement(QListWidget.Static)
        self.list.setWordWrap(True); self.list.setSpacing(4); self.list.setMinimumHeight(300)
        self.list.itemDoubleClicked.connect(lambda it: win.open_in_source(it.data(Qt.UserRole)))
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        self.lay.addWidget(self.list, 1)
        self.lay.addWidget(muted("Double-click to preview in the Source monitor. Right-click for more."))

    def add_item(self, path, info):
        pm = self.win.assets.thumb_sync(path, min(5.0, info.duration / 2), 264)
        it = QListWidgetItem(QIcon(pm), f"{os.path.basename(path)}\n{fmt_short(info.duration)} · {info.height}p{info.fps:g}")
        it.setData(Qt.UserRole, path); it.setData(Qt.UserRole + 1, it.text()); it.setToolTip(path)
        if os.path.exists(engine.proxy_path(path)):
            it.setText(it.text() + " · ⚡")
        self.list.addItem(it)
        return it

    def set_badge(self, path, badge: str):
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.UserRole) == path:
                base = it.data(Qt.UserRole + 1)
                it.setText(base + (f" · {badge}" if badge else ""))

    def selected_paths(self):
        return [it.data(Qt.UserRole) for it in self.list.selectedItems()]

    def _menu(self, pos):
        it = self.list.itemAt(pos)
        if not it:
            return
        path = it.data(Qt.UserRole); w = self.win
        m = QMenu(self)
        m.addAction(icons.icon("eye"), "Open in Source monitor", lambda: w.open_in_source(path))
        m.addAction(icons.icon("plus"), "Add whole video to timeline",
                    lambda: w.add_clips([Clip(path, 0, w.media[path].duration)], "Add video"))
        m.addAction(icons.icon("bolt"), "Find highlights", lambda: (w.show_panel("highlights"), w.panels["highlights"].scan(path)))
        m.addAction(icons.icon("captions"), "Generate captions", lambda: (w.show_panel("captions"), w.panels["captions"].transcribe([path])))
        m.addSeparator()
        m.addAction(icons.icon("folder"), "Show in folder", lambda: w.reveal(path))
        m.addAction(icons.icon("trash"), "Remove from project", lambda: w.remove_media(path))
        m.exec(self.list.mapToGlobal(pos))


# ============================================================ Highlights
class HighlightRow(QWidget):
    def __init__(self, h, pm):
        super().__init__()
        lay = QHBoxLayout(self); lay.setContentsMargins(4, 2, 4, 2)
        img = QLabel(); img.setFixedSize(100, 56)
        if pm:
            img.setPixmap(pm.scaled(100, 56, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
        lay.addWidget(img)
        col = QVBoxLayout(); col.setSpacing(3)
        icon = next((v for k, v in (("ictory", "🏆"), ("kill", "🔥"), ("treak", "💀"), ("eadshot", "🎯"),
                                     ("Explosion", "💥"), ("Callout", "📣")) if k in h.label), "✚" if h.label != "Gunfight" else "💥")
        col.addWidget(QLabel(f"{icon} <b>{h.label}</b>  <span style='color:{MUTED}'>@ {fmt_short(h.time)}</span>"))
        bar = QProgressBar(); bar.setRange(0, 100); bar.setValue(int(h.score * 100)); bar.setTextVisible(False)
        col.addWidget(bar)
        col.addWidget(muted(f"Intensity {int(h.score * 100)} · {h.end - h.start:.1f}s", False))
        lay.addLayout(col, 1)


class HighlightsPanel(Panel):
    title, subtitle = "Highlights", "Finds kill streaks, multi-kills, wins and big fights in your recordings."

    def __init__(self, win):
        super().__init__(win)
        self.results: dict[str, list] = {}
        f = QFormLayout(); f.setVerticalSpacing(8)
        self.count = QSpinBox(); self.count.setRange(1, 60); self.count.setValue(12)
        self.lead = QDoubleSpinBox(); self.lead.setRange(0.5, 30); self.lead.setValue(3.5); self.lead.setSuffix(" s")
        self.tail = QDoubleSpinBox(); self.tail.setRange(0.5, 30); self.tail.setValue(2.0); self.tail.setSuffix(" s")
        self.sens = SliderRow(0.3, 3.0, 0.1, 1.0, "{:.1f}×")
        self.motion = QCheckBox("Also analyse on-screen motion (slower)")
        self.smart = QCheckBox("Smart detection — read kill feed, medals && victory screens")
        self.smart.setChecked(True)
        self.smart.setToolTip("Reads on-screen text (DOUBLE KILL, VICTORY, HEADSHOT, kill streaks…) together with the "
                              "game audio. Works offline.")
        f.addRow(self.smart)
        f.addRow("Max moments", self.count); f.addRow("Lead-in", self.lead); f.addRow("Follow-through", self.tail)
        f.addRow("Sensitivity", self.sens); f.addRow(self.motion)
        self.lay.addLayout(f)
        self.btn = text_button("Find highlights", "bolt", lambda: self.scan(), "accent"); self.lay.addWidget(self.btn)
        self.prog = QProgressBar(); self.prog.setVisible(False); self.lay.addWidget(self.prog)
        self.list = QListWidget(); self.list.setSelectionMode(QAbstractItemView.ExtendedSelection); self.list.setMinimumHeight(260)
        self.list.itemDoubleClicked.connect(self._preview)
        self.lay.addWidget(self.list, 1)
        r = QHBoxLayout()
        r.addWidget(text_button("Add selected", "plus", lambda: self.add(False)))
        r.addWidget(text_button("Add all", "plus", lambda: self.add(True)))
        self.lay.addLayout(r)

    def scan(self, path=None):
        path = path or (self.win.panels["media"].selected_paths() or list(self.win.media))[:1]
        path = path[0] if isinstance(path, list) else path
        if not path:
            self.win.toast("Import a recording first", "warn"); return
        args = dict(max_count=self.count.value(), before=self.lead.value(), after=self.tail.value(),
                    sensitivity=self.sens.value(), use_motion=self.motion.isChecked())
        smart = self.smart.isChecked()

        def job(w):
            if smart:
                hs = autoedit.smart_candidates(path, args["before"], args["after"], args["sensitivity"],
                                               lambda f, m: w.progress.emit(f, m))
                if hs:
                    return sorted(sorted(hs, key=lambda h: -h.score)[:args["max_count"]], key=lambda h: h.time)
            return engine.find_highlights(path, on_progress=lambda f: w.progress.emit(f, ""), **args)
        w = Worker(job)
        w.progress.connect(lambda f, m: (self.prog.setValue(int(f * 100)), m and self.btn.setText(m)))
        w.done.connect(lambda hs: self._done(path, hs))
        w.failed.connect(lambda e: (self._busy(False), self.win.toast(e, "error")))
        self.win.workers.append(w); self._busy(True, os.path.basename(path)); w.start()

    def _busy(self, b, name=""):
        self.btn.setEnabled(not b); self.btn.setText(f"Scanning {name}…" if b else "Find highlights")
        self.prog.setVisible(b); self.prog.setValue(5)

    def _done(self, path, hs):
        self._busy(False)
        self.results[path] = hs
        self.list.clear()
        for h in hs:
            it = QListWidgetItem(); it.setData(Qt.UserRole, (path, h))
            row = HighlightRow(h, self.win.assets.thumb_sync(path, h.time, 200))
            it.setSizeHint(row.sizeHint() + QSize(0, 6))
            self.list.addItem(it); self.list.setItemWidget(it, row)
        self.win.monitor_markers(path)
        self.win.toast(f"Found {len(hs)} moments" if hs else "No standout moments — raise Sensitivity", "ok" if hs else "warn")

    def _preview(self, it):
        path, h = it.data(Qt.UserRole)
        self.win.open_in_source(path, h.start, (h.start, h.end), play=True)

    def add(self, all_):
        items = [self.list.item(i) for i in range(self.list.count())] if all_ else self.list.selectedItems()
        clips = [Clip(p, round(h.start, 2), round(h.end, 2), label=h.label)
                 for p, h in sorted((it.data(Qt.UserRole) for it in items), key=lambda x: x[1].time)]
        if clips:
            self.win.add_clips(clips, f"Add {len(clips)} highlight(s)"); self.win.timeline.canvas.zoom_to_fit()


# ============================================================ AI Director
SUGGESTIONS = [("30s TikTok of best kills", "Make a 30 second vertical TikTok of my best kills"),
               ("Multi-kills + win montage", "Find my multi-kills, kill streaks and the win, and make a hype montage ending on the best play"),
               ("Hype text on kills", "Add short hype text on every kill"),
               ("Slow-mo the best play", "Find the single best moment and give it a smooth slow-mo ramp with a punch-in"),
               ("Sync cuts to music", "Sync the cuts to the music beat and add a subtle beat pulse"),
               ("Cut the boring parts", "Watch the clips and cut anything boring — menus, walking, reloading"),
               ("60s Short + captions", "Turn this into a 60s YouTube Short with captions")]


class AIPanel(Panel):
    title, subtitle = "AI Director", "Let AI build and polish your edit."

    def __init__(self, win):
        super().__init__(win)
        self.assistant = None
        self.worker = None
        # ---- auto edit card
        card = QWidget(); card.setObjectName("card"); cl = QVBoxLayout(card); cl.setContentsMargins(12, 12, 12, 12)
        hh = QHBoxLayout(); ic = QLabel(); ic.setPixmap(icons.pixmap("wand", 18, ACCENT)); hh.addWidget(ic)
        t = QLabel("Auto Edit"); t.setObjectName("h2"); hh.addWidget(t); b = QLabel("OFFLINE · FREE"); b.setObjectName("badge")
        hh.addStretch(); hh.addWidget(b); cl.addLayout(hh)
        cl.addWidget(muted("Finds your best moments and cuts a finished video — zooms, slow-mo, text, beat sync."))
        cl.addWidget(section("Style"))
        self.style = Chips([(k, k) for k in autoedit.STYLES], "Hype"); cl.addWidget(self.style)
        self.style_desc = muted(autoedit.STYLES["Hype"]); cl.addWidget(self.style_desc)
        self.style.changed.connect(lambda v: self.style_desc.setText(autoedit.STYLES[v]))
        cl.addWidget(section("Length"))
        self.length = Chips([("15s", 15), ("30s", 30), ("45s", 45), ("60s", 60), ("90s", 90), ("3m", 180)], 30)
        cl.addWidget(self.length)
        cl.addWidget(section("Format"))
        self.fmt = QComboBox()
        for k, pr in PRESETS.items():
            self.fmt.addItem(pr.label, k)
        self.fmt.setCurrentIndex(self.fmt.findData("vert_blur")); cl.addWidget(self.fmt)
        self.fmt.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon); self.fmt.setMinimumContentsLength(12)
        self.use_caps = QCheckBox("Add captions"); self.use_caps.setToolTip("Uses transcripts from the Captions panel")
        cl.addWidget(self.use_caps)
        cl.addWidget(muted("Uses all imported recordings, or just the ones selected in Media. Music from the Audio panel is beat-synced."))
        self.gen = text_button("Generate edit", "sparkles", self.auto, "accent"); cl.addWidget(self.gen)
        self.aprog = QProgressBar(); self.aprog.setVisible(False); cl.addWidget(self.aprog)
        self.astat = muted(""); cl.addWidget(self.astat)
        cl.addStretch()

        # ---- Claude chat card
        card2 = QWidget(); card2.setObjectName("card"); c2 = QVBoxLayout(card2); c2.setContentsMargins(12, 12, 12, 12)
        hh = QHBoxLayout(); ic = QLabel(); ic.setPixmap(icons.pixmap("chat", 18, "#B197FC")); hh.addWidget(ic)
        t = QLabel("Conversation"); t.setObjectName("h2"); hh.addWidget(t); hh.addStretch()
        hh.addWidget(icon_button("plus", "New conversation", self.new_chat, size=16))
        c2.addLayout(hh)
        self.nokey = QWidget(); nk = QVBoxLayout(self.nokey); nk.setContentsMargins(0, 0, 0, 0)
        nk.addWidget(muted("Chat with Claude to edit by describing what you want. It can watch your footage, "
                           "find kills, cut, zoom, add text, captions and music sync. Needs an Anthropic API key "
                           "(billed per use by Anthropic)."))
        nk.addWidget(text_button("Add API key…", "settings", win.open_settings))
        c2.addWidget(self.nokey)
        self.chat = QTextBrowser(); self.chat.setOpenExternalLinks(True); self.chat.setMinimumHeight(200)
        c2.addWidget(self.chat, 1)
        self.sugg = QWidget(); sg = QGridLayout(self.sugg); sg.setContentsMargins(0, 0, 0, 0); sg.setSpacing(6)
        for k, (lab, full) in enumerate(SUGGESTIONS):
            b = QPushButton(lab); b.setObjectName("chip"); b.setCursor(Qt.PointingHandCursor); b.setToolTip(full)
            b.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            b.clicked.connect(lambda _=False, s=full: self.send(s)); sg.addWidget(b, k // 2, k % 2)
        c2.addWidget(self.sugg)
        self.input = QPlainTextEdit(); self.input.setPlaceholderText("Describe your edit…  (Enter to send)")
        self.input.setFixedHeight(64); self.input.installEventFilter(self)
        c2.addWidget(self.input)
        r = QHBoxLayout(); self.status = muted("", False); r.addWidget(self.status, 1)
        self.sendb = text_button("Send", "send", lambda: self.send(), "accent"); r.addWidget(self.sendb)
        c2.addLayout(r)
        from PySide6.QtWidgets import QTabWidget
        self.tabs = QTabWidget()
        self.tabs.addTab(card, icons.icon("wand"), "Auto Edit")
        self.tabs.addTab(card2, icons.icon("chat"), "Ask Claude")
        self.lay.addWidget(self.tabs, 1)
        self.refresh()
        self._bubble("assistant", "Hey! Tell me what kind of video you want — e.g. <i>“30-second TikTok of my best "
                                  "kills with captions”</i> — and I'll cut it on the timeline. Every AI edit is one undo step.")

    def refresh(self):
        has = bool(self.win.settings.get("api_key"))
        self.nokey.setVisible(not has)
        for w in (self.chat, self.sugg, self.input, self.sendb):
            w.setVisible(has)

    def eventFilter(self, obj, e):
        if obj is self.input and e.type() == e.Type.KeyPress and e.key() in (Qt.Key_Return, Qt.Key_Enter) \
                and not (e.modifiers() & Qt.ShiftModifier):
            self.send(); return True
        return super().eventFilter(obj, e)

    # ---- offline
    def auto(self):
        w = self.win
        srcs = w.panels["media"].selected_paths() or list(w.media)
        if not srcs:
            w.toast("Import some gameplay first", "warn"); return
        p = w.project
        args = dict(target=float(self.length.value() or 30), preset=self.fmt.currentData(), style=self.style.value() or "Hype",
                    music_path=p.music_path, music_start=p.music_start, captions=self.use_caps.isChecked(),
                    transcripts=dict(p.transcripts))
        job = Worker(lambda wk: autoedit.auto_edit(srcs, on_progress=lambda f, m: wk.progress.emit(f, m), **args))
        job.progress.connect(lambda f, m: (self.aprog.setValue(int(f * 100)), self.astat.setText(m)))
        job.done.connect(self._auto_done)
        job.failed.connect(lambda e: (self._abusy(False), w.toast(e, "error")))
        w.workers.append(job); self._abusy(True); job.start()

    def _abusy(self, b):
        self.gen.setEnabled(not b); self.aprog.setVisible(b); self.aprog.setValue(3)
        if not b:
            self.astat.setText("")

    def _auto_done(self, newp):
        self._abusy(False)
        p = self.win.project
        newp.overlays, newp.transcripts = p.overlays, p.transcripts
        for k in ("encoder", "quality", "loudness", "container", "vcodec", "use_gpu", "target_mb", "gif_width", "gif_fps"):
            if hasattr(p, k):
                setattr(newp, k, getattr(p, k))
        if not self.use_caps.isChecked():
            newp.captions = p.captions
        self.win.replace_project(newp, f"Auto Edit ({self.style.value()})")
        self.win.toast(f"Auto Edit built {len(newp.clips)} clips · {fmt_short(newp.total_length())}", "ai", 4500)

    # ---- Claude
    def new_chat(self):
        if self.assistant:
            self.assistant.reset()
        self.chat.clear(); self._bubble("assistant", "New conversation. What should we make?")

    def _bubble(self, who, text):
        if who == "user":
            h = (f"<table width='100%' cellpadding='0'><tr><td width='18%'></td><td style='background:#2A1C22;"
                 f"border-radius:10px;padding:8px 10px;'>{html.escape(text)}</td></tr></table>")
        elif who == "tool":
            h = f"<div style='color:{MUTED};font-size:8pt;margin:2px 4px;'>⚙ {html.escape(text)}</div>"
        else:
            body = text if text.startswith("Hey!") or text.startswith("New conv") else html.escape(text).replace("\n", "<br>")
            h = (f"<table width='100%' cellpadding='0'><tr><td style='background:#1F2230;border-radius:10px;"
                 f"padding:8px 10px;'><span style='color:#B197FC;font-weight:700'>Claude</span><br>{body}</td>"
                 f"<td width='12%'></td></tr></table>")
        self.chat.append(h)
        self.chat.moveCursor(QTextCursor.End)

    def send(self, text=None):
        text = (text or self.input.toPlainText()).strip()
        if not text or self.worker:
            return
        key = self.win.settings.get("api_key")
        if not key:
            self.win.open_settings(); return
        model = self.win.settings.get("ai_model", ai.DEFAULT_MODEL)
        if self.assistant is None or self.assistant.model != model:
            try:
                self.assistant = ai.Assistant(key, model)
            except Exception as e:
                self.win.toast(f"Couldn't start Claude: {e}", "error"); return
        self.input.clear(); self._bubble("user", text)
        media = list(self.win.media)
        snapshot = self.win.project
        wm = self.win.settings.get("whisper_model", "base")

        def job(wk):
            return self.assistant.ask(text, snapshot, media, wm,
                                      on_event=lambda k, t: wk.progress.emit(0.0, f"{k}|{t}"),
                                      should_cancel=lambda: wk.cancel)
        self.worker = Worker(job)
        self.worker.progress.connect(self._event)
        self.worker.done.connect(lambda r: self._done(text, r))
        self.worker.failed.connect(self._failed)
        self.win.set_ai_busy(True)
        self.sendb.setText("Stop"); self.sendb.clicked.disconnect(); self.sendb.clicked.connect(self._stop)
        self.status.setText("Thinking…")
        self.worker.start()

    def _stop(self):
        if self.worker:
            self.worker.cancel = True; self.status.setText("Stopping after this step…")

    def _event(self, _, s):
        kind, _, t = s.partition("|")
        if kind == "tool":
            nice = t.replace("_", " ")
            self._bubble("tool", nice); self.status.setText(f"Using {nice}…")
        else:
            self.status.setText(t)

    def _reset_send(self):
        self.worker = None
        self.win.set_ai_busy(False)
        self.sendb.setText("Send"); self.sendb.clicked.disconnect(); self.sendb.clicked.connect(lambda: self.send())
        self.status.setText("")

    def _done(self, prompt, result):
        newp, reply, changed = result
        self._reset_send()
        self._bubble("assistant", reply)
        if changed:
            self.win.replace_project(newp, "AI: " + prompt[:40])
            self.win.toast("Claude updated your edit — Ctrl+Z to undo", "ai", 4500)

    def _failed(self, msg):
        self._reset_send()
        low = msg.lower()
        if "authentication" in low or "401" in low or "api key" in low:
            msg = "Your API key was rejected. Check it in Settings."
        elif "cancel" in low:
            msg = "Stopped."
        self._bubble("assistant", f"⚠ {msg[:400]}")


# ============================================================ Captions
class CaptionsPanel(Panel):
    title, subtitle = "Captions", "Speech-to-text runs on your PC — nothing is uploaded."

    def __init__(self, win):
        super().__init__(win)
        self._loading = False
        if not captions.available():
            self.lay.addWidget(muted("Speech-to-text isn't available in this build."))
        f = QFormLayout(); f.setVerticalSpacing(8)
        self.model = QComboBox()
        for k, d in captions.MODELS.items():
            self.model.addItem(f"{k.title()} — {d}", k)
        self.model.setCurrentIndex(max(0, self.model.findData(win.settings.get("whisper_model", "base"))))
        self.model.currentIndexChanged.connect(lambda: win.settings.update(whisper_model=self.model.currentData()))
        f.addRow("Accuracy", self.model)
        self.lay.addLayout(f)
        self.btn = text_button("Generate captions", "captions", lambda: self.transcribe(), "accent")
        self.lay.addWidget(self.btn)
        self.prog = QProgressBar(); self.prog.setVisible(False); self.lay.addWidget(self.prog)
        self.pstat = muted(""); self.lay.addWidget(self.pstat)
        self.lay.addWidget(hline())
        self.enabled = QCheckBox("Show captions"); self.lay.addWidget(self.enabled)
        self.lay.addWidget(section("Style"))
        self.style = Chips([(k, k) for k in CAPTION_STYLES], "Hype"); self.lay.addWidget(self.style)
        g = QFormLayout(); g.setVerticalSpacing(8)
        self.font_ = QComboBox(); self.font_.addItems(list(FONTS))
        self.size = SliderRow(3, 12, 0.5, 7.5, "{:.1f}")
        self.color = ColorButton("#FFFFFF", "Text colour"); self.hi = ColorButton("#FFE14D", "Highlight colour")
        self.outline = ColorButton("#000000", "Outline colour")
        cr = QHBoxLayout(); cr.addWidget(self.color); cr.addWidget(muted("word", False)); cr.addWidget(self.hi)
        cr.addWidget(muted("outline", False)); cr.addWidget(self.outline); cr.addStretch()
        self.words = QSpinBox(); self.words.setRange(1, 10)
        self.upper = QCheckBox("UPPERCASE"); self.box = QCheckBox("Background box"); self.pop = QCheckBox("Pop current word")
        self.pos = SliderRow(0.1, 0.92, 0.01, 0.72, "{:.0%}")
        g.addRow("Font", self.font_); g.addRow("Size", self.size); g.addRow("Colours", cr)
        g.addRow("Words per line", self.words); g.addRow("Height", self.pos)
        g.addRow("", self.upper); g.addRow("", self.box); g.addRow("", self.pop)
        self.lay.addLayout(g)
        self.lay.addWidget(section("Transcript  ·  double-click a line to fix it"))
        self.lines = QListWidget(); self.lines.setMinimumHeight(180)
        self.lines.itemDoubleClicked.connect(self._edit_line)
        self.lay.addWidget(self.lines, 1)
        for w in (self.enabled, self.upper, self.box, self.pop):
            w.toggled.connect(self._apply)
        self.font_.currentIndexChanged.connect(self._apply); self.words.valueChanged.connect(self._apply)
        for w in (self.size, self.pos):
            w.valueChanged.connect(self._apply)
        for w in (self.color, self.hi, self.outline):
            w.changed.connect(self._apply)
        self.style.changed.connect(self._style)

    def refresh(self):
        cap = self.p.captions
        self._loading = True
        self.enabled.setChecked(cap.enabled); self.style.set_value(cap.style); self.font_.setCurrentText(cap.font)
        self.size.setValue(cap.size); self.color.set_color(cap.color); self.hi.set_color(cap.highlight)
        self.outline.set_color(cap.outline); self.words.setValue(cap.words); self.upper.setChecked(cap.uppercase)
        self.box.setChecked(cap.box); self.pop.setChecked(cap.pop); self.pos.setValue(cap.position)
        self._loading = False
        self.lines.clear()
        for path, words in self.p.transcripts.items():
            hdr = QListWidgetItem(os.path.basename(path)); hdr.setFlags(Qt.NoItemFlags); self.lines.addItem(hdr)
            cur = []
            for w in words + [None]:
                if w is None or (cur and (w[0] - cur[-1][1] > 0.7 or len(cur) >= 10)):
                    if cur:
                        it = QListWidgetItem(f"{fmt_short(cur[0][0])}   " + " ".join(x[2] for x in cur))
                        it.setData(Qt.UserRole, (path, cur[0][0], cur[-1][1])); self.lines.addItem(it)
                    cur = []
                if w is not None:
                    cur.append(w)

    def _style(self, name):
        self.p.captions.apply_style(name)
        self.win.commit("Caption style"); self.refresh(); self.win.refresh_view()

    def _apply(self, *_):
        if self._loading:
            return
        c = self.p.captions
        c.enabled = self.enabled.isChecked(); c.font = self.font_.currentText(); c.size = self.size.value()
        c.color, c.highlight, c.outline = self.color.color, self.hi.color, self.outline.color
        c.words = self.words.value(); c.uppercase = self.upper.isChecked(); c.box = self.box.isChecked()
        c.pop = self.pop.isChecked(); c.position = self.pos.value()
        self.win.commit_later("Caption settings"); self.win.refresh_view()

    def transcribe(self, paths=None):
        if not captions.available():
            self.win.toast("Speech-to-text isn't available in this build", "error"); return
        paths = paths or sorted({c.path for c in self.p.clips}) or list(self.win.media)
        if not paths:
            self.win.toast("Add clips to the timeline first", "warn"); return
        model = self.model.currentData()

        def job(wk):
            out = {}
            for k, pth in enumerate(paths):
                out[pth] = captions.transcribe(pth, model, on_progress=lambda f, m, k=k: wk.progress.emit(
                    (k + f) / len(paths), f"{os.path.basename(pth)}: {m}"))
            return out
        w = Worker(job)
        w.progress.connect(lambda f, m: (self.prog.setValue(int(f * 100)), self.pstat.setText(m)))
        w.done.connect(self._done)
        w.failed.connect(lambda e: (self._busy(False), self.win.toast(f"Transcription failed: {e}", "error", 6000)))
        self.win.workers.append(w); self._busy(True); w.start()

    def _busy(self, b):
        self.btn.setEnabled(not b); self.prog.setVisible(b); self.prog.setValue(2)
        self.btn.setText("Transcribing…" if b else "Generate captions")
        if not b:
            self.pstat.setText("")

    def _done(self, res):
        self._busy(False)
        n = sum(len(v) for v in res.values())
        self.p.transcripts.update(res)
        self.p.captions.enabled = True
        self.win.commit("Generate captions"); self.refresh(); self.win.refresh_view()
        self.win.toast(f"Captions ready — {n} words" if n else "No speech found", "ok" if n else "warn")

    def _edit_line(self, it):
        data = it.data(Qt.UserRole)
        if not data:
            return
        path, s, e = data
        words = self.p.transcripts[path]
        idx = [i for i, w in enumerate(words) if s <= w[0] <= e]
        from PySide6.QtWidgets import QInputDialog
        old = " ".join(words[i][2] for i in idx)
        new, ok = QInputDialog.getText(self, "Fix caption", "Text:", text=old)
        if not ok or new.strip() == old:
            return
        toks = new.split()
        if not toks:
            for i in reversed(idx):
                words.pop(i)
        else:
            t0, t1 = words[idx[0]][0], words[idx[-1]][1]
            step = (t1 - t0) / len(toks)
            new_words = [[round(t0 + k * step, 3), round(t0 + (k + 1) * step, 3), tok] for k, tok in enumerate(toks)]
            words[idx[0]:idx[-1] + 1] = new_words
        self.win.commit("Edit caption"); self.refresh(); self.win.refresh_view()


# ============================================================ Audio
class AudioPanel(Panel):
    title, subtitle = "Audio & Music", "Background music, beat sync and loudness."

    def __init__(self, win):
        super().__init__(win)
        self._loading = False
        self.lay.addWidget(section("Music"))
        r = QHBoxLayout()
        self.name = QLabel("No music"); self.name.setWordWrap(True); r.addWidget(self.name, 1)
        r.addWidget(text_button("Choose…", "music", self.choose))
        r.addWidget(icon_button("close", "Remove music", self.clear, size=16))
        self.lay.addLayout(r)
        self.bpm = muted(""); self.lay.addWidget(self.bpm)
        f = QFormLayout(); f.setVerticalSpacing(8)
        self.vol = SliderRow(0, 1.5, 0.01, 0.35, "{:.0%}")
        self.start = QDoubleSpinBox(); self.start.setRange(0, 3600); self.start.setSuffix(" s"); self.start.setSingleStep(0.5)
        self.duck = QCheckBox("Auto-duck under loud gameplay")
        f.addRow("Volume", self.vol); f.addRow("Start song at", self.start); f.addRow("", self.duck)
        self.lay.addLayout(f)
        self.lay.addWidget(section("Beat sync"))
        self.pulse = SliderRow(0, 0.12, 0.005, 0.0, "{:.1%}")
        g = QFormLayout(); g.addRow("Zoom pulse on beat", self.pulse); self.lay.addLayout(g)
        self.snap = text_button("Snap cuts to beats", "beat", self.snap_cuts); self.lay.addWidget(self.snap)
        self.lay.addWidget(muted("Moves each cut (by up to 0.6 s) so it lands exactly on a beat."))
        self.lay.addWidget(section("Mastering"))
        self.loud = QCheckBox("Normalize loudness to −14 LUFS (YouTube/TikTok)"); self.lay.addWidget(self.loud)
        self.lay.addStretch()
        self.vol.valueChanged.connect(self._apply); self.pulse.valueChanged.connect(self._apply)
        self.start.valueChanged.connect(self._apply); self.duck.toggled.connect(self._apply); self.loud.toggled.connect(self._apply)

    def refresh(self):
        p = self.p
        self._loading = True
        self.name.setText(os.path.basename(p.music_path) if p.music_path else "No music")
        self.vol.setValue(p.music_volume); self.start.setValue(p.music_start); self.duck.setChecked(p.music_duck)
        self.pulse.setValue(p.beat_pulse); self.loud.setChecked(p.loudness)
        for w in (self.vol, self.start, self.duck, self.pulse, self.snap):
            w.setEnabled(bool(p.music_path))
        self._loading = False
        self._detect()

    def _detect(self):
        path = self.p.music_path
        if not path:
            self.bpm.setText(""); self.win.set_beats([]); return
        self.bpm.setText("Detecting tempo…")
        w = Worker(lambda wk: (beats.detect_beats(path), beats.timeline_beats(self.p)))
        w.done.connect(lambda r: (self.bpm.setText(f"{r[0][0]:.0f} BPM · {len(r[0][1])} beats"), self.win.set_beats(r[1])))
        w.failed.connect(lambda e: self.bpm.setText("Couldn't read tempo"))
        self.win.workers.append(w); w.start()

    def choose(self):
        f, _ = QFileDialog.getOpenFileName(self, "Background music", self.win.settings.get("last_dir", ""), AUDIO_FILTER)
        if f:
            self.p.music_path = f
            self.win.commit("Add music"); self.refresh(); self.win.refresh_view()

    def clear(self):
        self.p.music_path = ""; self.p.beat_pulse = 0.0
        self.win.commit("Remove music"); self.refresh(); self.win.refresh_view()

    def _apply(self, *_):
        if self._loading:
            return
        p = self.p
        p.music_volume = self.vol.value(); p.music_start = self.start.value(); p.music_duck = self.duck.isChecked()
        p.beat_pulse = self.pulse.value(); p.loudness = self.loud.isChecked()
        self.win.commit_later("Audio settings")
        if self.sender() is self.start:
            QTimer.singleShot(300, self._detect)

    def snap_cuts(self):
        n = beats.snap_cuts_to_beats(self.p)
        self.win.commit("Snap to beats"); self.win.refresh_view(); self._detect()
        self.win.toast(f"Moved {n} cut(s) onto the beat" if n else "Cuts were already on the beat (or too far)", "ok")


# ============================================================ Overlays
class OverlaysPanel(Panel):
    title, subtitle = "Overlays", "Logos, stickers, watermarks and picture-in-picture."

    def __init__(self, win):
        super().__init__(win)
        self._loading = False
        r = QHBoxLayout()
        r.addWidget(text_button("Image / logo", "image", lambda: self.add(False)))
        r.addWidget(text_button("Video (PiP)", "pip", lambda: self.add(True)))
        self.lay.addLayout(r)
        self.list = QListWidget(); self.list.setFixedHeight(150)
        self.list.currentRowChanged.connect(self._select)
        self.lay.addWidget(self.list)
        self.form = QWidget(); f = QFormLayout(self.form); f.setContentsMargins(0, 0, 0, 0); f.setVerticalSpacing(8)
        self.start = QDoubleSpinBox(); self.end = QDoubleSpinBox()
        for s in (self.start, self.end):
            s.setRange(0, 36000); s.setSuffix(" s"); s.setSingleStep(0.5)
        self.x = SliderRow(0, 1, 0.01, 0.85, "{:.0%}"); self.y = SliderRow(0, 1, 0.01, 0.15, "{:.0%}")
        self.scale = SliderRow(0.03, 1.0, 0.01, 0.2, "{:.0%}"); self.op = SliderRow(0.05, 1.0, 0.01, 1.0, "{:.0%}")
        self.fade = QDoubleSpinBox(); self.fade.setRange(0, 3); self.fade.setSuffix(" s"); self.fade.setSingleStep(0.1)
        self.src = QDoubleSpinBox(); self.src.setRange(0, 36000); self.src.setSuffix(" s")
        corners = QHBoxLayout()
        for lab, (cx, cy) in [("↖", (0.14, 0.1)), ("↗", (0.86, 0.1)), ("↙", (0.14, 0.9)), ("↘", (0.86, 0.9)), ("•", (0.5, 0.5))]:
            b = QPushButton(lab); b.setFixedWidth(34); b.clicked.connect(lambda _=False, cx=cx, cy=cy: self._corner(cx, cy))
            corners.addWidget(b)
        corners.addStretch()
        f.addRow("Starts", self.start); f.addRow("Ends", self.end); f.addRow("Snap to", corners)
        f.addRow("Left ↔ right", self.x); f.addRow("Top ↕ bottom", self.y); f.addRow("Size", self.scale)
        f.addRow("Opacity", self.op); f.addRow("Fade", self.fade); f.addRow("Video from", self.src)
        whole = text_button("Whole video", "fit", self._whole); dl = text_button("Delete", "trash", self.delete)
        rr = QHBoxLayout(); rr.addWidget(whole); rr.addWidget(dl); f.addRow(rr)
        self.lay.addWidget(self.form); self.lay.addStretch()
        for w in (self.start, self.end, self.fade, self.src):
            w.valueChanged.connect(self._apply)
        for w in (self.x, self.y, self.scale, self.op):
            w.valueChanged.connect(self._apply)

    def refresh(self):
        row = self.list.currentRow()
        self.list.blockSignals(True); self.list.clear()
        for o in self.p.overlays:
            it = QListWidgetItem(icons.icon("pip" if o.is_video else "image"),
                                 f"{o.name or os.path.basename(o.path)}   {fmt_short(o.start)}–{fmt_short(o.end)}")
            self.list.addItem(it)
        self.list.blockSignals(False)
        if self.p.overlays:
            self.list.setCurrentRow(min(max(row, 0), len(self.p.overlays) - 1))
        self._select(self.list.currentRow())

    def select(self, j):
        self.list.setCurrentRow(j)

    def _cur(self):
        j = self.list.currentRow()
        return self.p.overlays[j] if 0 <= j < len(self.p.overlays) else None

    def _select(self, j):
        o = self._cur()
        self.form.setEnabled(o is not None)
        if not o:
            return
        self._loading = True
        self.start.setValue(o.start); self.end.setValue(o.end); self.x.setValue(o.x); self.y.setValue(o.y)
        self.scale.setValue(o.scale); self.op.setValue(o.opacity); self.fade.setValue(o.fade); self.src.setValue(o.src_start)
        self.src.setEnabled(o.is_video)
        self._loading = False
        self.win.timeline.canvas.ov_sel = j; self.win.timeline.canvas.update()

    def add(self, video):
        f, _ = QFileDialog.getOpenFileName(self, "Add overlay", self.win.settings.get("last_dir", ""),
                                           VIDEO_FILTER if video else IMAGE_FILTER)
        if not f:
            return
        t = self.win.timeline.canvas.playhead
        total = max(self.p.total_length(), t + 3)
        o = Overlay(f, round(t, 2), round(min(total, t + 5), 2) if video else round(total, 2),
                    x=0.76 if video else 0.86, y=0.26 if video else 0.1, scale=0.38 if video else 0.18,
                    name=os.path.basename(f))
        if not video and t < 0.1:
            o.start, o.end = 0.0, round(total, 2)
        self.p.overlays.append(o)
        self.win.commit("Add overlay"); self.refresh(); self.list.setCurrentRow(len(self.p.overlays) - 1)
        self.win.refresh_view()

    def _corner(self, cx, cy):
        self.x.setValue(cx); self.y.setValue(cy); self._apply()

    def _whole(self):
        o = self._cur()
        if o:
            o.start, o.end = 0.0, round(self.p.total_length(), 2)
            self.win.commit("Overlay length"); self.refresh(); self.win.refresh_view()

    def _apply(self, *_):
        o = self._cur()
        if self._loading or not o:
            return
        o.start = self.start.value(); o.end = max(o.start + 0.1, self.end.value())
        o.x, o.y, o.scale, o.opacity = self.x.value(), self.y.value(), self.scale.value(), self.op.value()
        o.fade, o.src_start = self.fade.value(), self.src.value()
        self.win.commit_later("Edit overlay"); self.win.refresh_view(light=True)

    def delete(self):
        j = self.list.currentRow()
        if 0 <= j < len(self.p.overlays):
            self.p.overlays.pop(j)
            self.win.commit("Delete overlay"); self.refresh(); self.win.refresh_view()


# ============================================================ Record
class LevelBar(QProgressBar):
    def __init__(self):
        super().__init__(); self.setRange(0, 100); self.setTextVisible(False); self.setFixedHeight(6)

    def set_level(self, v: float):
        self.setValue(int(min(1.0, v) ** 0.5 * 100))


class RecordPanel(Panel):
    title, subtitle = "Record", "Capture gameplay with game audio, mic and Instant Replay."

    def __init__(self, win):
        super().__init__(win)
        from . import recorder as R
        self.R = R
        self._loading = False
        cfgd = dict(win.settings.get("rec", {}))
        if not win.settings.get("hotkeys_v2"):        # 3.2.10: default hotkeys moved to Alt+F9 / Alt+F10
            if cfgd.get("hotkey_record", "F9") == "F9":
                cfgd["hotkey_record"] = "Alt+F9"
            if cfgd.get("hotkey_replay", "F10") == "F10":
                cfgd["hotkey_replay"] = "Alt+F10"
            win.settings["hotkeys_v2"] = True
            win.settings["rec"] = cfgd
        self.cfg = R.RecConfig(**{k: v for k, v in cfgd.items() if k in R.RecConfig.__dataclass_fields__})

        # ---- live card
        card = QWidget(); card.setObjectName("card"); cl = QVBoxLayout(card); cl.setContentsMargins(14, 14, 14, 14)
        top = QHBoxLayout()
        self.dot = QLabel(); self.dot.setPixmap(icons.pixmap("record", 22, "#5A5D6A")); top.addWidget(self.dot)
        self.state = QLabel("Ready"); self.state.setObjectName("h2"); top.addWidget(self.state); top.addStretch()
        self.timer_lbl = QLabel(""); self.timer_lbl.setStyleSheet("font-family:'Cascadia Mono',Consolas,monospace;"
                                                                  "font-size:11pt;color:#FF6B6B;font-weight:700;")
        top.addWidget(self.timer_lbl)
        cl.addLayout(top)
        # live view of exactly what's being captured
        self.preview = QLabel("Nothing is being captured"); self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumHeight(150); self.preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.preview.setStyleSheet("background:#07080B;border-radius:8px;color:#5A5D6A;")
        self.preview.setToolTip("Live view of what Killcam is capturing (updates every second)")
        cl.addWidget(self.preview)
        self.rec_btn = text_button("Start recording", "record", win.toggle_recording, "accent")
        self.rec_btn.setMinimumHeight(42); cl.addWidget(self.rec_btn)
        rr = QHBoxLayout()
        self.replay_chk = QCheckBox("Instant Replay"); self.replay_chk.toggled.connect(win.set_replay)
        self.save_btn = text_button("Save replay", "replay", win.save_replay); self.save_btn.setEnabled(False)
        rr.addWidget(self.replay_chk); rr.addStretch(); rr.addWidget(self.save_btn); cl.addLayout(rr)
        self.keys_lbl = muted(""); self.keys_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred); cl.addWidget(self.keys_lbl)
        m = QFormLayout(); m.setVerticalSpacing(6)
        self.game_lvl, self.mic_lvl, self.voice_lvl = LevelBar(), LevelBar(), LevelBar()
        m.addRow("Game", self.game_lvl); m.addRow("Voice", self.voice_lvl); m.addRow("Mic", self.mic_lvl)
        cl.addLayout(m)
        self.health = muted("", False); cl.addWidget(self.health)
        self.tips = QLabel("<b>Capture below your frame rate?</b> The game is using the whole graphics card, so Windows "
                           "has no time left to hand frames to the recorder.<br>"
                           "• Settings → Performance → <b>Run Killcam as administrator</b> (gives recording GPU priority, "
                           "like OBS)<br>• In the game, use <b>Fullscreen</b> or <b>Fullscreen Borderless</b>, not Windowed<br>"
                           "• Cap the game's frame rate a little below your monitor's refresh rate")
        self.tips.setWordWrap(True); self.tips.setStyleSheet("color:#FFD8A8;background:rgba(255,146,43,0.10);"
                                                             "border-radius:8px;padding:8px;")
        self.tips.hide(); cl.addWidget(self.tips)
        self.lay.addWidget(card)

        # ---- game capture & auto sessions
        self.lay.addWidget(section("Game capture"))
        gc = QWidget(); gc.setObjectName("card"); gl = QVBoxLayout(gc); gl.setContentsMargins(12, 10, 12, 10)
        self.detected = QLabel("No game running"); self.detected.setObjectName("h2"); self.detected.setWordWrap(True)
        self.detected_sub = muted(""); gl.addWidget(self.detected); gl.addWidget(self.detected_sub)
        self.mode = Chips([("Follow the game", "game"), ("Game window only (beta)", "window"),
                           ("Whole display", "display")], self.cfg.capture_mode)
        self.mode.setToolTip("Follow the game: records the game's screen at full frame rate (recommended).\n"
                             "Game window only: hides windows on top of the game, but some games stall with it — "
                             "Killcam switches back automatically if that happens.")
        gl.addWidget(self.mode)
        self.auto_rec = QCheckBox("Auto-record full game sessions")
        self.auto_rec.setToolTip("Starts when a game launches, stops when you quit it")
        self.auto_rep = QCheckBox("Arm Instant Replay while gaming")
        self.auto_clip = QCheckBox("Auto-clip best moments after a session")
        self.auto_clip.setToolTip("Kill streaks, multi-kills, wins, headshots and big fights — saved as separate clips")
        self.keep = QCheckBox("Keep the full session video")
        self.anyfs = QCheckBox("Treat any fullscreen app as a game")
        self.badge = QCheckBox("Show REC indicator on screen (not recorded)")
        self.livep = QCheckBox("Live preview of what's being captured")
        for w in (self.auto_rec, self.auto_rep, self.auto_clip, self.keep, self.anyfs, self.badge, self.livep):
            gl.addWidget(w)
        ar = QHBoxLayout(); ar.addWidget(muted("Max clips per session", False)); self.maxc = QSpinBox(); self.maxc.setRange(1, 50)
        ar.addWidget(self.maxc); ar.addStretch(); gl.addLayout(ar)
        # per-game profile
        self.prof_box = QWidget(); pl = QVBoxLayout(self.prof_box); pl.setContentsMargins(0, 6, 0, 0); pl.setSpacing(6)
        self.prof_on = QCheckBox("Custom settings for this game")
        pl.addWidget(self.prof_on)
        pr = QHBoxLayout(); pr.setSpacing(6)
        self.p_fps = QComboBox(); [self.p_fps.addItem(f"{v} fps", v) for v in (30, 60, 120, 144)]
        self.p_res = QComboBox(); [self.p_res.addItem(lab, v) for lab, v in (("Native", "Native"), ("1440p", "1440p"),
                                                                            ("1080p", "1080p"), ("720p", "720p"))]
        self.p_q = QComboBox(); [self.p_q.addItem(lab, v) for lab, v in (("High", 18), ("Balanced", 21), ("Small", 25))]
        for w in (self.p_fps, self.p_res, self.p_q):
            w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed); pr.addWidget(w)
            w.currentIndexChanged.connect(self._save_profile)
        pl.addLayout(pr)
        self.prof_on.toggled.connect(self._save_profile)
        gl.addWidget(self.prof_box); self.prof_box.hide()
        gl.addWidget(text_button("Add a game…", "plus", self._add_game))
        self.lay.addWidget(gc)

        # ---- settings
        self.lay.addWidget(section("Video"))
        f = QFormLayout(); f.setVerticalSpacing(8)
        self.display = QComboBox(); self.display.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.display.setMinimumContentsLength(12)
        from PySide6.QtGui import QGuiApplication
        for k, sc in enumerate(QGuiApplication.screens()):
            g = sc.geometry(); dpr = sc.devicePixelRatio()
            self.display.addItem(f"Display {k + 1} · {int(g.width() * dpr)}×{int(g.height() * dpr)}"
                                 f"{' (main)' if sc == QGuiApplication.primaryScreen() else ''}", k)
        self.fps = Chips([("30", 30), ("60", 60), ("120", 120)], self.cfg.fps)
        self.res = QComboBox()
        for lab, v in [("Native (as displayed)", "Native"), ("1440p", "1440p"), ("1080p", "1080p"), ("720p", "720p")]:
            self.res.addItem(lab, v)
        self.qual = Chips([("High", 18), ("Balanced", 21), ("Small", 25)], self.cfg.quality)
        self.enc = QComboBox(); self.enc.addItem("Automatic (GPU if available)", "auto")
        self.enc.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon); self.enc.setMinimumContentsLength(12)
        self.cursor = QCheckBox("Record mouse cursor")
        f.addRow("Display", self.display); f.addRow("Frame rate", self.fps); f.addRow("Resolution", self.res)
        f.addRow("Quality", self.qual); f.addRow("Encoder", self.enc); f.addRow("", self.cursor)
        self.lay.addLayout(f)
        self.lay.addWidget(section("Audio"))
        g = QFormLayout(); g.setVerticalSpacing(8)
        self.game = QCheckBox("Game && system sound"); self.mic = QCheckBox("Microphone")
        self.mic.setToolTip("Recorded on its own track — captions use it for much better accuracy")
        self.micg = SliderRow(0, 2, 0.05, 1.0, "{:.0%}")
        self.sync = QDoubleSpinBox(); self.sync.setRange(-1, 1); self.sync.setSingleStep(0.02); self.sync.setSuffix(" s")
        self.sync.setToolTip("Shift audio if it's early/late in your recordings (+ = later)")
        self.voice = QCheckBox("Discord voice on its own track")
        self.voice.setToolTip("Your friends' voices are recorded separately from the game, so you can mute or "
                              "lower them in edits and shares (Windows 10 2004+ / 11)")
        self.denoise = QCheckBox("Mic noise suppression")
        self.denoise.setToolTip("Removes fan hum, keyboard clicks and background hiss from your mic track")
        g.addRow("", self.game); g.addRow("", self.voice); g.addRow("", self.mic); g.addRow("", self.denoise)
        g.addRow("Mic volume", self.micg); g.addRow("A/V sync", self.sync)
        self.lay.addLayout(g)
        self.lay.addWidget(section("Instant Replay & hotkeys"))
        h = QFormLayout(); h.setVerticalSpacing(8); h.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.rlen = Chips([("15s", 15), ("30s", 30), ("1m", 60), ("2m", 120), ("5m", 300)], self.cfg.replay_seconds)
        self.hk_rec = QLineEdit(); self.hk_rep = QLineEdit(); self.hk_bm = QLineEdit()
        for w in (self.hk_rec, self.hk_rep, self.hk_bm):
            w.setPlaceholderText("e.g. Alt+F9 or Ctrl+Shift+R")
        h.addRow("Replay length", self.rlen); h.addRow("Record hotkey", self.hk_rec); h.addRow("Save replay hotkey", self.hk_rep)
        h.addRow("Bookmark hotkey", self.hk_bm)
        self.hk_bm.setToolTip("Press while recording when something good happens — it always becomes a clip. "
                              "Without a recording running, it saves an Instant Replay instead.")
        self.lay.addLayout(h)
        self.lay.addWidget(section("Saving"))
        k = QFormLayout(); k.setVerticalSpacing(8)
        self.folder = QLabel(); self.folder.setWordWrap(True); self.folder.setObjectName("muted")
        fr = QHBoxLayout(); fr.addWidget(self.folder, 1)
        fr.addWidget(icon_button("folder", "Change folder", self._pick_folder, size=16))
        fr.addWidget(icon_button("eye", "Open folder", lambda: win.reveal(self.cfg.out_folder()), size=16))
        self.cont = Chips([("MP4", "mp4"), ("MKV", "mkv")], self.cfg.container)
        self.cont.setToolTip("MKV survives a crash or power cut mid-recording")
        self.autohl = QCheckBox("Auto-find highlights")
        self.autohl.setToolTip("Scan full recordings for highlights as soon as they're saved")
        k.addRow("Folder", fr); k.addRow("Format", self.cont); k.addRow("", self.autohl)
        self.lay.addLayout(k)
        self.lay.addWidget(section("Recent captures"))
        self.recent = QListWidget(); self.recent.setMinimumHeight(140)
        self.recent.itemDoubleClicked.connect(lambda it: (win.add_media(it.data(Qt.UserRole)), win.open_in_source(it.data(Qt.UserRole))))
        self.lay.addWidget(self.recent)
        self.note = muted(""); self.lay.addWidget(self.note)

        for w in (self.fps, self.qual, self.rlen, self.cont, self.mode):
            w.changed.connect(self._apply)
        for w in (self.auto_rec, self.auto_rep, self.auto_clip, self.keep, self.anyfs, self.badge, self.livep):
            w.toggled.connect(self._apply)
        self.maxc.valueChanged.connect(self._apply)
        self.res.currentIndexChanged.connect(self._apply)
        for w in (self.cursor, self.game, self.mic, self.autohl, self.voice, self.denoise):
            w.toggled.connect(self._apply)
        self.display.currentIndexChanged.connect(self._apply); self.enc.currentIndexChanged.connect(self._apply)
        self.micg.valueChanged.connect(self._apply); self.sync.valueChanged.connect(self._apply)
        self.hk_rec.editingFinished.connect(self._apply); self.hk_rep.editingFinished.connect(self._apply)
        self.hk_bm.editingFinished.connect(self._apply)
        self._load_cfg()
        w = Worker(lambda wk: [e for e in engine.detect_encoders() if e.startswith("h264")])
        w.done.connect(self._encs); win.workers.append(w); w.start()

    def _encs(self, encs):
        cur = self.cfg.encoder
        self.enc.blockSignals(True)
        for e in encs:
            self.enc.addItem(engine.ENCODERS.get(e, e), e)
        self.enc.setCurrentIndex(max(0, self.enc.findData(cur)))
        self.enc.blockSignals(False)

    def _load_cfg(self):
        c = self.cfg
        self._loading = True
        self.display.setCurrentIndex(max(0, self.display.findData(c.monitor)))
        self.fps.set_value(c.fps); self.res.setCurrentIndex(max(0, self.res.findData(c.resolution))); self.qual.set_value(c.quality)
        self.cursor.setChecked(c.cursor); self.game.setChecked(c.game_audio); self.mic.setChecked(c.mic)
        self.voice.setChecked(c.voice_chat); self.denoise.setChecked(c.mic_denoise)
        self.mode.set_value(c.capture_mode); self.auto_rec.setChecked(c.auto_record); self.auto_rep.setChecked(c.auto_replay)
        self.auto_clip.setChecked(c.auto_clip); self.keep.setChecked(c.keep_session); self.anyfs.setChecked(c.any_fullscreen)
        self.maxc.setValue(c.max_clips); self.badge.setChecked(c.show_badge); self.livep.setChecked(c.live_preview)
        self._was_auto = c.auto_record
        self.micg.setValue(c.mic_gain); self.sync.setValue(c.sync_offset); self.rlen.set_value(c.replay_seconds)
        self.hk_rec.setText(c.hotkey_record); self.hk_rep.setText(c.hotkey_replay); self.hk_bm.setText(c.hotkey_bookmark)
        self.folder.setText(c.out_folder()); self.cont.set_value(c.container); self.autohl.setChecked(c.auto_highlights)
        self._loading = False
        self.keys_lbl.setText(f"In-game:  {c.hotkey_record} record  ·  {c.hotkey_replay} save replay  ·  {c.hotkey_bookmark} bookmark")
        self.refresh_recent()

    def _apply(self, *_):
        if self._loading:
            return
        from . import hotkeys
        c = self.cfg
        c.monitor = self.display.currentData() or 0; c.fps = self.fps.value() or 60
        c.resolution = self.res.currentData() or "Native"; c.quality = self.qual.value() or 21
        c.encoder = self.enc.currentData() or "auto"; c.cursor = self.cursor.isChecked()
        c.game_audio, c.mic = self.game.isChecked(), self.mic.isChecked()
        c.voice_chat, c.mic_denoise = self.voice.isChecked(), self.denoise.isChecked()
        c.mic_gain, c.sync_offset = self.micg.value(), self.sync.value()
        c.replay_seconds = self.rlen.value() or 60; c.container = self.cont.value() or "mp4"
        c.auto_highlights = self.autohl.isChecked()
        c.capture_mode = self.mode.value() or "game"; c.auto_record = self.auto_rec.isChecked()
        c.auto_replay = self.auto_rep.isChecked(); c.auto_clip = self.auto_clip.isChecked()
        c.keep_session = self.keep.isChecked(); c.any_fullscreen = self.anyfs.isChecked(); c.max_clips = self.maxc.value()
        was_auto = getattr(self, "_was_auto", c.auto_record)
        c.show_badge = self.badge.isChecked(); c.live_preview = self.livep.isChecked()
        for le, attr in ((self.hk_rec, "hotkey_record"), (self.hk_rep, "hotkey_replay"), (self.hk_bm, "hotkey_bookmark")):
            t = le.text().strip()
            if t and hotkeys.parse(t) is None:
                self.win.toast(f"“{t}” isn't a valid hotkey", "warn"); le.setText(getattr(c, attr))
            else:
                setattr(c, attr, t)
        self.win.settings["rec"] = asdict_safe(c); self.win._save_settings()
        self.win.apply_rec_config()
        if c.auto_record and not was_auto:
            self.win.auto_record_enabled()           # game already running? start its session now
        self._was_auto = c.auto_record
        self.keys_lbl.setText(f"In-game:  {c.hotkey_record} record  ·  {c.hotkey_replay} save replay  ·  {c.hotkey_bookmark} bookmark")

    def _add_game(self):
        f, _ = QFileDialog.getOpenFileName(self, "Pick the game's .exe", "C:\\", "Programs (*.exe)")
        if f:
            exe = os.path.basename(f).lower()
            name = os.path.splitext(os.path.basename(f))[0].replace("-Win64-Shipping", "")
            self.cfg.custom_games[exe] = name
            self._apply(); self.win.toast(f"{name} will be detected as a game", "ok")

    def show_preview(self, pm):
        if pm is not None and not pm.isNull():
            self.preview.setPixmap(pm.scaled(self.preview.width(), self.preview.height(), Qt.KeepAspectRatio,
                                             Qt.SmoothTransformation))

    def _save_profile(self, *_):
        g = getattr(self, "_prof_game", "")
        if not g or getattr(self, "_prof_loading", False):
            return
        for w in (self.p_fps, self.p_res, self.p_q):
            w.setEnabled(self.prof_on.isChecked())
        if self.prof_on.isChecked():
            self.cfg.profiles[g] = {"fps": self.p_fps.currentData(), "resolution": self.p_res.currentData(),
                                    "quality": self.p_q.currentData()}
        else:
            self.cfg.profiles.pop(g, None)
        self.win.settings["rec"] = asdict_safe(self.cfg); self.win._save_settings()
        self.win.apply_rec_config()

    def show_game(self, game):
        self._prof_game = game.name if game else ""
        self.prof_box.setVisible(bool(game))
        if game:
            self._prof_loading = True
            p = self.cfg.profiles.get(game.name)
            self.prof_on.setText(f"Custom settings for {game.name}")
            self.prof_on.setChecked(bool(p))
            p = p or {"fps": self.cfg.fps, "resolution": self.cfg.resolution, "quality": self.cfg.quality}
            self.p_fps.setCurrentIndex(max(0, self.p_fps.findData(p["fps"])))
            self.p_res.setCurrentIndex(max(0, self.p_res.findData(p["resolution"])))
            self.p_q.setCurrentIndex(max(0, self.p_q.findData(p["quality"])))
            for w in (self.p_fps, self.p_res, self.p_q):
                w.setEnabled(bool(self.cfg.profiles.get(game.name)))
            self._prof_loading = False
        if game:
            kind = "fullscreen" if game.fullscreen else f"windowed {game.rect[2]}×{game.rect[3]}"
            self.detected.setText(f"🎮  {game.name}")
            self.detected_sub.setText(f"{game.exe} · {kind} · Display {game.monitor + 1}")
        else:
            self.detected.setText("No game running")
            self.detected_sub.setText("Killcam watches for games and can record them automatically.")

    def _pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Save recordings to", self.cfg.out_folder())
        if d:
            self.cfg.folder = d; self.folder.setText(d); self._apply(); self.refresh_recent()

    def refresh_recent(self):
        self.recent.clear()
        try:
            folder = self.cfg.out_folder()
            files = sorted((os.path.join(folder, f) for f in os.listdir(folder)
                            if f.lower().endswith((".mp4", ".mkv"))), key=os.path.getmtime, reverse=True)[:12]
        except OSError:
            files = []
        for p in files:
            it = QListWidgetItem(icons.icon("replay" if os.path.basename(p).startswith("Replay") else "record"),
                                 f"{os.path.basename(p)}   ·   {os.path.getsize(p) / 1e6:.0f} MB")
            it.setData(Qt.UserRole, p); self.recent.addItem(it)

    def show_status(self, st: dict):
        rec, rep = st["recording"], st["replay"]
        col = ACCENT if rec else ("#51CF66" if rep else "#5A5D6A")
        self.dot.setPixmap(icons.pixmap("record", 22, col))
        g = st.get("game") or ""
        self.state.setText(("Recording" if rec else ("Instant Replay armed" if rep else "Ready")) + (f" · {g}" if g and (rec or rep) else ""))
        e = st["elapsed"]
        self.timer_lbl.setText(f"{int(e // 3600):02d}:{int(e % 3600 // 60):02d}:{int(e % 60):02d}" if rec else "")
        self.rec_btn.setText("Stop recording" if rec else "Start recording")
        self.rec_btn.setIcon(icons.icon("stop" if rec else "record", "#FFFFFF"))
        self.save_btn.setEnabled(rep)
        self.replay_chk.blockSignals(True); self.replay_chk.setChecked(rep); self.replay_chk.blockSignals(False)
        lv = st.get("levels", {})
        self.game_lvl.set_level(lv.get("Game", 0)); self.mic_lvl.set_level(lv.get("Mic", 0))
        self.voice_lvl.set_level(lv.get("Voice chat", 0))
        if rec or rep:
            real = st.get("real_fps", 0) or st["fps"]
            warn = "⚠ capture frozen — switching to screen capture · " if st.get("stalled") else ""
            if st.get("gpu_priority") in ("realtime", "high"):
                warn += "GPU priority ✓ · "
            low = bool(engine.IS_WIN and real and real < 0.8 * self.cfg.fps)
            self._low_n = (getattr(self, "_low_n", 0) + 1) if low else 0
            self.tips.setVisible(self._low_n > 12)            # sustained (~3 s), not a static menu blip
            if low:
                warn += "⚠ below target — see tips · "
            self.health.setText(f"{warn}{real:.0f} fps captured · {st['drops']} dropped · {' · '.join([engine.ENCODERS.get(st['encoder'].split(' · ')[0], st['encoder'].split(' · ')[0])] + st['encoder'].split(' · ')[1:])}")
        else:
            self.health.setText("")
        if not (rec or rep):
            self.preview.clear(); self.preview.setText("Nothing is being captured")
        errs = st.get("audio_errors") or {}
        self.note.setText(" ".join(f"⚠ {k} audio: {v[:120]}" for k, v in errs.items()))


def asdict_safe(c):
    from dataclasses import asdict
    return asdict(c)


# ============================================================ Library
class LibraryPanel(Panel):
    title, subtitle = "Library", "Your sessions, replays and auto-clipped best moments."

    KIND_ICON = {"win": "🏆", "multi": "🔥", "streak": "💀", "shot": "🎯", "kill": "✚", "gunfight": "💥"}

    def __init__(self, win):
        super().__init__(win)
        from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem
        self.QTreeWidgetItem = QTreeWidgetItem
        r = QHBoxLayout()
        r.addWidget(text_button("Refresh", "back5", self.reload))
        r.addWidget(text_button("Open folder", "folder", lambda: win.reveal(self._root())))
        r.addStretch(); self.lay.addLayout(r)
        self.tree = QTreeWidget(); self.tree.setHeaderHidden(True); self.tree.setIconSize(QSize(96, 54))
        self.tree.setMinimumHeight(170); self.tree.setIndentation(14)
        self.tree.setStyleSheet("QTreeWidget{background:transparent;border:none;} QTreeWidget::item{padding:4px;border-radius:6px;}"
                                "QTreeWidget::item:selected{background:rgba(255,70,85,0.18);}")
        self.tree.itemDoubleClicked.connect(self._open)
        self.tree.currentItemChanged.connect(lambda *_: self._sel_changed())
        self.lay.addWidget(self.tree, 1)
        self.info = muted(""); self.info.setWordWrap(True); self.lay.addWidget(self.info)
        self.prog = QProgressBar(); self.prog.setVisible(False); self.lay.addWidget(self.prog)
        g = QGridLayout(); g.setSpacing(6)
        self.b_edit = text_button("Edit moments", "film", self.edit_moments, "accent")
        self.b_montage = text_button("Auto montage", "sparkles", self.montage)
        self.b_find = text_button("Find moments", "bolt", self.find_moments)
        self.b_share = text_button("Quick share", "export", self.share_menu)
        self.b_show = text_button("Show", "folder", lambda: self._cur() and win.reveal(self._cur()["path"]))
        self.b_del = text_button("Delete", "trash", self.delete)
        for k, b in enumerate((self.b_edit, self.b_montage, self.b_find, self.b_share, self.b_show, self.b_del)):
            b.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed); g.addWidget(b, k // 2, k % 2)
        self.lay.addLayout(g)
        self._busy = None
        self._sel_changed()

    def _root(self):
        return self.win.panels["record"].cfg.out_folder()

    def _cur(self):
        it = self.tree.currentItem()
        return it.data(0, Qt.UserRole) if it else None

    def refresh(self):
        pass                    # project edits don't change the library

    def reload(self):
        from . import moments as M
        root = self._root()
        self.tree.clear()
        groups: dict[str, list[str]] = {}
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.endswith(" - Highlights")]
            for f in files:
                if f.lower().endswith((".mp4", ".mkv")):
                    rel = os.path.relpath(dirpath, root)
                    groups.setdefault("Other captures" if rel == "." else rel, []).append(os.path.join(dirpath, f))
        total_sessions = 0
        for game in sorted(groups, key=lambda g: (g == "Other captures", g.lower())):
            files = sorted(groups[game], key=os.path.getmtime, reverse=True)
            top = self.QTreeWidgetItem([f"{game}   ·   {len(files)}"]); top.setFlags(Qt.ItemIsEnabled)
            f = top.font(0); f.setBold(True); top.setFont(0, f)
            self.tree.addTopLevelItem(top)
            for path in files:
                total_sessions += 1
                sess = M.load_session(path)
                try:
                    dur = engine.probe(path).duration
                except Exception:
                    dur = 0
                is_replay = os.path.basename(path).startswith("Replay")
                badge = ""
                if sess:
                    n = len(sess.get("clips", []))
                    kinds = [m["kind"] for m in sess.get("moments", [])[:5]]
                    badge = f"  ·  {n} clips " + "".join(self.KIND_ICON.get(k, "") for k in kinds)
                it = self.QTreeWidgetItem([f"{os.path.splitext(os.path.basename(path))[0]}\n{fmt_short(dur)}"
                                           f"{'  ·  replay' if is_replay else ''}{badge}"])
                it.setIcon(0, QIcon(self.win.assets.thumb_sync(path, min(4.0, dur / 2), 192)))
                it.setData(0, Qt.UserRole, {"type": "video", "path": path, "session": sess})
                top.addChild(it)
                if sess:
                    hl = os.path.join(os.path.dirname(path), os.path.splitext(os.path.basename(path))[0] + " - Highlights")
                    for c in sess.get("clips", []):
                        cp = os.path.join(hl, c)
                        if os.path.exists(cp):
                            mk = next((m for m in sess.get("moments", []) if c[3:].startswith(m["label"])), None)
                            icon = self.KIND_ICON.get(mk["kind"], "") if mk else ""
                            ch = self.QTreeWidgetItem([f"{icon}  {os.path.splitext(c)[0]}"])
                            ch.setData(0, Qt.UserRole, {"type": "clip", "path": cp, "moment": mk})
                            it.addChild(ch)
            top.setExpanded(True)
            if top.childCount():
                top.child(0).setExpanded(True)          # newest session shows its clips
        if not total_sessions:
            e = self.QTreeWidgetItem(["No captures yet — record a session or turn on auto-record in Record"])
            e.setFlags(Qt.NoItemFlags); self.tree.addTopLevelItem(e)
        self._sel_changed()

    def _sel_changed(self):
        d = self._cur()
        vid = bool(d and d["type"] == "video")
        has = bool(vid and d.get("session"))
        self.b_edit.setEnabled(has); self.b_montage.setEnabled(has); self.b_find.setEnabled(vid and not self._busy)
        for b in (self.b_share, self.b_show, self.b_del):
            b.setEnabled(bool(d))
        if self._busy:
            return                                  # keep showing the scan's progress text
        if not d:
            self.info.setText("Select a session or clip.")
        elif d["type"] == "clip":
            m = d.get("moment")
            self.info.setText(f"{m['label']} · {m['end'] - m['start']:.1f}s · score {int(m['score'] * 100)}" if m else "Clip")
        elif has:
            ms = d["session"].get("moments", [])
            best = ", ".join(m["label"] for m in ms[:4])
            self.info.setText(f"{len(ms)} moments found — best: {best}")
        else:
            self.info.setText("Not analysed yet — press Find moments to detect kill streaks, wins and best plays.")

    def _open(self, it, _col=0):
        d = it.data(0, Qt.UserRole)
        if d:
            self.win.add_media(d["path"], open_it=False); self.win.open_in_source(d["path"])

    def edit_moments(self):
        d = self._cur()
        if not d or not d.get("session"):
            return
        ms = sorted(d["session"]["moments"], key=lambda m: m["start"])[:20]
        self.win.add_media(d["path"], open_it=False)
        clips = [Clip(d["path"], round(m["start"], 2), round(m["end"], 2), label=m["label"]) for m in ms if m["score"] >= 0.2]
        self.win.add_clips(clips, f"Add {len(clips)} moments")
        self.win.timeline.canvas.zoom_to_fit()

    def montage(self):
        d = self._cur()
        if d and d.get("session"):
            self.win.add_media(d["path"], open_it=False)
            ai = self.win.panels["ai"]
            self.win.show_panel("ai"); ai.tabs.setCurrentIndex(0)
            self.win.panels["media"].list.clearSelection()
            for i in range(self.win.panels["media"].list.count()):
                item = self.win.panels["media"].list.item(i)
                item.setSelected(item.data(Qt.UserRole) == d["path"])
            ai.auto()

    def find_moments(self):
        d = self._cur()
        if not d or d["type"] != "video" or self._busy:
            return
        self.win.process_session(d["path"], "", panel=self)

    def set_progress(self, f: float | None, msg: str = ""):
        self._busy = f is not None
        self.prog.setVisible(f is not None)
        if f is not None:
            self.prog.setValue(int(f * 100)); self.info.setText(msg)
        self._sel_changed()

    def share_menu(self):
        d = self._cur()
        if not d:
            return
        m = QMenu(self)
        for lab, preset, mb in [("Discord · under 10 MB", "x720", 10), ("Discord Nitro · 50 MB", "yt1080", 50),
                                ("TikTok / Shorts / Reels · 9:16", "vert_blur", 0), ("YouTube 1080p60", "yt1080", 0)]:
            m.addAction(lab, lambda p=preset, mb=mb, lab=lab: self.win.quick_share(d["path"], p, mb, lab, d.get("session")))
        m.exec(self.b_share.mapToGlobal(self.b_share.rect().bottomLeft()))

    def delete(self):
        d = self._cur()
        if not d:
            return
        from PySide6.QtWidgets import QMessageBox
        name = os.path.basename(d["path"])
        extra = " and its highlight clips" if d["type"] == "video" and d.get("session") else ""
        if QMessageBox.question(self, "Delete", f"Permanently delete {name}{extra}? This can't be undone.") != QMessageBox.Yes:
            return
        import shutil
        from . import moments as M
        try:
            if any(c.path == d["path"] for c in self.win.project.clips):
                self.win.toast("That file is used on the timeline", "warn"); return
            os.remove(d["path"])
            if d["type"] == "video":
                sc = M.sidecar_path(d["path"])
                if os.path.exists(sc):
                    os.remove(sc)
                hl = os.path.splitext(d["path"])[0] + " - Highlights"
                if os.path.isdir(hl):
                    shutil.rmtree(hl, ignore_errors=True)
            self.win.toast(f"Deleted {name}", "info")
        except OSError as e:
            self.win.toast(f"Couldn't delete: {e}", "error")
        self.reload()
