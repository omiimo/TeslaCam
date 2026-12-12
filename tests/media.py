"""Entirely generated inputs. Never point tests at a user's TeslaCam drive."""

import subprocess

from teslacam.layout import CAMERAS

STAMP = '2030-04-15_09-30-00'


def clip(folder, stamp=STAMP, camera='front', *, size=(96, 64), rate=24,
         duration=1, audio=False, start=0, flash=True, color=None):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{stamp}-{camera}.mp4'
    source = f'testsrc2=size={size[0]}x{size[1]}:rate={rate}' if not color else (
        f'color={color}:size={size[0]}x{size[1]}:rate={rate}')
    cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-n', '-f', 'lavfi', '-i', source]
    if audio:
        cmd += ['-f', 'lavfi', '-i', 'sine=frequency=523.25:sample_rate=48000',
                '-af', "volume='if(between(t,0.5,0.75),1,0)':eval=frame",
                '-c:a', 'aac']
    if flash:
        cmd += ['-vf', "drawbox=x=0:y=0:w=iw/4:h=ih/4:t=fill:color=white:"
                "enable='between(t,0.5,0.749)'"]
    cmd += ['-t', str(duration), '-c:v', 'libx264', '-threads', '3', '-preset', 'ultrafast',
            '-crf', '18', '-g', str(rate), '-pix_fmt', 'yuv420p', '-output_ts_offset',
            str(start), str(path)]
    subprocess.run(cmd, check=True, timeout=90)
    return path


def six(folder, native=False, duration=1):
    for i, camera in enumerate(CAMERAS):
        size = (2896, 1876) if i == 0 else (1448, 938)
        if not native:
            size = (192, 128) if i == 0 else (96, 64)
        clip(folder, camera=camera, size=size, rate=(36, 24, 30)[i % 3],
             duration=duration, audio=not i)
