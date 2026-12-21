"""Killcam editing engine (v3).

GUI-free core built on FFmpeg, so it can be tested headlessly and mirrored
by the Android port.

  probe() / waveform() / thumbnail()   media analysis + caches
  find_highlights()                    audio burst + gunfire band + optional motion scan
  Clip / Project                       non-destructive edit model (JSON .killcam)
  build_export() / run_export()        one FFmpeg graph: fit, zoom, color, text,
                                       fades, speed, transitions, music ducking,
                                       loudness normalisation, HW encoders
  detect_encoders()                    which GPU/CPU encoders actually work here
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field, asdict, fields
from functools import lru_cache
from typing import Callable, Optional

import numpy as np

IS_WIN = platform.system() == "Windows"
_NO_WINDOW = 0x08000000 if IS_WIN else 0


def _find_tool(name: str) -> str:
    """Prefer an FFmpeg bundled next to the app (bin/), then PATH."""
    exe = name + (".exe" if IS_WIN else "")
    roots = [os.path.dirname(os.path.abspath(sys.executable)),
             os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
             getattr(sys, "_MEIPASS", "")]
    for r in roots:
        for cand in (os.path.join(r, "bin", exe), os.path.join(r, exe)):
            if r and os.path.isfile(cand):
                return cand
    return shutil.which(name) or name


FFMPEG = os.environ.get("KILLCAM_FFMPEG") or _find_tool("ffmpeg")
FFPROBE = os.environ.get("KILLCAM_FFPROBE") or _find_tool("ffprobe")


@lru_cache(maxsize=1)
def ffmpeg_major() -> int:
    try:
        out = subprocess.run([FFMPEG, "-hide_banner", "-version"], capture_output=True, text=True,
                             stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW).stdout
        tok = out.split()[2]                      # "ffmpeg version 8.0-essentials_build ..."
        digits = "".join(ch for ch in tok.split(".")[0] if ch.isdigit())
        return int(digits) if digits else 99      # git builds ("N-12345-g...") are newest
    except Exception:
        return 6


def filter_script_args(path: str) -> list[str]:
    """FFmpeg 7+ reads a graph file with -/filter_complex; 8 removed -filter_complex_script."""
    return ["-/filter_complex", path] if ffmpeg_major() >= 7 else ["-filter_complex_script", path]


def app_data_dir() -> str:
    base = os.environ.get("APPDATA") if IS_WIN else os.path.expanduser("~/.local/share")
    d = os.path.join(base or tempfile.gettempdir(), "Killcam")
    os.makedirs(d, exist_ok=True)
    return d


CACHE_DIR = os.path.join(app_data_dir(), "cache")
os.makedirs(CACHE_DIR, exist_ok=True)


def _run(cmd, **kw):
    # stdin=DEVNULL: a windowed .exe has no console handles; inheriting them crashes subprocess on Windows
    return subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW, **kw)


# ======================================================================= presets
@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    width: int
    height: int
    fit: str                    # pad | blur | crop
    max_seconds: Optional[float] = None


PRESETS = {p.key: p for p in [
    Preset("yt1080", "YouTube 1080p  ·  16:9", 1920, 1080, "pad"),
    Preset("yt1440", "YouTube 1440p  ·  16:9", 2560, 1440, "pad"),
    Preset("yt2160", "YouTube 4K  ·  16:9", 3840, 2160, "pad"),
    Preset("vert_blur", "Shorts / TikTok / Reels  ·  9:16 blurred fill", 1080, 1920, "blur", 180),
    Preset("vert_crop", "Shorts / TikTok / Reels  ·  9:16 center crop", 1080, 1920, "crop", 180),
    Preset("square", "Square  ·  1:1", 1080, 1080, "blur"),
    Preset("x720", "Twitter/X · Discord  ·  720p", 1280, 720, "pad"),
    Preset("vert_1440", "Shorts / TikTok  ·  9:16 1440p (sharpest)", 1440, 2560, "blur", 180),
    Preset("vert_720", "Shorts / TikTok  ·  9:16 720p (small file)", 720, 1280, "blur", 180),
    Preset("ig_feed", "Instagram feed  ·  4:5", 1080, 1350, "blur"),
    Preset("cinema", "Cinematic ultrawide  ·  21:9", 2560, 1080, "crop"),
    Preset("source", "Match source  ·  original size", 0, 0, "pad"),
]}

def preset_size(project) -> tuple[int, int]:
    """Output size; 'source' follows the first clip (even dimensions, capped at 4K)."""
    pre = PRESETS[project.preset]
    if pre.width:
        return pre.width, pre.height
    for c in project.clips:
        try:
            i = probe(c.path)
            k = min(1.0, 3840 / max(i.width, 1), 2160 / max(i.height, 1))
            return max(2, int(i.width * k) // 2 * 2), max(2, int(i.height * k) // 2 * 2)
        except Exception:
            pass
    return 1920, 1080


COLOR_GRADES = {
    "None": "",
    "Vibrant": "eq=saturation=1.35:contrast=1.06",
    "Punchy": "eq=saturation=1.2:contrast=1.15:gamma=0.95,unsharp=5:5:0.6",
    "Cinematic": "curves=preset=medium_contrast,colorbalance=rs=-0.05:bs=0.06:rh=0.06:bh=-0.04,eq=saturation=0.9",
    "Warm": "colorbalance=rs=0.08:gs=0.02:bs=-0.08:rm=0.05:bm=-0.05",
    "Cool": "colorbalance=rs=-0.06:bs=0.08:bm=0.05",
    "Night Vision": "hue=s=0,colorchannelmixer=.2:.5:.1:0:.3:.8:.2:0:.1:.3:.1:0,eq=contrast=1.2",
    "Black & White": "hue=s=0,eq=contrast=1.1",
    "Vintage": "curves=preset=vintage,vignette=PI/5",
}

TEXT_POSITIONS = {
    "Top": ("(w-text_w)/2", "h*0.08"),
    "Center": ("(w-text_w)/2", "(h-text_h)/2"),
    "Lower third": ("w*0.06", "h*0.78-text_h"),
    "Bottom": ("(w-text_w)/2", "h*0.88-text_h"),
}
TEXT_ANIMS = ["None", "Fade", "Pop", "Slide up"]

FONTS = {   # display name -> candidate files (Windows first)
    "Impact": ["impact.ttf"],
    "Bahnschrift": ["bahnschrift.ttf"],
    "Arial Black": ["ariblk.ttf"],
    "Segoe UI Bold": ["segoeuib.ttf"],
    "Arial Bold": ["arialbd.ttf"],
}
_FONT_DIRS = [r"C:\Windows\Fonts", os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Windows\Fonts"),
              "/system/fonts", "/usr/share/fonts/truetype/dejavu", "/Library/Fonts"]
_FALLBACKS = ["DejaVuSans-Bold.ttf", "Roboto-Bold.ttf", "Arial Bold.ttf"]


def font_file(name: str) -> str:
    for fn in FONTS.get(name, []) + FONTS["Arial Bold"] + _FALLBACKS:
        for d in _FONT_DIRS:
            p = os.path.join(d, fn)
            if os.path.exists(p):
                return p
    return ""


# ======================================================================= model
@dataclass
class TextStyle:
    text: str = ""
    font: str = "Impact"
    size: float = 8.0               # % of the frame's short side
    color: str = "#FFFFFF"
    outline: str = "#000000"
    box: bool = False               # translucent box behind text
    position: str = "Bottom"
    anim: str = "Pop"
    start: float = 0.0              # seconds into the clip
    duration: float = 0.0           # 0 = until end of clip


def _smooth(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3 - 2 * u)


@dataclass
class Clip:
    path: str
    start: float
    end: float
    speed: float = 1.0
    volume: float = 1.0             # 0..2
    mute: bool = False
    voice_volume: float = 1.0       # Discord/voice chat track level (Killcam recordings with a Voice chat track)
    fade_in: float = 0.0
    fade_out: float = 0.0
    color: str = "None"
    zoom: float = 1.0               # static punch-in (used when no keyframes)
    zoom_x: float = 0.5
    zoom_y: float = 0.5
    keyframes: list = field(default_factory=list)   # [{"t": local s, "zoom", "x", "y"}], eased
    ramp: dict = field(default_factory=dict)        # {"at": source s, "speed", "hold", "ease"}
    text: TextStyle = field(default_factory=TextStyle)
    label: str = ""

    # ---- speed / ramp
    def segments(self) -> list[tuple[float, float, float]]:
        """Source ranges and their playback speeds (a ramp becomes eased steps)."""
        base = self.speed
        r = self.ramp
        if not r or not (self.start < r.get("at", -1) < self.end):
            return [(self.start, self.end, base)]
        slow = max(0.1, min(float(r.get("speed", 0.35)), 4.0))
        hold = max(0.05, float(r.get("hold", 0.8)))
        ease = max(0.0, float(r.get("ease", 0.4)))
        a = float(r["at"])
        steps = 4 if ease > 0.05 else 0
        pts = []
        h0, h1 = a - hold / 2, a + hold / 2
        for k in range(steps):           # ease in
            s0 = h0 - ease + ease * k / steps
            pts.append((s0, s0 + ease / steps, base * (slow / base) ** ((k + 0.5) / steps)))
        pts.append((h0, h1, slow))
        for k in range(steps):           # ease out
            s0 = h1 + ease * k / steps
            pts.append((s0, s0 + ease / steps, base * (slow / base) ** (1 - (k + 0.5) / steps)))
        segs, cur = [], self.start
        for s0, s1, sp in pts:
            s0, s1 = max(s0, self.start), min(s1, self.end)
            if s1 - s0 < 1 / 120:
                continue
            if s0 > cur + 1 / 120:
                segs.append((cur, s0, base))
            segs.append((max(s0, cur), s1, sp))
            cur = s1
        if self.end - cur > 1 / 120:
            segs.append((cur, self.end, base))
        return segs or [(self.start, self.end, base)]

    @property
    def length(self) -> float:
        return max(0.0, sum((s1 - s0) / sp for s0, s1, sp in self.segments()))

    def src_to_local(self, ts: float) -> float:
        acc = 0.0
        for s0, s1, sp in self.segments():
            if ts <= s1:
                return acc + max(0.0, ts - s0) / sp
            acc += (s1 - s0) / sp
        return acc

    def local_to_src(self, tl: float) -> tuple[float, float]:
        """-> (source time, speed at that point)"""
        acc = 0.0
        segs = self.segments()
        for s0, s1, sp in segs:
            d = (s1 - s0) / sp
            if tl <= acc + d:
                return s0 + (tl - acc) * sp, sp
            acc += d
        return self.end, segs[-1][2]

    # ---- motion
    def zoom_at(self, tl: float) -> tuple[float, float, float]:
        kf = sorted(self.keyframes, key=lambda k: k["t"])
        if not kf:
            return self.zoom, self.zoom_x, self.zoom_y
        if tl <= kf[0]["t"]:
            k = kf[0]; return k["zoom"], k["x"], k["y"]
        for a, b in zip(kf, kf[1:]):
            if tl <= b["t"]:
                s = _smooth((tl - a["t"]) / max(1e-6, b["t"] - a["t"]))
                return tuple(a[q] + (b[q] - a[q]) * s for q in ("zoom", "x", "y"))
        k = kf[-1]; return k["zoom"], k["x"], k["y"]

    def has_motion(self) -> bool:
        return bool(self.keyframes) or self.zoom > 1.001

    def split(self, at: float) -> tuple["Clip", "Clip"]:
        """Split at a source time."""
        if not (self.start < at < self.end):
            raise ValueError("split point must be inside the clip")
        cut = self.src_to_local(at)
        a, b = copy.deepcopy(self), copy.deepcopy(self)
        a.end, a.fade_out = at, 0.0
        b.start, b.fade_in, b.text = at, 0.0, TextStyle()
        if self.keyframes:
            z, x, y = self.zoom_at(cut)
            a.keyframes = [k for k in self.keyframes if k["t"] < cut] + [{"t": cut, "zoom": z, "x": x, "y": y}]
            b.keyframes = [{"t": 0.0, "zoom": z, "x": x, "y": y}] + \
                          [dict(k, t=k["t"] - cut) for k in self.keyframes if k["t"] > cut]
        if self.ramp:
            (b if self.ramp.get("at", 0) >= at else a).ramp = dict(self.ramp)
            (a if self.ramp.get("at", 0) >= at else b).ramp = {}
        return a, b


@dataclass
class Overlay:
    path: str
    start: float = 0.0              # timeline seconds
    end: float = 5.0
    x: float = 0.85                 # centre, fraction of frame
    y: float = 0.15
    scale: float = 0.2              # width as fraction of frame width
    opacity: float = 1.0
    fade: float = 0.3
    src_start: float = 0.0          # for video overlays
    name: str = ""

    @property
    def is_video(self) -> bool:
        return self.path.lower().endswith((".mp4", ".mkv", ".mov", ".webm", ".avi", ".gif"))


CAPTION_STYLES = {   # preset -> overrides
    "Hype": dict(font="Impact", size=7.5, color="#FFFFFF", highlight="#FFE14D", outline="#000000",
                 uppercase=True, words=3, box=False, pop=True),
    "Clean": dict(font="Segoe UI Bold", size=5.0, color="#FFFFFF", highlight="#FFFFFF", outline="#000000",
                  uppercase=False, words=6, box=False, pop=False),
    "Boxed": dict(font="Arial Black", size=5.5, color="#FFFFFF", highlight="#FF4655", outline="#000000",
                  uppercase=True, words=4, box=True, pop=False),
    "Neon": dict(font="Bahnschrift", size=6.5, color="#FFFFFF", highlight="#00F0FF", outline="#7A00FF",
                 uppercase=True, words=3, box=False, pop=True),
}


@dataclass
class CaptionSettings:
    enabled: bool = False
    style: str = "Hype"
    font: str = "Impact"
    size: float = 7.5               # % of frame short side
    color: str = "#FFFFFF"
    highlight: str = "#FFE14D"      # current word
    outline: str = "#000000"
    uppercase: bool = True
    words: int = 3                  # max words per line
    box: bool = False
    pop: bool = True
    position: float = 0.72          # vertical centre, fraction of frame height

    def apply_style(self, name: str):
        self.style = name
        for k, v in CAPTION_STYLES.get(name, {}).items():
            setattr(self, k, v)


@dataclass
class Project:
    clips: list[Clip] = field(default_factory=list)
    transition: str = "fade"
    transition_dur: float = 0.35
    preset: str = "yt1080"
    fps: int = 60
    music_path: str = ""
    music_volume: float = 0.35
    music_start: float = 0.0        # seconds into the song
    music_duck: bool = True         # lower music while the game is loud
    beat_pulse: float = 0.0         # 0 = off, else zoom amount per beat (e.g. 0.05)
    loudness: bool = True           # normalise to -14 LUFS (YouTube/TikTok target)
    encoder: str = "libx264"        # legacy (v1-v3.0); see vcodec/use_gpu
    quality: int = 20
    container: str = "mp4"
    vcodec: str = "h264"
    use_gpu: bool = True
    target_mb: int = 0              # 0 = quality mode; else fit the file under this size
    gif_width: int = 480
    gif_fps: int = 15
    overlays: list[Overlay] = field(default_factory=list)
    captions: CaptionSettings = field(default_factory=CaptionSettings)
    watermark: str = ""             # your gamertag, drawn on every frame
    watermark_pos: str = "Bottom right"
    transcripts: dict = field(default_factory=dict)   # source path -> [[start, end, word], ...]
    version: int = 3

    def transition_length(self) -> float:
        if self.transition == "None" or len(self.clips) < 2:
            return 0.0
        return min(self.transition_dur, min(c.length for c in self.clips) * 0.45)

    def total_length(self) -> float:
        T = self.transition_length()
        return max(0.0, sum(c.length for c in self.clips) - T * max(0, len(self.clips) - 1))

    def export_offsets(self) -> list[float]:
        T, o, out = self.transition_length(), 0.0, []
        for c in self.clips:
            out.append(o); o += c.length - T
        return out

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Project":
        d = dict(d)
        tfields = {f.name for f in fields(TextStyle)}
        cfields = {f.name for f in fields(Clip)}
        clips = []
        for c in d.pop("clips", []):
            c = dict(c)
            t = c.pop("text", {})
            if isinstance(t, str):              # v1 project: text was a plain string
                t = {"text": t, "position": c.pop("text_pos", "bottom").capitalize()}
            c.pop("text_pos", None)
            clip = Clip(**{k: v for k, v in c.items() if k in cfields})
            clip.text = TextStyle(**{k: v for k, v in t.items() if k in tfields})
            clips.append(clip)
        ofields = {f.name for f in fields(Overlay)}
        overlays = [Overlay(**{k: v for k, v in o.items() if k in ofields}) for o in d.pop("overlays", [])]
        capd = d.pop("captions", {}) or {}
        caps = CaptionSettings(**{k: v for k, v in capd.items() if k in {f.name for f in fields(CaptionSettings)}})
        known = {f.name for f in fields(cls)}
        p = cls(**{k: v for k, v in d.items() if k in known})
        if p.preset not in PRESETS:     # v1 keys
            p.preset = {"youtube1080": "yt1080", "youtube1440": "yt1440", "shorts_blur": "vert_blur",
                        "shorts_crop": "vert_crop"}.get(p.preset, "yt1080")
        if p.transition == "none":
            p.transition = "None"
        p.clips, p.overlays, p.captions = clips, overlays, caps
        if "vcodec" not in d:                                  # pre-3.1 projects
            p.vcodec = "hevc" if p.encoder.startswith(("hevc", "libx265")) else "h264"
            p.use_gpu = True
        if p.container not in CONTAINERS:
            p.container = "mp4"
        p.transcripts = dict(p.transcripts or {})
        return p

    def save(self, path: str) -> None:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=1)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: str) -> "Project":
        with open(path, encoding="utf-8") as f:
            return cls.from_dict(json.load(f))

    # ---- captions: map source-anchored words onto the timeline
    def caption_words(self, offsets: Optional[list[float]] = None) -> list[tuple[float, float, str]]:
        offsets = offsets if offsets is not None else self.export_offsets()
        out = []
        for c, off in zip(self.clips, offsets):
            for s, e, w in self.transcripts.get(c.path, []):
                mid = (s + e) / 2
                if c.start <= mid < c.end:
                    ts, te = c.src_to_local(max(s, c.start)), c.src_to_local(min(e, c.end))
                    out.append((off + ts, off + max(te, ts + 0.05), w))
        out.sort()
        return out

    def caption_lines(self, offsets: Optional[list[float]] = None):
        """Group words into short lines -> [(start, end, [(ws, we, word), ...])]"""
        words = self.caption_words(offsets)
        cap = self.captions
        lines, cur = [], []
        for w in words:
            gap = cur and (w[0] - cur[-1][1] > 0.6)
            punct = cur and cur[-1][2].rstrip()[-1:] in ".!?,"
            if cur and (len(cur) >= max(1, cap.words) or gap or punct):
                lines.append(cur); cur = []
            cur.append(w)
        if cur:
            lines.append(cur)
        out = []
        for i, ln in enumerate(lines):
            end = ln[-1][1] + 0.15
            if i + 1 < len(lines):
                end = min(end, lines[i + 1][0][0])
            out.append((ln[0][0], max(end, ln[-1][1]), ln))
        return out


# ======================================================================= analysis
@dataclass
class MediaInfo:
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    vcodec: str = ""
    size_mb: float = 0.0
    audio_tracks: tuple = ()              # titles, e.g. ("Mix", "Game", "Mic") for Killcam recordings

    def track(self, name: str) -> Optional[int]:
        """Index of the audio track with this title (case-insensitive), or None."""
        for i, t in enumerate(self.audio_tracks):
            if t.lower() == name.lower():
                return i
        return None


@lru_cache(maxsize=256)
def probe(path: str) -> MediaInfo:
    r = _run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path])
    if r.returncode != 0:
        raise RuntimeError(f"Can't read video: {r.stderr.decode(errors='ignore').strip()}")
    d = json.loads(r.stdout)
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
    if v is None:
        raise RuntimeError("File has no video stream")
    num, den = (v.get("avg_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den) if float(den) else 30.0
    return MediaInfo(
        duration=float(d["format"].get("duration") or v.get("duration") or 0),
        width=int(v["width"]), height=int(v["height"]), fps=round(fps, 2),
        has_audio=any(s["codec_type"] == "audio" for s in d["streams"]),
        vcodec=v.get("codec_name", ""), size_mb=float(d["format"].get("size", 0)) / 1e6,
        audio_tracks=tuple((s.get("tags", {}).get("title") or s.get("tags", {}).get("handler_name") or "").strip()
                           for s in d["streams"] if s["codec_type"] == "audio"))


@lru_cache(maxsize=256)
def media_duration(path: str) -> float:
    """Duration of any media file (audio-only included)."""
    r = _run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path])
    try:
        return float(r.stdout.decode().strip())
    except ValueError:
        return 0.0


def _cache_key(path: str, *extra) -> str:
    st = os.stat(path)
    raw = f"{os.path.abspath(path)}|{st.st_size}|{st.st_mtime}|{extra}"
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _decode_audio(path: str, sr: int, track: Optional[int] = None) -> np.ndarray:
    m = ["-map", f"0:a:{track}"] if track is not None else []
    r = _run([FFMPEG, "-v", "error", "-i", path, *m, "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"])
    return np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def waveform(path: str, per_second: int = 50) -> np.ndarray:
    """Peak envelope (0..1) at `per_second` points per second, cached on disk."""
    if not probe(path).has_audio:
        return np.zeros(int(probe(path).duration * per_second) + 1, dtype=np.float32)
    f = os.path.join(CACHE_DIR, f"wf_{_cache_key(path, per_second)}.npy")
    if os.path.exists(f):
        return np.load(f)
    sr = 8000
    pcm = np.abs(_decode_audio(path, sr))
    hop = sr // per_second
    n = pcm.size // hop
    peaks = pcm[: n * hop].reshape(n, hop).max(axis=1) if n else np.zeros(1, np.float32)
    peaks = np.sqrt(peaks).astype(np.float32)        # perceptual-ish scaling
    np.save(f, peaks)
    return peaks


def thumbnail(path: str, t: float, width: int = 240) -> str:
    """Cached JPEG thumbnail at time t (rounded to 0.5 s)."""
    t = round(t * 2) / 2
    f = os.path.join(CACHE_DIR, f"th_{_cache_key(path, t, width)}.jpg")
    if not os.path.exists(f):
        _run([FFMPEG, "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
              "-vf", f"scale={width}:-2", "-q:v", "4", f])
    return f


# ======================================================================= highlights
@dataclass
class Highlight:
    time: float
    start: float
    end: float
    score: float           # 0..1
    label: str             # Gunfight / Explosion / Action / Callout


def _moving(x: np.ndarray, n: int) -> np.ndarray:
    n = max(1, min(n, len(x)))
    if n == 1:
        return x.astype(np.float32)
    pad = np.pad(x, (n // 2, n - 1 - n // 2), mode="edge")     # no fake edges at start/end
    return np.convolve(pad, np.ones(n) / n, mode="valid").astype(np.float32)


def _motion_curve(path: str, rate: int = 10) -> Optional[np.ndarray]:
    """Frame-difference energy at `rate` per second (low-res decode)."""
    w, h = 64, 36
    r = _run([FFMPEG, "-v", "error", "-hwaccel", "auto", "-i", path, "-an",
              "-vf", f"fps={rate},scale={w}:{h},format=gray", "-f", "rawvideo", "-"])
    raw = np.frombuffer(r.stdout, dtype=np.uint8)
    n = raw.size // (w * h)
    if n < 3:
        return None
    frames = raw[: n * w * h].reshape(n, h, w).astype(np.int16)
    diff = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))
    return np.concatenate([[0], diff]).astype(np.float32)


def find_highlights(path: str, max_count: int = 10, before: float = 4.0, after: float = 2.5,
                    min_gap: float = 8.0, sensitivity: float = 1.0, use_motion: bool = False,
                    on_progress: Optional[Callable[[float], None]] = None) -> list[Highlight]:
    """Score every 100 ms of the recording and return the best moments.

    Signals (each normalised against a rolling ~30 s background so quiet and
    loud games both work):
      * broadband loudness bursts  - fights, explosions, hype callouts
      * 1.5-4 kHz transient energy - gunfire and hitmarker/kill sounds
      * frame motion (optional)    - flicks, explosions, scene chaos
    """
    info = probe(path)
    if not info.has_audio and not use_motion:
        return []
    rate = 10
    n_win = int(info.duration * rate)
    score = np.zeros(max(n_win, 1), dtype=np.float32)
    gun = np.zeros_like(score)
    loud = np.zeros_like(score)

    if info.has_audio:
        sr = 16000
        pcm = _decode_audio(path, sr, info.track("Game"))       # Killcam recordings: game audio only
        if on_progress:
            on_progress(0.35)
        hop = sr // rate
        n = min(pcm.size // hop, n_win) or pcm.size // hop
        frames = pcm[: n * hop].reshape(n, hop)
        rms_db = 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1) + 1e-10))

        spec = np.abs(np.fft.rfft(frames * np.hanning(hop), axis=1))
        freqs = np.fft.rfftfreq(hop, 1 / sr)
        band = spec[:, (freqs > 1500) & (freqs < 4000)].sum(axis=1) + 1e-6
        band_db = 20 * np.log10(band)
        onset = np.clip(np.diff(band_db, prepend=band_db[0]), 0, None)   # sharp attacks

        def rel(x, short=5, bg=300):
            return np.clip(_moving(x, short) - _moving(x, bg), 0, None)

        loud_s = _moving(rel(rms_db), 20)
        gun_s = _moving(rel(band_db) + 0.5 * _moving(onset, 3), 20)
        m = min(len(score), len(loud_s))
        loud[:m] = loud_s[:m]
        gun[:m] = gun_s[:m]

        def z(x):
            s = x.std()
            return (x - x.mean()) / s if s > 1e-6 else x * 0

        score[:m] = 0.55 * z(loud[:m]) + 0.45 * z(gun[:m])

    if use_motion:
        mc = _motion_curve(path, rate)
        if on_progress:
            on_progress(0.8)
        if mc is not None:
            m = min(len(score), len(mc))
            mz = _moving(np.clip(mc - _moving(mc, 300), 0, None), 15)[:m]
            if mz.std() > 1e-6:
                score[:m] += 0.4 * (mz - mz.mean()) / mz.std()

    thresh = score.mean() + score.std() * (1.0 / max(sensitivity, 0.1))
    order = np.argsort(score)[::-1]
    picked: list[int] = []
    gap = int(min_gap * rate)
    for i in order:
        if score[i] < thresh or len(picked) >= max_count:
            break
        if all(abs(i - p) >= gap for p in picked):
            picked.append(int(i))
    if not picked:
        return []

    top = max(score[picked].max(), 1e-6)
    gmax, lmax = max(gun.max(), 1e-6), max(loud.max(), 1e-6)
    out = []
    for i in sorted(picked):
        t = i / rate
        g, l = gun[i] / gmax, loud[i] / lmax
        if g > 0.55 and g >= l * 0.8:
            label = "Gunfight"
        elif l > 0.75:
            label = "Explosion"
        elif l > 0.4:
            label = "Callout"
        else:
            label = "Action"
        out.append(Highlight(t, max(0.0, t - before), min(info.duration, t + after),
                             float(np.clip(score[i] / top, 0, 1)), label))
    if on_progress:
        on_progress(1.0)
    return out


# ======================================================================= encoders
ENCODERS = {
    "libx264": "H.264  ·  CPU", "h264_nvenc": "H.264  ·  NVIDIA GPU", "h264_amf": "H.264  ·  AMD GPU",
    "h264_qsv": "H.264  ·  Intel Quick Sync",
    "libx265": "H.265  ·  CPU", "hevc_nvenc": "H.265  ·  NVIDIA GPU", "hevc_amf": "H.265  ·  AMD GPU",
    "hevc_qsv": "H.265  ·  Intel Quick Sync",
    "libsvtav1": "AV1  ·  CPU (SVT)", "libaom-av1": "AV1  ·  CPU (AOM, slow)", "av1_nvenc": "AV1  ·  NVIDIA RTX 40+",
    "av1_amf": "AV1  ·  AMD RX 7000+", "av1_qsv": "AV1  ·  Intel Arc",
    "libvpx-vp9": "VP9  ·  CPU", "prores_ks": "ProRes 422 HQ  ·  CPU",
}

VCODECS = {   # key: (label, GPU encoders in preference order, CPU fallbacks)
    "h264": ("H.264 — plays everywhere", ["h264_nvenc", "h264_amf", "h264_qsv"], ["libx264"]),
    "hevc": ("H.265 / HEVC — half the size, same quality", ["hevc_nvenc", "hevc_amf", "hevc_qsv"], ["libx265"]),
    "av1": ("AV1 — smallest files, newest devices", ["av1_nvenc", "av1_amf", "av1_qsv"], ["libsvtav1", "libaom-av1"]),
    "vp9": ("VP9 — web / WebM", [], ["libvpx-vp9"]),
    "prores": ("Apple ProRes 422 HQ — for further editing", [], ["prores_ks"]),
}

CONTAINERS = {  # key: (label, extension, allowed codecs)
    "mp4": ("MP4", "mp4", ["h264", "hevc", "av1"]),
    "mov": ("QuickTime MOV", "mov", ["h264", "hevc", "prores"]),
    "mkv": ("Matroska MKV", "mkv", ["h264", "hevc", "av1", "vp9"]),
    "webm": ("WebM", "webm", ["vp9", "av1"]),
    "gif": ("Animated GIF", "gif", []),
}

TARGET_SIZES = {0: "Best quality (no limit)", 10: "Discord · under 10 MB", 25: "Discord Nitro Basic · 25 MB",
                50: "50 MB", 100: "100 MB", 500: "Discord Nitro · 500 MB"}


@lru_cache(maxsize=1)
def detect_encoders() -> list[str]:
    """Encoders that are compiled in AND actually initialise on this machine."""
    r = _run([FFMPEG, "-hide_banner", "-encoders"])
    listed = r.stdout.decode(errors="ignore")
    ok = []
    for enc in ENCODERS:
        if f" {enc} " not in listed:
            continue
        if enc.startswith(("lib", "prores")):
            ok.append(enc)
            continue
        t = _run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=s=256x256:d=0.1", "-frames:v", "2",
                  "-c:v", enc, "-f", "null", "-"], timeout=20)
        if t.returncode == 0:
            ok.append(enc)
    return ok


HW_ACCEL = [True]          # Settings → Performance → Hardware acceleration


def gpu_name() -> str:
    """Friendly name of the GPU encoder family available here, or ''."""
    avail = detect_encoders()
    for e, n in (("h264_nvenc", "NVIDIA NVENC"), ("h264_amf", "AMD AMF"), ("h264_qsv", "Intel Quick Sync")):
        if e in avail:
            return n
    return ""


def choose_encoder(vcodec: str, use_gpu: bool = True) -> str:
    use_gpu = use_gpu and HW_ACCEL[0]
    avail = detect_encoders()
    label, gpus, cpus = VCODECS.get(vcodec, VCODECS["h264"])
    for e in (gpus if use_gpu else []) + cpus:
        if e in avail:
            return e
    return "libx264"


def available_codecs() -> list[str]:
    avail = set(detect_encoders())
    return [k for k, (_, g, c) in VCODECS.items() if avail & set(g + c)]


def _video_codec_args(enc: str, q: int, kbps: int = 0) -> list[str]:
    """q: 16 (max) .. 26 (small). kbps > 0 = target bitrate mode."""
    br = ["-b:v", f"{kbps}k", "-maxrate", f"{int(kbps * 1.25)}k", "-bufsize", f"{kbps * 2}k"] if kbps else []
    if enc == "libx264":
        return ["-c:v", enc, "-preset", "medium", "-profile:v", "high"] + (br or ["-crf", str(q)])
    if enc == "libx265":
        return ["-c:v", enc, "-preset", "medium", "-tag:v", "hvc1"] + (br or ["-crf", str(q + 2)])
    if enc.endswith("nvenc"):
        a = ["-c:v", enc, "-preset", "p5", "-tune", "hq"] +             (["-rc", "vbr"] + br if kbps else ["-rc", "vbr", "-cq", str(q + 1 if enc.startswith("h") else q + 3), "-b:v", "0"])
        return a + (["-tag:v", "hvc1"] if enc.startswith("hevc") else [])
    if enc.endswith("amf"):
        a = ["-c:v", enc, "-quality", "quality"] +             (["-rc", "vbr_peak"] + br if kbps else ["-rc", "cqp", "-qp_i", str(q), "-qp_p", str(q + 2)])
        return a + (["-tag:v", "hvc1"] if enc.startswith("hevc") else [])
    if enc.endswith("qsv"):
        return ["-c:v", enc, "-preset", "slower"] + (br or ["-global_quality", str(q + 2)]) +                (["-tag:v", "hvc1"] if enc.startswith("hevc") else [])
    if enc == "libsvtav1":
        return ["-c:v", enc, "-preset", "8"] + (br or ["-crf", str(q + 12)])
    if enc == "libaom-av1":
        return ["-c:v", enc, "-cpu-used", "6", "-row-mt", "1"] + (br or ["-crf", str(q + 12), "-b:v", "0"])
    if enc == "libvpx-vp9":
        return ["-c:v", enc, "-deadline", "good", "-cpu-used", "3", "-row-mt", "1"] + (br or ["-crf", str(q + 12), "-b:v", "0"])
    if enc == "prores_ks":
        return ["-c:v", enc, "-profile:v", "3", "-vendor", "apl0"]
    return ["-c:v", "libx264", "-crf", str(q)]


# ======================================================================= export
def _esc_path(p: str) -> str:
    p = os.path.abspath(p).replace("\\", "/")
    return p.replace(":", r"\:").replace("'", r"\'")


def _strip_emoji(s: str) -> str:
    return "".join(ch for ch in s if ord(ch) <= 0xFFFF and not 0xFE00 <= ord(ch) <= 0xFE0F
                   and not 0x2600 <= ord(ch) <= 0x27BF and not 0xD800 <= ord(ch) <= 0xDFFF).strip()


def _hex(c: str, alpha: float = 1.0) -> str:
    c = c.lstrip("#")
    return f"0x{c[:6].upper()}@{alpha:.2f}"


def _atempo_chain(speed: float) -> str:
    parts, s = [], speed
    while s > 2.0:
        parts.append("atempo=2.0"); s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5"); s /= 0.5
    parts.append(f"atempo={s:.4f}")
    return ",".join(parts)


def _text_filter(ts: TextStyle, clip_len: float, W: int, H: int, textfile: str) -> str:
    size = max(10, int(min(W, H) * ts.size / 100))
    x, y = TEXT_POSITIONS.get(ts.position, TEXT_POSITIONS["Bottom"])
    t0 = max(0.0, ts.start)
    t1 = clip_len if ts.duration <= 0 else min(clip_len, t0 + ts.duration)
    rt = f"(t-{t0:.3f})"           # time since text appeared
    fs: str = str(size)
    alpha = "1"
    if ts.anim == "Fade":
        alpha = f"min(1,{rt}/0.3)*min(1,({t1:.3f}-t)/0.3)"
    elif ts.anim == "Pop":
        fs = f"'{size}*if(lt({rt},0.12),0.4+{rt}/0.12*0.75,if(lt({rt},0.22),1.15-({rt}-0.12)/0.1*0.15,1))'"
        alpha = f"min(1,{rt}/0.08)*min(1,({t1:.3f}-t)/0.2)"
    elif ts.anim == "Slide up":
        y = f"({y})+h*0.06*max(0,1-{rt}/0.35)"
        alpha = f"min(1,{rt}/0.25)*min(1,({t1:.3f}-t)/0.25)"
    font = font_file(ts.font)
    parts = [f"drawtext=textfile='{_esc_path(textfile)}'", f"fontsize={fs}",
             f"fontcolor={_hex(ts.color)}", f"borderw={max(2, size // 12)}",
             f"bordercolor={_hex(ts.outline, 0.9)}", "shadowx=4", "shadowy=4",
             "shadowcolor=black@0.45", f"x='{x}'", f"y='{y}'",
             f"alpha='max(0,{alpha})'", f"enable='between(t,{t0:.3f},{t1:.3f})'"]
    if font:
        parts.insert(1, f"fontfile='{_esc_path(font)}'")
    if ts.box:
        parts += ["box=1", "boxcolor=black@0.55", f"boxborderw={size // 3}"]
    return ":".join(parts)


@dataclass
class ExportPlan:
    cmd: list[str]
    duration: float
    tempdir: str


def _kf_expr(kf: list[dict], key: str) -> str:
    """Piecewise smooth-step expression of t for one keyframed value."""
    kf = sorted(kf, key=lambda k: k["t"])
    E = f"{kf[-1][key]:.4f}"
    for a, b in reversed(list(zip(kf, kf[1:]))):
        dt = max(1e-3, b["t"] - a["t"])
        u = f"min(1,max(0,(t-{a['t']:.3f})/{dt:.3f}))"
        E = f"if(lt(t,{b['t']:.3f}),{a[key]:.4f}+({b[key] - a[key]:.4f})*{u}*{u}*(3-2*{u}),{E})"
    return f"if(lt(t,{kf[0]['t']:.3f}),{kf[0][key]:.4f},{E})"


def _fit_chain(v: str, i: int, pre: Preset, W: int, H: int, graph: list[str]):
    if pre.fit == "pad":
        graph.append(v + f",scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,"
                         f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1[base{i}]")
    elif pre.fit == "crop":
        graph.append(v + f",scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
                         f"crop={W}:{H},setsar=1[base{i}]")
    else:   # blurred fill, blur at quarter size for speed
        graph.append(v + f",split[s{i}a][s{i}b]")
        graph.append(f"[s{i}a]scale={W//4}:{H//4}:force_original_aspect_ratio=increase,"
                     f"crop={W//4}:{H//4},boxblur=10:2,eq=brightness=-0.1:saturation=1.2,scale={W}:{H}[bg{i}]")
        graph.append(f"[s{i}b]scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos[fg{i}]")
        graph.append(f"[bg{i}][fg{i}]overlay=(W-w)/2:(H-h)/2,setsar=1[base{i}]")


def build_export(project: Project, out_path: str) -> ExportPlan:
    if not project.clips:
        raise ValueError("The timeline is empty")
    pre = PRESETS[project.preset]
    (W, H), FPS = preset_size(project), project.fps
    tmp = tempfile.mkdtemp(prefix="killcam_")
    n = len(project.clips)
    T = project.transition_length()
    total = project.total_length()

    cmd = [FFMPEG, "-y", "-hide_banner", "-nostdin"]
    graph: list[str] = []
    for c in project.clips:
        cmd += ["-ss", f"{c.start:.3f}", "-t", f"{c.end - c.start:.3f}", "-i", c.path]

    for i, c in enumerate(project.clips):
        info = probe(c.path)
        L = c.length
        segs = c.segments()
        # ---- video: speed / ramp
        if len(segs) == 1:
            v = f"[{i}:v]setpts=(PTS-STARTPTS)/{segs[0][2]:.4f},fps={FPS}"
        else:
            m = len(segs)
            graph.append(f"[{i}:v]split={m}" + "".join(f"[vs{i}_{k}]" for k in range(m)))
            for k, (s0, s1, sp) in enumerate(segs):
                graph.append(f"[vs{i}_{k}]trim=start={s0 - c.start:.4f}:end={s1 - c.start:.4f},"
                             f"setpts=(PTS-STARTPTS)/{sp:.4f}[vt{i}_{k}]")
            graph.append("".join(f"[vt{i}_{k}]" for k in range(m)) + f"concat=n={m}:v=1:a=0[vr{i}]")
            v = f"[vr{i}]fps={FPS}"
        # ---- motion
        sw, sh = info.width // 2 * 2, info.height // 2 * 2
        if c.keyframes:
            Z, X, Y = (_kf_expr(c.keyframes, k) for k in ("zoom", "x", "y"))
            v += (f",scale=w='2*trunc(iw*max(1,{Z})/2)':h='2*trunc(ih*max(1,{Z})/2)':eval=frame:flags=bicubic,"
                  f"crop=w={sw}:h={sh}:x='(iw-{sw})*({X})':y='(ih-{sh})*({Y})'")
        elif c.zoom > 1.001:
            z = min(c.zoom, 3.0)
            v += (f",crop=iw/{z:.3f}:ih/{z:.3f}:"
                  f"(iw-iw/{z:.3f})*{c.zoom_x:.3f}:(ih-ih/{z:.3f})*{c.zoom_y:.3f}")
        if COLOR_GRADES.get(c.color):
            v += "," + COLOR_GRADES[c.color]
        _fit_chain(v, i, pre, W, H, graph)

        chain = []
        txt = _strip_emoji(c.text.text)
        if txt:
            tf = os.path.join(tmp, f"text{i}.txt")
            with open(tf, "w", encoding="utf-8") as f:
                f.write(txt)
            chain.append(_text_filter(c.text, L, W, H, tf))
        if c.fade_in > 0:
            chain.append(f"fade=t=in:st=0:d={min(c.fade_in, L / 2):.3f}")
        if c.fade_out > 0:
            d = min(c.fade_out, L / 2)
            chain.append(f"fade=t=out:st={L - d:.3f}:d={d:.3f}")
        chain.append("format=yuv420p")
        graph.append(f"[base{i}]" + ",".join(chain) + f"[v{i}]")

        # ---- audio
        if info.has_audio and not c.mute:
            pre_a = f"[{i}:a]asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo"
            vt = info.track("Voice chat")
            if vt is not None and abs(c.voice_volume - 1.0) > 1e-3:
                # rebuild the mix from the separate tracks with voice chat at its own level
                parts = [(k, t) for k, t in enumerate(info.audio_tracks) if t and t != "Mix"]
                ins = []
                for k, t in parts:
                    lvl = c.voice_volume if t == "Voice chat" else 1.0
                    if lvl <= 1e-3:
                        continue
                    graph.append(f"[{i}:a:{k}]asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,"
                                 f"volume={lvl:.3f}[vm{i}_{k}]")
                    ins.append(f"[vm{i}_{k}]")
                if ins:
                    graph.append("".join(ins) + f"amix=inputs={len(ins)}:duration=first:normalize=0[vmix{i}]")
                    pre_a = f"[vmix{i}]anull"
            if len(segs) == 1:
                a = pre_a + ("," + _atempo_chain(segs[0][2]) if abs(segs[0][2] - 1) > 1e-3 else "")
            else:
                m = len(segs)
                graph.append(pre_a + f",asplit={m}" + "".join(f"[as{i}_{k}]" for k in range(m)))
                for k, (s0, s1, sp) in enumerate(segs):
                    graph.append(f"[as{i}_{k}]atrim=start={s0 - c.start:.4f}:end={s1 - c.start:.4f},"
                                 f"asetpts=PTS-STARTPTS,{_atempo_chain(sp)}[at{i}_{k}]")
                graph.append("".join(f"[at{i}_{k}]" for k in range(m)) + f"concat=n={m}:v=0:a=1[ar{i}]")
                a = f"[ar{i}]anull"
            if abs(c.volume - 1.0) > 1e-3:
                a += f",volume={c.volume:.3f}"
            if c.fade_in > 0:
                a += f",afade=t=in:st=0:d={min(c.fade_in, L / 2):.3f}"
            if c.fade_out > 0:
                d = min(c.fade_out, L / 2)
                a += f",afade=t=out:st={L - d:.3f}:d={d:.3f}"
        else:
            a = f"anullsrc=r=48000:cl=stereo,atrim=0:{L:.3f}"
        graph.append(a + f",apad=whole_dur={L:.3f},atrim=0:{L:.3f},asetpts=PTS-STARTPTS[a{i}]")

    # ---- join clips
    if T > 0:
        vprev, aprev, offset = "v0", "a0", 0.0
        tr = project.transition.lower()
        for i in range(1, n):
            offset += project.clips[i - 1].length - T
            vo, ao = (f"vx{i}", f"ax{i}") if i < n - 1 else ("vcat", "game")
            graph.append(f"[{vprev}][v{i}]xfade=transition={tr}:duration={T:.3f}:offset={offset:.3f}[{vo}]")
            graph.append(f"[{aprev}][a{i}]acrossfade=d={T:.3f}[{ao}]")
            vprev, aprev = vo, ao
    elif n > 1:
        graph.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vcat][game]")
    else:
        graph.append("[v0]null[vcat]"); graph.append("[a0]anull[game]")
    vcur = "vcat"
    next_in = n

    # ---- beat pulse (zoom bump on every beat of the music)
    from . import beats as _beats
    pp = _beats.pulse_params(project) if project.music_path else None
    if pp:
        ph, per = pp
        A, D = min(project.beat_pulse, 0.2), min(0.2, per * 0.45)
        Z = f"(1+{A:.3f}*pow(max(0,1-mod(t-{ph:.3f}+{per * 1000:.3f},{per:.4f})/{D:.3f}),2))"
        graph.append(f"[{vcur}]scale=w='2*trunc({W}*{Z}/2)':h='2*trunc({H}*{Z}/2)':eval=frame:flags=bicubic,"
                     f"crop={W}:{H}:(iw-{W})/2:(ih-{H})/2,setsar=1[vpulse]")
        vcur = "vpulse"

    # ---- music input (index reserved before overlays)
    music_in = None
    if project.music_path:
        music_in = next_in; next_in += 1
        if project.music_start > 0:
            cmd += ["-ss", f"{project.music_start:.3f}"]
        cmd += ["-stream_loop", "-1", "-i", project.music_path]

    # ---- overlays (logos, stickers, picture-in-picture)
    for j, o in enumerate(project.overlays):
        if not os.path.exists(o.path) or o.end <= o.start:
            continue
        dur = min(o.end, total) - o.start
        if dur <= 0:
            continue
        if o.is_video:
            cmd += ["-ss", f"{o.src_start:.3f}", "-t", f"{dur:.3f}", "-i", o.path]
        else:
            cmd += ["-loop", "1", "-t", f"{dur:.3f}", "-i", o.path]
        k = next_in; next_in += 1
        ow = max(2, int(W * o.scale) // 2 * 2)
        f = (f"[{k}:v]fps={FPS},format=rgba,scale=w={ow}:h=-2,colorchannelmixer=aa={o.opacity:.3f},"
             f"setpts=PTS-STARTPTS+{o.start:.3f}/TB")
        if o.fade > 0:
            f += (f",fade=t=in:st={o.start:.3f}:d={o.fade:.3f}:alpha=1"
                  f",fade=t=out:st={max(o.start, o.start + dur - o.fade):.3f}:d={o.fade:.3f}:alpha=1")
        graph.append(f + f"[ovs{j}]")
        graph.append(f"[{vcur}][ovs{j}]overlay=x='{W * o.x:.1f}-w/2':y='{H * o.y:.1f}-h/2':"
                     f"enable='between(t,{o.start:.3f},{o.start + dur:.3f})':eof_action=pass[ovl{j}]")
        vcur = f"ovl{j}"

    # ---- branding watermark
    if project.watermark.strip():
        wf = os.path.join(tmp, "watermark.txt")
        with open(wf, "w", encoding="utf-8") as f:
            f.write(project.watermark.strip())
        sz = max(12, int(min(W, H) * 0.034))
        m = int(min(W, H) * 0.035)
        pos = {"Bottom right": (f"w-tw-{m}", f"h-th-{m}"), "Bottom left": (f"{m}", f"h-th-{m}"),
               "Top right": (f"w-tw-{m}", f"{m}"), "Top left": (f"{m}", f"{m}")}.get(project.watermark_pos,
                                                                                    (f"w-tw-{m}", f"h-th-{m}"))
        font = font_file("Segoe UI Bold") or font_file("Arial")
        graph.append(f"[{vcur}]drawtext=textfile='{_esc_path(wf)}'" + (f":fontfile='{_esc_path(font)}'" if font else "")
                     + f":fontsize={sz}:fontcolor=white@0.8:borderw={max(1, sz // 14)}:bordercolor=black@0.6"
                     f":x='{pos[0]}':y='{pos[1]}'[vwm]")
        vcur = "vwm"

    # ---- captions
    if project.captions.enabled and project.transcripts:
        from . import captions as _cap
        ass = _cap.build_ass(project, W, H)
        if "Dialogue:" in ass:
            af = os.path.join(tmp, "captions.ass")
            with open(af, "w", encoding="utf-8") as f:
                f.write(ass)
            fd = r"C:\Windows\Fonts" if IS_WIN else ""
            opt = f":fontsdir='{_esc_path(fd)}'" if fd and os.path.isdir(fd) else ""
            graph.append(f"[{vcur}]ass=filename='{_esc_path(af)}'{opt}[vcap]")
            vcur = "vcap"
    graph.append(f"[{vcur}]null[vout]")

    # ---- audio mix
    if music_in is not None:
        mus = (f"[{music_in}:a]aresample=48000,aformat=channel_layouts=stereo,"
               f"volume={project.music_volume:.2f},atrim=0:{total:.3f},asetpts=PTS-STARTPTS,"
               f"afade=t=in:d=0.5,afade=t=out:st={max(0, total - 2.5):.3f}:d=2.5")
        if project.music_duck:
            graph.append("[game]asplit[g1][gsc]")
            graph.append(mus + "[mraw]")
            graph.append("[mraw][gsc]sidechaincompress=threshold=0.04:ratio=6:attack=15:release=400[mus]")
            graph.append("[g1][mus]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[amix]")
        else:
            graph.append(mus + "[mus]")
            graph.append("[game][mus]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[amix]")
    else:
        graph.append("[game]anull[amix]")
    if project.loudness:
        graph.append("[amix]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]")
    else:
        graph.append("[amix]alimiter=limit=0.95[aout]")

    cont = project.container if project.container in CONTAINERS else "mp4"
    if cont == "gif":                                   # palette-optimised GIF, no audio
        gw = max(64, int(project.gif_width) // 2 * 2)
        graph.append(f"[vout]fps={project.gif_fps},scale={gw}:-2:flags=lanczos,split[g1][g2];"
                     f"[g1]palettegen=stats_mode=diff:max_colors=200[pal];"
                     f"[g2][pal]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle[vgif]")
        graph.append("[aout]anullsink")
    script = os.path.join(tmp, "graph.txt")
    with open(script, "w", encoding="utf-8") as f:
        f.write(";\n".join(graph))
    if cont == "gif":
        cmd += [*filter_script_args(script), "-map", "[vgif]", "-loop", "0", "-t", f"{total:.3f}",
                "-progress", "pipe:1", "-nostats", "-f", "gif", out_path]
        return ExportPlan(cmd, total, tmp)
    vcodec = project.vcodec if project.vcodec in CONTAINERS[cont][2] else CONTAINERS[cont][2][0]
    enc = choose_encoder(vcodec, project.use_gpu)
    audio_k = 128 if project.target_mb else 256
    kbps = 0
    if project.target_mb and total > 0:
        kbps = max(120, int(project.target_mb * 8192 * 0.94 / total) - audio_k)
    if cont == "webm":
        acodec = ["-c:a", "libopus", "-b:a", f"{audio_k}k"]
    elif vcodec == "prores":
        acodec = ["-c:a", "pcm_s16le"]
    else:
        acodec = ["-c:a", "aac", "-b:a", f"{audio_k}k"]
    pix = ["-pix_fmt", "yuv422p10le"] if enc == "prores_ks" else ["-pix_fmt", "yuv420p"]
    cmd += [*filter_script_args(script), "-map", "[vout]", "-map", "[aout]",
            *_video_codec_args(enc, project.quality, kbps), *pix, "-r", str(FPS), "-g", str(FPS * 2),
            *acodec, "-ar", "48000"]
    if cont in ("mp4", "mov"):
        cmd += ["-movflags", "+faststart"]
    cmd += ["-t", f"{total:.3f}", "-progress", "pipe:1", "-nostats", out_path]
    return ExportPlan(cmd, total, tmp)


def output_ext(project) -> str:
    return CONTAINERS.get(project.container, CONTAINERS["mp4"])[1]


def run_export(project: Project, out_path: str,
               on_progress: Optional[Callable[[float, float], None]] = None,
               should_cancel: Optional[Callable[[], bool]] = None) -> None:
    """on_progress(fraction, eta_seconds)."""
    plan = build_export(project, out_path)
    t_start = time.time()
    try:
        proc = subprocess.Popen(plan.cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                creationflags=_NO_WINDOW)
        err: list[str] = []
        th = threading.Thread(target=lambda: err.extend(proc.stderr), daemon=True)
        th.start()
        for line in proc.stdout:
            if should_cancel and should_cancel():
                proc.kill(); proc.wait()
                try:
                    os.remove(out_path)
                except OSError:
                    pass
                raise RuntimeError("Export cancelled")
            if line.startswith("out_time_us=") and on_progress and plan.duration > 0:
                try:
                    frac = min(1.0, int(line.split("=")[1]) / 1e6 / plan.duration)
                except ValueError:
                    continue
                el = time.time() - t_start
                eta = el / frac - el if frac > 0.02 else -1
                on_progress(frac, eta)
        proc.wait(); th.join(timeout=2)
        if proc.returncode != 0:
            raise RuntimeError("FFmpeg failed:\n" + "".join(err[-25:]))
        if on_progress:
            on_progress(1.0, 0)
    finally:
        shutil.rmtree(plan.tempdir, ignore_errors=True)


def export_clips_separately(project: Project, folder: str, base: str = "highlight",
                            on_progress: Optional[Callable[[float, float], None]] = None,
                            should_cancel: Optional[Callable[[], bool]] = None) -> list[str]:
    """Export every timeline clip as its own video (one per highlight)."""
    outs, n = [], len(project.clips)
    for i, c in enumerate(project.clips):
        single = copy.deepcopy(project)
        single.clips = [copy.deepcopy(c)]
        single.overlays = []
        out = os.path.join(folder, f"{base}_{i + 1:02d}{'_' + c.label.lower() if c.label else ''}.{output_ext(project)}")
        run_export(single, out,
                   (lambda f, e, i=i: on_progress((i + f) / n, -1)) if on_progress else None,
                   should_cancel)
        outs.append(out)
    return outs


# ============================================================ preview proxies
# Editing 1440p/4K, HEVC/AV1 or very high-bitrate recordings directly makes the preview stutter.
# Like Premiere/Resolve, Killcam plays a light 720p H.264 copy (keyframe every 0.25 s for instant
# scrubbing) in the monitors, while exports always use the full-quality original.
PROXY_DIR = os.path.join(CACHE_DIR, "proxies")


def needs_proxy(info: "MediaInfo", mode: str = "auto") -> bool:
    if mode == "off" or not info.width:
        return False
    if mode == "always":
        return True
    mbps = info.size_mb * 8 / max(info.duration, 0.1)
    return (info.height > 1100 or info.fps > 61 or info.vcodec not in ("h264",) or mbps > 45)


def proxy_path(path: str) -> str:
    return os.path.join(PROXY_DIR, f"{_cache_key(path, 'proxy2')}.mp4")


def preview_path(path: str) -> str:
    """What the monitors should play: the proxy when it's ready, else the original."""
    p = proxy_path(path)
    return p if os.path.exists(p) else path


