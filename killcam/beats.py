"""Music beat detection and beat-synced editing."""
from __future__ import annotations

import json
import os

import numpy as np

from . import engine

SR = 11025
HOP = 256


def _onset_envelope(path: str) -> tuple[np.ndarray, float]:
    pcm = engine._decode_audio(path, SR)
    if pcm.size < SR * 2:
        return np.zeros(1), SR / HOP
    n_fft = 1024
    n = 1 + (pcm.size - n_fft) // HOP
    idx = np.arange(n_fft)[None, :] + HOP * np.arange(n)[:, None]
    frames = pcm[idx] * np.hanning(n_fft)
    mag = np.log1p(30 * np.abs(np.fft.rfft(frames, axis=1)))
    flux = np.clip(np.diff(mag, axis=0), 0, None).sum(axis=1)
    flux = np.concatenate([[0], flux])
    flux -= engine._moving(flux, 32)          # remove slow loudness drift
    flux = np.clip(flux, 0, None)
    return flux / (flux.max() + 1e-9), SR / HOP


def detect_beats(path: str) -> tuple[float, list[float]]:
    """-> (bpm, beat times in seconds of the music file). Cached on disk."""
    cache = os.path.join(engine.CACHE_DIR, f"beats_{engine._cache_key(path)}.json")
    if os.path.exists(cache):
        with open(cache) as f:
            d = json.load(f)
        return d["bpm"], d["beats"]
    env, fr = _onset_envelope(path)
    if env.size < fr * 4:
        return 0.0, []
    # tempo: autocorrelation over 70-180 BPM, biased toward ~120
    ac = np.correlate(env - env.mean(), env - env.mean(), mode="full")[env.size - 1:]
    lags = np.arange(len(ac))
    lo, hi = int(fr * 60 / 180), int(fr * 60 / 70)
    bpm_of = lambda lag: 60 * fr / max(lag, 1)
    w = np.exp(-0.5 * (np.log2(np.array([bpm_of(l) for l in lags[lo:hi]]) / 120) / 0.9) ** 2)
    score = ac[lo:hi] * w
    lag = lo + int(np.argmax(score))
    if 0 < lag < len(ac) - 1:                 # parabolic refinement
        a, b, c = ac[lag - 1], ac[lag], ac[lag + 1]
        lag = lag + 0.5 * (a - c) / (a - 2 * b + c + 1e-9)
    period = float(lag)
    bpm = bpm_of(period)
    # phase: which offset collects the most onset energy
    best, phase = -1.0, 0.0
    for ph in np.arange(0, period, 0.5):
        idx = (ph + period * np.arange(int((env.size - ph) / period))).astype(int)
        s = env[idx].sum()
        if s > best:
            best, phase = s, ph
    beats = []
    k = 0
    win = max(1, int(period * 0.08))
    while phase + k * period < env.size:
        c = int(phase + k * period)
        a, b = max(0, c - win), min(env.size, c + win + 1)
        beats.append((a + int(np.argmax(env[a:b]))) / fr)
        k += 1
    beats = [round(t, 3) for t in beats]
    with open(cache, "w") as f:
        json.dump({"bpm": round(bpm, 2), "beats": beats}, f)
    return round(bpm, 2), beats


def timeline_beats(project: "engine.Project") -> list[float]:
    """Beat times on the exported timeline."""
    if not project.music_path or not os.path.exists(project.music_path):
        return []
    bpm, beats = detect_beats(project.music_path)
    if not beats:
        return []
    total = project.total_length()
    dur = engine.media_duration(project.music_path)
    out, loop = [], 0.0
    while loop - project.music_start < total + 1 and dur > 1:      # music loops
        out += [b + loop - project.music_start for b in beats]
        loop += dur
    return [b for b in out if 0 <= b <= total]


def pulse_params(project) -> tuple[float, float] | None:
    """(phase, period) for the beat-pulse zoom, or None."""
    if not project.music_path or project.beat_pulse <= 0:
        return None
    bpm, beats = detect_beats(project.music_path)
    if not beats or bpm <= 0:
        return None
    period = 60.0 / bpm
    return (beats[0] - project.music_start) % period, period


def snap_cuts_to_beats(project, max_shift: float = 0.6, min_len: float = 0.8) -> int:
    """Nudge clip ends so each cut lands on a beat. Returns how many cuts moved."""
    beats = np.array(timeline_beats(project))
    if beats.size == 0 or len(project.clips) < 2:
        return 0
    moved = 0
    T = project.transition_length()
    for i in range(len(project.clips) - 1):
        offs = project.export_offsets()
        c = project.clips[i]
        cut = offs[i + 1] + T / 2
        dur = engine.probe(c.path).duration
        for b in beats[np.argsort(np.abs(beats - cut))][:3]:
            d = float(b - cut)
            if abs(d) < 0.01:
                break
            if abs(d) > max_shift:
                continue
            tail_speed = c.segments()[-1][2]
            new_end = c.end + d * tail_speed
            if c.start < new_end <= dur and (c.length + d) >= min_len:
                c.end = new_end
                moved += 1
                break
    return moved
