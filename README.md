# Killcam 3.0 — Pro Gameplay Editor with an AI Director (Windows)

Turn hours of Warzone, BO6 or any other gameplay into finished edits for TikTok, Shorts, Reels and YouTube.

**Download:** grab `KillcamSetup-x.y.z.exe` from [Releases](../../releases). FFmpeg and the speech model engine are included.

## ✨ AI Director
- **Auto Edit** (offline and free): pick a style (Hype, Cinematic or Clean), a length and a format, then press *Generate*. Killcam:
  - finds your best fights
  - opens on a hook and saves the best play for last
  - punch-zooms on each kill and adds slow-mo to the best moment
  - adds hype text and syncs cuts to your music
- **Ask Claude**: describe the edit you want and Claude builds it on your timeline. For example:
  - *"30-second TikTok of my best kills with captions"*
  - *"slow-mo the snipe at 2:14"*
  - *"cut anything boring"*

  Claude can look at frames to check kills, and it uses every editing tool in the app. Each request is a single undo step. To use it, add an Anthropic API key under **Settings**. Anthropic bills usage, and a typical request costs a few cents.

## Tools
| Area | What it does |
|---|---|
| **Highlights** | Finds gunfights, explosions and callouts from the game audio, ranked by intensity. It can also analyze on-screen motion. |
| **Captions** | Turns your mic into captions on your own PC with Whisper. Styles: Hype, Clean, Boxed and Neon, with the current word highlighted. Fix any line with a double-click. |
| **Audio & Music** | Detects the beat, snaps cuts to it and adds a zoom pulse on each beat. Lowers the music when the game gets loud, and normalizes loudness to −14 LUFS. |
| **Overlays** | Logos, stickers, watermarks and picture-in-picture video, with position, size, opacity and fades. |
| **Motion** | Keyframed zoom and pan with smooth easing, one-click Punch-in and Push-in, and slow-mo speed ramps that ease in and out (audio follows the ramp). |
| **Look** | Nine color grades (including Punchy, Cinematic and Night Vision), fades and static punch-in zoom. |
| **Text** | Impact, Bahnschrift and other fonts, outline, box, Pop and Slide animations, and timing. |
| **Timeline** | Tracks: Titles, Video (filmstrip, keyframe diamonds, slow-mo zones), Overlays, Game audio (waveform), Music (beat grid) and Captions. Trim handles, drag to reorder, snapping, zoom. |
| **Monitor** | **Source** shows the raw recording with In/Out marks and highlight markers. **Timeline** plays the live edit in the export shape, with text, captions, overlays, zoom and app safe areas. |
| **Export** | Formats from 720p to 4K, at 30, 60 or 120 fps. Encoders: NVIDIA, AMD, Intel or CPU. Batch mode exports every clip as its own Short. |

Projects autosave every 30 seconds and recover after a crash. Undo and redo cover every edit. Your recordings are never changed.

## Shortcuts (F1 in the app)
| Key | Action |
|---|---|
| Space / K | Play / pause |
| J / L | Back / forward 5 s |
| ← / → | Previous / next frame |
| ↑ / ↓ | Previous / next cut |
| I / O / A | Mark In / Mark Out / add the marked range |
| S | Split at playhead |
| Q / W | Trim clip start / end to playhead |
| R | Slow-mo ramp at playhead |
| Ctrl+K | Zoom keyframe at playhead |
| B | Snap cuts to beats |
| N | Toggle snapping |
| Ctrl+D | Duplicate clip |
| Del | Delete clip |
| Ctrl+Z / Ctrl+Shift+Z | Undo / redo |
| Alt+1…6 | Switch panels |
| Ctrl+L | Ask Claude |
| Ctrl+E | Export |

## Code
| File | What it contains |
|---|---|
| `engine.py` | Edit model and FFmpeg export graph (speed ramps, keyframes, overlays, captions, beat pulse, transitions, mix) |
| `autoedit.py` | Offline AI Director |
| `ai.py` | Claude tool-use assistant (21 editing tools, vision) |
| `captions.py` | Whisper transcription and karaoke-style ASS captions |
| `beats.py` | Tempo and beat detection, snap-to-beat |
| `app.py`, `panels.py`, `inspector.py`, `timeline.py`, `monitor.py`, `dialogs.py`, `widgets.py`, `icons.py`, `theme.py` | Interface |

Every push to `main` builds and self-tests the Windows installer on GitHub Actions. The self-test runs a full-feature export and real speech-to-text.
