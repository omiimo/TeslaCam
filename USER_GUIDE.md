# Tesla Dashcam Composer - User Guide

This guide covers the legacy CLI. For standalone Watch, native-size export and private YouTube uploads, see the [desktop guide](DESKTOP_GUIDE.md).

Combine six Tesla camera angles into a single fixed-layout composite video, with optional **GPU acceleration**.

**Cross-platform**: runs on Windows (NVIDIA NVENC) and macOS (Apple VideoToolbox). Automatically tracks processed videos and generates detailed reports.

---

## What It Does

Your Tesla saves dashcam footage as separate video files per camera per minute. This tool automatically:

1. Scans your clip folders (`SavedClips`, `SentryClips`, or `RecentClips`)
2. Composes all 6 camera views into a **single widescreen video**
3. Labels each camera on screen
4. Displays event metadata (time, location, trigger reason) from `event.json`
5. Outputs organised into sub-folders by source and date

### Output Layout (5792 x 2814 px - ~2:1 Ultrawide)

```
+--------------+----------------------------+--------------+
|LEFT REPEATER |         FRONT              |RIGHT REPEATER|
| 1448 x 938   |      2896 x 1876          | 1448 x 938   |
+--------------+       (center)             +--------------+
|LEFT PILLAR   |                            |RIGHT PILLAR  |
| 1448 x 938   |                            | 1448 x 938   |
+--------------+----------------------------+--------------+
|  EVENT INFO  |         BACK               |   LOCATION   |
| 1448 x 938   |    (centered, native res)  | 1448 x 938   |
|  Time, Reason|                            | Street, City |
|  Clips count |                            | GPS coords   |
+--------------+----------------------------+--------------+
```

- **Camera layout maps to real Tesla positions** - left cameras on left, right on right
- **Front camera** centered at native 2896x1876 (2x resolution = 4x pixel area)
- **Side cameras** shown at native 1448x938, stacked by side
- **Back camera** centered at native 1448x938 in bottom center area
- **Event Info panel** (bottom-left) shows event name, time, reason, clip count
- **Location panel** (bottom-right) shows street, city, GPS coordinates
- **Fixed target geometry** - matches the sizes above; other sources are scaled, and default MP4 encoding is lossy
- **Audio** from front camera (the only camera with a microphone)
- **36 fps** (default, configurable via `--fps`; normalized for proper playback speed)

---

## Requirements

| Software | Minimum Version | Windows Install                     | macOS Install                |
| -------- | --------------- | ----------------------------------- | ---------------------------- |
| Python   | 3.7+            | `winget install Python.Python.3.12` | `brew install python`        |
| FFmpeg   | 5.0+            | `winget install Gyan.FFmpeg`        | `brew install ffmpeg-full`\* |

\* macOS needs the `ffmpeg-full` formula (from `homebrew-ffmpeg/ffmpeg` tap) for the drawtext filter and VideoToolbox GPU encoding.

### Automatic Setup (recommended)

Setup scripts are included that install **all** dependencies automatically:

**macOS:**

```bash
bash setup_mac.sh
```

Installs: Xcode CLT, Homebrew, Python 3, ffmpeg-full (native ARM64 with drawtext + VideoToolbox).

**Windows (PowerShell as Administrator):**

```powershell
powershell -ExecutionPolicy Bypass -File setup_windows.ps1
```

Installs: Python 3, FFmpeg Gyan full build (drawtext + NVENC) via winget.

> **Automatic trigger**: If you run the main script and ffmpeg is not found, it will offer to run the setup script for you automatically.

### Manual Setup

After installing, **restart your terminal** so commands are on your PATH.

### Verify Installation

**Windows (PowerShell)**:

```powershell
python --version    # Python 3.x
ffmpeg -version     # ffmpeg version ...
```

