# Killcam 3.2 — Record, Edit & AI-Direct Your Gameplay (Windows)

Turn hours of Warzone, BO6 or any other gameplay into finished edits for TikTok, Shorts, Reels and YouTube.

**Download:** grab `KillcamSetup-x.y.z.exe` from [Releases](../../releases). FFmpeg and the speech model engine are included.

## 🔴 Record
- **Record** the whole session (**Alt+F9**), or arm **Instant Replay** and press **Alt+F10** after a great play to save the last 15 s–5 min. The hotkeys work in-game.
- Uses the same Desktop Duplication capture as OBS, with NVIDIA, AMD or Intel GPU encoding at 30, 60 or 120 fps, at native resolution or 1440p, 1080p or 720p.
- Game audio and your mic are recorded on separate tracks (Mix, Game and Mic). Highlights listen to the game track and captions transcribe only your voice.
- A tray icon, a REC indicator and live audio meters show what's happening. Saved clips land in Media automatically, and full recordings get scanned for highlights.

## 🎮 Game capture & auto sessions (3.2)
- Detects the running game (CoD, Warzone, Delta Force, Valorant, Apex, Fortnite, CS2… or any fullscreen app; add your own .exe).
- **Follow the game**: true game capture (Windows Graphics Capture) — records only the game window, even with Killcam or other windows on top. Falls back to screen capture automatically.
- **Auto-record full sessions**: starts when the game launches, stops when you quit; saved to `Videos\Killcam\<Game>\`.
- **Best-moment clipping**: after a session Killcam reads the kill feed, medals and victory screens (DOUBLE/TRIPLE KILL, kill streaks, HEADSHOT, VICTORY/WINNER) plus gunfire audio, then saves each play as its own clip in `<session> - Highlights\`.
- **Library**: sessions per game with their moments → Edit moments, Auto montage, Quick share (Discord <10 MB, Shorts 9:16, YouTube).

## 🎞 Clips gallery (3.3)
- Moments-style home screen: every highlight, session, replay and shared copy as a card, newest first.
- Hover a card to scrub through it instantly; cards lift with smooth animations.
- Filter by type and game, search, right-click for actions.
- Viewer: play, instant lossless trim, Quick share, Edit in Killcam, show, delete.
- Highlight clips are cut losslessly (no re-encode) — a 15 s 1440p120 clip saves in about a second.

## ⚡ Performance
- Zero-copy GPU recording: Desktop Duplication → NVENC/AMF without copying frames through the CPU (auto-falls back).
- Preview proxies: 1440p/4K, HEVC/AV1 and high-bitrate videos get a light 720p preview copy so playback and scrubbing are smooth. Exports always use the originals. Settings → Performance.
- Hardware video decoding in the monitors; the preview pauses while you record.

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
| **Export** | **MP4, MOV, MKV, WebM, GIF** · **H.264, H.265, AV1, VP9, ProRes** · Discord size targets (10, 25, 50 MB) · shapes 16:9 up to 4K, 9:16 (720p–1440p), 4:5, 1:1, 21:9 and *match source* · 24–120 fps · GPU encoding · batch export of every clip |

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
| Alt+F9 / Alt+F10 | Record / save Instant Replay (in-game, changeable) |
| Ctrl+Shift+R | Start / stop recording |

## Code
| File | What it contains |
|---|---|
| `recorder.py`, `hotkeys.py` | Screen + WASAPI audio capture, Instant Replay ring buffer, global hotkeys |
| `engine.py` | Edit model and FFmpeg export graph (speed ramps, keyframes, overlays, captions, beat pulse, transitions, mix) |
| `autoedit.py` | Offline AI Director |
| `ai.py` | Claude tool-use assistant (21 editing tools, vision) |
| `captions.py` | Whisper transcription and karaoke-style ASS captions |
| `beats.py` | Tempo and beat detection, snap-to-beat |
| `app.py`, `panels.py`, `inspector.py`, `timeline.py`, `monitor.py`, `dialogs.py`, `widgets.py`, `icons.py`, `theme.py` | Interface |

Every push to `main` builds and self-tests the Windows installer on GitHub Actions. The self-test runs a full-feature export and real speech-to-text.
