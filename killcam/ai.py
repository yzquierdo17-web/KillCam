"""Claude-powered AI editor: natural-language editing through tool use.

The assistant works on a *copy* of the project in a background thread; the UI
swaps it in as a single undo step when the turn finishes.
"""
from __future__ import annotations

import base64
import copy
import json
import os
from typing import Callable, Optional

from . import engine, beats, autoedit
from .engine import Clip, Overlay, Project, TextStyle, PRESETS, COLOR_GRADES, TEXT_POSITIONS, TEXT_ANIMS, CAPTION_STYLES

MODELS = {"claude-sonnet-5-5": "Claude Sonnet 5.5 — fast & smart (recommended)",
          "claude-opus-5-5": "Claude Opus 5.5 — best judgement, slower",
          "claude-haiku-5-5": "Claude Haiku 5.5 — quickest & cheapest"}
DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_STEPS = 30
MAX_FRAMES_PER_TURN = 24

TRANSITION_NAMES = ["None", "fade", "fadeblack", "fadewhite", "dissolve", "slideleft", "slideup", "wipeleft",
                    "smoothleft", "circleopen", "radial", "pixelize", "zoomin", "squeezeh"]

SYSTEM = f"""You are the AI editor inside Killcam, a gameplay video editor (Call of Duty / Warzone and other shooters).
You edit by calling tools. The user sees the timeline update when you finish, as ONE undo step.

Conventions
- Clips are indexed from 0 in timeline order. Clip start/end are SOURCE times (seconds into the recording).
- "Local" times (text.start, keyframe t) are seconds from the beginning of that clip on the timeline (after speed changes).
- Formats: {", ".join(f"{k} ({p.label})" for k, p in PRESETS.items())}.
- Color grades: {", ".join(COLOR_GRADES)}. Text positions: {", ".join(TEXT_POSITIONS)}. Text animations: {", ".join(TEXT_ANIMS)}.
- Transitions: {", ".join(TRANSITION_NAMES)}. Caption styles: {", ".join(CAPTION_STYLES)}.

What makes a great gameplay edit
- Hook in the first 1-2 seconds: open on action, never on menus, loading or walking.
- Tight clips: 2-6 s each; cut dead air. Shorts/TikTok/Reels: 15-60 s total, vertical (vert_blur or vert_crop).
- Punch-in zoom (1.2-1.4x) right on a kill, slow-mo ramp (0.3-0.5x) on the single best moment, short hype text (1-3 words, Impact, Pop).
- Use captions when the player talks. Sync cuts to music beats when there is music.
- find_moments is the best source of plays: it reads the kill feed, medals and victory screens (DOUBLE KILL, VICTORY, HEADSHOT, kill streaks) and combines that with gunfire audio. Use its labels (e.g. "Triple kill") for hype text. find_highlights is audio-only.
- When unsure whether a moment is a real kill, use view_frames to look (kill feed, hitmarkers, "eliminated" banners).
- Prefer ordering a montage as: strong hook, build-up, best play (often the win or biggest multi-kill) last.

How to work
- Start from the project state you're given. Use list_media / find_moments / get_transcript / view_frames to understand footage.
- For "make me a video/short/montage" requests, auto_edit is a strong starting point; then refine it.
- Make the edit directly; only ask a question if the request is truly impossible to interpret.
- Finish with a SHORT reply (max ~5 lines): what you changed and why. No markdown headings."""


def _tool(name, desc, props, req=()):
    return {"name": name, "description": desc,
            "input_schema": {"type": "object", "properties": props, "required": list(req)}}


NUM, STR, BOOL, INT = {"type": "number"}, {"type": "string"}, {"type": "boolean"}, {"type": "integer"}
TEXT_SCHEMA = {"type": "object", "properties": {
    "text": STR, "font": {"type": "string", "enum": list(engine.FONTS)}, "size": NUM, "color": STR, "outline": STR,
    "box": BOOL, "position": {"type": "string", "enum": list(TEXT_POSITIONS)},
    "anim": {"type": "string", "enum": TEXT_ANIMS}, "start": NUM, "duration": NUM}}
