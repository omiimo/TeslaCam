"""Entirely generated inputs. Never point tests at a user's TeslaCam drive."""

import os
import subprocess
import sys
from pathlib import Path

from teslacam.layout import CAMERAS

STAMP = '2030-04-15_09-30-00'


def desktop_test_app():
    from teslacam.watch import application
    if sys.platform == 'win32' and os.environ.get('QT_QPA_PLATFORM') == 'offscreen':
        os.environ.setdefault('QT_QPA_FONTDIR', str(Path(os.environ['WINDIR']) / 'Fonts'))
    app = application()
    if sys.platform == 'win32' and app.platformName() == 'offscreen':
        from PySide6.QtGui import QFont
        font = QFont(app.font())
        font.setFamily('Segoe UI')
        app.setFont(font)
    return app


def clip(folder, stamp=STAMP, camera='front', *, size=(96, 64), rate=24,
         duration=1, audio=False, start=0, flash=True, color=None, audio_rate=48000, stereo=False):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{stamp}-{camera}.mp4'
    source = f'testsrc2=size={size[0]}x{size[1]}:rate={rate}' if not color else (
        f'color={color}:size={size[0]}x{size[1]}:rate={rate}')
    cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-n', '-f', 'lavfi', '-i', source]
    if audio:
        effect = "volume='if(between(t,0.5,0.75),1,0)':eval=frame"
        if stereo:
            effect += ',pan=stereo|c0=c0|c1=0.25*c0'
        cmd += ['-f', 'lavfi', '-i', f'sine=frequency=523.25:sample_rate={audio_rate}',
                '-af', effect, '-c:a', 'aac']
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
