"""System-wide hotkeys (work while a game has focus). Windows: RegisterHotKey on a message thread."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal

from . import engine

MODS = {"ALT": 0x1, "CTRL": 0x2, "CONTROL": 0x2, "SHIFT": 0x4, "WIN": 0x8}
VK = {**{f"F{i}": 0x6F + i for i in range(1, 25)}, **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
      **{str(d): 0x30 + d for d in range(10)}, "HOME": 0x24, "END": 0x23, "INSERT": 0x2D, "PAUSE": 0x13,
      "PRINTSCREEN": 0x2C, "SCROLLLOCK": 0x91, "NUMPAD0": 0x60, "NUMPAD1": 0x61, "NUMPAD2": 0x62}


def parse(combo: str) -> tuple[int, int] | None:
    parts = [p.strip().upper() for p in combo.replace("-", "+").split("+") if p.strip()]
    if not parts:
        return None
    mods = 0
    for p in parts[:-1]:
        if p not in MODS:
            return None
        mods |= MODS[p]
    vk = VK.get(parts[-1])
    return (mods | 0x4000, vk) if vk else None        # 0x4000 = MOD_NOREPEAT


class GlobalHotkeys(QObject):
    triggered = Signal(str)          # action name
    failed = Signal(str, str)        # action, combo

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = None
        self._tid = None
        self._bindings: dict[str, str] = {}

    def set_bindings(self, bindings: dict[str, str]):
        """{"record": "F9", "replay": "F10"} — re-registers everything."""
        self.stop()
        self._bindings = {k: v for k, v in bindings.items() if v}
        if engine.IS_WIN and self._bindings:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def _loop(self):
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._tid = kernel32.GetCurrentThreadId()
        ids = {}
        for n, (action, combo) in enumerate(self._bindings.items(), start=1):
            pk = parse(combo)
            if not pk or not user32.RegisterHotKey(None, n, pk[0], pk[1]):
                self.failed.emit(action, combo)
                continue
            ids[n] = action
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312 and msg.wParam in ids:      # WM_HOTKEY
                self.triggered.emit(ids[msg.wParam])
        for n in ids:
            user32.UnregisterHotKey(None, n)

    def stop(self):
        if engine.IS_WIN and self._thread and self._tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)   # WM_QUIT
            self._thread.join(1.0)
        self._thread, self._tid = None, None
