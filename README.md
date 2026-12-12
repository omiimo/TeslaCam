<p align="center">
  <img src="https://img.shields.io/badge/Tesla-Dashcam_Composer-cc0000?style=for-the-badge&logo=tesla&logoColor=white" alt="Tesla Dashcam Composer" />
</p>

<h1 align="center">Tesla Dashcam Composer</h1>

<p align="center">
  <b>Watch your cameras together, or export one car-mapped ultrawide video.</b>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.7+-3776AB?logo=python&logoColor=white" alt="Python 3.7+" />
  <img src="https://img.shields.io/badge/ffmpeg-5.0+-007808?logo=ffmpeg&logoColor=white" alt="FFmpeg 5.0+" />
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS-lightgrey?logo=windows&logoColor=white" alt="Platform" />
  <img src="https://img.shields.io/badge/GPU-NVENC%20%7C%20VideoToolbox-76B900?logo=nvidia&logoColor=white" alt="GPU Acceleration" />
  <img src="https://img.shields.io/badge/license-MIT-blue" alt="License" />
</p>

---

## Desktop app

**Watch first:** open a drive or folder, choose an event or day, and play the original camera files in sync. No rendering, account or output folder is required. Export a high-quality H.264 MP4 for viewing/YouTube, or a separate **`.master.mp4`** with FFV1, exact 24/36 fps or mixed camera timing, and original front PCM. Only a prepared upload copy is eligible for the private-by-default YouTube flow. See the [desktop guide](DESKTOP_GUIDE.md) for portable builds, supported lossless inputs, privacy choices and safe cleanup. The commands below document the **legacy CLI**.

## Output Layout

The composer creates a **5792 × 2814 px** (~2:1 cinematic ultrawide) canvas with cameras mapped to their real positions on the car:

```
+--------------+----------------------------+--------------+
|LEFT REPEATER |           FRONT            |RIGHT REPEATER|
| 1448 × 938   |       2896 × 1876         | 1448 × 938   |
+--------------+        (center)            +--------------+
| LEFT PILLAR  |                            | RIGHT PILLAR |
| 1448 × 938   |                            | 1448 × 938   |
+--------------+----------------------------+--------------+
|  EVENT INFO  |           BACK             |   LOCATION   |
|  Time, Reason|   (centered, native res)   | Street, City |
|  Clip count  |                            | GPS coords   |
+--------------+----------------------------+--------------+
```

- **Front camera** dominates at native 2896 × 1876 (2× resolution, 4× pixel area)
- **Side cameras** at native 1448 × 938, stacked to match physical position
- **Back camera** centered at native resolution in a padded bottom-center area
- **Event Info** and **Location** panels overlay metadata from `event.json`
- **Audio** from the front camera (the only Tesla camera with a microphone)

> These are the CLI's fixed target dimensions. Other inputs are scaled to fit; labels and grid lines alter pixels, and the default encoder is lossy.

---

## Features

- **All 6 cameras** composed into a single widescreen video
- **Large output canvas** for the listed camera sizes; resolution and compression quality are different
- **Car-mapped layout** — cameras positioned to match real Tesla positions
- **GPU acceleration** — NVIDIA NVENC (Windows) / Apple VideoToolbox (macOS)
- **Cross-platform** — Windows & macOS (Apple Silicon supported)
- **Smart tracking** — SQLite database skips already-processed events
- **Two modes** — per-event videos or full-day merged videos
- **Rich overlays** — event time, location, trigger reason, GPS coordinates
- **Auto-generated reports** — Markdown reports with system info & performance stats
- **Configurable** — FPS, quality (CRF), preset, output directory
- **Dry-run mode** — preview the task list without encoding
- **Auto-setup** — prompts to install dependencies if missing

---

## Quick Start

### 1. Install Dependencies

<details>
<summary><b>Automatic setup (recommended)</b></summary>

**macOS:**

```bash
bash setup_mac.sh
```

Installs Xcode CLT, Homebrew, Python 3, and `ffmpeg-full` (with drawtext + VideoToolbox).

**Windows** (PowerShell as Administrator):

```powershell
powershell -ExecutionPolicy Bypass -File setup_windows.ps1
```

Installs Python 3 and FFmpeg Gyan full build (with drawtext + NVENC) via winget.

</details>

<details>
<summary><b>Manual setup</b></summary>

