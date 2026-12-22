"""Gameplay recorder with Instant Replay.

Windows: video via FFmpeg Desktop Duplication (ddagrab, the same API OBS uses; gdigrab fallback)
with GPU encoding; game audio via WASAPI loopback and the mic via WASAPI (PyAudioWPatch).
Elsewhere (and in tests) a synthetic "test" backend stands in for screen and audio.

Audio and video are captured separately and lined up by wall-clock timestamps:
  * video start time = wall time when FFmpeg reports output time t  minus  t
  * audio frame index = (wall time - audio start) * sample rate  (silence gaps are zero-filled,
    because WASAPI loopback delivers nothing while no sound is playing)
Recordings get up to three audio tracks: Mix (what viewers hear), Game, Mic — the editor uses
Mix, captions use Mic, highlight detection uses Game.
"""
from __future__ import annotations

import csv
import glob
import collections
import ctypes
import functools
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from collections import deque
from dataclasses import dataclass, asdict, field
from datetime import datetime
from typing import Callable, Optional

import numpy as np

from . import engine

SEG = 2  # replay segment length (s)


@dataclass
class RecConfig:
    monitor: int = 0
    fps: int = 60
    resolution: str = "Native"            # Native | 1440p | 1080p | 720p
    encoder: str = "auto"
    quality: int = 21                     # lower = better
    cursor: bool = False
    game_audio: bool = True
    mic: bool = False
    mic_gain: float = 1.0
    mic_denoise: bool = True              # noise suppression on the mic track
    voice_chat: bool = True               # Discord (and other voice apps) on their own track
    voice_apps: str = "discord.exe"       # comma-separated process names for the voice track
    replay_seconds: int = 60
    folder: str = ""
    container: str = "mp4"                # mp4 | mkv
    sync_offset: float = 0.0              # + delays audio (s)
    hotkey_record: str = "Alt+F9"
    hotkey_replay: str = "Alt+F10"
    hotkey_bookmark: str = "Alt+F8"       # mark a moment while recording (always becomes a clip)
    auto_highlights: bool = True
    capture_mode: str = "game"            # game (follow the running game) | display
    auto_record: bool = False             # record full game sessions automatically
    auto_replay: bool = True              # arm Instant Replay while a game runs
    auto_clip: bool = True                # after a session: find best moments and save them as clips
    keep_session: bool = True             # keep the full session video after clipping
    max_clips: int = 12
    any_fullscreen: bool = True           # treat unknown fullscreen apps as games
    custom_games: dict = field(default_factory=dict)   # exe -> name
    profiles: dict = field(default_factory=dict)       # game name -> {"fps", "resolution", "quality"}
    show_badge: bool = True               # on-screen REC indicator (never recorded)
    live_preview: bool = True             # live thumbnail of what's being captured

    def out_folder(self, game: str = "") -> str:
        f = self.folder or os.path.join(os.path.expanduser("~"), "Videos", "Killcam")
        if game:
            from .games import safe_name
            f = os.path.join(f, safe_name(game))
        os.makedirs(f, exist_ok=True)
        return f


# ============================================================ audio
class AudioTrack:
    """Thread-safe capture buffer: ring for Instant Replay + optional WAV file for recordings."""

    def __init__(self, name: str, sr: int, ring_seconds: float):
        self.name, self.sr = name, sr
        self.lock = threading.Lock()
        self.ring: deque = deque()
        self.ring_frames = 0
        self.ring_max = int((ring_seconds + 15) * sr)
        self.t0: Optional[float] = None          # wall time of frame 0
        self.total = 0                            # frames since t0
        self.level = 0.0
        self.file: Optional[wave.Wave_write] = None
        self.file_path = ""
        self.file_start = 0                       # frame index where the file begins

    def set_ring(self, seconds: float):
        with self.lock:
            self.ring_max = int((seconds + 15) * self.sr)

    def push(self, block: np.ndarray, now: Optional[float] = None):
        """block: int16 (n, 2)."""
        now = time.perf_counter() if now is None else now
        n = len(block)
        with self.lock:
            if self.t0 is None:
                self.t0 = now - n / self.sr
            missing = int((now - self.t0) * self.sr) - (self.total + n)
            if missing > self.sr * 0.04:          # device went quiet -> fill the gap with silence
                self._append(np.zeros((missing, 2), np.int16))
            self._append(block)
            if n:
                self.level = 0.8 * self.level + 0.2 * min(1.0, float(np.abs(block).max()) / 32767)

    def fill_silence(self, now: Optional[float] = None):
        now = time.perf_counter() if now is None else now
        with self.lock:
            if self.t0 is None:
                return
            missing = int((now - self.t0) * self.sr) - self.total - int(self.sr * 0.05)
            if missing > self.sr * 0.1:
                self._append(np.zeros((missing, 2), np.int16))
                self.level *= 0.5

    def _append(self, b: np.ndarray):
        self.ring.append(b); self.ring_frames += len(b); self.total += len(b)
        while self.ring_frames - len(self.ring[0]) > self.ring_max:
            self.ring_frames -= len(self.ring.popleft())
        if self.file:
            self.file.writeframes(b.tobytes())

    def start_file(self, path: str):
        with self.lock:
            self.file = wave.open(path, "wb")
            self.file.setnchannels(2); self.file.setsampwidth(2); self.file.setframerate(self.sr)
            self.file_path, self.file_start = path, self.total

    def stop_file(self) -> tuple[str, float]:
        """-> (path, wall time of the file's first frame)"""
        with self.lock:
            if self.file:
                self.file.close(); self.file = None
            t = (self.t0 or 0) + self.file_start / self.sr
            return self.file_path, t

    def slice_wall(self, w0: float, dur: float) -> np.ndarray:
        """Audio from wall time w0 for dur seconds (zero-padded where unavailable)."""
        with self.lock:
            if self.t0 is None:
                return np.zeros((int(dur * self.sr), 2), np.int16)
            data = np.concatenate(list(self.ring)) if self.ring else np.zeros((0, 2), np.int16)
            ring_start = self.total - len(data)
            a = int(round((w0 - self.t0) * self.sr)) - ring_start
        n = int(round(dur * self.sr))
        out = np.zeros((n, 2), np.int16)
        s0, s1 = max(0, a), min(len(data), a + n)
        if s1 > s0:
            out[s0 - a:s1 - a] = data[s0:s1]
        return out


