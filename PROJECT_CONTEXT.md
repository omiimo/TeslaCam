# Tesla Dashcam Composer - Project Context

> **Scope**: Legacy CLI reference. The integrated desktop player, export and upload paths are described in [DESKTOP_GUIDE.md](DESKTOP_GUIDE.md).
> Last updated: 2026-02-21

---

## Project Overview

A cross-platform Python tool that combines Tesla's 6 dashcam camera angles into composite videos.
Script location: `tesla_dashcam_composer.py` (inside TeslaCam directory)

**Key design goals (current version):**
- **Cross-platform** - runs on Windows and macOS (Apple Silicon M-series supported)
- **Fixed target sizes** - match the listed camera dimensions; labels, FPS conversion and default encoding are not lossless
- **Front-dominant layout** - front camera at 2x size (4x pixel area), centered in car-mapped grid
- **Car-mapped positioning** - cameras arranged to match real Tesla camera positions
- **Configurable FPS** - default 36 fps; supports `--fps auto` (detect from clips) or explicit value
- **GPU acceleration** - NVIDIA NVENC on Windows, Apple VideoToolbox on macOS, via `--gpu`
- **Flexible modes** - per-event video OR per-day merged video
- **Processing tracking** - SQLite DB tracks completed videos; avoids re-processing (survives output deletion)
- **Auto-generated reports** - Markdown processing reports with system info, timing, and performance stats
- **Organised output** - sub-folder hierarchy by source and date
- **Rich overlays** - event metadata from `event.json` displayed in dedicated panel

---

## Tesla Dashcam File Structure

```
D:\TESLADRIVE\TeslaCam\
+-- SavedClips/            <- Source footage (user-saved events)
|   +-- YYYY-MM-DD_HH-MM-SS/     <- Event folder
|       +-- event.json
|       +-- thumb.png
|       +-- YYYY-MM-DD_HH-MM-SS-front.mp4
|       +-- YYYY-MM-DD_HH-MM-SS-back.mp4
|       +-- YYYY-MM-DD_HH-MM-SS-left_repeater.mp4
|       +-- YYYY-MM-DD_HH-MM-SS-right_repeater.mp4
|       +-- YYYY-MM-DD_HH-MM-SS-left_pillar.mp4
|       +-- YYYY-MM-DD_HH-MM-SS-right_pillar.mp4
|       +-- ... (more ~1 min clip groups)
+-- SentryClips/           <- Sentry mode (same structure)
+-- RecentClips/           <- Rolling buffer (same structure)
+-- EncryptedClips/
+-- Photobooth/
+-- ComposedVideos/        <- OUTPUT (sub-folder hierarchy)
|   +-- SavedClips/
|   |   +-- 2026-02-20/
|   |       +-- Tesla_Dashcam_2026-02-20_08-58-53.mp4  <- event mode
|   |       +-- Tesla_Dashcam_2026-02-20_09-17-57.mp4
|   |       +-- Tesla_Dashcam_2026-02-20.mp4            <- day mode
|   +-- SentryClips/
|   +-- RecentClips/
|   +-- processing_history.db                            <- SQLite tracking DB
|   +-- processing_report.md                             <- latest session report
|   +-- reports/                                         <- all session reports
|       +-- report_2026-02-21_17-49-25.md
+-- tesla_dashcam_composer.py
+-- PROJECT_CONTEXT.md
+-- USER_GUIDE.md
```

### Camera Specs

| Camera           | Position              | Native Resolution | FPS                 |
|------------------|-----------------------|-------------------|---------------------|
| `front`          | Front bumper, center  | 2896 x 1876       | 24-36 fps (varies)  |
| `back`           | Rear license plate    | 1448 x 938        | 24-36 fps (varies)  |
| `left_repeater`  | Left fender mirror    | 1448 x 938        | 24-36 fps (varies)  |
| `right_repeater` | Right fender mirror   | 1448 x 938        | 24-36 fps (varies)  |
| `left_pillar`    | Left B-pillar         | 1448 x 938        | 24-36 fps (varies)  |
| `right_pillar`   | Right B-pillar        | 1448 x 938        | 24-36 fps (varies)  |

