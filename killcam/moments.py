"""Smart moment detection for shooters: kill streaks, multi-kills, wins and best plays.

Two signals, fused:
  * on-screen text (local OCR, RapidOCR/ONNX — nothing leaves the PC): medals and banners such as
    DOUBLE KILL, SQUAD WIPE, HEADSHOT, VICTORY, kill-feed "ELIMINATED" lines; deaths are recognised
    too ("YOU DIED", "KILLED BY") so they don't count as highlights
  * game audio (engine.find_highlights): gunfight intensity, used to frame each moment and as a
    fallback for games without readable text

Frames are sampled about once per second (keyframes only for Killcam recordings, which put a
keyframe every second), and OCR only runs on frames whose HUD regions changed.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, asdict, field
from typing import Callable, Optional

import numpy as np

from . import engine

# ---------------------------------------------------------------- vocabulary
WIN = ["VICTORY", "WINNER", "WINNERS", "CHAMPION", "CHAMPIONS", "YOU WIN", "MATCH WON", "WARZONE VICTORY",
       "VICTORY ROYALE", "SQUAD WINS", "#1", "TOP 1", "WE WON", "ROUND WON", "MISSION COMPLETE",
       "MATCH VICTORY", "TEAM VICTORY", "EXTRACTED", "EXTRACTION SUCCESSFUL", "SUCCESSFUL EXTRACTION",
       "EXTRACTION COMPLETE", "MISSION ACCOMPLISHED", "OBJECTIVE COMPLETE"]
MULTI = {"DOUBLE": 2, "TRIPLE": 3, "QUAD": 4, "QUADRA": 4, "PENTA": 5, "FURY": 5, "FRENZY": 6, "SUPER": 6,
         "MEGA": 6, "ULTRA": 7, "KILLTACULAR": 4, "KILLTROCITY": 5, "RAMPAGE": 5, "ACE": 5, "MULTI": 3}
STREAK = ["KILLSTREAK", "STREAK", "SQUAD WIPE", "TEAM WIPE", "WIPED", "UNSTOPPABLE", "MERCILESS", "RELENTLESS",
          "BRUTAL", "NUCLEAR", "UNTOUCHABLE", "SHUTDOWN", "CLUTCH", "COLLATERAL", "KILLJOY", "BLOODTHIRSTY",
          "SAVIOR", "BUZZKILL", "REVENGE", "FIRST BLOOD", "ON FIRE", "DOMINATION", "GODLIKE", "LEGENDARY",
          "SQUAD WIPED", "ENEMY SQUAD WIPED", "TEAM WIPED", "SQUAD ELIMINATED", "ENEMY TEAM ELIMINATED",
          "RAMPAGE", "KILL CHAIN", "LAST STAND", "COMEBACK", "ONE MAN ARMY"]
FINAL = ["FINAL KILLCAM", "FINAL KILL CAM", "PLAY OF THE GAME", "PLAY OF THE MATCH", "BEST PLAY", "POTG"]
SHOT = ["HEADSHOT", "LONGSHOT", "LONG SHOT", "NO SCOPE", "NOSCOPE", "QUICKSCOPE", "POINT BLANK", "ONE SHOT"]
KILL = ["ELIMINATED", "ELIMINATION", "KILLED", "KILL", "ELIM", "DOWNED", "KNOCKED", "FINISHED", "+100",
        "ENEMY DOWN", "KNOCKED DOWN", "KILL CONFIRMED", "ENEMY KILLED"]
DEATH = ["YOU DIED", "KILLED BY", "ELIMINATED BY", "DOWNED BY", "KNOCKED BY", "YOU WERE", "SPECTATING",
         "DEFEAT", "GAME OVER", "MATCH LOST", "YOU LOST", "RESPAWN", "WASTED"]

LABELS = {"win": "Victory", "streak": "Kill streak", "multi": "Multi-kill", "shot": "Headshot",
          "kill": "Elimination", "gunfight": "Gunfight", "action": "Best play", "final": "Final Killcam",
          "bookmark": "Bookmark"}


@dataclass
class Event:
    t: float
    kind: str            # win | multi | streak | shot | kill | death
    text: str
    count: int = 1       # kills represented (multi-kills)


@dataclass
class Moment:
    start: float
    end: float
    peak: float
    kind: str            # win | streak | multi | shot | kill | gunfight
    label: str           # human text, e.g. "Triple kill", "Victory", "4-kill streak"
    score: float         # 0..1
    kills: int = 0
    texts: list = field(default_factory=list)

    @property
    def length(self):
        return self.end - self.start


# ---------------------------------------------------------------- OCR
_ocr = None


def ocr_available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


def _engine():
    global _ocr
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr = RapidOCR()
    return _ocr


# Menus, lobbies and challenge lists use the same words as medals ("GET 5 HEADSHOTS WITH SHOTGUNS",
# "DAILY CHALLENGE: 3 DOUBLE KILLS"). Real medals and banners are short and never phrased as tasks.
NOT_EVENT = re.compile(r"\b(GET|EARN|WITH|USING|CHALLENGES?|DAILY|WEEKLY|REWARDS?|UNLOCKS?|UNLOCKED|LEVEL|TIER|"
                       r"COMPLETE \d|PROGRESS|CAMO|MASTERY|OPERATOR|LOADOUT|EQUIP|PURCHASE|STORE|BATTLE ?PASS|"
                       r"XP|PLAYLIST|PARTY|INVITE|SETTINGS|PRESS|HOLD)\b")
TASK_COUNT = re.compile(r"\b\d+\s+(HEADSHOTS|KILLS|ELIMINATIONS|DOUBLE|TRIPLE|MULTI|LONGSHOTS|MEDALS|WINS|MATCHES|GAMES)\b")


def is_menu_text(up: str) -> bool:
    if NOT_EVENT.search(up) or TASK_COUNT.search(up) or "/" in up:
        return True
    # OCR often glues words together ("GET5HEADSHOTSWITHSHOTGUNS"): check the spaceless form too
    compact = re.sub(r"[^A-Z0-9]", "", up)
    if re.search(r"\d+(HEADSHOTS|KILLS|ELIMINATIONS|DOUBLE|TRIPLE|MULTI|LONGSHOTS|MEDALS|WINS)", compact):
        return True
    if any(w in compact for w in ("WITH", "USING", "CHALLENGE", "DAILY", "WEEKLY", "UNLOCK", "REWARD")):
        return True
    if len(re.sub(r"[^A-Z]", "", compact)) > 20:   # longer than any medal or banner
        return True
    words = [w for w in up.split() if not w.startswith("+")]
    return len(words) > 4                           # medals/banners are 1-4 words


def classify(text: str) -> Optional[Event]:
    """Map one OCR string to an event (t filled in by the caller)."""
    up = re.sub(r"\s+", " ", text.upper()).strip()
    if len(up) < 2 or is_menu_text(up):
        return None
    if any(f in up for f in FINAL):
        return Event(0, "final", up)
    if any(d in up for d in DEATH):
        return Event(0, "death", up)
    if any(w in up for w in WIN) and not any(n in up for n in ("DEFEAT", "LOST")):
        return Event(0, "win", up)
    compact = re.sub(r"[^A-Z]", "", up)
    for w, n in MULTI.items():
        if f"{w}KILL" in compact:
            return Event(0, "multi", up, n)
        if re.search(rf"\b{w}\b", up) and ("KILL" in up or w in ("ACE", "RAMPAGE", "KILLTACULAR", "KILLTROCITY",
                                                                 "PENTA", "QUADRA")):
            return Event(0, "multi", up, n)
    if any(s in up for s in STREAK):
        n = re.search(r"(\d+)\s*(?:KILL)?\s*STREAK", up)
        return Event(0, "streak", up, int(n.group(1)) if n else 3)
    if any(s in up for s in SHOT):
        return Event(0, "shot", up)
    if any(re.search(rf"\b{re.escape(k)}\b", up) for k in KILL):
        return Event(0, "kill", up)
    return None


# HUD regions as (x0, y0, x1, y1) fractions: centre medals, top banner, both kill feeds
REGIONS = {"feed": (0.0, 0.0, 1.0, 0.3, 0.7),           # both kill feeds + top banners (x0, y0, x1, y1, scale)
           "center": (0.15, 0.12, 0.85, 0.75, 0.75)}     # medals, hit text, VICTORY banners

# Extra HUD areas per game (matched against the detected game name). Call of Duty (Black Ops 6, MW, Warzone)
# shows the kill feed bottom-left and medals/score pop-ups under the crosshair; Delta Force shows kill and
# knock notifications in the lower centre and the extraction result centre-screen.
GAME_REGIONS = {
    "call of duty": {"cod_feed": (0.0, 0.55, 0.38, 0.95, 0.8), "cod_medals": (0.3, 0.55, 0.7, 0.85, 0.8)},
    "warzone": {"cod_feed": (0.0, 0.55, 0.38, 0.95, 0.8), "cod_medals": (0.3, 0.55, 0.7, 0.85, 0.8)},
    "black ops": {"cod_feed": (0.0, 0.55, 0.38, 0.95, 0.8), "cod_medals": (0.3, 0.55, 0.7, 0.85, 0.8)},
    "delta force": {"df_notify": (0.25, 0.6, 0.75, 0.9, 0.8)},
}


def regions_for(game: str = "") -> dict:
    r = dict(REGIONS)
    g = (game or "").lower()
    for key, extra in GAME_REGIONS.items():
        if key in g:
            r.update(extra)
    return r


_GPU_DECODE_OK = [engine.IS_WIN]


def _frames(path: str, fps: float, width: int, keyframes_only: bool):
    """Yield (t, BGR frame) sampled ~fps per second at the given width.

    On Windows the video is decoded on the GPU (D3D11VA, works on NVIDIA/AMD/Intel) and frames are
    dropped *before* they leave the GPU, so a 1440p120 recording costs about as much as a 1 fps video."""
    if _GPU_DECODE_OK[0]:
        n = 0
        try:
            for item in _frames_impl(path, fps, width, keyframes_only, gpu=True):
                n += 1
                yield item
        except _DecodeFailed:
            pass
        if n:
            return
        _GPU_DECODE_OK[0] = False                     # fall back to CPU decode for the rest of the session
    yield from _frames_impl(path, fps, width, keyframes_only, gpu=False)


class _DecodeFailed(Exception):
    pass


def _frames_impl(path: str, fps: float, width: int, keyframes_only: bool, gpu: bool):
    info = engine.probe(path)
    h = int(round(width * info.height / max(info.width, 1) / 2)) * 2
    pick = "" if keyframes_only else f"fps={fps},"
    if gpu:
        vf = f"{pick}hwdownload,format=nv12,scale={width}:{h}"
        cmd = [engine.FFMPEG, "-v", "error", "-hwaccel", "d3d11va", "-hwaccel_output_format", "d3d11"]
    else:
        vf = f"{pick}scale={width}:{h}"
        cmd = [engine.FFMPEG, "-v", "error", "-hwaccel", "auto"]
    if keyframes_only:
        cmd += ["-skip_frame", "nokey"]
    sync = ["-fps_mode", "passthrough"] if engine.ffmpeg_major() >= 5 else ["-vsync", "0"]
    cmd += ["-i", path, "-an", "-vf", vf + ",showinfo", *sync, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                         creationflags=engine._NO_WINDOW)
    import threading
    times: list[float] = []

    def read_err():
        for line in p.stderr:
            m = re.search(rb"pts_time:\s*([\d.]+)", line)
            if m:
                times.append(float(m.group(1)))
    th = threading.Thread(target=read_err, daemon=True); th.start()
    size = width * h * 3
    k = 0
    while True:
        buf = p.stdout.read(size)
        if len(buf) < size:
            break
        for _ in range(50):                       # pts line may lag the pixels slightly
            if len(times) > k:
                break
            import time as _t; _t.sleep(0.002)
        t = times[k] if len(times) > k else k / max(fps, 1e-6)
        k += 1
        yield t, np.frombuffer(buf, np.uint8).reshape(h, width, 3)
    if p.wait() != 0 and gpu and k == 0:
        raise _DecodeFailed()


def _keyframe_interval(path: str) -> float:
    """Average keyframe spacing in the first ~20 s (cheap)."""
    r = engine._run([engine.FFPROBE, "-v", "error", "-select_streams", "v", "-skip_frame", "nokey",
                     "-show_entries", "frame=pts_time", "-read_intervals", "%+20", "-of", "csv=p=0", path])
    ts = [float(x) for x in r.stdout.decode().split() if x.replace(".", "", 1).isdigit()]
    return float(np.mean(np.diff(ts))) if len(ts) > 2 else 99.0


def scan_text(path: str, on_progress: Optional[Callable[[float], None]] = None,
              should_cancel: Callable[[], bool] = lambda: False,
              windows: Optional[list[tuple[float, float]]] = None, sparse: float = 10.0, game: str = "") -> list[Event]:
    """OCR the HUD: every second inside `windows` (fights), every `sparse` s elsewhere."""
    regions = regions_for(game)
    if not ocr_available():
        return []
    ocr = _engine()
    dur = max(engine.probe(path).duration, 0.1)
    kf = _keyframe_interval(path) <= 1.6                # Killcam recordings: keyframe every second
    W = 1280
    prev: dict[str, np.ndarray] = {}
    events: list[Event] = []
    last_text: dict[str, tuple[float, str]] = {}
    since_ocr: dict[str, int] = {}
    last_sparse = -1e9
    for t, fr in _frames(path, 1.0, W, kf):
        if should_cancel():
            break
        H = fr.shape[0]
        active = windows is None or any(a <= t <= b for a, b in windows)
        if not active and (t - last_sparse) < sparse:
            continue
        if not active:
            last_sparse = t
        for name, (x0, y0, x1, y1, sc) in regions.items():
            crop = fr[int(y0 * H):int(y1 * H), int(x0 * W):int(x1 * W)]
            small = crop[::4, ::4].mean(axis=2)
            change = float(np.abs(small - prev[name]).mean()) if name in prev else 99.0
            prev[name] = small
            since_ocr[name] = since_ocr.get(name, 99) + 1
            if change < 1.5 and since_ocr[name] < 4:      # frozen screen (menu, pause): skip repeats
                continue
            since_ocr[name] = 0
            if sc != 1.0:
                import cv2
                crop = cv2.resize(crop, (int(crop.shape[1] * sc), int(crop.shape[0] * sc)), interpolation=cv2.INTER_AREA)
            try:
                res, _ = ocr(crop, use_cls=False)
            except Exception:
                res = None
            lines = [str(text) for box, text, conf in (res or []) if float(conf) >= 0.6]
            found = [classify(x) for x in lines]
            # medals are often split into words ("TRIPLE" + "KILL"): try neighbouring pairs too
            if not any(e and e.kind in ("multi", "win", "streak", "shot", "death", "final") for e in found):
                for a, b in zip(lines, lines[1:]):
                    e = classify(f"{a} {b}")
                    if e and e.kind in ("multi", "win", "streak", "shot", "death", "final"):
                        found.append(e)
            for ev in found:
                if not ev:
                    continue
                key = f"{ev.kind}:{ev.text}"
                lt = last_text.get(key)
                hold = 90.0 if ev.kind == "win" else (sparse + 2 if not active else 4.0)
                if lt and t - lt[0] < hold:             # same banner still on screen
                    last_text[key] = (t, ev.text)
                    continue
                last_text[key] = (t, ev.text)
                ev.t = round(t, 2)
                events.append(ev)
        if on_progress:
            on_progress(min(0.99, t / dur))
    # merge split words like "TRIPLE" + "KILL" detected as separate boxes: reclassify pairs
    return _merge_split(events)


def _merge_split(events: list[Event]) -> list[Event]:
    """Drop duplicates of the same banner read from overlapping regions."""
    events.sort(key=lambda e: e.t)
    out: list[Event] = []
    for e in events:
        if any(o.kind == e.kind and o.text == e.text and abs(o.t - e.t) < 2.5 for o in out[-6:]):
            continue
        out.append(e)
    return out


def scan_text_full(path: str, **kw) -> list[Event]:
    """scan_text, but also joins all words found in one region of one frame before classifying."""
    return scan_text(path, **kw)


# ---------------------------------------------------------------- fusion
def build_moments(events: list[Event], audio_peaks: list, duration: float,
                  lead: float = 4.0, tail: float = 2.5, bookmarks: Optional[list] = None) -> list[Moment]:
    """Group events into highlight moments."""
    deaths = [e.t for e in events if e.kind == "death"]
    good = [e for e in events if e.kind != "death"]
    moments: list[Moment] = []

    # 1) kill clusters -> streaks / multi-kills (gap <= 12 s keeps a streak alive)
    killish = sorted([e for e in good if e.kind in ("kill", "multi", "streak", "shot")], key=lambda e: e.t)
    cluster: list[Event] = []

    def flush():
        if not cluster:
            return
        t0, t1 = cluster[0].t, cluster[-1].t
        kills = max(sum(1 for e in cluster if e.kind in ("kill", "shot")),
                    max((e.count for e in cluster if e.kind in ("multi", "streak")), default=0))
        multi = max((e.count for e in cluster if e.kind == "multi"), default=0)
        has_streak = any(e.kind == "streak" for e in cluster)
        has_shot = any(e.kind == "shot" for e in cluster)
        if multi >= 2:
            label = {2: "Double kill", 3: "Triple kill", 4: "Quad kill"}.get(multi, f"{multi}-kill multi")
            kind, score = "multi", 0.6 + 0.08 * min(multi, 5)
        elif has_streak or kills >= 3:
            label = f"{max(kills, 3)}-kill streak" if kills >= 3 else "Kill streak"
            kind, score = "streak", 0.55 + 0.06 * min(kills, 6)
        elif kills >= 2:
            label, kind, score = "Double kill", "multi", 0.6
        elif has_shot:
            label, kind, score = "Headshot", "shot", 0.45
        else:
            label, kind, score = "Elimination", "kill", 0.3
        died = any(t0 - 1 <= d <= t1 + 3 for d in deaths)
        if died:
            score *= 0.8
        moments.append(Moment(max(0.0, t0 - lead), min(duration, t1 + tail), t1, kind, label,
                              min(1.0, score), kills, [e.text for e in cluster][:6]))
        cluster.clear()

    for e in killish:
        if cluster and e.t - cluster[-1].t > 12.0:
            flush()
        cluster.append(e)
    flush()

    # 2) wins: the fight that won it, through the banner
    for e in good:
        if e.kind == "win" and not any(m.kind == "win" and abs(m.peak - e.t) < 30 for m in moments):
            fights = [p for p in audio_peaks if e.t - 20 <= p <= e.t]
            start = max(min(fights) - 4, e.t - 20) if fights else e.t - 10
            moments.append(Moment(max(0.0, start), min(duration, e.t + 5), e.t, "win", "Victory", 1.0, 0, [e.text]))

    # 2b) final killcam / play of the game: the replay that follows the banner
    for e in good:
        if e.kind == "final" and not any(m.kind == "final" and abs(m.peak - e.t) < 30 for m in moments):
            moments.append(Moment(max(0.0, e.t - 1), min(duration, e.t + 11), e.t, "final", "Final Killcam", 0.7,
                                  0, [e.text]))

    # 2c) your bookmarks (Alt+F8): you said it was good — always a clip
    for b in bookmarks or []:
        moments.append(Moment(max(0.0, b - 15), min(duration, b + 3), b, "bookmark", "Bookmark", 0.97, 0,
                              ["Bookmarked"]))

    # 3) audio-only gunfights not covered by any text moment
    for p in audio_peaks:
        if not any(m.start - 2 <= p <= m.end + 2 for m in moments):
            moments.append(Moment(max(0.0, p - lead), min(duration, p + tail), p, "gunfight", "Gunfight", 0.25))

    # merge overlaps, keep the better label
    moments.sort(key=lambda m: m.start)
    merged: list[Moment] = []
    for m in moments:
        both_fights = merged and merged[-1].kind == "gunfight" and m.kind == "gunfight"
        too_long = both_fights and max(merged[-1].end, m.end) - merged[-1].start > 16.0
        if merged and m.start <= merged[-1].end + 0.5 and not too_long:
            a = merged[-1]
            best = a if a.score >= m.score else m
            # a bookmark on top of a detected play: keep the play's name ("Triple kill"), bookmark's priority
            if best.kind == "bookmark":
                other = m if best is a else a
                if other.kind not in ("gunfight", "bookmark"):
                    best = Moment(best.start, best.end, other.peak, other.kind, other.label, best.score, other.kills,
                                  other.texts)
            merged[-1] = Moment(a.start, max(a.end, m.end), best.peak, best.kind, best.label,
                                min(1.0, max(a.score, m.score) + 0.05), max(a.kills, m.kills), a.texts + m.texts)
        else:
            if too_long and m.start < merged[-1].end:          # chained gunfire: split, no overlap
                m = Moment(merged[-1].end, m.end, max(m.peak, merged[-1].end), m.kind, m.label, m.score,
                           m.kills, m.texts)
                if m.end - m.start < 3:
                    continue
            merged.append(m)
    return sorted(merged, key=lambda m: -m.score)


def analyze(path: str, use_text: bool = True, sensitivity: float = 1.0,
            on_progress: Optional[Callable[[float, str], None]] = None,
            should_cancel: Callable[[], bool] = lambda: False, game: str = "",
            bookmarks: Optional[list] = None) -> list[Moment]:
    """Full pipeline with an on-disk cache. Returns moments sorted best-first."""
    bookmarks = sorted(round(float(b), 2) for b in (bookmarks or load_bookmarks(path)))
    cache = os.path.join(engine.CACHE_DIR, f"mom_{engine._cache_key(path, use_text, sensitivity, game, tuple(bookmarks))}.json")
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            return [Moment(**m) for m in json.load(f)]
    prog = on_progress or (lambda f, m: None)
    info = engine.probe(path)
    prog(0.02, "Listening for gunfights…")
    hs = engine.find_highlights(path, max_count=60, before=4, after=2.5, min_gap=6, sensitivity=sensitivity) \
        if info.has_audio else []
    peaks = [h.time for h in hs]
    # where to read the HUD every second: around any gunfire, plus the last 2 minutes (wins)
    windows = None
    if info.has_audio:
        busy = engine.find_highlights(path, max_count=2000, before=0, after=0, min_gap=3, sensitivity=0.45)
        windows = [(b.time - 8, b.time + 6) for b in busy] + [(info.duration - 120, info.duration)]
    events: list[Event] = []
    if use_text and ocr_available():
        prog(0.1, "Reading kill feed and medals…")
        windows = (windows or []) + [(b - 16, b + 4) for b in bookmarks] if windows is not None else None
        events = scan_text(path, on_progress=lambda f: prog(0.1 + 0.85 * f, "Reading kill feed and medals…"),
                           should_cancel=should_cancel, windows=windows, game=game)
    moments = build_moments(events, peaks, info.duration, bookmarks=bookmarks)
    # audio scores lift text moments that also have heavy gunfire
    for m in moments:
        near = [h.score for h in hs if m.start <= h.time <= m.end]
        if near and m.kind != "gunfight":
            m.score = min(1.0, m.score + 0.1 * max(near))
        elif m.kind == "gunfight" and near:
            m.score = 0.15 + 0.3 * max(near)
    moments.sort(key=lambda m: -m.score)
    with open(cache, "w", encoding="utf-8") as f:
        json.dump([asdict(m) for m in moments], f)
    prog(1.0, f"{len(moments)} moments")
    return moments


# ---------------------------------------------------------------- clip export
def export_clip(path: str, start: float, end: float, out: str, encoder: str = "auto") -> str:
    """Save one moment as its own video. Killcam recordings have a keyframe every second, so the clip is
    cut losslessly without re-encoding — instant, like Moments. Other videos get a fast GPU re-encode."""
    try:
        if _keyframe_interval(path) <= 1.25:
            r = engine._run([engine.FFMPEG, "-y", "-v", "error", "-ss", f"{max(0, start):.3f}", "-i", path,
                             "-t", f"{end - start:.3f}", "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
                             "-avoid_negative_ts", "make_zero", "-map_metadata", "0", "-movflags", "+faststart", out])
            if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 1000:
                return out
    except Exception:
        pass
    enc = engine.choose_encoder("h264", True) if encoder == "auto" else encoder
    args = engine._video_codec_args(enc, 19)
    info = engine.probe(path)
    maps = ["-map", "0:v:0"] + [x for i in range(len(info.audio_tracks)) for x in ("-map", f"0:a:{i}")]
    cmd = [engine.FFMPEG, "-y", "-v", "error", "-ss", f"{max(0, start):.3f}", "-i", path, "-t", f"{end - start:.3f}",
           *maps, *args, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-map_metadata", "0",
           "-movflags", "+faststart", out]
    r = engine._run(cmd)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="ignore")[-500:])
    return out


def sidecar_path(video: str) -> str:
    return os.path.splitext(video)[0] + ".killcam.json"


def save_session(video: str, game: str, moments: list[Moment], clips: list[str]):
    data = {"video": os.path.basename(video), "game": game, "moments": [asdict(m) for m in moments],
            "clips": [os.path.basename(c) for c in clips], "version": 1}
    with open(sidecar_path(video), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)


def bookmarks_path(video: str) -> str:
    return os.path.splitext(video)[0] + ".bookmarks.json"


def save_bookmarks(video: str, times: list) -> None:
    if times:
        with open(bookmarks_path(video), "w", encoding="utf-8") as f:
            json.dump(sorted(float(t) for t in times), f)


def load_bookmarks(video: str) -> list:
    try:
        with open(bookmarks_path(video), encoding="utf-8") as f:
            return [float(x) for x in json.load(f)]
    except Exception:
        return []


def load_session(video: str) -> Optional[dict]:
    try:
        with open(sidecar_path(video), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def clip_session(video: str, game: str = "", max_clips: int = 12, min_score: float = 0.2,
                 on_progress: Optional[Callable[[float, str], None]] = None,
                 should_cancel: Callable[[], bool] = lambda: False) -> tuple[list[Moment], list[str]]:
    """Analyse a recording and save its best moments as separate clips next to it."""
    prog = on_progress or (lambda f, m: None)
    moments = analyze(video, on_progress=lambda f, m: prog(0.8 * f, m), should_cancel=should_cancel, game=game)
    # On-screen plays (multi-kills, streaks, wins, headshots, kills) always qualify. Audio-only "gunfights"
    # are a weaker signal (menu music, explosions near you), so only strong ones are clipped.
    plays = [m for m in moments if m.kind != "gunfight" and m.score >= min_score]
    fights = [m for m in moments if m.kind == "gunfight"]
    fights = [m for m in fights if m.score >= 0.4][:2] if plays else \
        [m for m in fights if m.score >= 0.33][:max(3, max_clips // 3)]
    best = sorted(plays + fights, key=lambda m: -m.score)[:max_clips]
    best.sort(key=lambda m: m.start)
    folder = os.path.join(os.path.dirname(video), os.path.splitext(os.path.basename(video))[0] + " - Highlights")
    clips = []
    if best:
        os.makedirs(folder, exist_ok=True)
    for i, m in enumerate(best):
        if should_cancel():
            break
        prog(0.8 + 0.2 * i / max(1, len(best)), f"Clipping {m.label}…")
        name = re.sub(r"[^\w\- ]+", "", f"{i + 1:02d} {m.label}").strip()
        out = os.path.join(folder, f"{name}.mp4")
        try:
            clips.append(export_clip(video, m.start, m.end, out))
        except Exception:
            pass
    save_session(video, game, moments, clips)
    prog(1.0, f"{len(clips)} clips")
    return moments, clips