| Dependency | Minimum | Windows                              | macOS                               |
|------------|---------|--------------------------------------|-------------------------------------|
| Python     | 3.7+    | `winget install Python.Python.3.12`  | `brew install python`               |
| FFmpeg     | 5.0+    | `winget install Gyan.FFmpeg`         | `brew install ffmpeg-full`*         |

\*macOS needs the `ffmpeg-full` formula from `homebrew-ffmpeg/ffmpeg` tap for drawtext filter and VideoToolbox GPU encoding.

Restart your terminal after installing so the commands are on your PATH.

</details>

### 2. Run It

The script needs to know where your Tesla dashcam footage lives (the `TeslaCam` folder) and where to put the composed videos. There are **two ways** to handle this:

#### Option A: Run directly from the TeslaCam directory (simplest)

If you `cd` into your `TeslaCam` folder (where the script lives alongside `SavedClips/`, `SentryClips/`, etc.), everything is auto-detected — no extra flags needed:

```bash
# Windows
cd D:\TESLADRIVE\TeslaCam
python tesla_dashcam_composer.py --list
python tesla_dashcam_composer.py --all --gpu

# macOS
cd /Volumes/TESLADRIVE/TeslaCam
python3 tesla_dashcam_composer.py --all --gpu
```

Input defaults to the script's directory. Output goes to `ComposedVideos/` inside that same directory.

#### Option B: Run from anywhere using `--input` and `--output`

If you want to run the script from a different location, or your footage is on a different drive, use `--input` to point to your `TeslaCam` folder and optionally `--output` to control where composed videos are saved:

```bash
# Point to TeslaCam folder on a USB drive, output to local disk
python tesla_dashcam_composer.py --input "D:\TESLADRIVE\TeslaCam" --output "C:\Videos\Tesla" --all --gpu

# macOS: footage on USB, output to Desktop
python3 tesla_dashcam_composer.py --input /Volumes/TESLADRIVE/TeslaCam --output ~/Desktop/TeslaVideos --all --gpu
```

If you omit `--output`, composed videos are saved to `ComposedVideos/` inside the `--input` directory.

> **How paths work:**
> - `--input` = root TeslaCam folder (must contain `SavedClips/`, `SentryClips/`, etc.)
> - `--source` = which subfolder to process (`SavedClips`, `SentryClips`, or `RecentClips`)
> - `--output` = where composed videos are saved (default: `{input}/ComposedVideos/`)
>
> The script reads from `{input}/{source}/` and writes to `{output}/{source}/{date}/`.

---

## Usage

```
python tesla_dashcam_composer.py [OPTIONS]
```

### Options

| Option              | Short | Description                                        | Default        |
|---------------------|-------|----------------------------------------------------|----------------|
| `--input PATH`      | `-i`  | Root TeslaCam directory (contains `SavedClips/` etc.) | Script's own directory |
| `--output PATH`     | `-o`  | Where to save composed videos                      | `{input}/ComposedVideos/` |
| `--source NAME`     | `-s`  | Which subfolder to process: `SavedClips`, `SentryClips`, `RecentClips` | `SavedClips` |
| `--list`            | `-l`  | List available dates/events and exit               | —              |
| `--mode event\|day` | `-m`  | One video per event, or one merged video per day   | `event`        |
| `--event NAME`      | `-e`  | Process a single event folder                      | —              |
| `--date YYYY-MM-DD` | `-d`  | Process all events for a date                      | —              |
| `--all`             | `-a`  | Process everything available                       | —              |
| `--force`           | `-f`  | Re-process already-completed events                | —              |
| `--gpu`             |       | GPU encoding (NVENC on Win, VideoToolbox on Mac)   | CPU            |
| `--fps N\|auto`     |       | Target frame rate (`36`, `auto`, or any integer)   | `36`           |
| `--crf N`           |       | Quality level (0 = highest, 18 = default, 28 = smaller; not an archival guarantee) | `18`   |
| `--preset NAME`     |       | CPU encoding speed (ignored with `--gpu`)          | `slow`         |
| `--dry-run`         |       | Preview task list without encoding                 | —              |

### Modes

| Mode    | Output                             | Best For                      |
|---------|------------------------------------|-------------------------------|
| `event` | One video per event folder         | Reviewing individual incidents |
| `day`   | One merged video per calendar day  | Full-day summary playback     |

### Sources

| Source        | Contents                   |
|---------------|----------------------------|
| `SavedClips`  | Manually saved events      |
| `SentryClips` | Sentry mode detections     |
| `RecentClips` | Rolling buffer recordings  |

