"""Offline AI Director: turns raw recordings into a finished edit, no internet needed."""
from __future__ import annotations

import copy
import os
from typing import Callable, Optional

from . import engine, beats
from .engine import Clip, Project, TextStyle

STYLES = {
    "Hype": "Punchy color, flash cuts, punch-in zoom on every kill, slow-mo on the best moment, hype text",
    "Cinematic": "Film grade, smooth dissolves, slow push-ins, gentle slow-mo",
    "Clean": "Natural color, hard cuts, no effects — just the plays (great with captions)",
}
HYPE_TEXT = {"Gunfight": ["NO WAY", "TOO CLEAN", "LIGHT 'EM UP"], "Explosion": ["BOOM", "SEND IT"],
             "Callout": ["LET'S GO", "CLUTCH"], "Action": ["CLUTCH", "EASY"]}
SMART_KINDS = {"win", "multi", "streak", "shot", "kill"}     # moments whose label becomes the on-screen text


def smart_candidates(path: str, lead: float, tail: float, sensitivity: float = 1.0,
                     on_progress=None) -> list:
    """Kill-feed / medal aware moments as engine.Highlight windows (label = 'Triple kill', 'Victory'…)."""
    from . import moments as M
    out = []
    for m in M.analyze(path, sensitivity=sensitivity, on_progress=on_progress):
        if m.kind in ("multi", "streak", "win"):            # keep the whole play, but not forever
            s0, e0 = max(m.start, m.peak - 9.0), min(m.end, m.peak + max(tail, 3.0))
            if m.kind != "win":
                s0 = min(s0, m.peak - lead)
        else:
            s0, e0 = m.peak - lead, m.peak + tail
        s0 = max(0.0, s0)
        out.append(engine.Highlight(m.peak, round(s0, 2), round(e0, 2), m.score,
                                    m.label if m.kind in SMART_KINDS else "Gunfight"))
    return out


def _window(target: float) -> tuple[float, float]:
    if target <= 20:
        return 2.2, 1.3
    if target <= 45:
        return 3.0, 1.8
    return 4.0, 2.5


