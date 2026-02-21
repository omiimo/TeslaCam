#!/usr/bin/env python3
"""
Tesla Dashcam Multi-Camera Composer
====================================
Combines all 6 Tesla camera angles into a single composite video.

NATIVE RESOLUTION - no downscaling, no quality loss:

    Front camera  : 2896 x 1876   (2x resolution of all others)
    Side cameras  : 1448 x 938    (back, repeaters, pillars)

    Composite canvas: 5792 x 2814 px  (~2:1 cinematic ultrawide)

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

    Camera layout maps to real Tesla camera positions:
    Left cameras on left, front centered, right cameras on right.
    Back centered below front. Metadata split into two bottom panels.
    All cameras shown at their native resolution - zero quality loss.

FPS: 36 fps by default (matches Tesla's high-light recording rate).
     Use --fps 24, --fps 30, or --fps auto (detect from source clips).

GPU: use --gpu for NVIDIA HEVC encoding (hevc_nvenc, supports >4K).

MODES:
    event  ->  one video per event folder  (default)
    day    ->  one video per calendar day  (all events of that day merged)

SOURCES:
    SavedClips, SentryClips, RecentClips

OUTPUT STRUCTURE:
    ComposedVideos/
    +-- SavedClips/
    |   +-- 2026-02-20/
    |   |   +-- Tesla_Dashcam_2026-02-20_08-58-53.mp4  (event mode)
    |   |   +-- Tesla_Dashcam_2026-02-20_09-17-57.mp4
    |   |   +-- Tesla_Dashcam_2026-02-20.mp4            (day mode)
    |   +-- ...
    +-- SentryClips/
        +-- ...

Usage:
    python tesla_dashcam_composer.py --list
    python tesla_dashcam_composer.py --mode event --date 2026-02-20
    python tesla_dashcam_composer.py --mode event --event 2026-02-20_08-58-53
    python tesla_dashcam_composer.py --mode day   --date 2026-02-20
    python tesla_dashcam_composer.py --all
    python tesla_dashcam_composer.py --all --gpu
    python tesla_dashcam_composer.py --source SentryClips --all --mode event

Requirements:
    - Python 3.7+
    - FFmpeg 5.0+  (winget install Gyan.FFmpeg)
"""

import os
import sys
import re
import json
import subprocess
import tempfile
import argparse
import shutil
from collections import defaultdict

# --- Camera Configuration -------------------------------------------------

# Input order for ffmpeg (determines stream indices 0-5)
CAMERAS = [
    'front',           # [0] center (dominant)       2896x1876
    'back',            # [1] bottom-center (padded)  1448x938 -> 2896x938
    'left_repeater',   # [2] top-left                1448x938
    'right_repeater',  # [3] top-right               1448x938
    'left_pillar',     # [4] mid-left                1448x938
    'right_pillar',    # [5] mid-right               1448x938
]

# --- Native Resolution Layout ---------------------------------------------
#
#  Front camera: 2896 x 1876  (2x resolution of all others)
#  Other cameras: 1448 x 938  (back, repeaters, pillars)
#
#  Layout: car-mapped widescreen (~2:1 ultrawide)
#
#   +--------------+----------------------------+--------------+
#   |LEFT REPEATER |         FRONT              |RIGHT REPEATER|
#   | 1448 x 938   |      2896 x 1876          | 1448 x 938   |
#   +--------------+       (center)             +--------------+
#   |LEFT PILLAR   |                            |RIGHT PILLAR  |
#   | 1448 x 938   |                            | 1448 x 938   |
#   +--------------+----------------------------+--------------+
#   |  EVENT INFO  |         BACK               |   LOCATION   |
#   | 1448 x 938   | (1448x938 centered in      | 1448 x 938   |
#   |              |  2896x938 padded area)     |              |
#   +--------------+----------------------------+--------------+
#
#  Camera layout maps to real Tesla camera positions:
#  Left cameras on left, front centered, right cameras on right.
#  Back centered below front. Metadata in two bottom corner panels.
#  All cameras at their native resolution - zero quality loss.
#

FRONT_W  = 2896
FRONT_H  = 1876
SIDE_W   = 1448
SIDE_H   = 938

OUTPUT_WIDTH  = FRONT_W + SIDE_W + SIDE_W    # 5792
OUTPUT_HEIGHT = FRONT_H + SIDE_H             # 2814

# Grid styling
GRID_COLOR     = 'gray@0.7'
GRID_THICKNESS = 4

# Frame rate -- default 36 fps (Tesla cameras record at 24 or 36 fps
# depending on lighting conditions; 36 is the max and most common in
# good conditions).  Overridable via --fps CLI argument.
DEFAULT_FPS = 36

# --- Source Folders --------------------------------------------------------

SOURCE_FOLDERS = ['SavedClips', 'SentryClips', 'RecentClips']

# --- Helpers ---------------------------------------------------------------

