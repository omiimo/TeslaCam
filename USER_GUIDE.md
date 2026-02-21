# Tesla Dashcam Composer - User Guide

Combine all 6 Tesla camera angles into a single composite video, at **full native resolution** with **GPU acceleration** support.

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
- **All cameras at native resolution** - zero quality loss
- **Audio** from front camera (the only camera with a microphone)
- **36 fps** (default, configurable via `--fps`; normalized for proper playback speed)

---

## Requirements

| Software | Minimum Version | How to Install                    |
|----------|-----------------|-----------------------------------|
| Python   | 3.7+            | `winget install Python.Python.3.12` |
| FFmpeg   | 5.0+            | `winget install Gyan.FFmpeg`      |

After installing, **restart your terminal** so commands are on your PATH.

### Verify Installation

```powershell
python --version    # Python 3.x
ffmpeg -version     # ffmpeg version ...
```

If `python` isn't found, use full path:
```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" --version
```

---

## Quick Start

```powershell
cd D:\TESLADRIVE\TeslaCam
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

### 6. Use GPU acceleration (NVIDIA RTX 4070 recommended)

```powershell
python tesla_dashcam_composer.py --all --gpu
```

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

| Option | Short | Description | Default |
|--------|-------|-------------|---------|
| `--list` | `-l` | List all available dates/events and exit | - |
| `--mode event\|day` | `-m` | Composition mode (see below) | `event` |
| `--event NAME` | `-e` | Process a single event folder by name | - |
| `--date YYYY-MM-DD` | `-d` | Process all events for a date | - |
| `--all` | `-a` | Process everything available | - |
| `--source NAME` | `-s` | Which clip folder to use | `SavedClips` |
| `--input PATH` | `-i` | Root TeslaCam directory | `D:\TESLADRIVE\TeslaCam` |
| `--output PATH` | `-o` | Base output directory | `D:\TESLADRIVE\TeslaCam\ComposedVideos` |
| `--gpu` | - | Use NVIDIA GPU (hevc_nvenc) encoding | CPU |
| `--fps N\|auto` | - | Target frame rate (see below) | `36` |
| `--crf N` | - | Quality level (see table below) | `18` |
| `--preset NAME` | - | CPU encoding speed (ignored with --gpu) | `slow` |
| `--dry-run` | - | Preview without encoding | - |

---

### Composition Modes

| Mode | What it produces | Best for |
|------|-----------------|----------|
| `event` | One video per event folder | Reviewing individual incidents |
| `day` | One merged video per calendar day | Full-day playback |

Both modes organise output under:
```
ComposedVideos/{source}/{YYYY-MM-DD}/Tesla_Dashcam_{label}.mp4
```

---

### Source Folders

| Source | Contents |
|--------|----------|
| `SavedClips` (default) | Manually saved events |
| `SentryClips` | Sentry mode detections |
| `RecentClips` | Rolling buffer clips |

---

### Quality (CRF / CQ)

| Value | Quality | File Size | Notes |
|-------|---------|-----------|-------|
| 0 | Lossless | Enormous | Archival only |
| **18** | **Visually lossless** | **Large** | **Default - recommended** |
| 23 | Very good | Moderate | Good balance |
| 28 | Good | Smaller | Save disk space |
| 35 | Noticeable loss | Small | Preview only |

> The default is **18** (visually lossless). Use `--crf 23` or higher if disk space is a concern.

---

### CPU Preset (--preset)

Applies only when `--gpu` is not used.

| Preset | Speed | Compression |
|--------|-------|-------------|
| `ultrafast` | Fastest | Worst (largest files) |
| `fast` | Fast | Reasonable |
| **`slow`** | **Balanced** | **Good** - **default** |
| `veryslow` | Slowest | Best per MB |

---

### Frame Rate (--fps)

| Value | Description |
|-------|-------------|
| **`36`** | **Default** - preserves full smoothness from Tesla's 36fps clips |
| `auto` | Detect max fps from front camera clips and round to nearest common rate (36/30/24) |
| `24` | Classic cinema rate; smaller files, drops frames from 36fps source clips |
| `30` | Standard video rate; good compromise |
| Any integer 1-120 | Custom rate |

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

Uses NVIDIA `hevc_nvenc` (HEVC/H.265) with:
- Quality-based VBR (`-rc vbr -cq N`)
- Preset `p7` (best quality NVENC preset)
- Max bitrate 200 Mbps (appropriate for the ultrawide canvas)
- `hvc1` tag for broad compatibility (Apple devices, browsers)

**Why HEVC instead of H.264?** The canvas is 5792 pixels wide, exceeding h264_nvenc's 4096px limit. hevc_nvenc supports up to 8192px and also provides better compression at the same quality.

GPU encoding is **much faster** than CPU and produces comparable quality. Recommended for RTX 4070 and similar.

The script will automatically fall back to CPU (libx264/H.264) if `hevc_nvenc` is not available.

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
    +-- ...
```