If `python` isn't found on Windows, use full path:

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" --version
```

**macOS (Terminal)**:

```bash
python3 --version    # Python 3.x
ffmpeg -version      # ffmpeg version ...
```

If `brew` is not installed, get it from https://brew.sh

---

## Quick Start

**Windows:**

```powershell
cd D:\TESLADRIVE\TeslaCam
```

**macOS** (USB drive mount point varies):

```bash
cd /Volumes/TESLADRIVE/TeslaCam
```

### 1. See what's available

```powershell
python tesla_dashcam_composer.py --list
```

### 2. Process one event (default mode)

```powershell
python tesla_dashcam_composer.py --mode event --event 2026-02-20_08-58-53
```

### 3. Process all events for a date

```powershell
python tesla_dashcam_composer.py --mode event --date 2026-02-20
```

### 4. Process an entire day as one merged video

```powershell
python tesla_dashcam_composer.py --mode day --date 2026-02-20
```

### 5. Process everything (all events, all dates)

```powershell
python tesla_dashcam_composer.py --all
```

### 6. Use GPU acceleration

```powershell
python tesla_dashcam_composer.py --all --gpu
```

> Windows uses NVIDIA NVENC (hevc_nvenc), macOS uses Apple VideoToolbox (hevc_videotoolbox). Both produce HEVC/H.265 output.

### 7. Preview without encoding

```powershell
python tesla_dashcam_composer.py --all --dry-run
```

---

## Command Reference

```
python tesla_dashcam_composer.py [OPTIONS]
```

### Options

| Option              | Short | Description                                      | Default                  |
| ------------------- | ----- | ------------------------------------------------ | ------------------------ |
| `--list`            | `-l`  | List all available dates/events and exit         | -                        |
| `--mode event\|day` | `-m`  | Composition mode (see below)                     | `event`                  |
| `--event NAME`      | `-e`  | Process a single event folder by name            | -                        |
| `--date YYYY-MM-DD` | `-d`  | Process all events for a date                    | -                        |
| `--all`             | `-a`  | Process everything available                     | -                        |
| `--force`           | `-f`  | Re-process even if already tracked as completed  | -                        |
| `--source NAME`     | `-s`  | Which clip folder to use                         | `SavedClips`             |
| `--input PATH`      | `-i`  | Root TeslaCam directory                          | auto (script location)   |
| `--output PATH`     | `-o`  | Base output directory                            | `{input}/ComposedVideos` |
| `--gpu`             | -     | GPU encoding (NVENC on Win, VideoToolbox on Mac) | CPU                      |
| `--fps N\|auto`     | -     | Target frame rate (see below)                    | `36`                     |
| `--crf N`           | -     | Quality level (see table below)                  | `18`                     |
| `--preset NAME`     | -     | CPU encoding speed (ignored with --gpu)          | `slow`                   |
| `--dry-run`         | -     | Preview without encoding                         | -                        |

---

### Composition Modes

| Mode    | What it produces                  | Best for                       |
| ------- | --------------------------------- | ------------------------------ |
| `event` | One video per event folder        | Reviewing individual incidents |
| `day`   | One merged video per calendar day | Full-day playback              |

Both modes organise output under:

```
ComposedVideos/{source}/{YYYY-MM-DD}/Tesla_Dashcam_{label}.mp4
```

---

### Source Folders

| Source                 | Contents               |
| ---------------------- | ---------------------- |
| `SavedClips` (default) | Manually saved events  |
| `SentryClips`          | Sentry mode detections |
| `RecentClips`          | Rolling buffer clips   |

---

### Quality (CRF / CQ)

| Value  | Quality               | File Size | Notes                     |
| ------ | --------------------- | --------- | ------------------------- |
| 0      | Highest               | Enormous  | Filters still change pixels; not a source archive |
| **18** | **High quality**      | **Large** | **Default, lossy** |
| 23     | Very good             | Moderate  | Good balance              |
| 28     | Good                  | Smaller   | Save disk space           |
| 35     | Noticeable loss       | Small     | Preview only              |

> The default is **18** (high quality, not lossless). Use `--crf 23` or higher if disk space is a concern.

---

### CPU Preset (--preset)

Applies only when `--gpu` is not used.

| Preset      | Speed        | Compression            |
| ----------- | ------------ | ---------------------- |
| `ultrafast` | Fastest      | Worst (largest files)  |
| `fast`      | Fast         | Reasonable             |
| **`slow`**  | **Balanced** | **Good** - **default** |
| `veryslow`  | Slowest      | Best per MB            |

---

### Frame Rate (--fps)

| Value             | Description                                                                        |
| ----------------- | ---------------------------------------------------------------------------------- |
| **`36`**          | **Default** - preserves full smoothness from Tesla's 36fps clips                   |
| `auto`            | Detect max fps from front camera clips and round to nearest common rate (36/30/24) |
| `24`              | Classic cinema rate; smaller files, drops frames from 36fps source clips           |
| `30`              | Standard video rate; good compromise                                               |
| Any integer 1-120 | Custom rate                                                                        |

```powershell
# Default 36fps (no flag needed)
python tesla_dashcam_composer.py --all --gpu

# Auto-detect from source clips
python tesla_dashcam_composer.py --all --gpu --fps auto