def find_ffmpeg():
    """Locate ffmpeg executable."""
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg:
        return ffmpeg
    candidates = [
        r'C:\ffmpeg\bin\ffmpeg.exe',
        r'C:\Program Files\ffmpeg\bin\ffmpeg.exe',
        os.path.expanduser(r'~\scoop\apps\ffmpeg\current\bin\ffmpeg.exe'),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    print('ERROR: ffmpeg not found. Install: winget install Gyan.FFmpeg')
    sys.exit(1)


def check_nvenc(ffmpeg_path):
    """Return True if hevc_nvenc encoder is available in this ffmpeg build."""
    try:
        result = subprocess.run(
            [ffmpeg_path, '-hide_banner', '-encoders'],
            capture_output=True, text=True, timeout=10,
        )
        return 'hevc_nvenc' in result.stdout
    except Exception:
        return False


def load_event_json(event_folder):
    """
    Load event.json from an event folder.
    Returns dict with event metadata, or empty dict if missing/invalid.
    """
    json_path = os.path.join(event_folder, 'event.json')
    if not os.path.isfile(json_path):
        return {}
    try:
        with open(json_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def format_reason(reason_str):
    """Convert raw reason code -> readable label."""
    mapping = {
        'user_interaction_dashcam_multifunction_selected': 'Manual Save',
        'user_interaction_dashcam_icon_tapped':            'Manual Save (tap)',
        'user_interaction_honk':                           'Honk',
        'sentry_aware_object_detection':                   'Sentry: Object Detected',
        'sentry_aware_acc_event':                          'Sentry: Acc Event',
    }
    if reason_str in mapping:
        return mapping[reason_str]
    return reason_str.replace('_', ' ').title() if reason_str else ''


def detect_fps(clip_sets, ffmpeg_hint_path=None):
    """
    Detect the best output FPS by probing front camera clips.
    Samples up to 10 clips, finds the maximum real FPS, and rounds
    to the nearest common rate (24, 30, 36).
    Returns int fps value.
    """
    ffprobe = shutil.which('ffprobe')
    if not ffprobe and ffmpeg_hint_path:
        # ffprobe is usually next to ffmpeg
        candidate = ffmpeg_hint_path.replace('ffmpeg', 'ffprobe')
        if os.path.isfile(candidate):
            ffprobe = candidate
    if not ffprobe:
        print('  WARNING: ffprobe not found, using default FPS.')
        return DEFAULT_FPS

    max_fps = 0.0
    # Sample up to 10 evenly-spaced front clips
    step = max(1, len(clip_sets) // 10)
    samples = clip_sets[::step][:10]
    for ts, folder in samples:
        clip_path = os.path.join(folder, f'{ts}-front.mp4')
        if not os.path.isfile(clip_path):
            continue
        try:
            out = subprocess.check_output([
                ffprobe, '-v', 'quiet', '-select_streams', 'v:0',
                '-show_entries', 'stream=nb_frames,duration',
                '-print_format', 'csv=p=0', clip_path,
            ], text=True, timeout=10)
            parts = out.strip().split(',')
            if len(parts) >= 2:
                nb = float(parts[0])
                dur = float(parts[1])
                if dur > 0.5:
                    fps = nb / dur
                    if fps > max_fps and fps < 120:
                        max_fps = fps
        except Exception:
            continue

    if max_fps < 20:
        return DEFAULT_FPS

    # Round to nearest common Tesla FPS
    for target in [36, 30, 24]:
        if max_fps >= target - 1:
            return target
    return DEFAULT_FPS


def escape_drawtext(s):
    """
    Escape a string for safe use inside an ffmpeg drawtext filter value.
    Handles: backslash, single-quote, colon, special chars.
    """
    s = str(s)
    s = s.replace('\\', '\\\\')
    s = s.replace("'",  "\\'")
    s = s.replace(':',  '\\:')
    s = s.replace(',',  '\\,')
    return s


def scan_source_dir(src_dir):
    """
    Scan a clips directory (SavedClips / SentryClips / RecentClips).
    Returns dict: { 'YYYY-MM-DD': { 'event_folder_name': full_path, ... }, ... }
    """
    day_groups = defaultdict(dict)
    if not os.path.isdir(src_dir):
        return {}
    for entry in sorted(os.listdir(src_dir)):
        full_path = os.path.join(src_dir, entry)
        if os.path.isdir(full_path):
            m = re.match(r'^(\d{4}-\d{2}-\d{2})(_\d{2}-\d{2}-\d{2})?$', entry)
            if m:
                date_key = m.group(1)
                day_groups[date_key][entry] = full_path
    return dict(day_groups)


def get_complete_clip_sets(event_folders):
    """
    From a list of event folder paths, return all clip timestamp groups
    where ALL 6 camera files are present.
    Returns sorted list of (timestamp_str, folder_path) tuples.
    """
    clip_sets = []
    for folder in event_folders:
        timestamps = set()
        try:
            entries = os.listdir(folder)
        except OSError:
            continue
        for filename in entries:
            if not filename.endswith('.mp4'):
                continue
            for cam in CAMERAS:
                suffix = f'-{cam}.mp4'
                if filename.endswith(suffix):
                    timestamps.add(filename[:-len(suffix)])
                    break
        for ts in sorted(timestamps):
            if all(
                os.path.isfile(os.path.join(folder, f'{ts}-{cam}.mp4'))
                for cam in CAMERAS
            ):
                clip_sets.append((ts, folder))
    clip_sets.sort(key=lambda x: x[0])
    return clip_sets


def create_concat_files(clip_sets, temp_dir):
    """
    Write one ffmpeg concat-demuxer text file per camera.
    Returns dict: { camera_name: concat_file_path }
    """
    concat_files = {}
    for cam in CAMERAS:
        concat_path = os.path.join(temp_dir, f'concat_{cam}.txt')
        with open(concat_path, 'w', encoding='utf-8') as f:
            for ts, folder in clip_sets:
                clip_path = os.path.join(folder, f'{ts}-{cam}.mp4')
                safe_path = clip_path.replace('\\', '/')
                f.write(f"file '{safe_path}'\n")
        concat_files[cam] = concat_path
    return concat_files


# --- Filter Complex Builder ------------------------------------------------

def build_filter_complex(label_str, event_info=None, clip_count=0,
                         target_fps=DEFAULT_FPS):
    """
    Build the ffmpeg -filter_complex string.

    Layout: car-mapped widescreen (5792 x 2814, ~2:1 ultrawide)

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

    Camera arrangement maps to real Tesla camera positions:
      - Left cameras on the left, right cameras on the right
      - Front centered (dominant view), back centered below
      - Metadata split into two info panels at bottom corners

    Input streams (0-5): front, back, left_repeater, right_repeater,
                         left_pillar, right_pillar
    Generated streams: meta_left, meta_right (color source + drawtext)

    All streams normalized to target_fps before compositing.

    xstack tiling (8 inputs, perfect coverage):
      lr(1448x938)      at (0, 0)
      front(2896x1876)  at (1448, 0)
      rr(1448x938)      at (4344, 0)
      lp(1448x938)      at (0, 938)
      rp(1448x938)      at (4344, 938)
      meta_l(1448x938)  at (0, 1876)
      back(2896x938)    at (1448, 1876)
      meta_r(1448x938)  at (4344, 1876)
    """

    # Font sizes tuned for 5792x2814 canvas
    front_font      = 60
    side_font       = 42
    back_font       = 42
    meta_title_font = 46
    meta_font       = 38

    # Explicit font file - avoids fontconfig dependency on Windows
    # Wrapped in escaped single-quotes so ':' in drive letter is not
    # parsed as a drawtext option delimiter by ffmpeg's filter parser.
    font_file = "\\'C:/Windows/Fonts/arial.ttf\\'"

    # Base text style: white with border + semi-transparent background box
    txt = (
        f'fontfile={font_file}'
        ':fontcolor=white'
        ':borderw=4:bordercolor=black'
        ':box=1:boxcolor=black@0.55:boxborderw=14'
    )
    # Lighter style for metadata info text
    txt_meta = (
        f'fontfile={font_file}'
        ':fontcolor=white@0.95'
        ':borderw=3:bordercolor=black@0.7'
        ':box=1:boxcolor=black@0.45:boxborderw=10'
    )
    # Title style for metadata panel headers
    txt_title = (
        f'fontfile={font_file}'
        ':fontcolor=white'
        ':borderw=4:bordercolor=black@0.8'
        ':box=1:boxcolor=black@0.6:boxborderw=14'
    )

    fps_str = str(target_fps)

    parts = []

    line_gap = meta_font + 18   # vertical spacing between metadata lines

    # -- Left metadata panel: EVENT INFO (generated from color source) ----
    meta_l = (
        f'color=black:s={SIDE_W}x{SIDE_H}:r={fps_str},'
        f'format=yuv420p,'
        f'drawtext=text=\'EVENT INFO\':fontsize={meta_title_font}:{txt_title}'
        f':x=(w-tw)/2:y=30'
    )
    y_pos = 110
    meta_l += (
        f',drawtext=text=\'Event\\: {escape_drawtext(label_str)}\':'
        f'fontsize={meta_font}:{txt_meta}:x=30:y={y_pos}'
    )
    y_pos += line_gap
    if event_info:
        ts = event_info.get('timestamp', '')
        if ts:
            ts_display = ts.replace('T', '  ')
            meta_l += (
                f',drawtext=text=\'Time\\: {escape_drawtext(ts_display)}\':'
                f'fontsize={meta_font}:{txt_meta}:x=30:y={y_pos}'
            )
            y_pos += line_gap
        reason = event_info.get('reason', '')
        if reason:
            meta_l += (
                f',drawtext=text=\'Reason\\: {escape_drawtext(format_reason(reason))}\':'
                f'fontsize={meta_font}:{txt_meta}:x=30:y={y_pos}'
            )
            y_pos += line_gap
    if clip_count > 0:
        meta_l += (
            f',drawtext=text=\'Clips\\: {clip_count} (~{clip_count} min)\':'
            f'fontsize={meta_font}:{txt_meta}:x=30:y={y_pos}'
        )
        y_pos += line_gap
    meta_l += (
        f',drawtext=text=\'Tesla Dashcam Composer\':'
        f'fontfile={font_file}:fontsize=28:fontcolor=white@0.3'
        f':borderw=1:bordercolor=black@0.2'
        f':x=30:y={SIDE_H - 50}'
    )
    parts.append(meta_l + '[meta_l]')

    # -- Right metadata panel: LOCATION (generated from color source) -----
    meta_r = (
        f'color=black:s={SIDE_W}x{SIDE_H}:r={fps_str},'
        f'format=yuv420p,'
        f'drawtext=text=\'LOCATION\':fontsize={meta_title_font}:{txt_title}'
        f':x=(w-tw)/2:y=30'
    )
    y_pos = 110
    if event_info:
        street = event_info.get('street', '')
        if street:
            meta_r += (
                f',drawtext=text=\'Street\\: {escape_drawtext(street)}\':'
                f'fontsize={meta_font}:{txt_meta}:x=30:y={y_pos}'
            )
            y_pos += line_gap
        city = event_info.get('city', '')
        if city:
            meta_r += (
                f',drawtext=text=\'City\\: {escape_drawtext(city)}\':'
                f'fontsize={meta_font}:{txt_meta}:x=30:y={y_pos}'
            )
            y_pos += line_gap
        lat = event_info.get('est_lat', '')
        lon = event_info.get('est_lon', '')
        if lat and lon:
            meta_r += (
                f',drawtext=text=\'GPS\\: {escape_drawtext(lat)}\\, {escape_drawtext(lon)}\':'
                f'fontsize={meta_font}:{txt_meta}:x=30:y={y_pos}'
            )
            y_pos += line_gap
    meta_r += (
        f',drawtext=text=\'{escape_drawtext(label_str)}\':'
        f'fontfile={font_file}:fontsize=32:fontcolor=white@0.4'
        f':borderw=2:bordercolor=black@0.3'
        f':x=(w-tw-30):y={SIDE_H - 50}'
    )
    parts.append(meta_r + '[meta_r]')

    # -- Front (input 0) -> 2896x1876 native (centered) ------------------
    parts.append(
        f'[0:v]setpts=PTS-STARTPTS,'
        f'fps={fps_str},'
        f'scale={FRONT_W}:{FRONT_H}:force_original_aspect_ratio=decrease,'
        f'pad={FRONT_W}:{FRONT_H}:(ow-iw)/2:(oh-ih)/2:black,'
        f'drawtext=text=\'FRONT\':fontsize={front_font}:{txt}:x=(w-tw)/2:y=22'
        f'[front]'
    )

    # -- Back (input 1) -> 1448x938 native, padded to 2896x938 (centered) -
    parts.append(
        f'[1:v]setpts=PTS-STARTPTS,'
        f'fps={fps_str},'
        f'scale={SIDE_W}:{SIDE_H}:force_original_aspect_ratio=decrease,'
        f'pad={SIDE_W}:{SIDE_H}:(ow-iw)/2:(oh-ih)/2:black,'
        f'pad={FRONT_W}:{SIDE_H}:({FRONT_W}-{SIDE_W})/2:0:black,'
        f'drawtext=text=\'BACK\':fontsize={back_font}:{txt}:x=(w-tw)/2:y=14'
        f'[back]'
    )

    # -- Left Repeater (input 2) -> 1448x938 native ----------------------
    parts.append(
        f'[2:v]setpts=PTS-STARTPTS,'
        f'fps={fps_str},'
        f'scale={SIDE_W}:{SIDE_H}:force_original_aspect_ratio=decrease,'
        f'pad={SIDE_W}:{SIDE_H}:(ow-iw)/2:(oh-ih)/2:black,'
        f'drawtext=text=\'LEFT REPEATER\':fontsize={side_font}:{txt}:x=(w-tw)/2:y=14'
        f'[lr]'
    )

    # -- Right Repeater (input 3) -> 1448x938 native ---------------------
    parts.append(
        f'[3:v]setpts=PTS-STARTPTS,'
        f'fps={fps_str},'
        f'scale={SIDE_W}:{SIDE_H}:force_original_aspect_ratio=decrease,'
        f'pad={SIDE_W}:{SIDE_H}:(ow-iw)/2:(oh-ih)/2:black,'
        f'drawtext=text=\'RIGHT REPEATER\':fontsize={side_font}:{txt}:x=(w-tw)/2:y=14'
        f'[rr]'
    )

    # -- Left Pillar (input 4) -> 1448x938 native ------------------------
    parts.append(
        f'[4:v]setpts=PTS-STARTPTS,'
        f'fps={fps_str},'
        f'scale={SIDE_W}:{SIDE_H}:force_original_aspect_ratio=decrease,'
        f'pad={SIDE_W}:{SIDE_H}:(ow-iw)/2:(oh-ih)/2:black,'
        f'drawtext=text=\'LEFT PILLAR\':fontsize={side_font}:{txt}:x=(w-tw)/2:y=14'
        f'[lp]'
    )

    # -- Right Pillar (input 5) -> 1448x938 native -----------------------
    parts.append(
        f'[5:v]setpts=PTS-STARTPTS,'
        f'fps={fps_str},'
        f'scale={SIDE_W}:{SIDE_H}:force_original_aspect_ratio=decrease,'
        f'pad={SIDE_W}:{SIDE_H}:(ow-iw)/2:(oh-ih)/2:black,'
        f'drawtext=text=\'RIGHT PILLAR\':fontsize={side_font}:{txt}:x=(w-tw)/2:y=14'
        f'[rp]'
    )

    # -- xstack: assemble 8 streams (6 cameras + 2 metadata panels) ------
    #
    #  lr(1448x938)      at (0, 0)
    #  front(2896x1876)  at (1448, 0)
    #  rr(1448x938)      at (4344, 0)
    #  lp(1448x938)      at (0, 938)
    #  rp(1448x938)      at (4344, 938)
    #  meta_l(1448x938)  at (0, 1876)
    #  back(2896x938)    at (1448, 1876)
    #  meta_r(1448x938)  at (4344, 1876)
    #
    x_left  = SIDE_W                     # 1448
    x_right = SIDE_W + FRONT_W           # 4344

    parts.append(
        f'[lr][front][rr][lp][rp][meta_l][back][meta_r]'
        f'xstack=inputs=8:'
        f'layout=0_0|{x_left}_0|{x_right}_0|'
        f'0_{SIDE_H}|{x_right}_{SIDE_H}|'
        f'0_{FRONT_H}|{x_left}_{FRONT_H}|{x_right}_{FRONT_H}'
        f':shortest=1'
        f'[grid]'
    )

    # -- Grid lines -------------------------------------------------------
    # Vertical at x=1448 (full height): left cols | center
    # Vertical at x=4344 (full height): center | right cols
    # Horizontal at y=938 (left+right cols only): repeaters | pillars
    # Horizontal at y=1876 (full width): camera area | bottom row
    parts.append(
        f'[grid]'
        f'drawbox=x={x_left}:y=0:w={GRID_THICKNESS}:h={OUTPUT_HEIGHT}'
        f':color={GRID_COLOR}:t=fill,'
        f'drawbox=x={x_right}:y=0:w={GRID_THICKNESS}:h={OUTPUT_HEIGHT}'
        f':color={GRID_COLOR}:t=fill,'
        f'drawbox=x=0:y={SIDE_H}:w={SIDE_W}:h={GRID_THICKNESS}'
        f':color={GRID_COLOR}:t=fill,'
        f'drawbox=x={x_right}:y={SIDE_H}:w={SIDE_W}:h={GRID_THICKNESS}'
        f':color={GRID_COLOR}:t=fill,'
        f'drawbox=x=0:y={FRONT_H}:w={OUTPUT_WIDTH}:h={GRID_THICKNESS}'
        f':color={GRID_COLOR}:t=fill'
        f'[v]'
    )

    return ';'.join(parts)


# --- FFmpeg Command Builder ------------------------------------------------

def build_ffmpeg_cmd(ffmpeg_path, concat_files, filter_complex,
                     output_file, crf, preset, use_gpu, target_fps=DEFAULT_FPS):
    """Assemble the complete ffmpeg command."""
    cmd = [ffmpeg_path, '-y', '-hide_banner']

    # 6 concat inputs - order must match CAMERAS list
    for cam in CAMERAS:
        cmd.extend([
            '-f', 'concat',
            '-safe', '0',
            '-i', concat_files[cam],
        ])

    cmd.extend(['-filter_complex', filter_complex])
    cmd.extend(['-map', '[v]'])      # composite video
    cmd.extend(['-map', '0:a?'])     # audio from front camera (optional)

    if use_gpu:
        # NVIDIA hevc_nvenc - HEVC supports up to 8192x8192
        cmd.extend([
            '-c:v', 'hevc_nvenc',
            '-preset', 'p7',          # NVENC quality preset (p1=fast...p7=best)
            '-rc', 'vbr',
            '-cq', str(crf),          # quality target
            '-b:v', '0',
            '-maxrate', '200M',
            '-bufsize', '400M',
            '-profile:v', 'main',
            '-pix_fmt', 'yuv420p',
            '-tag:v', 'hvc1',         # better compatibility (Apple, browsers)
        ])
    else:
        cmd.extend([
            '-c:v', 'libx264',
            '-preset', preset,
            '-crf', str(crf),
            '-pix_fmt', 'yuv420p',
        ])

    cmd.extend([
        '-r', str(target_fps),        # output fps (normalized in filter)
        '-c:a', 'aac',
        '-b:a', '192k',
        '-ac',  '2',
        '-movflags', '+faststart',   # web-friendly: metadata at file start
        output_file,
    ])
    return cmd


# --- Run FFmpeg ------------------------------------------------------------

def run_ffmpeg(cmd, label=''):
    """Execute ffmpeg and stream live progress to stdout."""
    print(f'  Encoding {label} ...')
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    stderr_lines = []
    last_progress = ''
    for line in process.stderr:
        stderr_lines.append(line)
        stripped = line.strip()
        if 'frame=' in stripped and 'time=' in stripped:
            last_progress = stripped
            print(f'\r  {stripped[:110]}', end='', flush=True)
    process.wait()
    if last_progress:
        print()   # newline after progress bar
    return process.returncode, stderr_lines


# --- Processing Functions --------------------------------------------------

def _do_encode(label, clip_sets, event_info, output_dir,
               ffmpeg_path, crf, preset, use_gpu, dry_run,
               target_fps=DEFAULT_FPS):
    """
    Core encode step shared by process_event and process_day.
    Returns output file path on success, None on failure.
    """
    os.makedirs(output_dir, exist_ok=True)
    output_file = os.path.join(output_dir, f'Tesla_Dashcam_{label}.mp4')

    if dry_run:
        print(f'  [DRY RUN] -> {output_file}')
        return output_file

    with tempfile.TemporaryDirectory(prefix='tesla_cam_') as temp_dir:
        concat_files   = create_concat_files(clip_sets, temp_dir)
        filter_complex = build_filter_complex(label, event_info, len(clip_sets),
                                                 target_fps=target_fps)
        cmd            = build_ffmpeg_cmd(
            ffmpeg_path, concat_files, filter_complex,
            output_file, crf, preset, use_gpu, target_fps=target_fps,
        )

        enc_tag = 'NVENC/GPU' if use_gpu else f'libx264 preset={preset}'
        print(f'  Output  : {output_file}')
        print(f'  Encoder : {enc_tag}  CRF/CQ={crf}')
        print(f'  FPS     : {target_fps}')
        print(f'  Canvas  : {OUTPUT_WIDTH} x {OUTPUT_HEIGHT}  (~2:1 ultrawide)')

        returncode, stderr = run_ffmpeg(cmd, label=label)

    if returncode != 0:
        print(f'  ERROR: ffmpeg exited with code {returncode}')
        print('  --- Last 20 lines of ffmpeg stderr ---')
        for line in stderr[-20:]:
            print(f'    {line.rstrip()}')
        return None

    if os.path.isfile(output_file):
        size = os.path.getsize(output_file)
        size_str = (f'{size / (1024**3):.2f} GB' if size > 1024**3
                    else f'{size / (1024**2):.1f} MB')
        print(f'  DONE  ->  {output_file}  ({size_str})')
        return output_file

    print('  ERROR: Output file was not created.')
    return None


def process_event(event_name, event_folder, output_dir,
                  ffmpeg_path, crf, preset, use_gpu, dry_run=False,
                  target_fps=DEFAULT_FPS):
    """Process a single event folder -> one composite video."""
    print(f'\n{"=" * 72}')
    print(f'  EVENT : {event_name}')
    print(f'  Folder: {event_folder}')
    print(f'{"=" * 72}')

    clip_sets = get_complete_clip_sets([event_folder])
    if not clip_sets:
        print('  WARNING: No complete clip sets (all 6 cameras required). Skipping.')
        return None

    event_info  = load_event_json(event_folder)
    total_clips = len(clip_sets)

    print(f'  Clips  : {total_clips}  (~{total_clips} min of footage)')
    print(f'  Range  : {clip_sets[0][0]}  ->  {clip_sets[-1][0]}')
    if event_info:
        loc    = ', '.join(filter(None, [event_info.get('street', ''),
                                         event_info.get('city', '')]))
        reason = format_reason(event_info.get('reason', ''))
        print(f'  Reason : {reason}')
        if loc:
            print(f'  Location: {loc}')

    return _do_encode(event_name, clip_sets, event_info, output_dir,
                      ffmpeg_path, crf, preset, use_gpu, dry_run,
                      target_fps=target_fps)


def process_day(date_str, event_dict, output_dir,
                ffmpeg_path, crf, preset, use_gpu, dry_run=False,
                target_fps=DEFAULT_FPS):
    """Merge all event folders for a date -> one composite video."""
    print(f'\n{"=" * 72}')
    print(f'  DAY   : {date_str}  ({len(event_dict)} event(s))')
    print(f'{"=" * 72}')

    all_clip_sets = get_complete_clip_sets(list(event_dict.values()))
    if not all_clip_sets:
        print('  WARNING: No complete clip sets found. Skipping.')
        return None

    # Use metadata from the first event folder
    first_folder = list(event_dict.values())[0]
    event_info   = load_event_json(first_folder)

    print(f'  Clips  : {len(all_clip_sets)} total')
    print(f'  Range  : {all_clip_sets[0][0]}  ->  {all_clip_sets[-1][0]}')

    return _do_encode(date_str, all_clip_sets, event_info, output_dir,
                      ffmpeg_path, crf, preset, use_gpu, dry_run,
                      target_fps=target_fps)


# --- Main ------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description='Tesla Dashcam Composer - native resolution, GPU support, event/day modes',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Canvas: 5792 x 2814 px  (~2:1 ultrawide)
Front centered at native 2896x1876. Side cameras at native 1448x938.
Camera layout maps to real car positions. Metadata in bottom corners.
FPS: 36 (default). Use --fps 24|30|36 or --fps auto.

MODES:
  event  (default)  - one video per event folder
  day               - one video per calendar day  (all events merged)

SOURCES: SavedClips (default), SentryClips, RecentClips

EXAMPLES:
  python tesla_dashcam_composer.py --list
  python tesla_dashcam_composer.py --mode event --date 2026-02-20
  python tesla_dashcam_composer.py --mode event --event 2026-02-20_08-58-53
  python tesla_dashcam_composer.py --mode day   --date 2026-02-20
  python tesla_dashcam_composer.py --mode day   --all
  python tesla_dashcam_composer.py --all --gpu
  python tesla_dashcam_composer.py --source SentryClips --all --mode event --gpu
  python tesla_dashcam_composer.py --all --dry-run
        """,
    )

    parser.add_argument('--input',  '-i',
        default=r'D:\TESLADRIVE\TeslaCam',
        help='Root TeslaCam directory (default: D:\\TESLADRIVE\\TeslaCam)')
    parser.add_argument('--output', '-o',
        default=r'D:\TESLADRIVE\TeslaCam\ComposedVideos',
        help='Base output directory (default: D:\\TESLADRIVE\\TeslaCam\\ComposedVideos)')
    parser.add_argument('--source', '-s',
        default='SavedClips', choices=SOURCE_FOLDERS,
        help='Which clip folder to process (default: SavedClips)')
    parser.add_argument('--mode', '-m',
        default='event', choices=['event', 'day'],
        help='"event" = one video per event folder (default); '
             '"day" = one video per calendar day')
    parser.add_argument('--date', '-d',
        help='Process a specific date YYYY-MM-DD (works in both modes)')
    parser.add_argument('--event', '-e',
        help='(event mode) Process a single event folder by name '
             'e.g. 2026-02-20_08-58-53')
    parser.add_argument('--all', '-a', action='store_true',
        help='Process all available dates/events')
    parser.add_argument('--list', '-l', action='store_true',
        help='List all available dates/events and exit')
    parser.add_argument('--crf', type=int, default=18,
        help='Quality: CRF for libx264 / CQ for NVENC. '
             '0=lossless, 18=visually lossless (default), 23=good, 28=smaller')
    parser.add_argument('--preset', default='slow',
        choices=['ultrafast','superfast','veryfast','faster','fast',
                 'medium','slow','slower','veryslow'],
        help='libx264 speed preset (default: slow). Ignored when --gpu is used.')
    parser.add_argument('--fps', default='36',
        help='Output FPS: 24, 30, 36 (default), or "auto" to detect '
             'from source front camera clips')
    parser.add_argument('--gpu', action='store_true',
        help='Use NVIDIA GPU (hevc_nvenc) for encoding - faster, supports >4K')
    parser.add_argument('--dry-run', action='store_true',
        help='Show what would be processed without encoding anything')

    args = parser.parse_args()

    # -- Validate paths --
    base_dir   = args.input
    source_dir = os.path.join(base_dir, args.source)

    if not os.path.isdir(base_dir):
        print(f'ERROR: Input directory not found: {base_dir}')
        sys.exit(1)

    # -- FFmpeg + NVENC --
    ffmpeg_path = find_ffmpeg()
    print(f'FFmpeg : {ffmpeg_path}')

    use_gpu = args.gpu
    if use_gpu:
        if check_nvenc(ffmpeg_path):
            print('GPU    : hevc_nvenc detected - GPU encoding enabled')
        else:
            print('WARNING: hevc_nvenc not found in this FFmpeg build. '
                  'Falling back to CPU libx264.')
            use_gpu = False

    # -- Scan source --
    print(f'Source : {source_dir}')
    day_groups = scan_source_dir(source_dir)

    if not day_groups:
        print(f'No dashcam event folders found in: {source_dir}')
        sys.exit(0)

    total_events = sum(len(ev) for ev in day_groups.values())
    print(f'\nFound {len(day_groups)} day(s), {total_events} event(s) '
          f'in {args.source}:\n')
    print(f'  {"Date":<14} {"Ev":>4}  Event(clips each)')
    print(f'  {"-"*14} {"-"*4}  {"-"*50}')

    for date_str in sorted(day_groups.keys()):
        ev_dict = day_groups[date_str]
        parts_str = []
        for ev_name in sorted(ev_dict.keys()):
            try:
                c = sum(1 for f in os.listdir(ev_dict[ev_name])
                        if f.endswith('-front.mp4'))
            except OSError:
                c = 0
            parts_str.append(f'{ev_name}({c})')
        print(f'  {date_str:<14} {len(ev_dict):>4}  {", ".join(parts_str)}')

    if args.list:
        print(f'\nCanvas: {OUTPUT_WIDTH} x {OUTPUT_HEIGHT}  |  Mode: {args.mode}  |  Source: {args.source}')
        return

    # -- Build task list --
    tasks = []

    def out_dir_for(date_str):
        return os.path.join(args.output, args.source, date_str)

    if args.mode == 'event':
        if args.event:
            found = False
            for date_str, ev_dict in day_groups.items():
                if args.event in ev_dict:
                    tasks.append((args.event, ev_dict[args.event],
                                  out_dir_for(date_str)))
                    found = True
                    break
            if not found:
                print(f'\nERROR: Event "{args.event}" not found in {args.source}.')
                sys.exit(1)

        elif args.date:
            if args.date not in day_groups:
                print(f'\nERROR: No events for date "{args.date}" in {args.source}.')
                sys.exit(1)
            out = out_dir_for(args.date)
            for ev_name, ev_path in sorted(day_groups[args.date].items()):
                tasks.append((ev_name, ev_path, out))

        elif args.all:
            for date_str in sorted(day_groups.keys()):
                out = out_dir_for(date_str)
                for ev_name, ev_path in sorted(day_groups[date_str].items()):
                    tasks.append((ev_name, ev_path, out))

        else:
            print('\nSpecify --event NAME, --date YYYY-MM-DD, or --all')
            sys.exit(0)

    else:  # day mode
        if args.date:
            if args.date not in day_groups:
                print(f'\nERROR: No events for date "{args.date}".')
                sys.exit(1)
            tasks.append((args.date, day_groups[args.date], out_dir_for(args.date)))

        elif args.all:
            for date_str in sorted(day_groups.keys()):
                tasks.append((date_str, day_groups[date_str], out_dir_for(date_str)))

        else:
            print('\nSpecify --date YYYY-MM-DD or --all')
            sys.exit(0)

    # -- Dry-run preview --
    if args.dry_run:
        print(f'\nDRY RUN  mode={args.mode}  {len(tasks)} task(s):')
        for task in tasks:
            label = task[0]
            out   = os.path.join(task[2], f'Tesla_Dashcam_{label}.mp4')
            print(f'  {out}')
        return

    # -- Resolve FPS --
    fps_arg = args.fps.strip().lower()
    if fps_arg == 'auto':
        # Detect from source clips of the first task
        print('\nDetecting FPS from source clips ...')
        if args.mode == 'event':
            detect_folders = [tasks[0][1]]  # first event folder
        else:
            detect_folders = list(tasks[0][1].values())[:3]  # first day's folders
        detect_clips = get_complete_clip_sets(detect_folders)
        target_fps = detect_fps(detect_clips, ffmpeg_hint_path=ffmpeg_path)
        print(f'  Auto-detected: {target_fps} fps')
    else:
        try:
            target_fps = int(fps_arg)
            if target_fps < 1 or target_fps > 120:
                raise ValueError
        except ValueError:
            print(f'ERROR: Invalid --fps value "{args.fps}". '
                  f'Use a number (e.g. 24, 30, 36) or "auto".')
            sys.exit(1)

    # -- Process --
    enc_label = ('NVENC/GPU' if use_gpu else f'libx264 preset={args.preset}')
    print(f'\nEncoder : {enc_label}  CRF/CQ={args.crf}')
    print(f'FPS     : {target_fps}')
    print(f'Mode    : {args.mode}')
    print(f'Canvas  : {OUTPUT_WIDTH} x {OUTPUT_HEIGHT}  (~2:1 ultrawide)')
    print(f'Tasks   : {len(tasks)}')

    results = []

    if args.mode == 'event':
        for ev_name, ev_path, out_dir in tasks:
            r = process_event(ev_name, ev_path, out_dir,
                              ffmpeg_path, args.crf, args.preset, use_gpu,
                              dry_run=False, target_fps=target_fps)
            results.append((ev_name, r))
    else:
        for date_str, ev_dict, out_dir in tasks:
            r = process_day(date_str, ev_dict, out_dir,
                            ffmpeg_path, args.crf, args.preset, use_gpu,
                            dry_run=False, target_fps=target_fps)
            results.append((date_str, r))

    # -- Summary --
    print(f'\n{"=" * 72}')
    print('  SUMMARY')
    print(f'{"=" * 72}')

    ok   = sum(1 for _, r in results if r)
    fail = sum(1 for _, r in results if not r)

    for label, result in results:
        icon   = '+' if result else 'X'
        detail = result if result else 'FAILED'
        print(f'  [{icon}] {label}: {detail}')

    print(f'\n  Total: {len(results)}  |  Success: {ok}  |  Failed: {fail}')
    if fail:
        sys.exit(1)


if __name__ == '__main__':
    main()