def auto_edit(sources: list[str], target: float = 30.0, preset: str = "vert_blur", style: str = "Hype",
              music_path: str = "", music_start: float = 0.0, captions: bool = False,
              transcripts: Optional[dict] = None, sensitivity: float = 1.0, use_motion: bool = False,
              on_progress: Optional[Callable[[float, str], None]] = None, smart: bool = True) -> Project:
    prog = on_progress or (lambda f, m: None)
    lead, tail = _window(target)
    cands = []
    for k, path in enumerate(sources):
        base = 0.05 + 0.6 * k / max(1, len(sources)); span = 0.6 / max(1, len(sources))
        prog(base, f"Scanning {os.path.basename(path)}…")
        hs = []
        if smart:
            try:
                hs = smart_candidates(path, lead, tail, sensitivity,
                                      lambda f, m: prog(base + span * f, f"{m} ({os.path.basename(path)})"))
            except Exception:
                hs = []
        if not hs:
            hs = engine.find_highlights(path, max_count=25, before=lead, after=tail, min_gap=lead + tail,
                                        sensitivity=sensitivity, use_motion=use_motion)
        cands += [(path, h) for h in hs]
    if not cands:
        raise RuntimeError("No highlight moments found. Try a longer recording or raise sensitivity.")
    prog(0.7, "Picking the best moments…")
    cands.sort(key=lambda x: -x[1].score)

    trans = {"Hype": ("fadewhite", 0.15), "Cinematic": ("dissolve", 0.5), "Clean": ("None", 0.0)}[style]
    picked, total = [], 0.0
    for path, h in cands:
        L = h.end - h.start
        if picked and total + L - trans[1] > target * 1.05:
            continue
        picked.append((path, h)); total += L - (trans[1] if picked else 0)
        if total >= target * 0.95:
            break

    # merge overlapping windows from the same recording
    picked.sort(key=lambda x: (sources.index(x[0]), x[1].start))
    merged: list[list] = []
    for path, h in picked:
        if merged and merged[-1][0] == path and h.start <= merged[-1][1].end + 0.3:
            m = merged[-1][1]
            best = m if m.score >= h.score else h
            merged[-1][1] = engine.Highlight(best.time, m.start, max(m.end, h.end), max(m.score, h.score), best.label)
        else:
            merged.append([path, copy.copy(h)])

    # order: Hype = hook (2nd best) first, then build up, best last; others = chronological
    if style == "Hype" and len(merged) > 2:
        by = sorted(merged, key=lambda x: x[1].score)
        best, hook = by[-1], by[-2]
        rest = [m for m in by[:-2]]
        merged = [hook] + rest + [best]

    p = Project(preset=preset, transition=trans[0], transition_dur=trans[1] or 0.35, fps=60)
    top_score = max(m[1].score for m in merged)
    peaks = []
    for path, h in merged:
        p.clips.append(Clip(path, round(h.start, 2), round(h.end, 2), label=h.label))
        peaks.append(h)

    # too few moments for the target length? let each one breathe a bit more
    short = target - p.total_length()
    if short > target * 0.25:
        extra = min(short / len(p.clips), 4.0)
        for c in p.clips:
            dur = engine.probe(c.path).duration
            c.start = round(max(0.0, c.start - extra * 0.6), 2)
            c.end = round(min(dur, c.end + extra * 0.4), 2)

    for c, h in zip(p.clips, peaks):
        is_best = h.score >= top_score - 1e-6
        if style == "Hype":
            c.color = "Punchy"
            if is_best:
                c.ramp = {"at": h.time, "speed": 0.35, "hold": 0.7, "ease": 0.35}
            pk, L = c.src_to_local(h.time), c.length
            c.keyframes = [{"t": 0.0, "zoom": 1.0, "x": 0.5, "y": 0.5},
                           {"t": max(0.0, pk - 0.25), "zoom": 1.0, "x": 0.5, "y": 0.5},
                           {"t": min(L, pk), "zoom": 1.32, "x": 0.5, "y": 0.47},
                           {"t": min(L, pk + 0.7), "zoom": 1.12, "x": 0.5, "y": 0.48},
                           {"t": L, "zoom": 1.06, "x": 0.5, "y": 0.5}]
            if h.label not in HYPE_TEXT:                    # smart moment: show what happened
                c.text = TextStyle(h.label.upper(), "Impact", 10.0, "#FFD43B" if "ictory" in h.label else "#FFFFFF",
                                   "#000000", False, "Top", "Pop", max(0.0, pk - 0.15), 2.0)
            elif h.score >= 0.8 * top_score:
                pool = HYPE_TEXT.get(h.label, HYPE_TEXT["Action"])
                c.text = TextStyle(pool[p.clips.index(c) % len(pool)], "Impact", 10.0, "#FFFFFF", "#000000",
                                   False, "Top", "Pop", max(0.0, pk - 0.15), 1.8)
        elif style == "Cinematic":
            c.color = "Cinematic"
            if is_best:
                c.ramp = {"at": h.time, "speed": 0.5, "hold": 1.0, "ease": 0.6}
            c.keyframes = [{"t": 0.0, "zoom": 1.0, "x": 0.5, "y": 0.5},
                           {"t": c.length, "zoom": 1.12, "x": 0.5, "y": 0.5}]
    if style != "Clean":
        p.clips[0].fade_in = 0.25
    p.clips[-1].fade_out = 0.6

    if music_path:
        p.music_path, p.music_start, p.music_duck = music_path, music_start, True
        p.music_volume = 0.4 if style != "Clean" else 0.25
        if style == "Hype":
            p.beat_pulse = 0.04
        prog(0.85, "Syncing cuts to the beat…")
        try:
            beats.snap_cuts_to_beats(p)
        except Exception:
            pass
    if captions and transcripts:
        p.transcripts = {k: v for k, v in transcripts.items() if k in sources}
        p.captions.enabled = bool(p.transcripts)
        p.captions.apply_style("Hype" if style == "Hype" else "Clean")
    prog(1.0, f"{len(p.clips)} clips · {p.total_length():.1f}s")
    return p
