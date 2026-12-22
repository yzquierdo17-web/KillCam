"""Killcam 3 - pro gameplay video editor with an AI director (Windows desktop, PySide6)."""
from __future__ import annotations

import copy
import json
import re
import time
import os
import subprocess
import sys

from PySide6.QtCore import Qt, QSize, QTimer, QUrl
from PySide6.QtGui import QAction, QKeySequence, QIcon, QShortcut, QDesktopServices, QPixmap
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFileDialog, QPushButton,
                               QSystemTrayIcon, QMenu,
                               QComboBox, QDoubleSpinBox, QMessageBox, QSplitter, QStackedWidget, QToolButton,
                               QButtonGroup)

from . import engine, icons
from .assets import AssetCache
from .dialogs import ExportDialog, SettingsDialog, StartDialog
from .engine import Clip, Project, TextStyle, PRESETS
from .inspector import Inspector
from .monitor import Monitor
from .panels import MediaPanel, HighlightsPanel, AIPanel, CaptionsPanel, AudioPanel, OverlaysPanel, RecordPanel
from .hotkeys import GlobalHotkeys
from .widgets import Worker
from .theme import STYLE, ACCENT, MUTED, fmt_short
from .timeline import Timeline
from .widgets import ToastHost, icon_button, text_button, muted

APP = "Killcam"
try:
    from ._version import VERSION
except Exception:
    VERSION = "3.1-dev"
VIDEO_EXT = (".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".ts", ".m4v", ".wmv", ".m2ts", ".mts", ".3gp",
             ".mpg", ".mpeg", ".vob", ".mxf", ".gif", ".hevc", ".264")
VIDEO_FILTER = "Videos (" + " ".join("*" + e for e in VIDEO_EXT) + ");;All files (*)"
AUTOSAVE = os.path.join(engine.app_data_dir(), "autosave.killcam")
SETTINGS = os.path.join(engine.app_data_dir(), "settings.json")
TRANSITIONS = {"None": "None", "Fade": "fade", "Dip to black": "fadeblack", "Flash": "fadewhite",
               "Dissolve": "dissolve", "Slide left": "slideleft", "Slide up": "slideup", "Wipe": "wipeleft",
               "Smooth wipe": "smoothleft", "Circle open": "circleopen", "Radial": "radial", "Pixelize": "pixelize",
               "Zoom in": "zoomin", "Squeeze": "squeezeh"}
RAIL = [("clips", "film", "Clips"), ("record", "record", "Record"), ("media", "media", "Media"), ("highlights", "bolt", "Highlights"), ("ai", "sparkles", "AI"),
        ("captions", "captions", "Captions"), ("audio", "music", "Audio"), ("overlays", "layers", "Overlays")]


class History:
    def __init__(self, project: Project):
        self.project = project
        self.reset()

    def reset(self):
        self.states = [json.dumps(self.project.to_dict())]; self.labels = ["Open"]; self.idx = self.saved_idx = 0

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
        self.project.__dict__.update(Project.from_dict(json.loads(self.states[self.idx])).__dict__)

    def undo(self):
        if self.idx > 0:
            lab = self.labels[self.idx]; self.idx -= 1; self._restore(); return lab

    def redo(self):
        if self.idx < len(self.states) - 1:
            self.idx += 1; self._restore(); return self.labels[self.idx]

    @property
    def dirty(self):
        return self.idx != self.saved_idx