---

## Examples

```bash
# GPU encode all saved clips (most common)
python tesla_dashcam_composer.py --all --gpu

# Single event with GPU
python tesla_dashcam_composer.py --event 2026-02-20_08-58-53 --gpu

# All sentry clips merged by day
python tesla_dashcam_composer.py --source SentryClips --mode day --all --gpu

# Preview without encoding
python tesla_dashcam_composer.py --all --dry-run

# Smaller files (higher CRF = more compression)
python tesla_dashcam_composer.py --all --gpu --crf 23

# Auto-detect FPS from source clips
python tesla_dashcam_composer.py --all --gpu --fps auto

# Run from anywhere — point to TeslaCam folder on USB drive
python tesla_dashcam_composer.py --input "D:\TESLADRIVE\TeslaCam" --all --gpu

# Run from anywhere — custom input AND output directories
python tesla_dashcam_composer.py --input "D:\TESLADRIVE\TeslaCam" --output "C:\Videos\Tesla" --all --gpu

# Force re-process everything
python tesla_dashcam_composer.py --all --gpu --force

# Process all three sources
python tesla_dashcam_composer.py --source SavedClips  --all --gpu
python tesla_dashcam_composer.py --source SentryClips --all --gpu
python tesla_dashcam_composer.py --source RecentClips --all --gpu
```

---

## GPU Encoding

| Platform | Encoder              | Codec | Notes                                    |
|----------|----------------------|-------|------------------------------------------|
| Windows  | `hevc_nvenc` (NVIDIA)| HEVC  | Requires NVIDIA GPU + up-to-date drivers |
| macOS    | `hevc_videotoolbox`  | HEVC  | Apple Silicon (M1/M2/M3/M4) only        |
| Fallback | `libx264` (CPU)      | H.264 | Works everywhere, 5–8× slower           |

GPU encoding is **5–8× faster** than CPU with comparable quality. Always use `--gpu` if your hardware supports it.

> **Why HEVC?** The 5792px-wide canvas exceeds H.264 NVENC's 4096px limit. HEVC supports up to 8192px and provides better compression at the same quality.

---

## Quality Guide

| CRF | Quality             | File Size | Notes           |
|-----|---------------------|-----------|-----------------|
| 0   | Highest             | Enormous  | The CLI still applies filters; GPU modes are not guaranteed lossless |
| **18** | **High quality** | **Large** | **Default, lossy**  |
| 23  | Very good           | Moderate  | Good balance    |
| 28  | Good                | Smaller   | Save disk space |

---

## Output Structure

Output is written to `{output}/{source}/{date}/`. By default, `{output}` is `ComposedVideos/` inside your TeslaCam directory:

```
TeslaCam/                              ← --input (default: script directory)
├── SavedClips/                        ← source footage (read by the script)
│   └── 2026-02-20_08-58-53/
├── SentryClips/
├── tesla_dashcam_composer.py
└── ComposedVideos/                    ← --output (default: {input}/ComposedVideos/)
    ├── SavedClips/
    │   └── 2026-02-20/
    │       ├── Tesla_Dashcam_2026-02-20_08-58-53.mp4   ← event mode
    │       ├── Tesla_Dashcam_2026-02-20_09-17-57.mp4
    │       └── Tesla_Dashcam_2026-02-20.mp4             ← day mode
    ├── SentryClips/
    │   └── ...
    ├── processing_history.db          ← SQLite tracking database
    ├── processing_report.md           ← latest session report
    └── reports/
        └── report_2026-02-21_17-49-25.md   ← per-session archive
```

---

## Processing Tracking

The script maintains a **SQLite database** (`processing_history.db`) that tracks every processed video:

- **Already-processed events are automatically skipped** — safe to re-run the same command
- **Tracking survives output deletion** — delete composed videos after uploading; the script won't re-process them
- **Use `--force`** to override and re-encode everything

---

## Processing Reports

After each session, a **Markdown report** is generated with:

- Session info (date, duration, mode, source)
- System configuration (OS, CPU, RAM, GPU, FFmpeg version)
- Encoding settings (encoder, quality, FPS, canvas size)
- Per-video stats (clips, duration, encode time, speed, output size)
- Performance summary (totals, averages, wall time)

Reports are saved to `ComposedVideos/reports/` and the latest is always at `ComposedVideos/processing_report.md`.