KF_SCHEMA = {"type": "array", "items": {"type": "object", "properties": {"t": NUM, "zoom": NUM, "x": NUM, "y": NUM},
                                        "required": ["t", "zoom"]}}

TOOLS = [
    _tool("get_project", "Full current project: clips (with effects), settings, overlays, captions.", {}),
    _tool("list_media", "Imported recordings with duration, resolution, whether a transcript/highlights exist.", {}),
    _tool("find_highlights", "Scan a recording's audio for intense moments (gunfights, explosions, callouts). "
          "Returns peak time, suggested window and 0-1 score.",
          {"path": STR, "max_count": INT, "sensitivity": {"type": "number", "description": "0.3-3, higher finds more"},
           "lead": NUM, "tail": NUM}, ["path"]),
    _tool("find_moments", "Smart detection of the best plays in a recording: reads the kill feed, medals and "
          "victory screens on screen plus gunfire audio. Returns moments best-first with kind "
          "(win/multi/streak/shot/kill/gunfight), label (e.g. 'Triple kill', 'Victory'), kills, window and 0-1 score. "
          "Slow the first time for long recordings (cached after).",
          {"path": STR, "max_count": INT, "kinds": {"type": "array", "items": {"type": "string",
           "enum": ["win", "multi", "streak", "shot", "kill", "gunfight"]}, "description": "only these kinds"}},
          ["path"]),
    _tool("get_transcript", "What the player says (speech-to-text words with source times). Only available after captions were generated.",
          {"path": STR, "start": NUM, "end": NUM}, ["path"]),
    _tool("view_frames", "Look at frames of a recording at given source times (max 6). Use to verify kills, menus, deaths.",
          {"path": STR, "times": {"type": "array", "items": NUM}}, ["path", "times"]),
    _tool("auto_edit", "Build a complete edit automatically from highlights (REPLACES the timeline). Keeps the "
          "project's music and transcripts.",
          {"paths": {"type": "array", "items": STR}, "target_seconds": NUM,
           "format": {"type": "string", "enum": list(PRESETS)},
           "style": {"type": "string", "enum": list(autoedit.STYLES)}, "captions": BOOL}, ["target_seconds"]),
    _tool("add_clip", "Insert a clip from a recording.",
          {"path": STR, "start": NUM, "end": NUM, "index": {"type": "integer", "description": "position; default end"},
           "label": STR}, ["path", "start", "end"]),
    _tool("remove_clips", "Remove clips by index.", {"indices": {"type": "array", "items": INT}}, ["indices"]),
    _tool("move_clip", "Move a clip to a new index.", {"from_index": INT, "to_index": INT}, ["from_index", "to_index"]),
    _tool("reorder_clips", "Set the full clip order as a permutation of current indices.",
          {"order": {"type": "array", "items": INT}}, ["order"]),
    _tool("update_clip", "Change clip properties. Only the fields given are changed.",
          {"index": INT, "start": NUM, "end": NUM, "speed": NUM, "volume": {"type": "number", "description": "0-2"},
           "mute": BOOL, "fade_in": NUM, "fade_out": NUM, "color": {"type": "string", "enum": list(COLOR_GRADES)},
           "zoom": {"type": "number", "description": "static punch-in 1-2.5 (ignored if keyframes exist)"},
           "zoom_x": NUM, "zoom_y": NUM, "label": STR, "text": TEXT_SCHEMA}, ["index"]),
    _tool("split_clip", "Split a clip at a SOURCE time into two clips.", {"index": INT, "at": NUM}, ["index", "at"]),
    _tool("set_keyframes", "Animated zoom/pan for a clip. t = local seconds, zoom 1-3, x/y = focus 0-1 (0.5 centre). "
          "Empty list removes motion.", {"index": INT, "keyframes": KF_SCHEMA}, ["index", "keyframes"]),
    _tool("punch_in", "Quick punch-in zoom on a moment: zooms in fast at the SOURCE time, then eases out.",
          {"index": INT, "at": NUM, "zoom": NUM}, ["index", "at"]),
    _tool("set_speed_ramp", "Smooth slow-motion ramp around a SOURCE time (speed 0.2-0.9, hold = seconds of "
          "source held slow). speed=1 removes the ramp.",
          {"index": INT, "at": NUM, "speed": NUM, "hold": NUM, "ease": NUM}, ["index", "at"]),
    _tool("set_project", "Project-wide settings. Only given fields change.",
          {"format": {"type": "string", "enum": list(PRESETS)}, "fps": {"type": "integer", "enum": [30, 60, 120]},
           "transition": {"type": "string", "enum": TRANSITION_NAMES}, "transition_duration": NUM,
           "music_path": STR, "music_volume": NUM, "music_start": NUM, "music_duck": BOOL,
           "beat_pulse": {"type": "number", "description": "0 off, 0.03-0.08 zoom bump on each beat"},
           "loudness": BOOL}),
    _tool("snap_to_beats", "Nudge cuts so they land on the music's beats (needs music).", {}),
    _tool("set_captions", "Caption settings (captions need a transcript; generate_captions creates one).",
          {"enabled": BOOL, "style": {"type": "string", "enum": list(CAPTION_STYLES)}, "position": NUM,
           "words": INT, "uppercase": BOOL, "highlight": STR}),
    _tool("generate_captions", "Transcribe speech in recordings (slow: ~real-time/4). Enables captions.",
          {"paths": {"type": "array", "items": STR}}),
    _tool("add_overlay", "Add an image/logo/sticker or video (picture-in-picture) on top. Times are timeline seconds; "
          "x/y = centre (0-1), scale = width fraction.",
          {"path": STR, "start": NUM, "end": NUM, "x": NUM, "y": NUM, "scale": NUM, "opacity": NUM}, ["path"]),
    _tool("remove_overlay", "Remove an overlay by index.", {"index": INT}, ["index"]),
]


