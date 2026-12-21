"""Auto captions: local speech-to-text (faster-whisper) + TikTok-style ASS rendering."""
from __future__ import annotations

import json
import os
from typing import Callable, Optional

import numpy as np

from . import engine

MODELS = {"tiny": "Fastest (75 MB)", "base": "Balanced (145 MB)", "small": "Accurate (480 MB)",
          "medium": "Most accurate (1.5 GB)"}
MODEL_DIR = os.path.join(engine.app_data_dir(), "models")


def available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def transcribe(path: str, model_size: str = "base", language: Optional[str] = None,
               on_progress: Optional[Callable[[float, str], None]] = None) -> list[list]:
    """-> [[start, end, word], ...] in source seconds. Cached per file + model."""
    cache = os.path.join(engine.CACHE_DIR, f"tr_{engine._cache_key(path, model_size, language)}.json")
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            return json.load(f)
    from faster_whisper import WhisperModel
    if on_progress:
        on_progress(0.02, f"Loading speech model '{model_size}' (first time downloads it)…")
    os.makedirs(MODEL_DIR, exist_ok=True)
    model = WhisperModel(model_size, device="cpu", compute_type="int8", download_root=MODEL_DIR)
    duration = engine.media_duration(path)
    probe_a = engine._run([engine.FFPROBE, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                           "-of", "csv=p=0", path])
    if not probe_a.stdout.strip():
        return []
    if on_progress:
        on_progress(0.08, "Extracting audio…")
    # isolate the voice band a little: mic chatter sits over gunfire
    mic = None
    try:
        mic = engine.probe(path).track("Mic")                    # Killcam recordings: transcribe the mic only
    except Exception:
        pass
    m = ["-map", f"0:a:{mic}"] if mic is not None else []
    r = engine._run([engine.FFMPEG, "-v", "error", "-i", path, *m, "-vn", "-ac", "1", "-ar", "16000",
                     "-af", "highpass=f=100,lowpass=f=7000,dynaudnorm=f=150:g=15", "-f", "s16le", "-"])
    audio = np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    segments, _ = model.transcribe(audio, language=language, word_timestamps=True, vad_filter=True,
                                   vad_parameters=dict(min_silence_duration_ms=400),
                                   initial_prompt="Gaming commentary. Call of Duty, Warzone.")
    words = []
    for seg in segments:
        for w in seg.words or []:
            t = w.word.strip()
            if t:
                words.append([round(w.start, 3), round(w.end, 3), t])
        if on_progress and duration:
            on_progress(min(0.99, 0.1 + 0.9 * seg.end / duration), f"Transcribing… {int(seg.end)}s")
    with open(cache, "w", encoding="utf-8") as f:
        json.dump(words, f)
    if on_progress:
        on_progress(1.0, f"{len(words)} words")
    return words


# ------------------------------------------------------------------ rendering
def _ass_color(hex_: str, alpha: int = 0) -> str:
    h = hex_.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _esc(t: str) -> str:
    return t.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


def _ts(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def build_ass(project, W: int, H: int, offsets=None) -> str:
    cap = project.captions
    lines = project.caption_lines(offsets)
    size = int(min(W, H) * cap.size / 100 * 1.35)
    bold = 0 if cap.font == "Impact" else -1
    border = 3 if cap.box else 1
    outline = max(2, size // 11) if not cap.box else max(4, size // 6)
    back = _ass_color("#000000", 0x60) if cap.box else _ass_color("#000000", 0x80)
    out_col = _ass_color("#101010", 0x30) if cap.box else _ass_color(cap.outline)
    font = {"Segoe UI Bold": "Segoe UI", "Arial Bold": "Arial"}.get(cap.font, cap.font)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
ScaledBorderAndShadow: yes
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{size},{_ass_color(cap.color)},{_ass_color(cap.highlight)},{out_col},{back},{bold},0,0,0,100,100,1,0,{border},{outline},{0 if cap.box else 3},5,40,40,40,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    x, y = W // 2, int(H * cap.position)
    hi, base = _ass_color(cap.highlight), _ass_color(cap.color)
    ev = []
    for ls, le, words in lines:
        toks = [_esc(w[2].upper() if cap.uppercase else w[2]) for w in words]
        for k, (ws, we, _) in enumerate(words):
            s = ls if k == 0 else ws
            e = words[k + 1][0] if k + 1 < len(words) else le
            if e - s < 0.02:
                continue
            parts = []
            for j, tok in enumerate(toks):
                if j == k:
                    pop = r"\fscx118\fscy118\t(0,90,\fscx100\fscy100)" if cap.pop else ""
                    parts.append(f"{{\\c{hi}{pop}}}{tok}{{\\c{base}\\fscx100\\fscy100}}")
                else:
                    parts.append(tok)
            intro = r"\fad(80,0)" if k == 0 else ""
            ev.append(f"Dialogue: 0,{_ts(s)},{_ts(e)},Cap,,0,0,0,,{{\\pos({x},{y}){intro}}}" + " ".join(parts))
    return head + "\n".join(ev) + "\n"


def line_at(project, t: float, offsets=None):
    """For the preview: (words-of-line, index-of-current-word) at timeline time t, or None."""
    for ls, le, words in project.caption_lines(offsets):
        if ls <= t < le:
            k = 0
            for i, w in enumerate(words):
                if w[0] <= t:
                    k = i
            return words, k
    return None