class _TestAudio(threading.Thread):
    """Synthetic source: game = tone bursts, mic = gated noise. Real-time paced."""

    def __init__(self, track: AudioTrack, kind: str):
        super().__init__(daemon=True)
        self.track, self.kind, self.stop_ev = track, kind, threading.Event()

    def run(self):
        sr, n, k = self.track.sr, 960, 0
        t_start = time.perf_counter()
        while not self.stop_ev.is_set():
            t = (k * n + np.arange(n)) / sr
            if self.kind == "game":
                x = 0.4 * np.sin(2 * np.pi * 220 * t) * ((t % 1.0) < 0.15)
            else:
                x = 0.2 * np.random.randn(n) * ((t % 2.0) < 0.6)
            b = (np.stack([x, x], 1) * 32767).astype(np.int16)
            k += 1
            target = t_start + k * n / sr
            time.sleep(max(0.0, target - time.perf_counter()))
            self.track.push(b)

    def stop(self):
        self.stop_ev.set()


class _WasapiAudio:
    """PyAudioWPatch: loopback of the default speakers (game) or the default mic."""

    def __init__(self, track: AudioTrack, kind: str, device_name: str = ""):
        import pyaudiowpatch as pyaudio
        self.pa = pyaudio.PyAudio()
        wasapi = self.pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        if kind == "game":
            dev = self.pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
            if not dev.get("isLoopbackDevice"):
                for lb in self.pa.get_loopback_device_info_generator():
                    if dev["name"] in lb["name"]:
                        dev = lb; break
                else:
                    raise RuntimeError("No loopback device for the default speakers")
        else:
            dev = self.pa.get_device_info_by_index(wasapi["defaultInputDevice"])
        self.dev = dev
        ch = max(1, int(dev["maxInputChannels"]))
        track.sr = int(dev["defaultSampleRate"])
        track.ring_max = int(track.ring_max / 48000 * track.sr) if track.sr != 48000 else track.ring_max
        self.ch, self.track = ch, track

        def cb(in_data, frame_count, time_info, status):
            x = np.frombuffer(in_data, dtype=np.int16).reshape(-1, ch)
            if ch == 1:
                st = np.repeat(x, 2, axis=1)
            elif ch == 2:
                st = x
            else:                                 # surround -> stereo (L+.7C, R+.7C)
                c = x[:, 2].astype(np.int32) * 7 // 10
                st = np.clip(np.stack([x[:, 0] + c, x[:, 1] + c], 1), -32768, 32767).astype(np.int16)
            track.push(np.ascontiguousarray(st))
            return (None, pyaudio.paContinue)
        self.stream = self.pa.open(format=pyaudio.paInt16, channels=ch, rate=track.sr, input=True,
                                   frames_per_buffer=int(track.sr / 100), input_device_index=dev["index"],
                                   stream_callback=cb)
        self.stream.start_stream()

    def stop(self):
        try:
            self.stream.stop_stream(); self.stream.close()
        finally:
            self.pa.terminate()


# ============================================================ video
def ddagrab_available() -> bool:
    r = engine._run([engine.FFMPEG, "-hide_banner", "-h", "filter=ddagrab"])
    return engine.IS_WIN and b"ddagrab" in r.stdout and b"Unknown" not in r.stdout


@functools.lru_cache(maxsize=None)
def filter_help(name: str) -> str:
    if not engine.IS_WIN and name == "gfxcapture":
        return ""
    r = engine._run([engine.FFMPEG, "-hide_banner", "-h", f"filter={name}"])
    out = (r.stdout + r.stderr).decode(errors="ignore")
    return "" if ("Unknown filter" in out or name not in out) else out


def has_filter(name: str) -> bool:
    return bool(filter_help(name))


def has_option(filt: str, opt: str) -> bool:
    return f" {opt} " in filter_help(filt) or f"\n  {opt} " in filter_help(filt)