- Front camera is exactly 2x the resolution of all other cameras (4x pixel area)
- All cameras record H.264 codec
- Clips are approximately 60 seconds each
- Tesla cameras switch between 24 fps and 36 fps depending on conditions (~82% at 24fps, ~16% at 36fps)
- All 6 cameras share the same framerate at any given time
- Output default is 36 fps to preserve full smoothness from 36fps clips; configurable via `--fps`

### event.json Format

```json
{
    "timestamp": "2026-02-20T08:58:51",
    "city": "15. Bezirk Rudolfsheim-Funfhaus",
    "street": "Felberstrasse",
    "est_lat": "48.1958",
    "est_lon": "16.3295",
    "reason": "user_interaction_dashcam_multifunction_selected",
    "camera": "0"
}
```

Known `reason` values:
- `user_interaction_dashcam_multifunction_selected` - Manual save
- `user_interaction_dashcam_icon_tapped` - Manual save (touchscreen)
- `user_interaction_honk` - Honk triggered save
- `sentry_aware_object_detection` - Sentry mode object detection

---

## Composite Video Layout

### Canvas: **5792 x 2814 px** (~2:1 cinematic ultrawide)

```
+--------------+----------------------------+--------------+
|LEFT REPEATER |         FRONT              |RIGHT REPEATER|
| 1448 x 938   |      2896 x 1876          | 1448 x 938   |
+--------------+       (center)             +--------------+
|LEFT PILLAR   |                            |RIGHT PILLAR  |
| 1448 x 938   |                            | 1448 x 938   |
+--------------+----------------------------+--------------+
|  EVENT INFO  |         BACK               |   LOCATION   |
| 1448 x 938   | (1448x938 centered in      | 1448 x 938   |
|              |  2896x938 padded area)     |              |
+--------------+----------------------------+--------------+
```

**Layout logic:**
- **Front camera** centered at native 2896x1876 - dominant view, no scaling
- **Left cameras** (repeater + pillar) stacked on the left at native 1448x938
- **Right cameras** (repeater + pillar) stacked on the right at native 1448x938
- **Back camera** centered at native 1448x938 in a 2896x938 padded area (bottom center)
- **Event Info panel** (bottom-left, 1448x938): event name, timestamp, reason, clip count
- **Location panel** (bottom-right, 1448x938): street, city, GPS coordinates, event label
- Gray grid lines (4px) separate all panels
- Camera arrangement maps to real Tesla camera positions

**Why this layout:**
- Cameras are positioned to match their physical location on the car
- Front camera is the primary driving view and Tesla's highest-resolution camera
- 2:1 ultrawide aspect ratio is cinematic and modern (common in phones/displays)
- Front camera's 2x resolution means it naturally occupies double the visual space
- The listed camera dimensions fit the canvas, but dimensions alone do not ensure pixel fidelity
- Bottom corner panels use otherwise-wasted space for useful metadata
- Metadata split into Event Info (left) and Location (right) for clarity

---

## Processing Modes

### `--mode event` (default)
One output video per event folder. Output goes to:
```
ComposedVideos/{source}/{YYYY-MM-DD}/Tesla_Dashcam_{YYYY-MM-DD_HH-MM-SS}.mp4
```

### `--mode day`
All event folders for a calendar day merged into one video. Output goes to:
```
ComposedVideos/{source}/{YYYY-MM-DD}/Tesla_Dashcam_{YYYY-MM-DD}.mp4
```

### Supported Sources
- `SavedClips` (default) - manually saved events
- `SentryClips` - sentry mode recordings
- `RecentClips` - rolling buffer clips

---

## Technical Implementation

### Processing Pipeline