def project_summary(p: Project) -> dict:
    offs = p.export_offsets()
    return {
        "format": p.preset, "fps": p.fps, "transition": p.transition, "transition_duration": p.transition_dur,
        "total_seconds": round(p.total_length(), 2),
        "music": ({"path": p.music_path, "volume": p.music_volume, "start": p.music_start, "duck": p.music_duck,
                   "beat_pulse": p.beat_pulse} if p.music_path else None),
        "captions": {"enabled": p.captions.enabled, "style": p.captions.style,
                     "transcribed": list(p.transcripts.keys())},
        "clips": [{"index": i, "label": c.label, "path": c.path, "start": round(c.start, 2), "end": round(c.end, 2),
                   "timeline_at": round(offs[i], 2), "length": round(c.length, 2), "speed": c.speed,
                   **({"ramp": c.ramp} if c.ramp else {}), **({"keyframes": c.keyframes} if c.keyframes else {}),
                   **({"zoom": c.zoom} if c.zoom > 1.001 and not c.keyframes else {}),
                   **({"color": c.color} if c.color != "None" else {}),
                   **({"text": {k: v for k, v in vars(c.text).items()}} if c.text.text else {}),
                   **({"volume": c.volume} if c.volume != 1 else {}), **({"mute": True} if c.mute else {}),
                   **({"fade_in": c.fade_in} if c.fade_in else {}), **({"fade_out": c.fade_out} if c.fade_out else {})}
                  for i, c in enumerate(p.clips)],
        "overlays": [{"index": i, **vars(o)} for i, o in enumerate(p.overlays)],
    }