def is_admin() -> bool:
    if not engine.IS_WIN:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def set_gpu_priority(proc) -> str:
    """Give the capture/encode process priority on the GPU so a game using 100% of the card can't starve it
    (the same thing OBS does). REALTIME/HIGH need Killcam to run as administrator."""
    if not engine.IS_WIN or proc is None:
        return ""
    try:
        f = ctypes.windll.gdi32.D3DKMTSetProcessSchedulingPriorityClass
        f.argtypes = [ctypes.c_void_p, ctypes.c_int]; f.restype = ctypes.c_long
        h = int(proc._handle)
        for level, name in ((5, "realtime"), (4, "high"), (3, "above normal")):
            if f(h, level) == 0:
                return name
    except Exception:
        pass
    return ""


def _even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def pick_encoder(pref: str = "auto") -> str:
    if not engine.HW_ACCEL[0]:
        return "libx264"
    encs = engine.detect_encoders()
    if pref != "auto" and pref in encs:
        return pref
    for e in ("h264_nvenc", "h264_amf", "h264_qsv", "libx264"):
        if e in encs:
            return e
    return "libx264"


def _enc_args(enc: str, q: int, fps: int) -> list[str]:
    g = ["-g", str(fps), "-keyint_min", str(fps), "-sc_threshold", "0"] if enc == "libx264" \
        else ["-g", str(fps)]                     # keyframe every second: exact replay cuts + fast moment scans
    if enc.endswith("nvenc"):
        return ["-c:v", enc, "-preset", "p4", "-tune", "ll", "-rc", "vbr", "-cq", str(q), "-b:v", "0",
                "-forced-idr", "1"] + g
    if enc.endswith("amf"):
        return ["-c:v", enc, "-usage", "lowlatency", "-quality", "balanced", "-rc", "cqp",
                "-qp_i", str(q), "-qp_p", str(q + 2)] + g
    if enc.endswith("qsv"):
        return ["-c:v", enc, "-preset", "veryfast", "-global_quality", str(q + 2), "-look_ahead", "0"] + g
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(q)] + g


