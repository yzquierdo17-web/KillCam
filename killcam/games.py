"""Game detection for auto-capture: known game executables + any fullscreen app, window rect and monitor."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from . import engine

# executable (lower-case) -> display name. Users can add more in the Record panel.
KNOWN_GAMES = {
    "cod.exe": "Call of Duty", "cod24-cod.exe": "Call of Duty", "codmw.exe": "Call of Duty",
    "blackops6.exe": "Black Ops 6", "bo6.exe": "Black Ops 6", "modernwarfare.exe": "Modern Warfare",
    "blackopscoldwar.exe": "Black Ops Cold War", "vanguard.exe": "CoD Vanguard", "cod23-cod.exe": "Call of Duty",
    "deltaforceclient-win64-shipping.exe": "Delta Force", "deltaforce.exe": "Delta Force",
    "valorant-win64-shipping.exe": "VALORANT", "cs2.exe": "Counter-Strike 2", "r5apex.exe": "Apex Legends",
    "r5apex_dx12.exe": "Apex Legends", "fortniteclient-win64-shipping.exe": "Fortnite",
    "overwatch.exe": "Overwatch 2", "rainbowsix.exe": "Rainbow Six Siege", "rainbowsix_be.exe": "Rainbow Six Siege",
    "rainbowsix_vulkan.exe": "Rainbow Six Siege", "tslgame.exe": "PUBG", "escapefromtarkov.exe": "Escape from Tarkov",
    "bf2042.exe": "Battlefield 2042", "bfv.exe": "Battlefield V", "bf6.exe": "Battlefield 6",
    "discovery.exe": "THE FINALS", "marvel-win64-shipping.exe": "Marvel Rivals", "destiny2.exe": "Destiny 2",
    "haloinfinite.exe": "Halo Infinite", "xdefiant.exe": "XDefiant", "hunt.exe": "Hunt: Showdown",
    "huntgame.exe": "Hunt: Showdown", "readyornot-win64-shipping.exe": "Ready or Not", "arma3_x64.exe": "Arma 3",
    "dayz_x64.exe": "DayZ", "rust.exe": "Rust", "insurgencyclient-win64-shipping.exe": "Insurgency Sandstorm",
    "splitgate-win64-shipping.exe": "Splitgate", "paladins.exe": "Paladins", "naraka.exe": "Naraka Bladepoint",
    "gta5.exe": "GTA V", "gta5_enhanced.exe": "GTA V", "rdr2.exe": "Red Dead Redemption 2", "rocketleague.exe": "Rocket League",
    "league of legends.exe": "League of Legends", "dota2.exe": "Dota 2", "minecraft.windows.exe": "Minecraft",
    "javaw.exe": "", "eldenring.exe": "Elden Ring", "cyberpunk2077.exe": "Cyberpunk 2077",
}
# never treated as a game even when fullscreen
NOT_GAMES = {"explorer.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe", "vlc.exe",
             "mpc-hc64.exe", "mpv.exe", "killcam.exe", "obs64.exe", "discord.exe", "spotify.exe", "claude.exe",
             "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "battle.net.exe", "applicationframehost.exe",
             "powerpnt.exe", "teams.exe", "zoom.exe", "code.exe", "windowsterminal.exe", "searchhost.exe",
             "textinputhost.exe", "lockapp.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe",
             "nvidia overlay.exe", "gamebar.exe", "python.exe", "pythonw.exe", "acrobat.exe", "excel.exe",
             "winword.exe", "coreldrw.exe", "photoshop.exe", "whatsapp.exe", "video.ui.exe", "mediaplayer.exe"}


@dataclass
class GameInfo:
    name: str
    exe: str
    pid: int
    rect: tuple[int, int, int, int]       # window rect (x, y, w, h) in physical pixels
    monitor: int                          # index into monitors()
    mon_rect: tuple[int, int, int, int]
    fullscreen: bool
    hwnd: int = 0                         # game window, for window capture (Windows Graphics Capture)


def monitors() -> list[tuple[int, int, int, int]]:
    """Monitor rects (x, y, w, h), primary first — the order Desktop Duplication usually uses."""
    if not engine.IS_WIN:
        return [(0, 0, 1920, 1080)]
    import ctypes
    from ctypes import wintypes
    out = []
    MonitorEnumProc = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                                         ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(hmon, hdc, lprc, data):
        r = lprc.contents
        out.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return 1
    ctypes.windll.user32.EnumDisplayMonitors(None, None, MonitorEnumProc(cb), 0)
    out.sort(key=lambda r: (r[0] != 0 or r[1] != 0, r[0], r[1]))     # primary (0,0) first
    return out


def _proc_names() -> dict[int, str]:
    try:
        import psutil
        return {p.info["pid"]: (p.info["name"] or "").lower() for p in psutil.process_iter(["pid", "name"])}
    except Exception:
        return {}


def _windows_of(pid: int):
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, lp):
        p = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            r = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            w, h = r.right - r.left, r.bottom - r.top
            if w > 320 and h > 240:
                found.append((w * h, hwnd, (r.left, r.top, w, h)))
        return True
    user32.EnumWindows(EnumProc(cb), 0)
    return sorted(found, reverse=True)


def _client_rect(hwnd) -> tuple[int, int, int, int]:
    import ctypes
    from ctypes import wintypes
    r = wintypes.RECT(); ctypes.windll.user32.GetClientRect(hwnd, ctypes.byref(r))
    pt = wintypes.POINT(0, 0); ctypes.windll.user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, r.right - r.left, r.bottom - r.top


def _monitor_for(rect, mons):
    cx, cy = rect[0] + rect[2] // 2, rect[1] + rect[3] // 2
    for i, (x, y, w, h) in enumerate(mons):
        if x <= cx < x + w and y <= cy < y + h:
            return i
    return 0


def _foreground_pid() -> int:
    import ctypes
    from ctypes import wintypes
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    p = wintypes.DWORD(); ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
    return p.value


def detect(extra: Optional[dict] = None, any_fullscreen: bool = True) -> Optional[GameInfo]:
    """Return the running game (known exe first, else a fullscreen foreground app), or None."""
    if not engine.IS_WIN:
        return None
    known = {**KNOWN_GAMES, **{k.lower(): v for k, v in (extra or {}).items()}}
    procs = _proc_names()
    mons = monitors()
    candidates = [(pid, exe) for pid, exe in procs.items() if exe in known and known[exe] != ""]
    fg = _foreground_pid()
    if not candidates and any_fullscreen and fg in procs and procs[fg] not in NOT_GAMES:
        candidates = [(fg, procs[fg])]
        require_full = True
    else:
        require_full = False
    for pid, exe in sorted(candidates, key=lambda c: c[0] != fg):
        wins = _windows_of(pid)
        if not wins:
            continue
        _, hwnd, rect = wins[0]
        try:
            rect = _client_rect(hwnd)
        except Exception:
            pass
        mi = _monitor_for(rect, mons)
        mr = mons[mi] if mi < len(mons) else mons[0]
        full = rect[2] >= mr[2] - 2 and rect[3] >= mr[3] - 2
        if require_full and not full:
            continue
        name = known.get(exe) or os.path.splitext(exe)[0].replace("-win64-shipping", "").replace("_", " ").title()
        return GameInfo(name, exe, pid, rect, mi, mr, full, int(hwnd or 0))
    return None


def is_running(pid: int) -> bool:
    try:
        import psutil
        return psutil.pid_exists(pid)
    except Exception:
        return False


def crop_for(game: GameInfo) -> Optional[tuple[int, int, int, int]]:
    """Crop (x, y, w, h) inside the game's monitor for windowed games; None when fullscreen."""
    if game.fullscreen:
        return None
    mx, my, mw, mh = game.mon_rect
    x, y, w, h = game.rect
    x0, y0 = max(0, x - mx), max(0, y - my)
    w, h = min(w, mw - x0), min(h, mh - y0)
    return (x0 // 2 * 2, y0 // 2 * 2, w // 2 * 2, h // 2 * 2) if w > 64 and h > 64 else None


def safe_name(s: str) -> str:
    return "".join(ch for ch in s if ch.isalnum() or ch in " -_.").strip() or "Game"
