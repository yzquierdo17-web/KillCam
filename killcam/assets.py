"""Async thumbnail / waveform loading so the UI never stalls on FFmpeg."""
from __future__ import annotations

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QPixmap

from . import engine


class _Job(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.fn()
        except Exception:
            pass


class AssetCache(QObject):
    changed = Signal()                     # something new is ready -> repaint

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(3)
        self._thumbs: dict[tuple, QPixmap] = {}
        self._thumb_files: dict[tuple, str] = {}
        self._pending: set = set()
        self._waves: dict[str, object] = {}

    # ---- thumbnails
    def thumb(self, path: str, t: float, width: int = 160) -> QPixmap | None:
        key = (path, round(t * 2) / 2, width)
        pm = self._thumbs.get(key)
        if pm is not None:
            return pm
        f = self._thumb_files.get(key)
        if f:                                   # file ready, make pixmap on GUI thread
            pm = QPixmap(f)
            self._thumbs[key] = pm
            return pm
        if key not in self._pending:
            self._pending.add(key)

            def work():
                self._thumb_files[key] = engine.thumbnail(path, key[1], width)
                self._pending.discard(key)
                self.changed.emit()
            self.pool.start(_Job(work))
        return None

    def thumb_sync(self, path: str, t: float, width: int = 240) -> QPixmap:
        return QPixmap(engine.thumbnail(path, t, width))

    # ---- waveforms
    def wave(self, path: str):
        w = self._waves.get(path)
        if w is None and path not in self._pending:
            self._pending.add(path)

            def work():
                self._waves[path] = engine.waveform(path)
                self._pending.discard(path)
                self.changed.emit()
            self.pool.start(_Job(work))
        return w
