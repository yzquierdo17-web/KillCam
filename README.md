# Killcam 2.0 — Pro Gameplay Video Editor (Windows)

Turn hours of BO6, Warzone or any other gameplay into tight highlight reels for YouTube, Shorts, TikTok and Reels.

## Setup (one time)
1. Unzip to a folder such as `C:\Killcam`.
2. Right-click **setup.ps1 → Run with PowerShell**. It installs Python packages and downloads FFmpeg into `bin\`.
3. Double-click **run.bat**.

Optional: `build_exe.ps1` builds a standalone `dist\Killcam\Killcam.exe` that doesn't need Python.

## Workspace
| Area | What it does |
|---|---|
| **Media** | Your recordings. Drag files in from Explorer. Right-click a file for more actions. |
| **⚡ Highlights** | Scans a recording for gunfights, explosions and callouts, and ranks each moment by intensity. Double-click a result to preview it, then use *Add all* or *Add selected*. |
| **Monitor** | **Source** shows the raw recording, with In/Out marks and highlight markers. **Timeline** plays your whole edit live, in the export format (16:9, 9:16 or 1:1), with text, zoom and safe areas. |
| **Inspector** | **Clip**: name, trim, speed (0.25×–4×). **Look**: color grade, punch-in zoom, fades. **Text**: font, size, color, outline, box, position, animation, timing. **Audio**: volume, mute. |
| **Timeline** | Text, video (filmstrip), game audio (waveform) and music tracks. Drag a clip to reorder it, drag its edges to trim, Ctrl+scroll to zoom, double-click to open the source. |

## Export
- **Formats:** YouTube 1080p, 1440p and 4K; Shorts/TikTok/Reels 9:16 with blurred fill or center crop; Square; 720p for X and Discord. Each at 30, 60 or 120 fps.
- **Encoders:** Killcam detects which ones work on your PC: NVIDIA NVENC, AMD AMF, Intel Quick Sync, or CPU x264/x265.
- **Batch mode:** exports every clip as its own video, useful for a week of Shorts in one go.
- **Audio:** normalizes loudness to −14 LUFS, the level YouTube and TikTok target. Background music lowers automatically when the game gets loud.
- **Progress:** shows the time left, and *Show in folder* opens the result when it's done.

## Safety
- **Undo/redo:** works for every edit, up to 200 steps.
- **Autosave:** saves every 30 seconds and offers to recover your edit after a crash.
- **Originals:** your recordings are never modified. Projects are saved as `.killcam` files, and v1 projects still open.

## Shortcuts (F1 in the app)
| Key | Action |
|---|---|
| Space / K | Play / pause |
| J / L | Back / forward 5 s |
| ← / → | Previous / next frame |
| ↑ / ↓ | Previous / next cut |
| I / O | Mark In / Out |
| A | Add marked range to timeline |
| S | Split at playhead |
| Q / W | Trim clip start / end to playhead |
| Del | Delete clip |
| Ctrl+D | Duplicate clip |
| Ctrl+Z / Ctrl+Shift+Z | Undo / redo |
| = / − | Zoom timeline in / out |
| Shift+Z | Fit timeline |
| Ctrl+E | Export |

## Code layout
- `killcam/engine.py`: the FFmpeg engine (analysis, highlights, export). It has no UI code, so the Android version can share its design.
- `killcam/timeline.py`: the custom timeline.
- `killcam/monitor.py`: the Source/Program monitor.
- `killcam/app.py`: the main window, inspector, highlights panel, export dialog, undo and autosave.
- `killcam/theme.py`, `killcam/assets.py`: styling and background thumbnail/waveform loading.