1. **Scan** selected source directory; group event folders by date
2. **Discover clips** - find all timestamp groups with all 6 camera files present
3. **Concat files** - one ffmpeg concat-demuxer `.txt` per camera
4. **Filter complex** - build ffmpeg filter graph:
   - `setpts=PTS-STARTPTS` - reset timestamps after concat
   - `fps=N` - normalize all cameras to target fps (default 36; prevents playback issues)
   - `scale` - fit to cell dimensions with `force_original_aspect_ratio=decrease`
   - `pad` - exact cell size, letterbox/pillarbox with black
   - Front camera: native 2896x1876 (no extra padding)
   - Back camera: pad to 2896x938 (centered, black sides)
   - Two generated `color` source panels (1448x938 each) for metadata
   - `drawtext` - camera label overlays on each cell
   - `drawtext` - event metadata on generated color panels
   - `xstack` - assemble 8 streams into car-mapped widescreen grid
   - `drawbox` - grid separator lines
5. **Encode**:
   - CPU: libx264, CRF 18, preset slow
   - GPU (Windows): hevc_nvenc (HEVC), CQ 18, preset p7, VBR, maxrate 200M
   - GPU (macOS): hevc_videotoolbox (HEVC), quality-mapped from CQ, hvc1 tag
6. **Track** - record success in SQLite tracking DB
7. **Output** to organised sub-folder
8. **Report** - generate Markdown processing report with system info and performance

### xstack Tiling (perfect coverage, no gaps)

```
lr(1448x938)      at (0, 0)           <- left repeater
front(2896x1876)  at (1448, 0)        <- front centered
rr(1448x938)      at (4344, 0)        <- right repeater
lp(1448x938)      at (0, 938)         <- left pillar
rp(1448x938)      at (4344, 938)      <- right pillar
meta_l(1448x938)  at (0, 1876)        <- event info panel
back(2896x938)    at (1448, 1876)     <- back centered with padding
meta_r(1448x938)  at (4344, 1876)     <- location panel
```

### Key Design Decisions