# Explicit 24fps for smaller files
python tesla_dashcam_composer.py --all --gpu --fps 24
```

> **Note**: Tesla cameras switch between 24 fps and 36 fps depending on driving conditions. Using 36 fps (default) ensures zero frame loss from the highest-rate clips.

---

### GPU Encoding (--gpu)

The script auto-detects the appropriate GPU encoder for your platform:

**Windows - NVIDIA NVENC** (`hevc_nvenc`):

- Quality-based VBR (`-rc vbr -cq N`)
- Preset `p7` (best quality NVENC preset)
- Max bitrate 200 Mbps (appropriate for the ultrawide canvas)
- `hvc1` tag for broad compatibility (Apple devices, browsers)
- Recommended for RTX 4070 and similar GPUs

**macOS - Apple VideoToolbox** (`hevc_videotoolbox`):

- Quality-based encoding (`-q:v`)
- CRF/CQ value mapped to VideoToolbox quality scale automatically
- `hvc1` tag for Apple ecosystem compatibility
- Recommended for Apple Silicon (M1/M2/M3) Macs

**Why HEVC instead of H.264?** The canvas is 5792 pixels wide, exceeding h264_nvenc's 4096px limit. HEVC supports up to 8192px and also provides better compression at the same quality.

GPU encoding is **much faster** than CPU and produces comparable quality.

The script will automatically fall back to CPU (libx264/H.264) if no GPU encoder is found.

---

### Processing Tracking

The script maintains a **SQLite database** (`processing_history.db`) in the output directory to track which videos have already been processed. This means:

- **Already-processed events are automatically skipped** - run the same command repeatedly without duplicating work
- **Tracking survives output file deletion** - if you delete composed videos after uploading them, the script still knows they were processed
- **Use `--force` to re-process** - override tracking and re-encode everything

```powershell
# Normal run: skips already-processed events
python tesla_dashcam_composer.py --all --gpu

# Force re-process everything
python tesla_dashcam_composer.py --all --gpu --force
```

The tracking database stores: event name, source, mode, encoder settings, encode time, output size, system info, and timestamp.

---

### Processing Reports

After each session, the script automatically generates a **Markdown processing report** containing:

- **Session info** - date, duration, mode, source, task count
- **System configuration** - OS, CPU, RAM, GPU, Python version, FFmpeg version
- **Encoding settings** - encoder, quality, FPS, canvas size
- **Processed videos table** - event, clips, duration, encode time, speed, output size, status
- **Performance summary** - totals, averages, session wall time
- **Input/output video specs** - camera resolutions, codec details

Reports are saved to:

- `ComposedVideos/processing_report.md` - latest session (overwritten each run)
- `ComposedVideos/reports/report_{timestamp}.md` - permanent per-session archive

---

## Examples

### Fastest GPU encode of all saved clips

```powershell
python tesla_dashcam_composer.py --all --gpu
```

### Single event with GPU

```powershell
python tesla_dashcam_composer.py --mode event --event 2026-02-20_08-58-53 --gpu
```

### All sentry clips, day mode

```powershell
python tesla_dashcam_composer.py --source SentryClips --mode day --all --gpu
```

### Force re-process (override tracking)

```powershell
python tesla_dashcam_composer.py --all --gpu --force
```

### All sources in one pass (run three times)

```powershell
python tesla_dashcam_composer.py --source SavedClips  --all --gpu
python tesla_dashcam_composer.py --source SentryClips --all --gpu
python tesla_dashcam_composer.py --source RecentClips --all --gpu
```

### Smaller files (CRF 23, faster CPU preset)

```powershell
python tesla_dashcam_composer.py --all --crf 23 --preset fast
```

### Custom output directory

```powershell
python tesla_dashcam_composer.py --all --gpu --output "E:\Videos\Tesla"
```

### macOS examples

```bash
# Using python3 on macOS
python3 tesla_dashcam_composer.py --all --gpu

# Custom input from USB drive
python3 tesla_dashcam_composer.py --input /Volumes/TESLADRIVE/TeslaCam --all --gpu

# Output to home directory
python3 tesla_dashcam_composer.py --all --gpu --output ~/Desktop/TeslaVideos
```

---

## Output Structure

```
ComposedVideos/
+-- SavedClips/
|   +-- 2026-02-20/
|   |   +-- Tesla_Dashcam_2026-02-20_08-58-53.mp4   <- event mode
|   |   +-- Tesla_Dashcam_2026-02-20_09-17-57.mp4
|   |   +-- Tesla_Dashcam_2026-02-20.mp4             <- day mode
|   +-- 2026-02-17/
|       +-- Tesla_Dashcam_2026-02-17_08-59-04.mp4
+-- SentryClips/
|   +-- ...
+-- RecentClips/
|   +-- ...
+-- processing_history.db                            <- SQLite tracking DB
+-- processing_report.md                             <- latest session report
+-- reports/
    +-- report_2026-02-21_17-49-25.md                <- per-session archive
    +-- report_2026-02-22_10-15-00.md