class Executor:
    """Runs tool calls against a project copy."""

    def __init__(self, project: Project, media: list[str], whisper_model: str = "base",
                 log: Callable[[str], None] = lambda s: None):
        self.p = project
        self.media = list(dict.fromkeys(media + [c.path for c in project.clips]))
        self.whisper_model = whisper_model
        self.log = log
        self.frames_sent = 0
        self.changed = False

    # -- helpers
    def _clip(self, i):
        if not isinstance(i, int) or not (0 <= i < len(self.p.clips)):
            raise ValueError(f"No clip at index {i}. There are {len(self.p.clips)} clips (0-{len(self.p.clips) - 1}).")
        return self.p.clips[i]

    def _path(self, path):
        if path in self.media:
            return path
        for m in self.media:                    # allow basename
            if os.path.basename(m) == path:
                return m
        raise ValueError(f"Unknown recording '{path}'. Known: {[os.path.basename(m) for m in self.media]}")

    def run(self, name: str, args: dict):
        fn = getattr(self, "t_" + name, None)
        if not fn:
            raise ValueError(f"Unknown tool {name}")
        return fn(**args)

    # -- read tools
    def t_get_project(self):
        return project_summary(self.p)

    def t_list_media(self):
        out = []
        for m in self.media:
            try:
                i = engine.probe(m)
                out.append({"path": m, "name": os.path.basename(m), "duration": round(i.duration, 2),
                            "resolution": f"{i.width}x{i.height}", "fps": i.fps, "has_audio": i.has_audio,
                            "has_transcript": m in self.p.transcripts})
            except Exception as e:
                out.append({"path": m, "error": str(e)})
        return out

    def t_find_highlights(self, path, max_count=10, sensitivity=1.0, lead=3.0, tail=2.0):
        path = self._path(path)
        self.log(f"Scanning {os.path.basename(path)} for highlights…")
        hs = engine.find_highlights(path, max_count=int(max_count), before=lead, after=tail, sensitivity=sensitivity)
        return [{"peak": round(h.time, 2), "start": round(h.start, 2), "end": round(h.end, 2),
                 "score": round(h.score, 2), "label": h.label} for h in hs]

    def t_find_moments(self, path, max_count=12, kinds=None):
        from . import moments as M
        path = self._path(path)
        self.log(f"Reading the kill feed in {os.path.basename(path)}…")
        ms = M.analyze(path)
        if kinds:
            ms = [m for m in ms if m.kind in kinds]
        return [{"kind": m.kind, "label": m.label, "peak": round(m.peak, 2), "start": round(m.start, 2),
                 "end": round(m.end, 2), "score": round(m.score, 2), "kills": m.kills,
                 "on_screen_text": m.texts[:4]} for m in ms[:int(max_count)]] or \
            "No moments found (no kill feed text or gunfire). Try find_highlights with higher sensitivity or view_frames."

    def t_get_transcript(self, path, start=0.0, end=1e9):
        path = self._path(path)
        words = [w for w in self.p.transcripts.get(path, []) if start <= w[0] <= end]
        if not words:
            return "No transcript for that range. Call generate_captions first if the player talks."
        lines, cur = [], []
        for w in words:
            if cur and (w[0] - cur[-1][1] > 0.8 or len(cur) >= 12):
                lines.append(cur); cur = []
            cur.append(w)
        if cur:
            lines.append(cur)
        return "\n".join(f"[{ln[0][0]:.1f}-{ln[-1][1]:.1f}] " + " ".join(w[2] for w in ln) for ln in lines)

    def t_view_frames(self, path, times):
        path = self._path(path)
        times = [float(t) for t in times][:6]
        if self.frames_sent + len(times) > MAX_FRAMES_PER_TURN:
            return f"Frame budget for this request is used up ({MAX_FRAMES_PER_TURN})."
        self.frames_sent += len(times)
        self.log(f"Looking at {len(times)} frame(s)…")
        blocks = []
        for t in times:
            f = engine.thumbnail(path, t, 512)
            with open(f, "rb") as fh:
                data = base64.b64encode(fh.read()).decode()
            blocks.append({"type": "text", "text": f"t={t:.1f}s"})
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
        return blocks

    # -- edit tools
    def t_auto_edit(self, target_seconds, paths=None, format=None, style="Hype", captions=None):
        srcs = [self._path(x) for x in (paths or self.media)]
        self.log(f"Auto-editing {len(srcs)} recording(s) into ~{target_seconds:.0f}s ({style})…")
        cap = bool(captions) if captions is not None else self.p.captions.enabled
        new = autoedit.auto_edit(srcs, float(target_seconds), format or self.p.preset, style,
                                 self.p.music_path, self.p.music_start, cap, self.p.transcripts)
        new.overlays, new.transcripts = self.p.overlays, self.p.transcripts
        for k in ("encoder", "quality", "loudness", "container", "vcodec", "use_gpu", "target_mb", "gif_width", "gif_fps"):
            if hasattr(self.p, k):
                setattr(new, k, getattr(self.p, k))
        if not cap:
            new.captions = self.p.captions
        self.p.__dict__.update(new.__dict__)
        self.changed = True
        return {"clips": len(self.p.clips), "total_seconds": round(self.p.total_length(), 2)}

    def t_add_clip(self, path, start, end, index=None, label=""):
        path = self._path(path)
        dur = engine.probe(path).duration
        start, end = max(0.0, float(start)), min(dur, float(end))
        if end - start < 0.2:
            raise ValueError(f"Clip too short or outside the recording (duration {dur:.1f}s).")
        c = Clip(path, round(start, 3), round(end, 3), label=label)
        idx = len(self.p.clips) if index is None else max(0, min(int(index), len(self.p.clips)))
        self.p.clips.insert(idx, c); self.changed = True
        return f"Added clip at index {idx} ({c.length:.2f}s)."

    def t_remove_clips(self, indices):
        for i in sorted(set(indices), reverse=True):
            self._clip(i)
            self.p.clips.pop(i)
        self.changed = True
        return f"Removed {len(set(indices))} clip(s); {len(self.p.clips)} left."

    def t_move_clip(self, from_index, to_index):
        c = self._clip(from_index)
        self.p.clips.pop(from_index)
        self.p.clips.insert(max(0, min(to_index, len(self.p.clips))), c); self.changed = True
        return "Moved."

    def t_reorder_clips(self, order):
        if sorted(order) != list(range(len(self.p.clips))):
            raise ValueError(f"order must be a permutation of 0..{len(self.p.clips) - 1}")
        self.p.clips = [self.p.clips[i] for i in order]; self.changed = True
        return "Reordered."

    def t_update_clip(self, index, **kw):
        c = self._clip(index)
        dur = engine.probe(c.path).duration
        if "text" in kw:
            t = kw.pop("text") or {}
            base = vars(c.text).copy() if c.text.text else vars(TextStyle()).copy()
            base.update({k: v for k, v in t.items() if k in base})
            c.text = TextStyle(**base)
        for k, v in kw.items():
            if k in ("start", "end"):
                v = max(0.0, min(dur, float(v)))
            if k == "speed":
                v = max(0.1, min(4.0, float(v)))
            if k == "zoom":
                v = max(1.0, min(3.0, float(v)))
            if hasattr(c, k):
                setattr(c, k, v)
        if c.end - c.start < 0.2:
            raise ValueError("Clip would be shorter than 0.2s.")
        self.changed = True
        return f"Clip {index} updated ({c.length:.2f}s)."

    def t_split_clip(self, index, at):
        c = self._clip(index)
        a, b = c.split(float(at))
        self.p.clips[index:index + 1] = [a, b]; self.changed = True
        return f"Split into clips {index} ({a.length:.2f}s) and {index + 1} ({b.length:.2f}s)."

    def t_set_keyframes(self, index, keyframes):
        c = self._clip(index)
        kf = []
        for k in keyframes:
            kf.append({"t": max(0.0, min(c.length, float(k["t"]))), "zoom": max(1.0, min(3.0, float(k["zoom"]))),
                       "x": float(k.get("x", 0.5)), "y": float(k.get("y", 0.5))})
        c.keyframes = sorted(kf, key=lambda k: k["t"]); self.changed = True
        return f"{len(kf)} keyframe(s) set."

    def t_punch_in(self, index, at, zoom=1.3):
        c = self._clip(index)
        pk, L = c.src_to_local(float(at)), c.length
        z = max(1.05, min(2.5, float(zoom)))
        c.keyframes = [{"t": 0.0, "zoom": 1.0, "x": 0.5, "y": 0.5},
                       {"t": max(0.0, pk - 0.2), "zoom": 1.0, "x": 0.5, "y": 0.5},
                       {"t": min(L, pk), "zoom": z, "x": 0.5, "y": 0.47},
                       {"t": min(L, pk + 0.8), "zoom": 1 + (z - 1) * 0.4, "x": 0.5, "y": 0.5},
                       {"t": L, "zoom": 1 + (z - 1) * 0.2, "x": 0.5, "y": 0.5}]
        self.changed = True
        return f"Punch-in at local {pk:.2f}s."

    def t_set_speed_ramp(self, index, at, speed=0.35, hold=0.8, ease=0.35):
        c = self._clip(index)
        if float(speed) >= 0.99:
            c.ramp = {}
        else:
            if not (c.start < float(at) < c.end):
                raise ValueError(f"'at' must be a source time inside the clip ({c.start:.2f}-{c.end:.2f}).")
            c.ramp = {"at": float(at), "speed": max(0.15, float(speed)), "hold": max(0.1, float(hold)),
                      "ease": max(0.0, float(ease))}
        self.changed = True
        return f"Clip {index} is now {c.length:.2f}s long."

    def t_set_project(self, **kw):
        p = self.p
        m = {"format": "preset", "transition_duration": "transition_dur"}
        for k, v in kw.items():
            k2 = m.get(k, k)
            if k2 == "music_path" and v:
                v = v if os.path.exists(v) else self._path(v)
            if hasattr(p, k2):
                setattr(p, k2, v)
        self.changed = True
        return "Project updated."

    def t_snap_to_beats(self):
        if not self.p.music_path:
            return "No music set. Ask the user to add a track in the Audio panel (or set_project music_path)."
        n = beats.snap_cuts_to_beats(self.p); self.changed = True
        bpm, _ = beats.detect_beats(self.p.music_path)
        return f"Music is {bpm:.0f} BPM; moved {n} cut(s) onto beats."

    def t_set_captions(self, **kw):
        cap = self.p.captions
        if "style" in kw:
            cap.apply_style(kw.pop("style"))
        for k, v in kw.items():
            if hasattr(cap, k):
                setattr(cap, k, v)
        self.changed = True
        return "Captions updated." + ("" if self.p.transcripts else " (No transcript yet — call generate_captions.)")

    def t_generate_captions(self, paths=None):
        from . import captions
        if not captions.available():
            return "Speech-to-text isn't installed in this build."
        srcs = [self._path(x) for x in (paths or sorted({c.path for c in self.p.clips} or set(self.media)))]
        n = 0
        for s in srcs:
            self.log(f"Transcribing {os.path.basename(s)}…")
            words = captions.transcribe(s, self.whisper_model)
            self.p.transcripts[s] = words; n += len(words)
        self.p.captions.enabled = True; self.changed = True
        return f"Transcribed {n} words across {len(srcs)} recording(s). Captions enabled."

    def t_add_overlay(self, path, start=0.0, end=None, x=0.85, y=0.12, scale=0.2, opacity=1.0):
        if not os.path.exists(path):
            raise ValueError("Overlay file not found.")
        end = self.p.total_length() if end is None else float(end)
        self.p.overlays.append(Overlay(path, float(start), end, float(x), float(y), float(scale), float(opacity),
                                       name=os.path.basename(path)))
        self.changed = True
        return f"Overlay {len(self.p.overlays) - 1} added."

    def t_remove_overlay(self, index):
        self.p.overlays.pop(int(index)); self.changed = True
        return "Overlay removed."