def make_proxy(path: str, on_progress: Optional[Callable[[float], None]] = None,
               should_cancel: Callable[[], bool] = lambda: False) -> str:
    out = proxy_path(path)
    if os.path.exists(out):
        return out
    os.makedirs(PROXY_DIR, exist_ok=True)
    info = probe(path)
    fps = min(60, round(info.fps) or 30)
    enc = choose_encoder("h264", True)
    venc = {"libx264": ["-c:v", "libx264", "-preset", "veryfast", "-tune", "fastdecode", "-crf", "23"]}.get(
        enc, ["-c:v", enc, "-preset", "p2", "-rc", "vbr", "-cq", "24", "-b:v", "0"] if enc.endswith("nvenc")
        else _video_codec_args(enc, 24))
    tmp = out + ".part.mp4"
    cmd = [FFMPEG, "-y", "-v", "error", "-hwaccel", "auto", "-i", path, "-map", "0:v:0", "-map", "0:a:0?",
           "-vf", f"scale=-2:'min(720,ih)':flags=bilinear,fps={fps},format=yuv420p", *venc,
           "-g", str(max(1, fps // 4)), "-bf", "0", "-c:a", "aac", "-b:a", "160k",
           "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", tmp]
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, creationflags=_NO_WINDOW)
    for line in p.stdout:
        if should_cancel():
            p.kill(); break
        if line.startswith("out_time_us=") and on_progress:
            try:
                on_progress(min(1.0, int(line.split("=")[1]) / 1e6 / max(info.duration, 0.1)))
            except ValueError:
                pass
    err = p.stderr.read()
    if p.wait() != 0 or should_cancel():
        try:
            os.remove(tmp)
        except OSError:
            pass
        if should_cancel():
            raise RuntimeError("Cancelled")
        raise RuntimeError(err[-400:])
    os.replace(tmp, out)
    return out


def make_card(title: str, subtitle: str, W: int, H: int, seconds: float = 2.0, accent: str = "#FF4655") -> str:
    """Branded intro/outro card (cached): dark background, big title, accent bar, subtitle, soft fade."""
    import hashlib
    key = hashlib.sha1(repr((title, subtitle, W, H, seconds, accent, 2)).encode()).hexdigest()[:16]
    out = os.path.join(CACHE_DIR, f"card_{key}.mp4")
    if os.path.exists(out):
        return out
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="kccard_")
    tf, sf = os.path.join(tmp, "t.txt"), os.path.join(tmp, "s.txt")
    with open(tf, "w", encoding="utf-8") as f:
        f.write(title)
    with open(sf, "w", encoding="utf-8") as f:
        f.write(subtitle)
    font = font_file("Impact") or font_file("Arial")
    ff = f":fontfile='{_esc_path(font)}'" if font else ""
    big, small = int(min(W, H) * 0.11), int(min(W, H) * 0.04)
    bar_w = int(W * 0.18)
    a = _hex(accent)
    vf = (f"drawbox=x=(iw-{bar_w})/2:y=ih/2+{big // 2 + 10}:w='{bar_w}*min(1,t/0.4)':h={max(4, H // 140)}:color={a}:t=fill,"
          f"drawtext=textfile='{_esc_path(tf)}'{ff}:fontsize={big}:fontcolor=white:x=(w-tw)/2:y=h/2-th/2-{big // 4}"
          f":alpha='min(1,t/0.3)',"
          f"drawtext=textfile='{_esc_path(sf)}'{ff}:fontsize={small}:fontcolor=white@0.75:x=(w-tw)/2"
          f":y=h/2+{big // 2 + 30}:alpha='min(1,max(0,(t-0.25)/0.3))',"
          f"fade=t=in:st=0:d=0.25,fade=t=out:st={seconds - 0.3:.2f}:d=0.3,format=yuv420p")
    r = _run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c=0x0B0C10:s={W}x{H}:r=60:d={seconds}",
              "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo", "-t", f"{seconds}", "-vf", vf,
              "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", "-shortest", out])
    shutil.rmtree(tmp, ignore_errors=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="ignore")[-300:])
    return out