- **Car-mapped layout**: Cameras arranged to match their physical position on the Tesla. Left cameras on the left, right cameras on the right, front centered, back below. Makes the composite intuitive to read.
- **Dual metadata panels**: Event info (left) and location (right) are generated as `color=black` source streams with `drawtext` overlays, using `xstack shortest=1` to stop when video inputs end.
- **FPS normalization**: All 6 cameras are normalized to the target fps (default 36) via the `fps` filter BEFORE xstack. This prevents the broken framerate issue (137+ fps) that occurs when combining streams with different framerates via `fps_mode passthrough`. The `--fps auto` option probes front camera clips to detect the max source framerate and rounds to the nearest common rate (36/30/24).
- **HEVC encoding (GPU)**: h264_nvenc has a 4096px max width limit on NVIDIA GPUs. hevc_nvenc supports up to 8192px, needed for the 5792px canvas. On macOS, hevc_videotoolbox provides native Apple Silicon hardware encoding. Both produce HEVC with hvc1 tag for broad compatibility.
- **Cross-platform support**: Platform detection (`sys.platform`) selects the right font path (`arial.ttf` on Windows, `Helvetica.ttc` on macOS), GPU encoder, FFmpeg search paths, and default directories. Single script works on both platforms.
- **Processing tracking (SQLite)**: A `processing_history.db` in the output directory records every successful encode. Before processing, the DB is checked to skip already-completed videos. `--force` overrides this. Tracking is independent of output file existence - users can delete composed videos (e.g. after uploading elsewhere) without losing the processing history.
- **Auto-generated reports**: Each session produces a Markdown report in `ComposedVideos/reports/` with system config, encoding settings, per-video timing/size, and performance summary. A `processing_report.md` in the output root always contains the latest report.
- **~2:1 ultrawide aspect ratio** (5792:2814 = ~2.058:1): Cinematic format that accommodates the front camera's dominant position naturally. Works well on modern widescreen displays.
- **Legacy fixed layout**: Sources with different dimensions scale to fit. Desktop exports instead grow the canvas to retain source dimensions.
- **concat demuxer** (not concat filter): efficient sequential joining without re-encoding
- **`force_original_aspect_ratio=decrease` + `pad`**: safe scaling that never distorts or crops
- **GPU VBR mode**: NVENC `-rc vbr -cq N` gives quality-based variable bitrate
- Audio from front camera only (`0:a?` - optional, won't fail if missing)
- `movflags=+faststart` for web/streaming-friendly MP4

### Dependencies

| Dependency | Version | Install (Windows)                | Install (macOS)         |
|------------|---------|----------------------------------|-------------------------|
| Python     | 3.7+    | `winget install Python.Python.3.12` | `brew install python`   |
| FFmpeg     | 5.0+    | `winget install Gyan.FFmpeg`     | `brew install ffmpeg`   |

### Output Video Specs

| Property         | Value                                    |
|------------------|------------------------------------------|
| Canvas           | 5792 x 2814 px  (~2:1 ultrawide)        |
| Front cell       | 2896 x 1876 px  (exact native, centered)  |
| Side cells       | 1448 x 938 px   (exact native)             |
| Back cell        | 1448 x 938 px centered in 2896x938 area   |
| Event Info panel | 1448 x 938 px   (bottom-left, generated)   |
| Location panel   | 1448 x 938 px   (bottom-right, generated)  |
| Frame Rate       | 36 fps (default; configurable via --fps) |
| Video Codec (CPU)| H.264 libx264, CRF 18, preset slow      |
| Video Codec (GPU)| Windows: HEVC hevc_nvenc, CQ 18, VBR p7, hvc1 |
|                  | macOS: HEVC hevc_videotoolbox, quality-mapped, hvc1 |
| Audio            | AAC 192 kbps stereo (from front camera)  |
| Container        | MP4, faststart                           |

---

## Data Inventory (as of 2026-02-21)

| Date       | Events | Clips | Est. Duration |
|------------|--------|-------|---------------|
| 2025-12-06 | 4      | 44    | ~44 min       |
| 2025-12-12 | 1      | 11    | ~11 min       |
| 2025-12-22 | 7      | 67    | ~67 min       |
| 2025-12-23 | 10     | 110   | ~110 min      |
| 2025-12-24 | 3      | 30    | ~30 min       |
| 2025-12-26 | 1      | 11    | ~11 min       |
| 2025-12-27 | 1      | 11    | ~11 min       |
| 2026-01-01 | 1      | 6     | ~6 min        |
| 2026-01-02 | 1      | 11    | ~11 min       |
| 2026-01-03 | 2      | 14    | ~14 min       |
| 2026-01-09 | 1      | 11    | ~11 min       |
| 2026-01-13 | 1      | 1     | ~1 min        |
| 2026-01-14 | 1      | 3     | ~3 min        |
| 2026-01-20 | 1      | 3     | ~3 min        |
| 2026-01-30 | 1      | 5     | ~5 min        |
| 2026-02-15 | 1      | 6     | ~6 min        |
| 2026-02-17 | 1      | 3     | ~3 min        |
| 2026-02-20 | 2      | 15    | ~15 min       |

**Total**: 18 days of SavedClips - plus additional SentryClips coverage

---

## Future Enhancement Ideas

- [x] ~~Skip already-processed files~~ → SQLite tracking DB with `--force` override
- [ ] Parallel processing of multiple events/days
- [ ] Overlay a running clock from clip filename timestamps
- [ ] GPS track overlay on back camera using est_lat/est_lon
- [ ] Configurable output resolution scaling (e.g. half-res canvas)
- [ ] Thumbnail/preview generation per event
- [ ] Web dashboard to browse and play composed videos
- [ ] Trim mode: extract a specific time range from an event
- [ ] Batch progress logging to a JSON report file