class VideoCapture:
    """One FFmpeg capture process writing either a single MKV or a replay ring of TS segments."""

    def __init__(self, cfg: RecConfig, backend: str, monitor: Optional[int] = None,
                 crop: Optional[tuple[int, int, int, int]] = None, window_title: str = "", gpu: bool = True,
                 hwnd: int = 0, win_size: Optional[tuple[int, int]] = None, thumb: str = ""):
        self.cfg, self.backend = cfg, backend
        self.gpu = gpu                  # zero-copy: frames stay on the GPU from capture to encoder
        self.zero_copy = False
        self.hwnd = hwnd                # gfxcapture: record only this window, even if others cover it
        self.win_size = win_size
        self.thumb = thumb              # live preview JPEG, rewritten once a second (filter_complex backends)
        self.monitor = cfg.monitor if monitor is None else monitor
        self.crop = crop
        self.window_title = window_title
        self.proc: Optional[subprocess.Popen] = None
        self.t_v0: Optional[float] = None          # wall time of video t=0
        self.fps = 0.0
        self.drops = 0
        self.dups = 0
        self.frame = 0
        self._hist = collections.deque(maxlen=40)       # (time, frame, dup) for the real capture rate
        self.real_fps = 0.0
        self.out_time = 0.0
        self.err: list[str] = []
        self.encoder = ""

    def _input(self) -> list[str]:
        c = self.cfg
        scale = {"1440p": ",scale=-2:1440", "1080p": ",scale=-2:1080", "720p": ",scale=-2:720"}.get(c.resolution, "")
        if self.backend == "gfxcapture":
            grab = (f"gfxcapture=hwnd={self.hwnd}:max_framerate={c.fps}:capture_cursor={int(c.cursor)}"
                    + (":display_border=0" if has_option("gfxcapture", "display_border") else ""))
            return self._gpu_graph(grab, scale)
        if self.backend == "ddagrab":
            area = ""
            if self.crop:
                x, y, w, h = self.crop
                area = f":offset_x={x}:offset_y={y}:video_size={w}x{h}"
            grab = f"ddagrab=output_idx={self.monitor}:framerate={c.fps}:draw_mouse={int(c.cursor)}{area}"
            return self._gpu_graph(grab, scale)
        if self.backend == "gdigrab":
            src = ["-i", "desktop"]
            if self.crop:
                from .games import monitors
                mons = monitors()
                mx, my = mons[self.monitor][:2] if self.monitor < len(mons) else (0, 0)
                x, y, w, h = self.crop
                src = ["-offset_x", str(mx + x), "-offset_y", str(my + y), "-video_size", f"{w}x{h}", "-i", "desktop"]
            return ["-f", "gdigrab", "-framerate", str(c.fps), "-draw_mouse", str(int(c.cursor)), *src,
                    "-vf", f"pad=ceil(iw/2)*2:ceil(ih/2)*2{scale},format=nv12"]
        return ["-re", "-f", "lavfi", "-i", f"testsrc2=s=1280x720:r={c.fps}", "-vf", f"format=nv12{scale}"]

    def _gpu_graph(self, grab: str, scale: str) -> list[str]:
        """Graph for a D3D11 source. Zero-copy: NVENC / AMF read the captured D3D11 textures directly, so no
        frame is copied to system memory or converted on the CPU — far less load while you play."""
        thumb_tail = ""
        if self.thumb:
            thumb_tail = ";[pv]fps=1,{dl}scale=480:-2,format=yuvj420p[p]"
        if self.gpu and self.encoder.endswith(("nvenc", "amf")):
            tgt = self._target_size()
            if tgt is None:
                self.zero_copy = True
                return self._with_thumb(f"{grab}", thumb_tail.replace("{dl}", "hwdownload,format=bgra,"))
            if has_filter("scale_d3d11"):
                self.zero_copy = True
                self.thumb = ""                                     # sw format after scale_d3d11 is unknown
                return ["-filter_complex", f"{grab},scale_d3d11=width={tgt[0]}:height={tgt[1]}[v]", "-map", "[v]"]
        self.zero_copy = False
        return self._with_thumb(f"{grab},hwdownload,format=bgra{scale},format=nv12", thumb_tail.replace("{dl}", ""))

    def _with_thumb(self, chain: str, thumb_tail: str) -> list[str]:
        if not self.thumb:
            return ["-filter_complex", f"{chain}[v]", "-map", "[v]"]
        return ["-filter_complex", f"{chain},split[v][pv]{thumb_tail}", "-map", "[v]"]

    def _target_size(self) -> Optional[tuple[int, int]]:
        """Output size when downscaling is needed, else None."""
        hmax = {"1440p": 1440, "1080p": 1080, "720p": 720}.get(self.cfg.resolution)
        if not hmax:
            return None
        if self.win_size:
            w, h = self.win_size
        elif self.crop:
            w, h = self.crop[2], self.crop[3]
        else:
            from .games import monitors
            mons = monitors()
            if not mons:
                return None
            _, _, w, h = mons[min(self.monitor, len(mons) - 1)]
        if h <= hmax:
            return None
        return _even(w * hmax / h), _even(hmax)

    def start(self, out: str, ring_dir: str = "", ring_count: int = 0):
        self.encoder = pick_encoder(self.cfg.encoder)
        cmd = [engine.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *self._input(),
               *_enc_args(self.encoder, self.cfg.quality, self.cfg.fps), "-an",
               # constant frame rate: Desktop Duplication only delivers changed frames, and a VFR
               # passthrough into MKV stretched the timeline on real hardware; CFR keeps A/V locked
               "-fps_mode", "cfr", "-r", str(self.cfg.fps),
               "-progress", "pipe:1", "-stats_period", "0.25"]
        if ring_dir:
            cmd += ["-f", "segment", "-segment_time", str(SEG), "-segment_format", "mpegts",
                    "-segment_wrap", str(ring_count), "-reset_timestamps", "1",
                    "-segment_list", os.path.join(ring_dir, "list.csv"), "-segment_list_type", "csv",
                    os.path.join(ring_dir, "seg%03d.ts")]
        else:
            cmd += ["-f", "matroska", out]
        if self.thumb and "[p]" in " ".join(cmd):
            cmd += ["-map", "[p]", "-c:v", "mjpeg", "-q:v", "6", "-update", "1", "-f", "image2", self.thumb]
        self.t_v0, self.err = None, []
        flags = engine._NO_WINDOW | (0x00008000 if engine.IS_WIN else 0)    # ABOVE_NORMAL_PRIORITY_CLASS
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8", errors="replace", creationflags=flags)
        self.gpu_priority = set_gpu_priority(self.proc)
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=lambda: self.err.extend(self.proc.stderr), daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            k, _, v = line.strip().partition("=")
            try:
                if k == "out_time_us" and v not in ("N/A", ""):
                    t = int(v) / 1e6
                    if t > 0:
                        est = time.perf_counter() - t
                        # keep the earliest estimate (least delayed progress report)
                        self.t_v0 = est if self.t_v0 is None else min(self.t_v0, est)
                        self.out_time = t
                elif k == "fps":
                    self.fps = float(v)
                elif k == "drop_frames":
                    self.drops = int(v)
                elif k == "frame":
                    self.frame = int(v)
                elif k == "dup_frames":
                    self.dups = int(v)
                elif k == "progress":
                    now = time.perf_counter()
                    self._hist.append((now, self.frame, self.dups))
                    old = next((h for h in self._hist if now - h[0] <= 3.2), None)
                    if old and now - old[0] > 1.0:
                        self.real_fps = max(0.0, ((self.frame - old[1]) - (self.dups - old[2])) / (now - old[0]))
            except ValueError:
                pass

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def wait_started(self, timeout=8.0) -> bool:
        t = time.time()
        while time.time() - t < timeout:
            if self.t_v0 is not None:
                return True
            if self.proc.poll() is not None:
                return False
            time.sleep(0.05)
        return False

    def stop(self, timeout=10.0):
        if not self.proc:
            return
        try:
            self.proc.stdin.write("q"); self.proc.stdin.flush()
        except Exception:
            pass
        try:
            self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill(); self.proc.wait()

    def error_text(self) -> str:
        return "".join(self.err[-15:]).strip()