class MainWindow(QMainWindow, ToastHost):
    def __init__(self):
        super().__init__()
        self.resize(1680, 1000)
        self.project = Project()
        self.history = History(self.project)
        self.project_path = ""
        self.media: dict[str, engine.MediaInfo] = {}
        self.assets = AssetCache(self)
        self.settings = self._load_settings()
        self.workers: list = []
        self._pending_label = "Edit"
        self._commit_timer = QTimer(self, singleShot=True, interval=450)
        self._commit_timer.timeout.connect(lambda: self.commit(self._pending_label))
        self._build()
        self._menus()
        self._shortcuts()
        self.setAcceptDrops(True)
        self._autosave_timer = QTimer(self, interval=30000); self._autosave_timer.timeout.connect(self._autosave)
        self._autosave_timer.start()
        self.hotkeys = GlobalHotkeys(self)
        self.hotkeys.triggered.connect(self._hotkey)
        self.hotkeys.failed.connect(lambda a, c: self.toast(f"Hotkey {c} is taken by another app — pick another in Record", "warn", 6000))
        self._build_tray()
        self._rec_timer = QTimer(self, interval=250); self._rec_timer.timeout.connect(self._rec_tick); self._rec_timer.start()
        self._game_timer = QTimer(self, interval=3000); self._game_timer.timeout.connect(self._watch_games); self._game_timer.start()
        self.apply_rec_config(start=False)
        QTimer.singleShot(4000, self._check_updates)
        QTimer.singleShot(1500, self.apply_autostart)
        QTimer.singleShot(20000, self.enforce_storage)
        self.refresh_all()

    # ======================================================== layout
    def _build(self):
        root = QWidget(); rl = QHBoxLayout(root); rl.setContentsMargins(0, 0, 0, 0); rl.setSpacing(0)
        rail = QWidget(); rail.setObjectName("rail"); rail.setFixedWidth(76)
        rv = QVBoxLayout(rail); rv.setContentsMargins(8, 10, 8, 10); rv.setSpacing(4)
        logo = QLabel(); logo.setPixmap(icons.pixmap("bolt", 30, ACCENT)); logo.setAlignment(Qt.AlignCenter)
        rv.addWidget(logo); rv.addSpacing(10)
        self.rail_group = QButtonGroup(self); self.rail_btns = {}
        for key, ic, lab in RAIL:
            b = QToolButton(); b.setObjectName("rail"); b.setText(lab); b.setIcon(icons.icon(ic, MUTED, "#FFFFFF", 22))
            b.setIconSize(QSize(22, 22)); b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon); b.setCheckable(True)
            b.setFixedSize(60, 56); b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.show_panel(k))
            self.rail_group.addButton(b); self.rail_btns[key] = b; rv.addWidget(b, 0, Qt.AlignHCenter)
        rv.addStretch()
        sb = QToolButton(); sb.setObjectName("rail"); sb.setText("Settings"); sb.setIcon(icons.icon("settings", MUTED, None, 22))
        sb.setIconSize(QSize(22, 22)); sb.setToolButtonStyle(Qt.ToolButtonTextUnderIcon); sb.setFixedSize(60, 56)
        sb.setCursor(Qt.PointingHandCursor); sb.clicked.connect(self.open_settings); rv.addWidget(sb, 0, Qt.AlignHCenter)
        rl.addWidget(rail)

        main = QWidget(); ml = QVBoxLayout(main); ml.setContentsMargins(0, 0, 10, 8); ml.setSpacing(8)
        top = QWidget(); top.setObjectName("topbar"); tl = QHBoxLayout(top); tl.setContentsMargins(4, 8, 0, 0); tl.setSpacing(6)
        self.title_lbl = QLabel("Untitled"); self.title_lbl.setObjectName("h1")
        self.dirty_lbl = muted("", False)
        tl.addWidget(self.title_lbl); tl.addWidget(self.dirty_lbl); tl.addSpacing(10)
        self._editor_only = [self.title_lbl, self.dirty_lbl]
        self.b_undo = icon_button("undo", "Undo (Ctrl+Z)", self.undo); self.b_redo = icon_button("redo", "Redo (Ctrl+Shift+Z)", self.redo)
        tl.addWidget(self.b_undo); tl.addWidget(self.b_redo)
        tl.addStretch()
        fl = QLabel(); fl.setPixmap(icons.pixmap("film", 16, MUTED)); tl.addWidget(fl)
        self._editor_only += [self.b_undo, self.b_redo, fl]
        self.fmt = QComboBox(); self.fmt.setMinimumWidth(300)
        for k, p in PRESETS.items():
            self.fmt.addItem(p.label, k)
        self.fmt.currentIndexChanged.connect(self._project_settings)
        tl.addWidget(self.fmt)
        self._editor_only.append(self.fmt)
        tl.addStretch()
        self.rec_pill = QPushButton(" REC 00:00"); self.rec_pill.setIcon(icons.icon("record", "#FFFFFF"))
        self.rec_pill.setStyleSheet("QPushButton{background:#E03131;border:none;border-radius:12px;padding:5px 12px;"
                                    "font-weight:800;color:white;} QPushButton:hover{background:#F03E3E;}")
        self.rec_pill.setToolTip("Recording — click to stop"); self.rec_pill.clicked.connect(self.toggle_recording)
        self.rec_pill.hide(); tl.addWidget(self.rec_pill)
        self.replay_pill = QPushButton(" REPLAY"); self.replay_pill.setIcon(icons.icon("replay", "#51CF66"))
        self.replay_pill.setStyleSheet("QPushButton{background:rgba(81,207,102,0.14);border:1px solid #2B8A3E;"
                                       "border-radius:12px;padding:5px 12px;font-weight:700;color:#8CE99A;}")
        self.replay_pill.setToolTip("Instant Replay is armed — click to save the last moments")
        self.replay_pill.clicked.connect(self.save_replay); self.replay_pill.hide(); tl.addWidget(self.replay_pill)
        self.update_btn = text_button("Update available", "download", self._open_update)
        self.update_btn.setStyleSheet("color:#8CE99A;"); self.update_btn.hide(); tl.addWidget(self.update_btn)
        b_save = text_button("Save", "save", lambda: self.save_project()); tl.addWidget(b_save)
        b_exp = text_button("Export", "export", self.export, "accent"); tl.addWidget(b_exp)
        self._editor_only += [b_save, b_exp]
        ml.addWidget(top)

        self.panel_stack = QStackedWidget()
        self.recorder = None
        self._rec_busy = False
        self.game = None              # currently detected game
        self._proxy_jobs: set[str] = set()
        self._was_recording = False
        self._preview_tick = 0
        self.apply_hw_accel()
        from .overlay import RecBadge
        self.badge = RecBadge()
        self._session_auto = False    # recording was started by the game watcher
        self._game_gone = 0
        self.panels = {"record": RecordPanel(self), "media": MediaPanel(self), "highlights": HighlightsPanel(self), "ai": AIPanel(self),
                       "captions": CaptionsPanel(self), "audio": AudioPanel(self), "overlays": OverlaysPanel(self)}
        for k, _, _ in RAIL:
            if k in self.panels:
                self.panel_stack.addWidget(self.panels[k])
        left = QWidget(); left.setObjectName("panel"); lv = QVBoxLayout(left); lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.panel_stack)

        mon = QWidget(); mon.setObjectName("panel"); mv = QVBoxLayout(mon); mv.setContentsMargins(6, 6, 6, 6)
        self.monitor = Monitor(self.project); mv.addWidget(self.monitor)
        self.monitor.btn_add.clicked.connect(self.add_source_range)
        self.monitor.programTime.connect(lambda t: self.timeline.canvas.set_playhead(t))
        self.busy = QLabel("✨  Claude is editing your video…", mon)
        self.busy.setAlignment(Qt.AlignCenter)
        self.busy.setStyleSheet("background:rgba(11,12,16,190); border-radius:12px; font-size:13pt; font-weight:700; color:#D0BFFF;")
        self.busy.hide()
        self._mon_panel = mon

        right = QWidget(); right.setObjectName("panel"); rv2 = QVBoxLayout(right); rv2.setContentsMargins(0, 0, 0, 0)
        self.inspector = Inspector(self); rv2.addWidget(self.inspector)
        self.inspector.changed.connect(self._inspector_changed)

        topsplit = QSplitter(Qt.Horizontal)
        topsplit.addWidget(left); topsplit.addWidget(mon); topsplit.addWidget(right)
        topsplit.setSizes([380, 900, 380]); topsplit.setChildrenCollapsible(False)

        tlw = QWidget(); tlw.setObjectName("panel"); tv = QVBoxLayout(tlw); tv.setContentsMargins(8, 6, 8, 2); tv.setSpacing(4)
        bar = QHBoxLayout(); bar.setSpacing(4)
        bar.addWidget(icon_button("scissors", "Split at playhead (S)", self.split_at_playhead))
        bar.addWidget(icon_button("trash", "Delete clip (Del)", self.delete_clip))
        bar.addWidget(icon_button("copy", "Duplicate clip (Ctrl+D)", self.duplicate_clip))
        bar.addWidget(icon_button("keyframe", "Add zoom keyframe at playhead (Ctrl+K)", lambda: self.inspector.add_kf()))
        bar.addWidget(icon_button("slowmo", "Slow-mo ramp at playhead (R)", self.ramp_at_playhead))
        bar.addWidget(icon_button("beat", "Snap cuts to music beats (B)", lambda: self.panels["audio"].snap_cuts()))
        self.b_snap = icon_button("magnet", "Snapping (N)", self._toggle_snap, checkable=True); self.b_snap.setChecked(True)
        bar.addWidget(self.b_snap)
        bar.addSpacing(14)
        bar.addWidget(muted("Transition", False))
        self.trans = QComboBox(); self.trans.addItems(list(TRANSITIONS)); bar.addWidget(self.trans)
        self.tdur = QDoubleSpinBox(); self.tdur.setRange(0.05, 2.0); self.tdur.setSingleStep(0.05); self.tdur.setSuffix(" s")
        bar.addWidget(self.tdur)
        self.trans.currentTextChanged.connect(self._project_settings); self.tdur.valueChanged.connect(self._project_settings)
        bar.addStretch()
        self.tl_info = muted("", False); bar.addWidget(self.tl_info); bar.addSpacing(10)
        self.timeline = Timeline(self.project, self.assets)
        bar.addWidget(icon_button("zoom_out", "Zoom out (−)", lambda: self._tl_zoom(1 / 1.4)))
        bar.addWidget(self.timeline.zoom)
        bar.addWidget(icon_button("zoom_in", "Zoom in (=)", lambda: self._tl_zoom(1.4)))
        bar.addWidget(icon_button("fit", "Fit (Shift+Z)", lambda: self.timeline.canvas.zoom_to_fit()))
        tv.addLayout(bar); tv.addWidget(self.timeline, 1)
        c = self.timeline.canvas
        c.playheadMoved.connect(self.monitor.seek_program)
        c.selected.connect(self._select)
        c.overlaySelected.connect(lambda j: (self.show_panel("overlays"), self.panels["overlays"].select(j)))
        c.edited.connect(lambda lab: (self.commit(lab), self.refresh_all()))
        c.clipActivated.connect(self._open_clip_source)
        c.contextRequested.connect(self._clip_menu)

        vsplit = QSplitter(Qt.Vertical)
        vsplit.addWidget(topsplit); vsplit.addWidget(tlw); vsplit.setSizes([600, 340]); vsplit.setChildrenCollapsible(False)
        from .gallery import Gallery
        self.gallery = Gallery(self)
        self.modes = QStackedWidget(); self.modes.addWidget(self.gallery); self.modes.addWidget(vsplit)
        ml.addWidget(self.modes, 1)
        rl.addWidget(main, 1)
        self.setCentralWidget(root)
        self.status = self.statusBar()
        self.show_panel("media")
        QTimer.singleShot(0, lambda: (self.gallery.reload(), self.gallery.entries and self.show_panel("clips")))
        from PySide6.QtWidgets import QAbstractItemView, QScrollArea
        for v in self.findChildren(QAbstractItemView):          # smooth, per-pixel scrolling everywhere
            v.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel); v.verticalScrollBar().setSingleStep(20)
        for a in self.findChildren(QScrollArea):
            a.verticalScrollBar().setSingleStep(20)

    def _menus(self):
        def add(menu, text, key, fn, ic=None):
            a = QAction(text, self)
            if key:
                a.setShortcut(QKeySequence(key))
            if ic:
                a.setIcon(icons.icon(ic))
            a.triggered.connect(fn); menu.addAction(a); return a
        m = self.menuBar().addMenu("&File")
        add(m, "New project", "Ctrl+N", self.new_project, "plus"); add(m, "Open project…", "Ctrl+O", lambda: self.open_project(), "folder")
        self.recent_menu = m.addMenu("Open recent"); self._fill_recent()
        add(m, "Save", "Ctrl+S", lambda: self.save_project(), "save"); add(m, "Save as…", "Ctrl+Shift+S", lambda: self.save_project(True))
        m.addSeparator()
        add(m, "Import videos…", "Ctrl+I", self.import_videos, "import"); add(m, "Export…", "Ctrl+E", self.export, "export")
        m.addSeparator(); add(m, "Settings…", "Ctrl+,", self.open_settings, "settings"); add(m, "Quit", "Ctrl+Q", self.quit_app)
        e = self.menuBar().addMenu("&Edit")
        add(e, "Undo", "Ctrl+Z", self.undo, "undo"); add(e, "Redo", "Ctrl+Shift+Z", self.redo, "redo"); add(e, "Redo ", "Ctrl+Y", self.redo)
        e.addSeparator()
        add(e, "Split at playhead", None, self.split_at_playhead, "scissors"); add(e, "Duplicate clip", "Ctrl+D", self.duplicate_clip, "copy")
        add(e, "Add keyframe at playhead", "Ctrl+K", lambda: self.inspector.add_kf(), "keyframe")
        v = self.menuBar().addMenu("&View")
        add(v, "Zoom timeline in", "=", lambda: self._tl_zoom(1.4)); add(v, "Zoom timeline out", "-", lambda: self._tl_zoom(1 / 1.4))
        add(v, "Fit timeline", "Shift+Z", lambda: self.timeline.canvas.zoom_to_fit())
        add(v, "Source monitor", "Shift+1", lambda: self.monitor.set_mode("source"))
        add(v, "Timeline monitor", "Shift+2", lambda: self.monitor.set_mode("program"))
        for k, (key, _, lab) in enumerate(RAIL):
            add(v, f"{lab} panel", f"Alt+{k + 1}", lambda _=False, key=key: self.show_panel(key))
        a = self.menuBar().addMenu("&AI")
        r = self.menuBar().addMenu("&Record")
        add(r, "Start / stop recording", "Ctrl+Shift+R", self.toggle_recording, "record")
        add(r, "Instant Replay on / off", None, lambda: self.set_replay(not self._replay_on()), "replay")
        add(r, "Save replay", "Ctrl+Alt+S", self.save_replay, "download")
        add(r, "Open recordings folder", None, lambda: self.reveal(self.panels["record"].cfg.out_folder()), "folder")
        add(a, "Auto Edit…", "Ctrl+Shift+A", lambda: self.show_panel("ai"), "sparkles")
        add(a, "Ask Claude…", "Ctrl+L", lambda: (self.show_panel("ai"), self.panels["ai"].tabs.setCurrentIndex(1),
                                                  self.panels["ai"].input.setFocus()), "chat")
        add(a, "Generate captions", None, lambda: (self.show_panel("captions"), self.panels["captions"].transcribe()), "captions")
        h = self.menuBar().addMenu("&Help")
        add(h, "Keyboard shortcuts", "F1", self.show_shortcuts, "info")

    def _shortcuts(self):
        mon = self.monitor
        for key, fn in [(Qt.Key_Space, mon.toggle), (Qt.Key_K, mon.toggle), (Qt.Key_I, mon.set_in), (Qt.Key_O, mon.set_out),
                        (Qt.Key_A, self.add_source_range), (Qt.Key_S, self.split_at_playhead),
                        (Qt.Key_Delete, self.delete_clip), (Qt.Key_Backspace, self.delete_clip),
                        (Qt.Key_J, lambda: mon.step(-5)), (Qt.Key_L, lambda: mon.step(5)),
                        (Qt.Key_Left, lambda: mon.step(-1 / 60)), (Qt.Key_Right, lambda: mon.step(1 / 60)),
                        (Qt.Key_Home, mon.go_start), (Qt.Key_End, mon.go_end),
                        (Qt.Key_Q, lambda: self.trim_to_playhead("start")), (Qt.Key_W, lambda: self.trim_to_playhead("end")),
                        (Qt.Key_Up, lambda: self._jump_clip(-1)), (Qt.Key_Down, lambda: self._jump_clip(1)),
                        (Qt.Key_N, lambda: (self.b_snap.toggle(), self._toggle_snap())), (Qt.Key_R, self.ramp_at_playhead),
                        (Qt.Key_B, lambda: self.panels["audio"].snap_cuts())]:
            QShortcut(QKeySequence(key), self).activated.connect(fn)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._layout_toasts()
        if hasattr(self, "busy"):
            self.busy.setGeometry(self._mon_panel.rect().adjusted(8, 8, -8, -8))

    # ======================================================== state
    def refresh_all(self):
        p = self.project
        tname = next((k for k, v in TRANSITIONS.items() if v == p.transition), "Fade")
        for w, fn in ((self.trans, lambda: self.trans.setCurrentText(tname)),
                      (self.tdur, lambda: self.tdur.setValue(p.transition_dur)),
                      (self.fmt, lambda: self.fmt.setCurrentIndex(max(0, self.fmt.findData(p.preset))))):
            w.blockSignals(True); fn(); w.blockSignals(False)
        c = self.timeline.canvas
        if c.sel >= len(p.clips):
            c.sel = len(p.clips) - 1
        if c.ov_sel >= len(p.overlays):
            c.ov_sel = -1
        self.inspector.set_clip(p.clips[c.sel] if 0 <= c.sel < len(p.clips) else None, c.sel)
        for pn in self.panels.values():
            pn.refresh()
        self.refresh_view()

    def refresh_view(self, light=False):
        self.timeline._sync(); self.timeline.canvas.update()
        self.monitor.refresh_program()
        if self.monitor.mode == "program" and not self.monitor._playing_program:
            self.monitor.seek_program(min(self.monitor.seq_t, self.monitor.seq_length()))
        self._status()

    def _status(self):
        p = self.project
        self.title_lbl.setText(os.path.splitext(os.path.basename(self.project_path))[0] if self.project_path else "Untitled project")
        self.dirty_lbl.setText("• unsaved" if self.history.dirty else "")
        self.setWindowTitle(f"{self.title_lbl.text()}{' •' if self.history.dirty else ''} — {APP} {VERSION}")
        self.tl_info.setText(f"{len(p.clips)} clips · {fmt_short(p.total_length())}")
        self.b_undo.setEnabled(self.history.idx > 0)
        self.b_redo.setEnabled(self.history.idx < len(self.history.states) - 1)

    def commit(self, label):
        self._commit_timer.stop()
        if self.history.commit(label):
            self._status()

    def commit_later(self, label):
        self._pending_label = label; self._commit_timer.start()

    def _inspector_changed(self, label):
        self.commit_later(label)
        self.timeline.canvas.update(); self._status()
        if self.monitor.mode == "program" and not self.monitor._playing_program:
            self.monitor.seek_program(self.monitor.seq_t)

    def _project_settings(self, *_):
        p = self.project
        p.transition = TRANSITIONS[self.trans.currentText()]; p.transition_dur = self.tdur.value()
        p.preset = self.fmt.currentData()
        self.commit("Project settings"); self.refresh_view()

    def replace_project(self, newp: Project, label: str):
        self.project.__dict__.update(newp.__dict__)
        self.commit(label)
        self.timeline.canvas.sel = 0 if self.project.clips else -1
        for path in {c.path for c in self.project.clips}:
            if path not in self.media and os.path.exists(path):
                self.add_media(path, open_it=False)
        self.refresh_all(); self.timeline.canvas.zoom_to_fit(); self.monitor.seek_program(0)

    def set_ai_busy(self, busy: bool):
        self.busy.setGeometry(self._mon_panel.rect().adjusted(8, 8, -8, -8))
        self.busy.setVisible(busy); self.busy.raise_()
        for w in (self.timeline, self.inspector):
            w.setEnabled(not busy)
        if busy:
            self.monitor.player.pause()

    def set_beats(self, beats):
        self.timeline.canvas.beats = beats; self.timeline.canvas.update()

    def _select(self, i):
        self.inspector.set_clip(self.project.clips[i] if 0 <= i < len(self.project.clips) else None, i)

    def show_panel(self, key):
        from .gallery import fade
        self.rail_btns[key].setChecked(True)
        if key == "clips":
            self.set_mode("gallery"); return
        self.set_mode("editor")
        if self.panel_stack.currentWidget() is not self.panels[key]:
            self.panel_stack.setCurrentWidget(self.panels[key])
            fade(self.panels[key], 150)

    def set_mode(self, mode):
        from .gallery import fade
        gal = mode == "gallery"
        target = self.gallery if gal else self.modes.widget(1)
        for w in self._editor_only:
            w.setVisible(not gal)
        if gal:
            self.rail_btns["clips"].setChecked(True)
            self.monitor.player.pause()
            if not self.gallery.entries:
                self.gallery.reload()
        elif self.rail_btns["clips"].isChecked():
            k = next((k for k, v in self.panels.items() if v is self.panel_stack.currentWidget()), "media")
            self.rail_btns[k].setChecked(True)
        if self.modes.currentWidget() is not target:
            self.modes.setCurrentWidget(target)
            if gal:
                fade(self.gallery, 170)            # (editor page has live video: no effect on it)

    def _toggle_snap(self):
        self.timeline.canvas.snap = self.b_snap.isChecked()
        self.toast("Snapping on" if self.b_snap.isChecked() else "Snapping off", "info", 1200)

    def local_playhead(self, idx):
        if not (0 <= idx < len(self.project.clips)):
            return None
        i, local = self.monitor.locate(self.timeline.canvas.playhead)
        return local if i == idx else None

    def seek_clip_local(self, idx, t):
        if 0 <= idx < len(self.project.clips) and self.monitor.mode == "program":
            tt = self.monitor.offsets()[idx] + min(t, self.project.clips[idx].length - 0.01)
            self.monitor.seek_program(tt); self.timeline.canvas.set_playhead(tt)

    # ======================================================== recording
    def _build_tray(self):
        self.tray = QSystemTrayIcon(QIcon(resource("killcam.ico")), self)
        m = QMenu()
        m.addAction(icons.icon("eye"), "Show Killcam", lambda: (self.showNormal(), self.raise_(), self.activateWindow()))
        self.tray_rec = m.addAction(icons.icon("record"), "Start recording", self.toggle_recording)
        self.tray_replay = m.addAction(icons.icon("replay"), "Instant Replay: off", lambda: self.set_replay(not self._replay_on()))
        m.addAction(icons.icon("download"), "Save replay", self.save_replay)
        m.addSeparator(); m.addAction("Quit Killcam", self.quit_app)
        self.tray.setContextMenu(m); self.tray.setToolTip("Killcam")
        self.tray.activated.connect(lambda r: r == QSystemTrayIcon.Trigger and (self.showNormal(), self.activateWindow()))
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _get_recorder(self):
        if self.recorder is None:
            from .recorder import Recorder
            self.recorder = Recorder(self.panels["record"].cfg, log=lambda m: None)
        return self.recorder

    def apply_rec_config(self, start=True):
        cfg = self.panels["record"].cfg
        self.hotkeys.set_bindings({"record": cfg.hotkey_record, "replay": cfg.hotkey_replay,
                                   "bookmark": cfg.hotkey_bookmark})
        if self.recorder:
            self.recorder.cfg = cfg
        if start and self._replay_on() and not self._rec_busy:      # restart replay with new settings
            self.set_replay(False); QTimer.singleShot(600, lambda: self.set_replay(True))

    def _replay_on(self):
        return bool(self.recorder and self.recorder.replay_active())

    def _hotkey(self, action):
        if action == "record":
            self.toggle_recording()
        elif action == "replay":
            if self._replay_on():
                self.save_replay()
            else:
                self.toast("Instant Replay is off — turn it on in Record", "warn")
        elif action == "bookmark":
            t = self.recorder.add_bookmark() if self.recorder else None
            if t is not None:
                self._beep()
                if self.panels["record"].cfg.show_badge:
                    area = self.recorder.capture_area()
                    self.badge.flash("★ Bookmarked", area[0] if area else None, 1400)
                self.toast(f"★ Bookmarked at {int(t // 60)}:{int(t % 60):02d} — it'll be a clip", "ok", 2500)
            elif self._replay_on():
                self.save_replay()
            else:
                self.toast("Start recording (or turn on Instant Replay) to bookmark moments", "warn")

    def _run_rec(self, fn, done=None, busy_text=""):
        if self._rec_busy:
            self.toast("Hang on — still finishing the last capture", "info", 1500); return
        self._rec_busy = True
        w = Worker(lambda wk: fn())
        w.done.connect(lambda r: (setattr(self, "_rec_busy", False), done and done(r)))
        w.failed.connect(lambda e: (setattr(self, "_rec_busy", False), self.toast(e[:300], "error", 8000), self._beep(False)))
        self.workers.append(w); w.start()
        if busy_text:
            self.toast(busy_text, "info", 1500)

    def _beep(self, ok=True):
        if engine.IS_WIN:
            try:
                import winsound
                winsound.MessageBeep(winsound.MB_OK if ok else winsound.MB_ICONHAND)
            except Exception:
                pass

    def toggle_recording(self):
        rec = self._get_recorder()
        if rec.recording():
            self._run_rec(rec.stop_recording, self._capture_saved, "Saving recording…")
        else:
            self._session_auto = False
            g = self.game
            self._run_rec(lambda: rec.start_recording(g), lambda _: (self._beep(), self.toast(
                f"Recording{' ' + g.name if g else ''} — press {rec.cfg.hotkey_record} to stop", "error", 2500)))

    def set_replay(self, on: bool):
        rec = self._get_recorder()
        if on and not rec.replay_active():
            g = self.game
            self._run_rec(lambda: rec.replay_on(g), lambda _: self.toast(
                f"Instant Replay armed — press {rec.cfg.hotkey_replay} to save the last {rec.cfg.replay_seconds}s", "ok", 4000))
        elif not on and rec.replay_active():
            rec.replay_off(); self.toast("Instant Replay off", "info", 1500)

    def save_replay(self):
        rec = self._get_recorder()
        if not rec.replay_active():
            self.toast("Instant Replay is off", "warn"); return
        self._run_rec(rec.save_replay, self._capture_saved)

    def _capture_saved(self, path):
        self._beep()
        if self.panels["record"].cfg.show_badge:
            from .games import monitors
            m = monitors()
            self.badge.flash("Replay saved" if os.path.basename(path).startswith("Replay") else "Recording saved",
                             m[0] if m else None)
        self.add_media(path, open_it=False)
        name = os.path.basename(path)
        self.toast(f"Saved {name} — added to Media", "ok", 4500)
        if self.tray.isVisible() and not self.isActiveWindow():
            self.tray.showMessage("Killcam", f"Saved {name}", QSystemTrayIcon.Information, 2500)
        self.panels["record"].refresh_recent()
        cfg = self.panels["record"].cfg
        self.gallery.reload()
        QTimer.singleShot(2000, self.enforce_storage)
        from . import moments as M
        bookmarked = os.path.exists(M.bookmarks_path(path))
        is_session = not name.startswith("Replay") and (engine.probe(path).duration > 30 or bookmarked)
        if is_session and (cfg.auto_clip or bookmarked):
            game = self.recorder.rec_game.name if self.recorder and self.recorder.rec_game else ""
            self.process_session(path, game, delete_after=not cfg.keep_session)
        elif is_session and cfg.auto_highlights:
            self.panels["highlights"].scan(path)

    def _rec_tick(self):
        if not self.recorder:
            return
        st = self.recorder.status()
        cfg = self.panels["record"].cfg
        area = self.recorder.capture_area() if (st["recording"] or st["replay"]) else None
        if st["recording"] and cfg.show_badge:
            self.badge.show_rec(st["elapsed"], area[0] if area else None)
        else:
            self.badge.stop()
        self._preview_tick = (self._preview_tick + 1) % 4             # 4 x 250 ms = once a second
        if (area and cfg.live_preview and self._preview_tick == 0 and self.isVisible() and not self.isMinimized()
                and self.panel_stack.currentWidget() is self.panels["record"]):
            try:
                pm = None
                thumb = area[2]
                if thumb and os.path.exists(thumb) and time.time() - os.path.getmtime(thumb) < 4:
                    pm = QPixmap(thumb)                     # the actual encoded picture
                if pm is None or pm.isNull():
                    from .overlay import grab_preview
                    pm = grab_preview(area[0], area[1], 560)
                self.panels["record"].show_preview(pm)
            except Exception:
                pass
        if st["recording"] and not self._was_recording:
            self.monitor.player.pause()            # free the GPU decoder for the game while recording
        self._was_recording = st["recording"]
        self.tray_rec.setText("Stop recording" if st["recording"] else "Start recording")
        if self.isMinimized() or not self.isVisible():
            return                                 # nothing to repaint while you're in-game
        self.panels["record"].show_status(st)
        e = st["elapsed"]
        self.rec_pill.setVisible(st["recording"])
        self.rec_pill.setText(f" REC {int(e // 60):02d}:{int(e % 60):02d}" if e < 3600 else f" REC {int(e // 3600)}:{int(e % 3600 // 60):02d}:{int(e % 60):02d}")
        self.replay_pill.setVisible(st["replay"])
        self.tray_rec.setText("Stop recording" if st["recording"] else "Start recording")
        self.tray_replay.setText(f"Instant Replay: {'on' if st['replay'] else 'off'}")
        self.tray.setToolTip("Killcam — " + ("recording" if st["recording"] else "replay armed" if st["replay"] else "idle"))

    # ======================================================== game sessions
    def _watch_games(self):
        cfg = self.panels["record"].cfg
        if not engine.IS_WIN:
            return
        try:
            from . import games
            g = games.detect(cfg.custom_games, cfg.any_fullscreen)
        except Exception:
            g = None
        prev = self.game
        if self._rec_busy:                          # a capture is starting/saving — look again next tick
            return
        if g and (not prev or prev.pid != g.pid):
            self.game = g; self._game_gone = 0
            self.panels["record"].show_game(g)
            self.toast(f"🎮 {g.name} detected", "info", 2500)
            rec = self._get_recorder()
            if cfg.auto_record and not rec.recording():
                self._session_auto = True
                self._run_rec(lambda: rec.start_recording(g), lambda _: (self._beep(), self.tray.showMessage(
                    "Killcam", f"Recording your {g.name} session", QSystemTrayIcon.Information, 2500)))
            elif cfg.auto_replay and not rec.replay_active():
                self._run_rec(lambda: rec.replay_on(g))
            return
        if prev and not g:
            from . import games
            if games.is_running(prev.pid):          # alt-tabbed out of a fullscreen game: keep the session
                return
            self._game_gone += 1
            if self._game_gone < 3:                 # ~9 s grace (crash/relaunch)
                return
            self.game = None
            self.panels["record"].show_game(None)
            rec = self.recorder
            if rec and rec.recording() and self._session_auto:
                self._session_auto = False
                self._run_rec(rec.stop_recording, self._capture_saved, f"{prev.name} closed — saving session…")
            if rec and rec.replay_active() and cfg.auto_replay and not rec.recording():
                rec.replay_off()
        elif g:
            self.game = g                           # refresh window rect / monitor

    def apply_hw_accel(self):
        hw = bool(self.settings.get("hw_accel", True))
        engine.HW_ACCEL[0] = hw
        from . import moments
        moments._GPU_DECODE_OK[0] = hw and engine.IS_WIN
        if self.recorder:
            self.recorder.gpu_ok = hw

    # ======================================================== sharing & branding
    def apply_branding(self, p):
        """Gamertag watermark + intro/outro cards on exports (Settings → Branding)."""
        st = self.settings
        tag = (st.get("brand_text") or "").strip()
        if not st.get("brand_on") or not tag:
            return p
        p.watermark, p.watermark_pos = tag, st.get("brand_pos", "Bottom right")
        if p.clips and (st.get("brand_intro") or st.get("brand_outro")):
            W, H = engine.preset_size(p)
            if not W:
                i0 = engine.probe(p.clips[0].path); W, H = i0.width, i0.height
            if st.get("brand_intro"):
                f = engine.make_card(tag, st.get("brand_intro_sub", "") or "", W, H, 1.8)
                p.clips.insert(0, Clip(f, 0, 1.8))
            if st.get("brand_outro"):
                f = engine.make_card(st.get("brand_outro_text", "") or f"Follow {tag}", "Thanks for watching", W, H, 2.2)
                p.clips.append(Clip(f, 0, 2.2))
        return p

    def make_montage(self, paths: list[str], title: str):
        """Auto-edit a set of clips into one montage (Hype style, beat-synced when music is set) and open it."""
        from . import autoedit
        total = sum(engine.media_duration(p) for p in paths)
        target = max(15.0, min(90.0, total * 0.8))
        preset = self.project.preset
        music = self.project.music_path if self.project.music_path and os.path.exists(self.project.music_path) else ""
        self.gallery.set_progress(0.01, f"Building {title}…")

        def job(w):
            return autoedit.auto_edit(paths, target=target, preset=preset, style="Hype", music_path=music,
                                      on_progress=lambda f, m: w.progress.emit(f, m))
        wk = Worker(job)
        wk.progress.connect(lambda f, m: self.gallery.set_progress(f, f"{title}: {m}"))

        def done(newp):
            self.gallery.set_progress(None)
            for k in ("encoder", "quality", "loudness", "container", "vcodec", "use_gpu", "target_mb"):
                setattr(newp, k, getattr(self.project, k))
            self.set_mode("editor")
            self.replace_project(newp, title)
            self.toast(f"{title} is on the timeline — press Export when you're happy", "ok", 6000)
        wk.done.connect(done)
        wk.failed.connect(lambda e: (self.gallery.set_progress(None), self.toast(f"Montage failed: {e[:200]}", "error", 7000)))
        self.workers.append(wk); wk.start()

    def copy_file(self, path):
        """Put the video file itself on the clipboard — Ctrl+V in Discord, Explorer, WhatsApp… attaches it."""
        from PySide6.QtCore import QMimeData, QUrl
        md = QMimeData(); md.setUrls([QUrl.fromLocalFile(path)])
        QApplication.clipboard().setMimeData(md)
        mb = os.path.getsize(path) / 1e6
        hint = "" if mb <= 10 else f" — {mb:.0f} MB is over Discord's free 10 MB limit; use Discord · under 10 MB"
        self.toast(f"Copied {os.path.basename(path)} — paste it into Discord with Ctrl+V{hint}", "ok", 5000)

    def post_discord(self, path):
        """Upload a clip to the user's own Discord channel webhook (Settings → Sharing)."""
        url = self.settings.get("discord_webhook", "").strip()
        if not url:
            self.toast("Add your Discord webhook in Settings → Sharing first", "warn"); return
        mb = os.path.getsize(path) / 1e6
        if mb > 25:
            self.toast(f"{mb:.0f} MB is too big for a Discord webhook (25 MB) — use Discord · under 10 MB first", "warn",
                       6000); return
        name = os.path.basename(path)

        def job(w):
            import urllib.request, uuid, json as _j
            b = uuid.uuid4().hex
            with open(path, "rb") as f:
                data = f.read()
            msg = _j.dumps({"content": f"🎮 {os.path.splitext(name)[0]} — clipped with Killcam"})
            body = (f"--{b}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
                    f"Content-Type: application/json\r\n\r\n{msg}\r\n"
                    f"--{b}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"{name}\"\r\n"
                    f"Content-Type: video/mp4\r\n\r\n").encode() + data + f"\r\n--{b}--\r\n".encode()
            req = urllib.request.Request(url, data=body, method="POST", headers={
                "Content-Type": f"multipart/form-data; boundary={b}", "User-Agent": "Killcam"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status
        wk = Worker(job)
        wk.done.connect(lambda _: self.toast(f"Posted {name} to Discord", "ok", 4000))
        wk.failed.connect(lambda e: self.toast(f"Discord upload failed: {e[:200]}", "error", 7000))
        self.workers.append(wk); wk.start()
        self.toast(f"Uploading {name} to Discord…", "info", 2500)

    def auto_record_enabled(self):
        """Auto-record was just switched on: if a game is already running, record this session now."""
        g, rec = self.game, self._get_recorder()
        if g and not rec.recording() and not self._rec_busy:
            self._session_auto = True
            self._run_rec(lambda: rec.start_recording(g), lambda _: (self._beep(), self.toast(
                f"Recording your {g.name} session — it stops when you quit the game", "error", 4000)))

    def process_session(self, path, game="", delete_after=False, panel=None):
        """Find best moments in a recording and save them as clips (background)."""
        from . import moments as M
        cfg = self.panels["record"].cfg
        lib = panel or self.gallery
        self.toast(f"Finding the best moments in {os.path.basename(path)}…", "ai", 3500)

        def job(w):
            return M.clip_session(path, game, cfg.max_clips,
                                  on_progress=lambda f, m: w.progress.emit(f, m), should_cancel=lambda: w.cancel)
        wk = Worker(job)
        wk.progress.connect(lambda f, m: lib.set_progress(f, m))

        def done(r):
            moments, clips = r
            lib.set_progress(None); lib.reload()
            best = ", ".join(m.label for m in sorted(moments, key=lambda m: -m.score)[:3])
            msg = f"{len(clips)} highlight clips saved" + (f" — {best}" if best else "")
            self.toast(msg, "ok", 6000)
            if not self.isActiveWindow():
                self.tray.showMessage("Killcam", msg, QSystemTrayIcon.Information, 4000)
            if delete_after and clips:
                try:
                    os.remove(path)
                except OSError:
                    pass
            self.show_panel("clips")
        wk.done.connect(done)
        wk.failed.connect(lambda e: (lib.set_progress(None), self.toast(f"Moment scan failed: {e[:200]}", "error", 8000)))
        self.workers.append(wk); wk.start()
        lib.set_progress(0.01, "Starting…")

    def quick_share(self, path, preset, target_mb, label, session=None):
        """One-click export of a clip (or a session's best moments) for Discord / Shorts / YouTube."""
        info = engine.probe(path)
        p = Project(preset=preset, fps=60 if preset != "x720" else 30, transition="fadewhite", transition_dur=0.15)
        p.target_mb = target_mb
        p.use_gpu = True
        if session and session.get("moments"):
            ms = sorted(sorted(session["moments"], key=lambda m: -m["score"])[:6], key=lambda m: m["start"])
            p.clips = [Clip(path, m["start"], m["end"], label=m["label"], color="Punchy") for m in ms]
        else:
            p.clips = [Clip(path, 0, info.duration)]
            p.transition = "None"
        if not self.settings.get("share_voice", True):
            for c in p.clips:
                c.voice_volume = 0.0                     # leave friends' voice chat out of shared clips
        self.apply_branding(p)
        tag = {"x720": "Discord", "vert_blur": "Shorts"}.get(preset, "YouTube")
        out = os.path.splitext(path)[0] + f" ({tag}{' ' + str(target_mb) + 'MB' if target_mb else ''}).mp4"
        self.toast(f"Exporting for {label}…", "info", 2500)
        lib = self.gallery

        def job(w):
            engine.run_export(p, out, lambda f, eta: w.progress.emit(f, ""), lambda: w.cancel)
            return out
        wk = Worker(job)
        wk.progress.connect(lambda f, m: lib.set_progress(f, f"Exporting for {label}… {int(f * 100)}%"))
        wk.done.connect(lambda o: (lib.set_progress(None), lib.reload(), self.reveal(o),
                                   self.toast(f"Ready to share: {os.path.basename(o)} ({os.path.getsize(o) / 1e6:.1f} MB)", "ok", 6000)))
        wk.failed.connect(lambda e: (lib.set_progress(None), self.toast(e[:300], "error", 8000)))
        self.workers.append(wk); wk.start()

    # ======================================================== updates
    UPDATE_FEEDS = ("yzquierdo17-web/KillCam-releases", "yzquierdo17-web/KillCam")

    def _check_updates(self):
        """Look for a newer Killcam; with auto-update on, download it in the background."""
        if "dev" in VERSION:
            return

        def job(w):
            import urllib.request
            best = ("", "", None)
            for repo in self.UPDATE_FEEDS:
                try:
                    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases?per_page=40",
                                                 headers={"User-Agent": "Killcam", "Accept": "application/vnd.github+json"})
                    with urllib.request.urlopen(req, timeout=8) as r:
                        rels = json.loads(r.read())
                except Exception:
                    continue
                for rel in rels:                       # newest *version*, not the first in GitHub's list
                    if rel.get("draft"):
                        continue
                    asset = next((a for a in rel.get("assets", []) if a["name"].startswith("KillcamSetup")), None)
                    if asset and self._ver(asset["name"]) > self._ver(best[2]["name"] if best[2] else ""):
                        best = (f"Killcam {'.'.join(map(str, self._ver(asset['name'])))}", rel.get("html_url", ""), asset)
            return best
        w = Worker(job)
        w.done.connect(self._update_result); self.workers.append(w); w.start()
        QTimer.singleShot(6 * 3600 * 1000, self._check_updates)        # and again every few hours

    @staticmethod
    def _ver(t):
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", t or "")
        return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)

    def _update_result(self, r):
        name, url, asset = r
        if self._ver(name) <= self._ver(VERSION):
            return
        self._update_url = url
        label = name.replace("Killcam ", "v")
        if asset and self.settings.get("auto_update", True) and engine.IS_WIN:
            self.update_btn.setText(f"Downloading {label}…"); self.update_btn.show()
            self._download_update(asset, label)
        else:
            self.update_btn.setText(f"Update: {label}"); self.update_btn.show()

    def _download_update(self, asset, label):
        import tempfile
        dst = os.path.join(tempfile.gettempdir(), asset["name"])

        def job(w):
            import urllib.request
            if os.path.exists(dst) and os.path.getsize(dst) == asset.get("size"):
                return dst
            req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "Killcam"})
            with urllib.request.urlopen(req, timeout=60) as r, open(dst + ".part", "wb") as f:
                total, got = int(r.headers.get("Content-Length") or asset.get("size") or 1), 0
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b); got += len(b)
                    w.progress.emit(got / total, "")
            os.replace(dst + ".part", dst)
            return dst
        wk = Worker(job)
        wk.progress.connect(lambda f, _m: self.update_btn.setText(f"Downloading {label}… {int(f * 100)}%"))

        def ready(path):
            self._update_file = path
            self.update_btn.setText(f"Restart to update to {label}")
            self.toast(f"Killcam {label} is ready — click “Restart to update” (top right) when you're done", "ok", 7000)
        wk.done.connect(ready)
        wk.failed.connect(lambda e: self.update_btn.setText(f"Update: {label}"))
        self.workers.append(wk); wk.start()

    def _open_update(self):
        f = getattr(self, "_update_file", "")
        if f and os.path.exists(f):
            if self.recorder and self.recorder.recording():
                self.toast("Stop recording first, then restart to update", "warn"); return
            if not self._confirm_discard():
                return
            self._discard_ok = True
            import subprocess
            subprocess.Popen([f, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
                             creationflags=0x00000008)          # DETACHED_PROCESS: outlives Killcam
            self._quitting = True
            self.close()
            QApplication.quit()
            return
        QDesktopServices.openUrl(QUrl(getattr(self, "_update_url", "https://github.com/yzquierdo17-web/KillCam/releases")))

    # ======================================================== startup & storage
    def apply_admin(self) -> bool:
        """'Run as administrator' compatibility flag. Returns True if Killcam must restart to apply it."""
        if not engine.IS_WIN or not getattr(sys, "frozen", False):
            return False
        from .recorder import is_admin
        want = bool(self.settings.get("run_admin"))
        try:
            import winreg
            k = winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                                 r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers")
            if want:
                winreg.SetValueEx(k, sys.executable, 0, winreg.REG_SZ, "~ RUNASADMIN")
            else:
                try:
                    winreg.DeleteValue(k, sys.executable)
                except FileNotFoundError:
                    pass
            winreg.CloseKey(k)
        except Exception as e:
            self.toast(f"Couldn't change Run as administrator: {e}", "warn")
            return False
        return want and not is_admin()

    def restart_elevated(self):
        if self.recorder and self.recorder.recording():
            self.toast("Stop recording first", "warn"); return
        if not self._confirm_discard():
            return
        self._discard_ok = True
        import ctypes
        if ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, "", None, 1) > 32:
            self._quitting = True
            self.close(); QApplication.quit()

    def apply_autostart(self):
        """Start with Windows — quietly in the tray. As administrator this needs a logon task (Windows won't
        elevate programs from the Run key)."""
        if not engine.IS_WIN or not getattr(sys, "frozen", False):
            return
        from .recorder import is_admin
        import subprocess
        on = bool(self.settings.get("autostart"))
        admin_task = on and self.settings.get("run_admin") and is_admin()
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                               winreg.KEY_SET_VALUE)
            if on and not admin_task:
                winreg.SetValueEx(k, "Killcam", 0, winreg.REG_SZ, f'"{sys.executable}" --tray')
            else:
                try:
                    winreg.DeleteValue(k, "Killcam")
                except FileNotFoundError:
                    pass
            winreg.CloseKey(k)
            if admin_task:
                subprocess.run(["schtasks", "/Create", "/TN", "Killcam", "/TR", f'"{sys.executable}" --tray',
                                "/SC", "ONLOGON", "/RL", "HIGHEST", "/F"], capture_output=True,
                               creationflags=engine._NO_WINDOW, stdin=subprocess.DEVNULL)
            elif is_admin():
                subprocess.run(["schtasks", "/Delete", "/TN", "Killcam", "/F"], capture_output=True,
                               creationflags=engine._NO_WINDOW, stdin=subprocess.DEVNULL)
        except Exception as e:
            self.toast(f"Couldn't change Start with Windows: {e}", "warn")

    def enforce_storage(self):
        """Keep the recordings folder under the storage limit by deleting the oldest full sessions.
        Highlight clips, favourites, replays and shared copies are never deleted."""
        gb = int(self.settings.get("storage_gb", 0) or 0)
        if gb <= 0:
            return
        from .gallery import scan
        root = self.panels["record"].cfg.out_folder()
        entries = scan(root)
        total = 0
        for dp, _, files in os.walk(root):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(dp, f))
                except OSError:
                    pass
        limit = gb * 1e9
        if total <= limit:
            return
        favs = self.gallery.favorites()
        used = {c.path for c in self.project.clips}
        removed = []
        for e in sorted((e for e in entries if e.kind == "session"), key=lambda e: e.mtime):
            if total <= limit:
                break
            if e.path in favs or e.path in used or time.time() - e.mtime < 600:
                continue
            try:
                sz = os.path.getsize(e.path); os.remove(e.path); total -= sz; removed.append(os.path.basename(e.path))
            except OSError:
                pass
        if removed:
            self.toast(f"Storage limit: removed {len(removed)} old full session(s) — highlight clips were kept", "info", 6000)
            self.gallery.reload()

    # ======================================================== clip context menu
    def _clip_menu(self, i, gpos):
        if not (0 <= i < len(self.project.clips)):
            return
        self.timeline.canvas.sel = i; self._select(i); self.timeline.canvas.update()
        c = self.project.clips[i]
        m = QMenu(self)
        m.addAction(icons.icon("scissors"), "Split at playhead\tS", self.split_at_playhead)
        m.addAction(icons.icon("copy"), "Duplicate\tCtrl+D", self.duplicate_clip)
        m.addAction(icons.icon("trash"), "Delete\tDel", self.delete_clip)
        m.addSeparator()
        m.addAction(icons.icon("zoom_in"), "Punch-in at playhead", lambda: (self.inspector.preset_punch(), self.refresh_view()))
        m.addAction(icons.icon("slowmo"), "Slow-mo at playhead\tR", self.ramp_at_playhead)
        sp = m.addMenu(icons.icon("fwd5"), "Speed")
        for v in (0.25, 0.5, 0.75, 1.0, 1.5, 2.0):
            sp.addAction(f"{v:g}×" + ("  ✓" if c.speed == v else ""), lambda v=v: self._set_clip(i, "Speed", speed=v))
        col = m.addMenu(icons.icon("eye"), "Color grade")
        for g in engine.COLOR_GRADES:
            col.addAction(g + ("  ✓" if c.color == g else ""), lambda g=g: self._set_clip(i, "Color grade", color=g))
        m.addAction(icons.icon("text"), "Add title…", lambda: (self.inspector.tabs.setCurrentIndex(3), self.inspector.text.setFocus()))
        m.addAction(icons.icon("volume"), "Unmute" if c.mute else "Mute", lambda: self._set_clip(i, "Mute", mute=not c.mute))
        m.addSeparator()
        m.addAction(icons.icon("eye"), "Open in Source monitor", lambda: self._open_clip_source(i))
        m.exec(gpos)

    def _set_clip(self, i, label, **kw):
        for k, v in kw.items():
            setattr(self.project.clips[i], k, v)
        self.commit(label); self.refresh_all()

    # ======================================================== media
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
            self.toast(f"Can't open {os.path.basename(path)}: {e}", "error", 6000); return False
        self.media[path] = info
        self.panels["media"].add_item(path, info)
        self.assets.wave(path)
        self.ensure_proxy(path, info)
        if open_it and len(self.media) == 1:
            self.open_in_source(path)
        self.toast(f"Imported {os.path.basename(path)}", "ok", 2000)
        return True

    def ensure_proxy(self, path, info=None):
        """Build a light preview copy in the background so playback/scrubbing stay smooth."""
        mode = self.settings.get("proxy_mode", "auto")
        info = info or self.media.get(path) or engine.probe(path)
        if not engine.needs_proxy(info, mode) or os.path.exists(engine.proxy_path(path)):
            return
        if path in self._proxy_jobs:
            return
        self._proxy_jobs.add(path)
        name = os.path.basename(path)
        wk = Worker(lambda w: engine.make_proxy(path, lambda f: w.progress.emit(f, ""), lambda: w.cancel))
        wk.progress.connect(lambda f, _m: self.panels["media"].set_badge(path, f"Optimizing {int(f * 100)}%"))

        def done(_):
            self._proxy_jobs.discard(path)
            self.panels["media"].set_badge(path, "⚡ Smooth playback")
            self.monitor.reload_if_showing(path)
        wk.done.connect(done)
        wk.failed.connect(lambda e: (self._proxy_jobs.discard(path), self.panels["media"].set_badge(path, "")))
        self.workers.append(wk); wk.start()

    def remove_media(self, path):
        if any(c.path == path for c in self.project.clips):
            self.toast("That recording is used on the timeline", "warn"); return
        lst = self.panels["media"].list
        for i in range(lst.count()):
            if lst.item(i).data(Qt.UserRole) == path:
                lst.takeItem(i); break
        self.media.pop(path, None)

    def monitor_markers(self, path):
        hs = self.panels["highlights"].results.get(path, [])
        if self.monitor.src_path == path:
            self.monitor.set_markers([(h.time, h.score) for h in hs])

    def open_in_source(self, path, t=0.0, mark=None, play=False):
        info = self.media.get(path) or engine.probe(path)
        hs = self.panels["highlights"].results.get(path, [])
        self.monitor.open_source(path, info.duration, t, [(h.time, h.score) for h in hs])
        if mark:
            self.monitor.mark_in, self.monitor.mark_out = mark
            self.monitor.bar.mark_in, self.monitor.bar.mark_out = mark; self.monitor.bar.update()
        if play:
            self.monitor.player.play()

    def _open_clip_source(self, i):
        c = self.project.clips[i]
        self.add_media(c.path, open_it=False)
        self.open_in_source(c.path, c.start, (c.start, c.end))

    def reveal(self, path):
        if engine.IS_WIN and os.path.isfile(path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)], stdin=subprocess.DEVNULL)
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path if os.path.isdir(path) else os.path.dirname(path)))

    # ======================================================== edits
    def add_clips(self, clips, label):
        c = self.timeline.canvas
        pos = c.sel + 1 if 0 <= c.sel < len(self.project.clips) else len(self.project.clips)
        self.project.clips[pos:pos] = clips
        c.sel = pos + len(clips) - 1
        self.commit(label); self.refresh_all()
        self.toast(label, "ok", 1800)

    def add_source_range(self):
        r = self.monitor.source_range()
        if self.monitor.mode != "source" or not r:
            self.toast("Open a recording in the Source monitor and mark In (I) / Out (O)", "info"); return
        self.add_clips([Clip(self.monitor.src_path, round(r[0], 3), round(r[1], 3))], "Add clip")
        self.monitor.clear_marks()

    def _sel(self):
        i = self.timeline.canvas.sel
        return (i, self.project.clips[i]) if 0 <= i < len(self.project.clips) else (i, None)

    def split_at_playhead(self):
        if not self.project.clips:
            return
        i, local = self.monitor.locate(self.timeline.canvas.playhead)
        c = self.project.clips[i]
        src, _ = c.local_to_src(local)
        if not (c.start + 0.1 < src < c.end - 0.1):
            self.toast("Move the playhead inside a clip to split it", "info"); return
        a, b = c.split(src)
        self.project.clips[i:i + 1] = [a, b]
        self.timeline.canvas.sel = i + 1
        self.commit("Split"); self.refresh_all()

    def trim_to_playhead(self, side):
        if not self.project.clips:
            return
        i, local = self.monitor.locate(self.timeline.canvas.playhead)
        c = self.project.clips[i]
        src, _ = c.local_to_src(local)
        if side == "start" and src < c.end - 0.2:
            c.start = src
            c.keyframes = [dict(k, t=max(0.0, k["t"] - local)) for k in c.keyframes]
        elif side == "end" and src > c.start + 0.2:
            c.end = src
        else:
            return
        self.timeline.canvas.sel = i
        self.commit("Trim to playhead"); self.refresh_all()

    def ramp_at_playhead(self):
        i, _ = self.monitor.locate(self.timeline.canvas.playhead)
        if 0 <= i < len(self.project.clips):
            self.timeline.canvas.sel = i; self._select(i)
            self.inspector.ramp_here(); self.inspector.tabs.setCurrentIndex(2); self.refresh_view()

    def delete_clip(self):
        i, c = self._sel()
        if c:
            self.project.clips.pop(i)
            self.timeline.canvas.sel = min(i, len(self.project.clips) - 1)
            self.commit("Delete clip"); self.refresh_all()

    def duplicate_clip(self):
        i, c = self._sel()
        if c:
            self.project.clips.insert(i + 1, copy.deepcopy(c)); self.timeline.canvas.sel = i + 1
            self.commit("Duplicate clip"); self.refresh_all()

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
            self.refresh_all(); self.toast(f"Undo: {lab}", "info", 1500)

    def redo(self):
        lab = self.history.redo()
        if lab:
            self.refresh_all(); self.toast(f"Redo: {lab}", "info", 1500)

    # ======================================================== export / settings
    def export(self):
        if not self.project.clips:
            self.toast("The timeline is empty — add some clips first", "warn"); return
        self.monitor.player.pause()
        d = ExportDialog(self.project, self, self.settings.get("export_dir", ""))
        d.exec()
        if d.out_path:
            self.settings["export_dir"] = d.out_path if os.path.isdir(d.out_path) else os.path.dirname(d.out_path)
            self._save_settings()
        self.commit("Export settings"); self.refresh_all()

    def open_settings(self):
        d = SettingsDialog(self.settings, self)
        if d.exec():
            self.apply_hw_accel()
            need_restart = self.apply_admin()
            self.apply_autostart()
            self.enforce_storage()
            rp = self.panels["record"]
            rp.cfg.encoder = self.settings.get("rec", {}).get("encoder", "auto")
            from .panels import asdict_safe
            self.settings["rec"] = asdict_safe(rp.cfg)
            self._save_settings(); self.panels["ai"].refresh(); self.panels["captions"].refresh()
            self.apply_rec_config()
            if need_restart:
                from PySide6.QtWidgets import QMessageBox
                if QMessageBox.question(self, "Restart as administrator",
                                        "Restart Killcam as administrator now so recording gets GPU priority?") \
                        == QMessageBox.Yes:
                    self.restart_elevated()
            self.toast("Settings saved", "ok", 1500)

    # ======================================================== files
    def _confirm_discard(self) -> bool:
        if not self.history.dirty or not (self.project.clips or self.project.overlays):
            return True
        r = QMessageBox.question(self, APP, "Save changes to the current project?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save_project()
        return r == QMessageBox.Discard

    def new_project(self):
        if self._confirm_discard():
            self.load_project(Project(), "")

    def load_project(self, proj: Project, path: str):
        self.project.__dict__.update(proj.__dict__)
        self.project_path = path
        for c in self.project.clips:
            if os.path.exists(c.path):
                self.add_media(c.path, open_it=False)
        missing = sorted({c.path for c in self.project.clips if not os.path.exists(c.path)})
        if missing:
            QMessageBox.warning(self, APP, "These recordings are missing:\n\n" + "\n".join(missing))
        self.history.reset()
        self.timeline.canvas.sel = 0 if self.project.clips else -1
        self.refresh_all(); self.timeline.canvas.zoom_to_fit(); self.monitor.seek_program(0)
        if path:
            self._add_recent(path)

    def open_project(self, path=None):
        if not self._confirm_discard():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Open project", self.settings.get("last_dir", ""), "Killcam project (*.killcam)")
        if path:
            try:
                self.load_project(Project.load(path), path)
            except Exception as e:
                QMessageBox.warning(self, APP, f"Couldn't open project:\n{e}")

    def save_project(self, as_new=False) -> bool:
        if as_new or not self.project_path:
            p, _ = QFileDialog.getSaveFileName(self, "Save project",
                                               os.path.join(self.settings.get("last_dir", ""), "my_edit.killcam"),
                                               "Killcam project (*.killcam)")
            if not p:
                return False
            self.project_path = p
        self.project.save(self.project_path)
        self.history.saved_idx = self.history.idx
        self._add_recent(self.project_path); self._status()
        self.toast("Project saved", "ok", 1500)
        return True

    def _add_recent(self, path):
        r = [path] + [x for x in self.settings.get("recent", []) if x != path]
        self.settings["recent"] = r[:10]; self._save_settings(); self._fill_recent()

    def _fill_recent(self):
        if not hasattr(self, "recent_menu"):
            return
        self.recent_menu.clear()
        for p in self.settings.get("recent", []):
            self.recent_menu.addAction(os.path.basename(p), lambda p=p: self.open_project(p))

    def _autosave(self):
        if self.history.dirty and self.project.clips:
            try:
                self.project.save(AUTOSAVE)
            except OSError:
                pass

    def offer_recovery(self) -> bool:
        if not os.path.exists(AUTOSAVE):
            return False
        r = QMessageBox.question(self, APP, "Killcam didn't close cleanly last time.\nRecover your unsaved edit?")
        try:
            if r == QMessageBox.Yes:
                self.load_project(Project.load(AUTOSAVE), "")
                self.history.saved_idx = -1; self._status()
                return True
        finally:
            try:
                os.remove(AUTOSAVE)
            except OSError:
                pass
        return False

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

    def quit_app(self):
        self._quitting = True
        if self.close():
            QApplication.quit()

    def closeEvent(self, e):
        if not getattr(self, "_quitting", False) and self.settings.get("close_to_tray", True) and self.tray.isVisible():
            self.hide()                                   # like Moments: keep recording/replay running in the tray
            if not self.settings.get("_tray_tip_shown"):
                self.tray.showMessage(APP, "Killcam is still running in the tray — right-click the icon to quit.",
                                      QSystemTrayIcon.Information, 4000)
                self.settings["_tray_tip_shown"] = True; self._save_settings()
            e.ignore(); return
        if self.recorder and self.recorder.recording():
            if QMessageBox.question(self, APP, "A recording is in progress. Stop and save it, then quit?") != QMessageBox.Yes:
                e.ignore(); return
            try:
                path = self.recorder.stop_recording()
                self.toast(f"Saved {os.path.basename(path)}", "ok")
            except Exception as ex:
                QMessageBox.warning(self, APP, f"Couldn't save the recording: {ex}")
        if not getattr(self, "_discard_ok", False) and not self._confirm_discard():
            self._quitting = False
            e.ignore(); return
        if self.recorder:
            self.recorder.shutdown()
        self.badge.close()
        self.hotkeys.stop()
        self.tray.hide()
        self._save_settings()
        try:
            os.remove(AUTOSAVE)
        except OSError:
            pass
        e.accept()
        QTimer.singleShot(0, QApplication.quit)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        from .engine import Overlay
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            low = p.lower()
            if low.endswith(".killcam"):
                self.open_project(p)
            elif low.endswith(VIDEO_EXT):
                self.add_media(p)
            elif low.endswith((".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac")):
                self.project.music_path = p; self.commit("Add music"); self.refresh_all(); self.show_panel("audio")
            elif low.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif")):
                self.project.overlays.append(Overlay(p, 0.0, round(max(self.project.total_length(), 5), 2), 0.86, 0.1, 0.18,
                                                     name=os.path.basename(p)))
                self.commit("Add overlay"); self.refresh_all(); self.show_panel("overlays")

    def show_shortcuts(self):
        rows = [("Space / K", "Play / pause"), ("J / L", "Back / forward 5 s"), ("← / →", "Step one frame"),
                ("↑ / ↓", "Previous / next cut"), ("I / O", "Mark In / Out (Source)"), ("A", "Add marked range"),
                ("S", "Split at playhead"), ("Q / W", "Trim clip start / end to playhead"), ("R", "Slow-mo ramp at playhead"),
                ("Ctrl+K", "Zoom keyframe at playhead"), ("B", "Snap cuts to beats"), ("N", "Toggle snapping"),
                ("Del", "Delete clip"), ("Ctrl+D", "Duplicate"), ("Ctrl+Z / Ctrl+Shift+Z", "Undo / redo"),
                ("= / − / Shift+Z", "Timeline zoom in / out / fit"), ("Alt+1…6", "Switch panels"),
                ("Ctrl+L", "Ask Claude"), ("Ctrl+E", "Export")]
        QMessageBox.information(self, "Keyboard shortcuts", "<table cellpadding=3>" + "".join(
            f"<tr><td><b>{k}</b></td><td>{v}</td></tr>" for k, v in rows) + "</table>")


# ============================================================ entry
def selftest() -> int:
    """Headless check used by CI: FFmpeg works and a full-feature export succeeds."""
    import tempfile
    from .engine import Overlay
    d = tempfile.mkdtemp()
    src, out = os.path.join(d, "in.mp4"), os.path.join(d, "out.mp4")
    r = engine._run([engine.FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=6",
                     "-f", "lavfi", "-i", "sine=f=440:d=6", "-shortest", "-c:v", "libx264", "-c:a", "aac", src])
    if r.returncode != 0:
        raise RuntimeError("FFmpeg failed: " + r.stderr.decode(errors="ignore"))
    c1 = Clip(src, 0, 3, text=TextStyle("SELFTEST"),
              keyframes=[{"t": 0, "zoom": 1, "x": .5, "y": .5}, {"t": 2, "zoom": 1.5, "x": .4, "y": .5}])
    c2 = Clip(src, 3, 6, color="Vibrant", ramp={"at": 4.5, "speed": 0.4, "hold": 0.5, "ease": 0.3})
    p = Project(clips=[c1, c2], preset="vert_blur", fps=30, transition="fadewhite", transition_dur=0.2)
    p.transcripts = {src: [[0.2, 0.6, "self"], [0.6, 1.0, "test"], [1.0, 1.4, "captions"]]}
    p.captions.enabled = True
    p.overlays = [Overlay(src, 0.5, 2.0, scale=0.3, src_start=1.0)]
    engine.run_export(p, out)
    info = engine.probe(out)
    lines = [f"ffmpeg={engine.FFMPEG} v{engine.ffmpeg_major()}", f"encoders={engine.detect_encoders()}", f"out={info}"]
    import anthropic                                   # AI assistant must be bundled
    from . import ai, beats
    anthropic.Anthropic(api_key="selftest")
    lines.append(f"anthropic={anthropic.__version__} tools={len(ai.TOOLS)}")
    from . import autoedit                             # offline director on the test clip
    ap = autoedit.auto_edit([src], 10, "vert_blur", "Hype")
    lines.append(f"autoedit clips={len(ap.clips)} len={ap.total_length():.1f}")
    ok = info.width == 1080 and info.height == 1920 and abs(info.duration - p.total_length()) < 0.25
    if "--captions" in sys.argv:
        from . import captions
        wav = sys.argv[sys.argv.index("--captions") + 1]
        words = captions.transcribe(wav, "tiny")
        lines.append("transcript=" + " ".join(w[2] for w in words))
        ok = ok and len(words) >= 3
    lines.append("SELFTEST " + ("PASS" if ok else "FAIL"))
    msg = "\n".join(lines) + "\n"
    log = os.environ.get("KILLCAM_SELFTEST_LOG")
    if log:
        with open(log, "w", encoding="utf-8") as f:
            f.write(msg)
    print(msg)
    return 0 if ok else 1


def selftest_record() -> int:
    """CI: really capture the screen (and audio if a device exists) on Windows."""
    import time as _t
    from .recorder import Recorder, RecConfig
    import tempfile
    out_dir = tempfile.mkdtemp()
    cfg = RecConfig(fps=30, folder=out_dir, replay_seconds=8, mic=True, encoder="auto")
    logs = []
    rec = Recorder(cfg, log=logs.append)
    lines = [f"backend={rec.backend}"]
    ok = True
    if engine.IS_WIN:                       # per-app audio (Discord track): COM path must at least not crash
        try:
            from . import procaudio
            from .recorder import AudioTrack
            tr = AudioTrack("Voice chat", 48000, 5)
            pl = procaudio.ProcessLoopback(tr, os.getpid(), procaudio.EXCLUDE); pl.start()
            ready = pl.wait_ready(); _t.sleep(1.0); pl.stop()
            lines.append(f"process loopback: supported={procaudio.supported()} ready={ready} "
                         f"frames={tr.total} err={pl.error[:120]}")
        except Exception as ex:
            lines.append(f"process loopback crashed: {ex}")
    try:
        rec.start_recording(); _t.sleep(5); p1 = rec.stop_recording()
        i1 = engine.probe(p1)
        nf = engine._run([engine.FFPROBE, "-v", "error", "-select_streams", "v", "-count_packets", "-show_entries",
                          "stream=nb_read_packets", "-of", "csv=p=0", p1]).stdout.decode().strip()
        nf = int(nf or 0)
        lines.append(f"recording={os.path.basename(p1)} dur={i1.duration:.2f} {i1.width}x{i1.height} "
                     f"frames={nf} (expect ~{int(i1.duration * cfg.fps)}) tracks={i1.audio_tracks}")
        ok &= i1.duration > 3 and abs(nf - i1.duration * cfg.fps) <= cfg.fps * 0.25
        rec.replay_on(); _t.sleep(11); p2 = rec.save_replay()
        i2 = engine.probe(p2)
        lines.append(f"replay={os.path.basename(p2)} dur={i2.duration:.2f} tracks={i2.audio_tracks}")
        ok &= 7.5 <= i2.duration <= 11
    except Exception as ex:
        lines.append(f"ERROR {ex}"); ok = False
    finally:
        st = rec.status(); rec.shutdown()
    lines += [f"backend_final={rec.backend} encoder={st.get('encoder')} audio_errors={st.get('audio_errors')}", *logs,
              "RECORD SELFTEST " + ("PASS" if ok else "FAIL")]
    msg = "\n".join(lines) + "\n"
    log = os.environ.get("KILLCAM_SELFTEST_LOG")
    if log:
        with open(log, "w", encoding="utf-8") as f:
            f.write(msg)
    print(msg)
    return 0 if ok else 1


def resource(name: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "packaging", name)


def selftest_moments() -> int:
    """CI: a synthetic match with kill-feed medals must be detected, clipped, and edited by the AI agent loop."""
    import tempfile
    from . import moments as M, aimock
    out = os.environ.get("KILLCAM_SELFTEST_LOG", os.path.join(tempfile.gettempdir(), "killcam_moments.txt"))
    lines = []
    log = lambda *a: lines.append(" ".join(str(x) for x in a))
    d = tempfile.mkdtemp(prefix="kcm_")
    vid = os.path.join(d, "Synthetic Session.mp4")
    font = "C\\:/Windows/Fonts/arialbd.ttf" if engine.IS_WIN else "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    def txt(t, a, b, size, y):
        return (f"drawtext=fontfile='{font}':text='{t}':fontsize={size}:fontcolor=white:borderw=4:bordercolor=black:"
                f"x=(w-text_w)/2:y={y}:enable='between(t,{a},{b})'")
    vf = ",".join([txt("DOUBLE KILL", 9, 12, 64, "h*0.42"), txt("TRIPLE KILL", 13, 16, 64, "h*0.42"),
                   txt("HEADSHOT", 30, 32, 56, "h*0.45"), txt("VICTORY", 50, 57, 140, "h*0.35")])
    r = engine._run([engine.FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=60",
                     "-f", "lavfi", "-i", "anoisesrc=a=0.02:d=60", "-vf", vf + ",hue=s=0.3",
                     "-c:v", "libx264", "-preset", "veryfast", "-g", "30", "-c:a", "aac", "-shortest", vid])
    if r.returncode != 0:
        log("synth failed", r.stderr.decode(errors="ignore")[-400:])
    ok = r.returncode == 0
    if ok:
        log("ocr available:", M.ocr_available())
        ms, clips = M.clip_session(vid, "Synthetic", 8)
        labels = [m.label for m in ms]
        log("moments:", [(m.label, round(m.start, 1), round(m.end, 1), round(m.score, 2)) for m in ms])
        log("clips:", [os.path.basename(c) for c in clips])
        ok = any("ictory" in l for l in labels) and any("riple" in l for l in labels) and len(clips) >= 2
        ok = ok and os.path.exists(M.sidecar_path(vid))
        ok = ok and aimock.main(vid, log) == 0
    log("MOMENTS", "PASS" if ok else "FAIL")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return 0 if ok else 1


def main():
    if "--selftest-moments" in sys.argv:
        try:
            return selftest_moments()
        except Exception:
            import traceback
            with open(os.environ.get("KILLCAM_SELFTEST_LOG", "selftest.txt"), "w", encoding="utf-8") as f:
                f.write("SELFTEST ERROR\n" + traceback.format_exc())
            return 2
    if "--selftest" in sys.argv or "--selftest-record" in sys.argv:
        try:
            return selftest_record() if "--selftest-record" in sys.argv else selftest()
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
    if engine.IS_WIN:
        try:
            with open(os.path.join(engine.app_data_dir(), "settings.json"), encoding="utf-8") as f:
                hw = json.load(f).get("hw_accel", True)
        except Exception:
            hw = True
        os.environ.setdefault("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", "d3d11va,dxva2,cuda,qsv" if hw else "")
        os.environ.setdefault("QT_MEDIA_BACKEND", "ffmpeg")
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setQuitOnLastWindowClosed(False)          # closing the window can keep Killcam in the tray
    app.setWindowIcon(QIcon(resource("killcam.ico")))
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    if not (os.path.isfile(engine.FFMPEG) or engine.shutil.which(engine.FFMPEG)):
        QMessageBox.critical(None, APP, "FFmpeg wasn't found.\n\nReinstall Killcam, or install FFmpeg and add it to PATH.")
        return 1
    w = MainWindow()
    tray_start = "--tray" in sys.argv
    if not tray_start:
        w.show()
    else:
        w.tray.showMessage(APP, "Killcam is running — Alt+F9 to record, Alt+F10 to save a replay",
                           QSystemTrayIcon.Information, 3000)
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if args:
        for a in args:
            if a.lower().endswith(".killcam"):
                w.open_project(a)
            elif os.path.isfile(a):
                w.add_media(a)
    elif tray_start:
        pass
    elif not w.offer_recovery():
        d = StartDialog(w.settings.get("recent", []), w)
        if d.exec():
            if d.choice == "open":
                w.open_project()
            elif d.choice == "recent":
                w.open_project(d.path)
            elif d.choice == "auto":
                w.show_panel("ai"); w.import_videos()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