```

### Video Specs

| Property        | Value                                       |
| --------------- | ------------------------------------------- |
| Resolution      | 5792 x 2814 px (~2:1 ultrawide)             |
| Front cell      | 2896 x 1876 px (native, 2x dominant size)   |
| Side cells      | 1448 x 938 px (native resolution)           |
| Back cell       | 1448 x 938 px (centered in 2896x938 area)   |
| Metadata        | 2896 x 938 px (bottom-left panel)           |
| Frame Rate      | 36 fps (default; configurable via --fps)    |
| Video (CPU)     | H.264 libx264, CRF 18, preset slow          |
| Video (Win GPU) | HEVC hevc_nvenc, CQ 18, VBR, p7, hvc1       |
| Video (Mac GPU) | HEVC hevc_videotoolbox, quality-based, hvc1 |
| Audio           | AAC 192 kbps stereo (front camera)          |
| Container       | MP4, fast-start                             |

---

## How Long Does It Take?

The ~2:1 ultrawide canvas (5792x2814) is lighter than the old 5.8K square layout.

### CPU (libx264 slow, CRF 18)

| Footage Duration | Approx. Encode Time |
| ---------------- | ------------------- |
| 1 min            | ~2-3 min            |
| 10 min           | ~20-30 min          |
| 60 min           | ~2-3 hours          |

### GPU (hevc_nvenc p7 / hevc_videotoolbox, CQ 18)

| Footage Duration | Approx. Encode Time |
| ---------------- | ------------------- |
| 1 min            | ~15-30 sec          |
| 10 min           | ~2-5 min            |
| 60 min           | ~15-30 min          |

> GPU encoding is 5-8x faster than CPU. Use `--gpu` whenever possible.
> Performance may vary between NVENC (Windows) and VideoToolbox (macOS).

---

## Troubleshooting

### "Python was not found"

**Windows:** Use full path, or disable Windows Store Python stub:

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" tesla_dashcam_composer.py --list
```

Or **Settings -> Apps -> Advanced app settings -> App execution aliases** -> turn off python.exe.

**macOS:** Use `python3` instead of `python`:

```bash
python3 tesla_dashcam_composer.py --list
```

### "ffmpeg not found"

**Windows:** Restart your terminal after installing. Or refresh PATH:

```powershell
$env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" +
            [System.Environment]::GetEnvironmentVariable("Path","User")
```

**macOS:** Install via Homebrew:

```bash
brew install ffmpeg
```

### "hevc_nvenc not found" / GPU fallback (Windows)

Your FFmpeg build may not include NVENC. Use the full version from Gyan.dev:

```powershell
winget install Gyan.FFmpeg
```

Also ensure NVIDIA drivers are up to date.

### "hevc_videotoolbox not found" / GPU fallback (macOS)

Ensure you have Apple Silicon (M1/M2/M3) and a recent FFmpeg build:

```bash
brew upgrade ffmpeg
```

VideoToolbox is not available on Intel Macs.

### Video plays in slow motion

This was fixed in the current version by normalizing all camera streams to a consistent fps before compositing. The default is 36 fps. If you still experience this, ensure you're running the latest version of the script.

### "No complete clip sets found. Skipping."

An event folder is missing one or more camera files. Causes:

- USB drive removed during recording
- Camera obstructed or malfunctioning
- Files manually deleted

The tool requires all 6 cameras to be present for each clip group.

### "Nothing to process (all tasks already completed)"

All events have been previously processed and are tracked in the database. To re-process:

```powershell
python tesla_dashcam_composer.py --all --gpu --force
```

### Files are very large

Use a higher CRF value:

```powershell
python tesla_dashcam_composer.py --all --gpu --crf 23
```

### Encoding is very slow (no GPU)

Switch to GPU:

```powershell
python tesla_dashcam_composer.py --all --gpu
```

Or use a faster CPU preset:

```powershell
python tesla_dashcam_composer.py --all --preset ultrafast --crf 23
```

### Out of disk space

Output to a different drive, or increase CRF:

```powershell
python tesla_dashcam_composer.py --all --gpu --crf 28 --output "C:\Videos\Tesla"
```

### Font not found (macOS)

The script looks for Arial or Helvetica in standard macOS font locations. If text overlays are missing, install Arial (included with Microsoft Office) or ensure `/System/Library/Fonts/Helvetica.ttc` exists.

---

## Tips

- **Start with `--list`** to see what you have
- **`--dry-run`** with `--all` previews the full task list without encoding
- **`--mode event`** is the default and most useful for reviewing incidents
- **`--mode day`** is convenient for a drive-day summary
- **Always use `--gpu`** if you have an NVIDIA GPU (Windows) or Apple Silicon (macOS)
- **CRF 18** (default) is lossy and produces large files - use 23 for a smaller copy
- **Already-processed events are skipped automatically** - safe to re-run the same command
- **Use `--force`** to re-process everything, even if already tracked as completed
- **Check the report** in `ComposedVideos/processing_report.md` for session details and performance stats
- The tracking database (`processing_history.db`) persists even if you delete output videos
- Process one event first to check quality before running `--all`
- On macOS, use `python3` instead of `python`