# ============================================================ mux
def _write_wav(path: str, data: np.ndarray, sr: int):
    with wave.open(path, "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(sr); w.writeframes(data.tobytes())


def mux(video: str, audio: list[tuple[str, str, float, int]], out: str, duration: float, mic_gain: float = 1.0,
        container: str = "mp4", denoise: bool = False):
    """audio: [(title, wav path, offset of video t=0 inside the wav (s), sr)].
    Writes up to three tracks: Mix (all sources), then each source on its own."""
    cmd = [engine.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", video]
    for _, path, off, _ in audio:
        if off > 0:
            cmd += ["-ss", f"{off:.4f}"]
        cmd += ["-i", path]
    n = len(audio)
    fc, maps = [], ["-map", "0:v"]
    for k, (title, _, off, _) in enumerate(audio):
        pad = f"adelay={int(round(-off * 1000))}:all=1," if off < -0.001 else ""
        gain = f"volume={mic_gain:.2f}," if title == "Mic" and abs(mic_gain - 1) > 1e-3 else ""
        if title == "Mic" and denoise:          # noise suppression: rumble filter + spectral denoiser
            gain = "highpass=f=80,afftdn=nr=18:nf=-40:tn=1," + gain
        chain = f"[{k + 1}:a]{pad}{gain}aresample=48000,apad,atrim=0:{duration:.3f},asetpts=PTS-STARTPTS"
        fc.append(chain + (f",asplit[c{k}][s{k}]" if n >= 2 else f"[s{k}]"))
    if n >= 2:
        fc.append("".join(f"[c{k}]" for k in range(n)) + f"amix=inputs={n}:duration=first:normalize=0,alimiter=limit=0.97[mix]")
        maps += ["-map", "[mix]"]
        titles = ["Mix"] + [a[0] for a in audio]
    else:
        titles = [a[0] for a in audio]
    maps += sum((["-map", f"[s{k}]"] for k in range(n)), [])
    meta = sum(([f"-metadata:s:a:{k}", f"title={t}", f"-metadata:s:a:{k}", f"handler_name={t}"]
                for k, t in enumerate(titles)), [])
    if fc:
        cmd += ["-filter_complex", ";".join(fc)]
    cmd += maps + ["-c:v", "copy"] + (["-c:a", "aac", "-b:a", "192k"] if n else []) + meta + ["-t", f"{duration:.3f}"]
    if container == "mp4":
        cmd += ["-movflags", "+faststart"]
    r = engine._run(cmd + [out])
    if r.returncode != 0:
        raise RuntimeError("Mux failed: " + r.stderr.decode(errors="ignore")[-800:])
    return out


def _fmt_name(prefix: str, ext: str) -> str:
    return f"{prefix} {datetime.now():%Y-%m-%d %H-%M-%S}.{ext}"


# ============================================================ recorder
class Recorder:
    """Owns audio capture, the replay ring and full recordings. Thread-safe enough for a UI timer."""

    def __init__(self, cfg: RecConfig, backend: str = "auto", log: Callable[[str], None] = lambda s: None):
        self.cfg = cfg
        if backend == "auto":
            backend = ("ddagrab" if ddagrab_available() else "gdigrab") if engine.IS_WIN else "test"
        self.backend = backend
        self.log = log
        self.tracks: dict[str, AudioTrack] = {}
        self.sources: dict[str, object] = {}
        self.audio_errors: dict[str, str] = {}
        self.replay: Optional[VideoCapture] = None
        self.replay_dir = ""
        self.rec: Optional[VideoCapture] = None
        self.rec_tmp = ""
        self.rec_started = 0.0
        self.rec_game = None          # GameInfo of the current recording, if any
        self.gpu_ok = True            # zero-copy GPU capture still worth trying
        self.gpu_ok_gfx = True
        self.bookmarks: list[float] = []
        self.voice_pid = 0
        self.gfx_ok = True            # Windows Graphics Capture (game window only) still worth trying
        self.thumb_ok = True
        self.replay_game = None
        self._watch = None
        self._stop_watch = threading.Event()

    # ---- audio
    def _audio_needed(self):
        return (self.replay and self.replay.running()) or (self.rec and self.rec.running())

    def _voice_pid(self) -> int:
        """Main process of the voice chat app (Discord by default), or 0."""
        if self.backend == "test" or not self.cfg.voice_chat:
            return 0
        try:
            from . import procaudio
            if not procaudio.supported():
                return 0
            pids = procaudio.find_pids(self.cfg.voice_apps.split(","))
            return pids[0] if pids else 0
        except Exception:
            return 0

    def ensure_audio(self):
        vpid = self._voice_pid() if not self.recording() else self.voice_pid
        want = [k for k, on in (("Game", self.cfg.game_audio), ("Mic", self.cfg.mic),
                                ("Voice chat", self.cfg.game_audio and bool(vpid))) if on]
        # voice app started/stopped since last time: rebuild the game track so it excludes it
        if vpid != self.voice_pid and not self.recording():
            self._stop_track("Game"); self._stop_track("Voice chat")
        self.voice_pid = vpid
        for k in list(self.tracks):
            if k not in want:
                self._stop_track(k)
        for k in want:
            if k in self.tracks:
                continue
            tr = AudioTrack(k, 48000, self.cfg.replay_seconds)
            try:
                if self.backend == "test":
                    src = _TestAudio(tr, "game" if k == "Game" else "mic"); src.start()
                elif k == "Voice chat" or (k == "Game" and vpid):
                    from . import procaudio
                    src = procaudio.ProcessLoopback(tr, vpid, procaudio.INCLUDE if k == "Voice chat" else procaudio.EXCLUDE)
                    src.start()
                    if not src.wait_ready():
                        err = src.error or "no audio"
                        src.stop()
                        if k == "Voice chat":
                            raise RuntimeError(f"Voice chat capture unavailable: {err}")
                        self.log(f"Per-app capture failed ({err}); recording all speaker audio instead")
                        tr = AudioTrack(k, 48000, self.cfg.replay_seconds)
                        src = _WasapiAudio(tr, "game")
                else:
                    src = _WasapiAudio(tr, "game" if k == "Game" else "mic")
                self.tracks[k], self.sources[k] = tr, src
                self.audio_errors.pop(k, None)
            except Exception as e:  # no device / no PyAudioWPatch
                self.audio_errors[k] = str(e)
                self.log(f"{k} audio unavailable: {e}")
        if self._watch is None:
            self._stop_watch.clear()
            self._watch = threading.Thread(target=self._watchdog, daemon=True); self._watch.start()

    def _watchdog(self):
        n = 0
        while not self._stop_watch.wait(0.1):
            for tr in list(self.tracks.values()):
                tr.fill_silence()
            n += 1
            if n % 10 == 0:
                try:
                    self._stall_guard()
                except Exception as e:
                    self.log(f"stall guard: {e}")

    def _stall_guard(self):
        """Window capture can stop delivering frames (game recreated its window, fullscreen switch…).
        Detect it and fall back to screen capture so recordings never freeze."""
        for cap in (self.rec, self.replay):
            if cap is None or not cap.running() or cap.backend != "gfxcapture":
                continue
            started = cap._hist[0][0] if cap._hist else time.perf_counter()
            if time.perf_counter() - started < 6:
                continue
            if cap.real_fps < max(2.0, cap.cfg.fps * 0.08):
                cap.stalled_since = getattr(cap, "stalled_since", 0) or time.perf_counter()
            else:
                cap.stalled_since = 0
        rep = self.replay
        if (rep is not None and not self.recording() and rep.backend == "gfxcapture"
                and getattr(rep, "stalled_since", 0) and time.perf_counter() - rep.stalled_since > 4):
            self.log("Game window capture stalled — switching Instant Replay to screen capture")
            self.gfx_ok = False
            game = self.replay_game
            threading.Thread(target=lambda: (self.replay_off(), self.replay_on(game)), daemon=True).start()
        if self.rec is not None and self.rec.backend == "gfxcapture" and getattr(self.rec, "stalled_since", 0):
            self.gfx_ok = False                       # next capture uses screen capture

    def _stop_track(self, k):
        src = self.sources.pop(k, None)
        if src:
            try:
                src.stop()
            except Exception:
                pass
        self.tracks.pop(k, None)

    def stop_audio_if_idle(self):
        if not self._audio_needed():
            for k in list(self.tracks):
                self._stop_track(k)
            self._stop_watch.set(); self._watch = None

    def levels(self) -> dict[str, float]:
        return {k: t.level for k, t in self.tracks.items()}

    # ---- instant replay
    def capture_area(self):
        """(monitor rect in physical px, crop or None) of the active capture, for previews/overlays."""
        cap = self.rec if self.recording() else (self.replay if self.replay_active() else None)
        if cap is None:
            return None
        from .games import monitors
        mons = monitors()
        mr = mons[min(cap.monitor, len(mons) - 1)] if mons else None
        return mr, cap.crop, cap.thumb

    def live_thumb(self) -> str:
        return os.path.join(tempfile.gettempdir(), f"killcam_live_{os.getpid()}.jpg")

    def cfg_for(self, game) -> "RecConfig":
        """Recording settings for this game: its profile overrides the defaults."""
        prof = (self.cfg.profiles or {}).get(game.name) if game is not None else None
        if not prof:
            return self.cfg
        import dataclasses
        return dataclasses.replace(self.cfg, **{k: v for k, v in prof.items() if k in ("fps", "resolution", "quality")})

    def _launch(self, mon, crop, out: str, ring_dir: str = "", count: int = 0, hwnd: int = 0,
                win_size=None, game=None) -> "VideoCapture":
        """Start a capture. Order: game window capture (zero-copy, then CPU convert) -> screen capture
        (zero-copy, then CPU convert) -> GDI. Each failure is remembered for the session."""
        attempts = []
        if hwnd and self.cfg.capture_mode == "window" and self.gfx_ok and self.backend == "ddagrab" \
                and has_filter("gfxcapture"):
            if self.gpu_ok_gfx:
                attempts.append(("gfxcapture", True))
            attempts.append(("gfxcapture", False))
        if self.backend == "ddagrab":
            if self.gpu_ok:
                attempts.append(("ddagrab", True))
            attempts.append(("ddagrab", False))
        attempts.append(("gdigrab", False) if self.backend != "test" else ("test", False))
        cap = None
        for backend, gpu in attempts:
            for with_thumb in ((True, False) if (self.thumb_ok and backend in ("gfxcapture", "ddagrab")) else (False,)):
                if ring_dir:
                    for f in glob.glob(os.path.join(ring_dir, "*")):
                        os.remove(f)
                cap = VideoCapture(self.cfg_for(game), backend, mon, None if backend == "gfxcapture" else crop, gpu=gpu,
                                   hwnd=hwnd, win_size=win_size if backend == "gfxcapture" else None,
                                   thumb=self.live_thumb() if with_thumb else "")
                cap.start(out, ring_dir, count)
                if cap.wait_started():
                    if backend in ("ddagrab", "gdigrab", "test"):
                        self.backend = backend
                    self.log(f"Capture: {backend}{' zero-copy' if cap.zero_copy else ''} · {cap.encoder}")
                    return cap
                self.log(f"Capture {backend}{' zero-copy' if gpu else ''}{' +preview' if with_thumb else ''} "
                         f"failed: {cap.error_text()[:200]}")
                cap.stop(2)
                if with_thumb:
                    continue                 # same mode again without the preview output
            if backend == "gfxcapture":
                if gpu:
                    self.gpu_ok_gfx = False
                else:
                    self.gfx_ok = False      # window capture unavailable here: use screen capture
            elif gpu:
                self.gpu_ok = False          # don't retry zero-copy this session
        return cap

    def _target(self, game):
        """(monitor, crop, hwnd, window size) for a capture: follow the game in game mode, else the display."""
        if game is not None and self.cfg.capture_mode in ("game", "window"):
            from .games import crop_for
            return game.monitor, crop_for(game), getattr(game, "hwnd", 0), (game.rect[2], game.rect[3])
        return self.cfg.monitor, None, 0, None

    def replay_on(self, game=None) -> bool:
        if self.replay and self.replay.running():
            return True
        self.replay_game = game
        self.ensure_audio()
        for t in self.tracks.values():
            t.set_ring(self.cfg.replay_seconds)
        self.replay_dir = tempfile.mkdtemp(prefix="killcam_replay_")
        count = int(math.ceil(self.cfg.replay_seconds / SEG)) + 3
        mon, crop, hwnd, wsize = self._target(game)
        self.replay = self._launch(mon, crop, "", self.replay_dir, count, hwnd, wsize, game)
        if not self.replay.running():
            err = self.replay.error_text()
            self.replay_off()
            raise RuntimeError(f"Instant Replay couldn't start capturing the screen. {err}")
        return True

    def replay_off(self):
        if self.replay:
            self.replay.stop(); self.replay = None
        if self.replay_dir:
            shutil.rmtree(self.replay_dir, ignore_errors=True); self.replay_dir = ""
        self.stop_audio_if_idle()

    def replay_active(self) -> bool:
        return bool(self.replay and self.replay.running())

    def save_replay(self, seconds: Optional[float] = None) -> str:
        if not self.replay_active():
            raise RuntimeError("Instant Replay is off")
        seconds = seconds or self.cfg.replay_seconds
        cap, d = self.replay, self.replay_dir
        save_wall = time.perf_counter()
        rows = []
        try:
            with open(os.path.join(d, "list.csv"), newline="") as f:
                rows = [r for r in csv.reader(f) if len(r) >= 3]
        except OSError:
            pass
        count = int(math.ceil(self.cfg.replay_seconds / SEG)) + 3
        chosen = []          # (path, start_time)
        if rows:
            last_name, last_end = rows[-1][0], float(rows[-1][2])
            idx = int(os.path.splitext(last_name)[0][3:])
            cur = os.path.join(d, f"seg{(idx + 1) % count:03d}.ts")
            if os.path.exists(cur) and os.path.getmtime(cur) >= os.path.getmtime(os.path.join(d, last_name)):
                chosen.append((cur, last_end))
            for r in reversed(rows):
                if sum(1 for _ in chosen) * SEG >= seconds + SEG:
                    break
                p = os.path.join(d, r[0])
                if os.path.exists(p) and all(p != c[0] for c in chosen):
                    chosen.append((p, float(r[1])))
            chosen.reverse()
        else:
            segs = sorted(glob.glob(os.path.join(d, "seg*.ts")), key=os.path.getmtime)
            chosen = [(s, 0.0) for s in segs[-int(seconds / SEG + 1):]]
        if not chosen:
            raise RuntimeError("Nothing captured yet — wait a couple of seconds")
        work = tempfile.mkdtemp(prefix="killcam_save_")
        try:
            lst = os.path.join(work, "list.txt")
            with open(lst, "w", encoding="utf-8") as f:
                for p, _ in chosen:
                    cp = os.path.join(work, os.path.basename(p))
                    shutil.copyfile(p, cp)                          # copy first: the ring keeps writing
                    f.write(f"file '{cp.replace(chr(92), '/')}'\n")
            vts = os.path.join(work, "video.ts")
            r = engine._run([engine.FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst,
                             "-c", "copy", vts])
            if r.returncode != 0:
                raise RuntimeError("Couldn't assemble the replay: " + r.stderr.decode(errors="ignore")[-400:])
            dur = engine.media_duration(vts)
            start_out = chosen[0][1]
            trim = max(0.0, dur - seconds - SEG)                    # last `seconds` (+ up to one keyframe gap)
            w0 = (cap.t_v0 or save_wall - dur) + start_out + trim + self.cfg.sync_offset
            keep = dur - trim
            if trim > 0.05:
                v2 = os.path.join(work, "video2.ts")
                engine._run([engine.FFMPEG, "-y", "-loglevel", "error", "-ss", f"{trim:.3f}", "-i", vts, "-c", "copy", v2])
                if os.path.exists(v2) and engine.media_duration(v2) > 0.5:
                    vts = v2
                    keep = engine.media_duration(v2)
                    w0 = (cap.t_v0 or save_wall - dur) + start_out + (dur - keep) + self.cfg.sync_offset
            audio = []
            for name in ("Game", "Mic"):
                tr = self.tracks.get(name)
                if tr:
                    wav = os.path.join(work, f"{name}.wav")
                    _write_wav(wav, tr.slice_wall(w0, keep), tr.sr)
                    audio.append((name, wav, 0.0, tr.sr))
            g = self.replay_game.name if self.replay_game else ""
            out = os.path.join(self.cfg.out_folder(g), _fmt_name(f"Replay - {g}" if g else "Replay", self.cfg.container))
            mux(vts, audio, out, keep, self.cfg.mic_gain, self.cfg.container)
            return out
        finally:
            shutil.rmtree(work, ignore_errors=True)

    # ---- full recording
    def recording(self) -> bool:
        return bool(self.rec and self.rec.running())

    def start_recording(self, game=None):
        if self.recording():
            return
        self.rec_game = game
        self.bookmarks = []
        mon, crop, hwnd, wsize = self._target(game)
        self.ensure_audio()
        self.rec_tmp = tempfile.mkdtemp(prefix="killcam_rec_")
        for name, tr in self.tracks.items():
            tr.start_file(os.path.join(self.rec_tmp, f"{name}.wav"))
        self.rec = self._launch(mon, crop, os.path.join(self.rec_tmp, "video.mkv"), hwnd=hwnd, win_size=wsize, game=game)
        self.rec_started = time.perf_counter()
        if not self.rec.running():
            err = self.rec.error_text()
            self.rec.stop(2); self.rec = None
            for tr in self.tracks.values():
                tr.stop_file()
            shutil.rmtree(self.rec_tmp, ignore_errors=True)
            self.stop_audio_if_idle()
            raise RuntimeError(f"Couldn't start capturing the screen. {err}")

    def elapsed(self) -> float:
        return time.perf_counter() - self.rec_started if self.recording() else 0.0

    def add_bookmark(self) -> Optional[float]:
        """Mark 'that was good' at the current point of the recording."""
        if not self.recording():
            return None
        t = round(self.elapsed(), 2)
        self.bookmarks.append(t)
        return t

    def stop_recording(self) -> str:
        if not self.rec:
            raise RuntimeError("Not recording")
        cap = self.rec
        cap.stop()
        files = {name: tr.stop_file() for name, tr in self.tracks.items()}
        self.rec = None
        self.stop_audio_if_idle()
        vid = os.path.join(self.rec_tmp, "video.mkv")
        try:
            if not os.path.exists(vid) or engine.media_duration(vid) <= 0:
                raise RuntimeError("The recording produced no video. " + cap.error_text())
            dur = engine.media_duration(vid)
            audio = []
            for name, (path, a0) in files.items():
                off = ((cap.t_v0 or a0) - a0) + self.cfg.sync_offset     # seconds into the wav where video t=0 is
                audio.append((name, path, off, self.tracks[name].sr if name in self.tracks else 48000))
            g = self.rec_game.name if self.rec_game else ""
            out = os.path.join(self.cfg.out_folder(g), _fmt_name(f"{g} Session" if g else "Recording", self.cfg.container))
            mux(vid, audio, out, dur, self.cfg.mic_gain, self.cfg.container, self.cfg.mic_denoise)
            if self.bookmarks:
                from .moments import save_bookmarks
                save_bookmarks(out, [b for b in self.bookmarks if b <= dur])
            return out
        finally:
            self.bookmarks = []
            shutil.rmtree(self.rec_tmp, ignore_errors=True)

    def status(self) -> dict:
        cap = self.rec if self.recording() else (self.replay if self.replay_active() else None)
        return {"recording": self.recording(), "elapsed": self.elapsed(), "replay": self.replay_active(),
                "game": g.name if (g := (self.rec_game if self.recording() else
                                         self.replay_game if self.replay_active() else None)) else "",
                "fps": cap.fps if cap else 0.0, "drops": cap.drops if cap else 0,
                "real_fps": cap.real_fps if cap else 0.0,
                "gpu_priority": getattr(cap, "gpu_priority", "") if cap else "",
                "stalled": bool(cap and cap.backend == "gfxcapture" and getattr(cap, "stalled_since", 0)),
                "encoder": (cap.encoder + (" · zero-copy" if cap.zero_copy else "")
                            + (" · game window" if cap.backend == "gfxcapture" else "")) if cap else "", "levels": self.levels(), "backend": self.backend,
                "audio_errors": dict(self.audio_errors)}

    def shutdown(self):
        try:
            if self.recording():
                self.stop_recording()
        except Exception:
            pass
        self.replay_off()
        for k in list(self.tracks):
            self._stop_track(k)
        self._stop_watch.set()