---

## Performance

### CPU (`libx264 slow`, CRF 18)

| Footage | Approx. Time |
|---------|-------------|
| 1 min   | 2–3 min     |
| 10 min  | 20–30 min   |
| 60 min  | 2–3 hours   |

### GPU (`hevc_nvenc` / `hevc_videotoolbox`, CQ 18)

| Footage | Approx. Time |
|---------|-------------|
| 1 min   | 15–30 sec   |
| 10 min  | 2–5 min     |
| 60 min  | 15–30 min   |

---

## Tesla Camera Specs

| Camera           | Position             | Resolution   | Notes               |
|------------------|----------------------|--------------|----------------------|
| `front`          | Front bumper, center | 2896 × 1876  | 2× res, has audio   |
| `back`           | Rear license plate   | 1448 × 938   |                      |
| `left_repeater`  | Left fender mirror   | 1448 × 938   |                      |
| `right_repeater` | Right fender mirror  | 1448 × 938   |                      |
| `left_pillar`    | Left B-pillar        | 1448 × 938   |                      |
| `right_pillar`   | Right B-pillar       | 1448 × 938   |                      |

All cameras record H.264 at 24–36 fps (varies by conditions). Clips are ~60 seconds each.

---

## Troubleshooting

<details>
<summary><b>"Python was not found"</b></summary>

**Windows:** Disable the Windows Store Python stub: Settings → Apps → Advanced app settings → App execution aliases → turn off `python.exe`. Or use the full path:

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" tesla_dashcam_composer.py --list
```

**macOS:** Use `python3` instead of `python`.

</details>

<details>
<summary><b>"ffmpeg not found"</b></summary>

Restart your terminal after installing. On Windows, refresh PATH:

```powershell
$env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" +
            [System.Environment]::GetEnvironmentVariable("Path","User")
```

On macOS: `brew install ffmpeg`

</details>

<details>
<summary><b>GPU encoder not found</b></summary>

**Windows (NVENC):** Install the Gyan full build: `winget install Gyan.FFmpeg`. Ensure NVIDIA drivers are up to date.

**macOS (VideoToolbox):** Requires Apple Silicon (M1+). Run `brew upgrade ffmpeg`. Not available on Intel Macs.

</details>

<details>
<summary><b>"No complete clip sets found"</b></summary>

An event folder is missing one or more camera files. This can happen if the USB drive was removed during recording, a camera was obstructed, or files were manually deleted. All 6 cameras must be present for each clip group.

</details>

<details>
<summary><b>"Nothing to process (all tasks already completed)"</b></summary>

All events are tracked as processed. Use `--force` to re-process:

```bash
python tesla_dashcam_composer.py --all --gpu --force
```

</details>

<details>
<summary><b>Files are very large</b></summary>

Use a higher CRF value (23 is a good balance):

```bash
python tesla_dashcam_composer.py --all --gpu --crf 23
```

</details>

<details>
<summary><b>Encoding is very slow</b></summary>

Use GPU encoding (`--gpu`) or a faster CPU preset:

```bash
python tesla_dashcam_composer.py --all --preset ultrafast --crf 23
```

</details>

---

## Tips

- Start with `--list` to see what's available
- Use `--dry-run` to preview before committing to a long encode
- Process one event first to verify quality before running `--all`
- Always use `--gpu` if your hardware supports it (5–8× faster)
- CRF 18 (default) is high quality but lossy — try CRF 23 for a smaller file
- The tracking database persists even if you delete output videos
- Check `ComposedVideos/processing_report.md` for detailed session stats

---

## Contributing

Contributions are welcome! Feel free to:

1. **Fork** this repository
2. **Create** a feature branch (`git checkout -b feature/my-feature`)
3. **Commit** your changes (`git commit -am 'Add some feature'`)
4. **Push** to the branch (`git push origin feature/my-feature`)
5. **Open** a Pull Request

### Ideas for Contributions

- Additional layout options (e.g., side-by-side, picture-in-picture)
- Web-based UI / Electron app wrapper
- Timestamp-based clip trimming
- Integration with Tesla API for automatic event enrichment
- Support for additional output formats (WebM, GIF previews)
- Batch processing queue with priority levels

---

## License

This project is open source and available under the [MIT License](LICENSE).

---

<p align="center">
  <sub>Built for the Tesla community. If this tool saved you time, give it a star!</sub>
</p>