class Assistant:
    """Keeps the conversation; each ask() runs the tool loop on a project copy."""

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, client=None):
        if client is None:
            import anthropic
            client = anthropic.Anthropic(api_key=api_key, max_retries=3, timeout=180)
        self.client = client
        self.model = model
        self.messages: list[dict] = []

    def reset(self):
        self.messages = []

    @staticmethod
    def _strip_images(msgs):
        for m in msgs:
            if isinstance(m.get("content"), list):
                for b in m["content"]:
                    if b.get("type") == "tool_result" and isinstance(b.get("content"), list):
                        b["content"] = [x for x in b["content"] if x.get("type") != "image"] or \
                                       [{"type": "text", "text": "[frames omitted]"}]

    def ask(self, prompt: str, project: Project, media: list[str], whisper_model: str = "base",
            on_event: Callable[[str, str], None] = lambda kind, text: None,
            should_cancel: Callable[[], bool] = lambda: False) -> tuple[Project, str, bool]:
        """-> (edited project copy, reply text, changed?)"""
        work = copy.deepcopy(project)
        ex = Executor(work, media, whisper_model, log=lambda s: on_event("status", s))
        state = json.dumps(project_summary(work), separators=(",", ":"))
        names = ", ".join(os.path.basename(m) for m in ex.media) or "none"
        self._strip_images(self.messages)
        msgs = self.messages + [{"role": "user", "content":
                                 f"<project_state>{state}</project_state>\n<media>{names}</media>\n\n{prompt}"}]
        reply = ""
        for step in range(MAX_STEPS):
            if should_cancel():
                raise RuntimeError("Cancelled")
            on_event("status", "Thinking…" if step == 0 else "Editing…")
            resp = self.client.messages.create(model=self.model, max_tokens=8000, system=SYSTEM,
                                               tools=TOOLS, messages=msgs)
            content = [b.model_dump(exclude_none=True) if hasattr(b, "model_dump") else dict(b) for b in resp.content]
            msgs.append({"role": "assistant", "content": content})
            texts = [b["text"] for b in content if b.get("type") == "text" and b.get("text", "").strip()]
            if texts:
                reply = "\n".join(texts)
            calls = [b for b in content if b.get("type") == "tool_use"]
            if resp.stop_reason != "tool_use" or not calls:
                break
            results = []
            for b in calls:
                on_event("tool", f"{b['name']}")
                try:
                    out = ex.run(b["name"], b.get("input") or {})
                    res = {"type": "tool_result", "tool_use_id": b["id"],
                           "content": out if isinstance(out, list) and out and isinstance(out[0], dict) and "type" in out[0]
                           else json.dumps(out, default=str)[:20000]}
                except Exception as e:
                    res = {"type": "tool_result", "tool_use_id": b["id"], "content": f"Error: {e}", "is_error": True}
                results.append(res)
            msgs.append({"role": "user", "content": results})
        else:
            reply = reply or "I hit my step limit — here's what I managed so far."
        self.messages = msgs[-40:]
        while self.messages and not (self.messages[0]["role"] == "user" and isinstance(self.messages[0]["content"], str)):
            self.messages.pop(0)                 # keep history starting on a plain user turn
        return work, reply.strip() or "Done.", ex.changed


def test_key(api_key: str, model: str = DEFAULT_MODEL) -> str:
    import anthropic
    c = anthropic.Anthropic(api_key=api_key, timeout=30)
    r = c.messages.create(model=model, max_tokens=10, messages=[{"role": "user", "content": "Reply OK"}])
    return "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