### Video Specs

| Property   | Value                                        |
|------------|----------------------------------------------|
| Resolution | 5792 x 2814 px  (~2:1 ultrawide)             |
| Front cell | 2896 x 1876 px  (native, 2x dominant size)   |
| Side cells | 1448 x 938 px   (native resolution)           |
| Back cell  | 1448 x 938 px   (centered in 2896x938 area)  |
| Metadata   | 2896 x 938 px   (bottom-left panel)           |
| Frame Rate | 36 fps (default; configurable via --fps)    |
| Video (CPU)| H.264 libx264, CRF 18, preset slow            |
| Video (GPU)| HEVC hevc_nvenc, CQ 18, VBR, p7, hvc1        |
| Audio      | AAC 192 kbps stereo  (front camera)           |
| Container  | MP4, fast-start                               |

---

## How Long Does It Take?

The ~2:1 ultrawide canvas (5792x2814) is lighter than the old 5.8K square layout.

### CPU (libx264 slow, CRF 18)

| Footage Duration | Approx. Encode Time |
|-----------------|---------------------|
| 1 min           | ~2-3 min            |
| 10 min          | ~20-30 min          |
| 60 min          | ~2-3 hours          |

### GPU (hevc_nvenc p7, CQ 18) - RTX 4070

| Footage Duration | Approx. Encode Time |
|-----------------|---------------------|
| 1 min           | ~15-30 sec          |
| 10 min          | ~2-5 min            |
| 60 min          | ~15-30 min          |

> GPU encoding is 5-8x faster than CPU. Use `--gpu` whenever possible.

---

## Troubleshooting

### "Python was not found"

Use full path, or disable Windows Store Python stub:
```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" tesla_dashcam_composer.py --list
```
Or **Settings -> Apps -> Advanced app settings -> App execution aliases** -> turn off python.exe.

### "ffmpeg not found"

Restart your terminal after installing. Or refresh PATH:
```powershell
$env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" +
            [System.Environment]::GetEnvironmentVariable("Path","User")
```

### "hevc_nvenc not found" / GPU fallback

Your FFmpeg build may not include NVENC. Use the full version from Gyan.dev:
```powershell
winget install Gyan.FFmpeg
```
Also ensure NVIDIA drivers are up to date.

### Video plays in slow motion

This was fixed in the current version by normalizing all camera streams to a consistent fps before compositing. The default is 36 fps. If you still experience this, ensure you're running the latest version of the script.

### "No complete clip sets found. Skipping."

An event folder is missing one or more camera files. Causes:
- USB drive removed during recording
- Camera obstructed or malfunctioning
- Files manually deleted

The tool requires all 6 cameras to be present for each clip group.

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

---

## Tips

- **Start with `--list`** to see what you have
- **`--dry-run`** with `--all` previews the full task list without encoding
- **`--mode event`** is the default and most useful for reviewing incidents
- **`--mode day`** is convenient for a drive-day summary
- **Always use `--gpu`** if you have an NVIDIA GPU - it's dramatically faster
- **CRF 18** (default) is visually lossless but produces large files - use 23 for a good balance
- The script **overwrites** existing output files safely - re-run as needed
- Process one event first to check quality before running `--all`
