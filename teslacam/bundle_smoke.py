"""Native CI probe: exercise the installed artifact, without PATH, footage or an account."""

import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import ssl
from fractions import Fraction
from pathlib import Path

import av
import certifi
import numpy as np
from PySide6.QtCore import QPoint, Qt

from .desktop import DesktopWindow
from .export import Options, render
from .outputs import Store
from .upload_ui import UploadDialog


def run(app, report, scheme=None):
    messages = []
    if report.suffix.lower() != '.txt' or report.exists() or report.is_symlink():
        return 2

    def wait_dialog(dialog):
        deadline = time.monotonic() + 10
        while dialog.busy:
            app.processEvents()
            if time.monotonic() > deadline:
                raise RuntimeError('The offline upload library did not load.')
            time.sleep(.005)
        app.processEvents()

    def capture(widget, name):
        if scheme:
            path = report.with_name(f'{report.stem}-{name}.png')
            if path.exists() or path.is_symlink() or not widget.grab().save(str(path)):
                raise ValueError('UI capture requires a new diagnostic filename.')

    try:
        if not getattr(sys, 'frozen', False):
            raise RuntimeError('The smoke test must run inside the installed bundle.')
        tools = Path(sys._MEIPASS) / 'tools'
        for name in ('ffmpeg', 'ffprobe'):
            exe = tools / (name + ('.exe' if os.name == 'nt' else ''))
            result = subprocess.run([str(exe), '-version'], capture_output=True, check=True, timeout=15)
            messages.append(result.stdout.decode().splitlines()[0])
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cafile=certifi.where())
        if not context.cert_store_stats()['x509_ca']:
            raise RuntimeError('No verified roots for Google HTTPS in the bundle.')
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp).resolve()
            source = tmp/'recordings'
            source.mkdir()
            clip = source/'2030-01-01_10-00-00-front.mp4'
            with av.open(str(clip), 'w') as out:
                v = out.add_stream('libx264', rate=36)
                v.width, v.height, v.pix_fmt = 96, 64, 'yuv420p'
                for i in range(5):
                    frame = av.VideoFrame.from_ndarray(np.full((64, 96, 3), 15*i, 'uint8'), format='rgb24')
                    for packet in v.encode(frame):
                        out.mux(packet)
                for packet in v.encode(None):
                    out.mux(packet)
            if scheme:
                app.styleHints().setColorScheme(Qt.ColorScheme.Dark if scheme == 'dark' else Qt.ColorScheme.Light)
                app.processEvents()
            win = DesktopWindow()
            messages.append(f'Native window: {win.windowTitle()}')
            if scheme:
                target = float(os.environ.get('QT_SCALE_FACTOR', '1'))
                screen = min(app.screens(), key=lambda s: abs(s.devicePixelRatio()-target))
                win.setScreen(screen)
                win.move(screen.availableGeometry().topLeft()+QPoint(16, 16))
                win.show()
                app.processEvents()
                dpr = win.devicePixelRatioF()
                win.resize(round(978/dpr), round(750/dpr))
            win.show()
            try:
                store = Store(tmp/'state'/'desktop.sqlite3')
                if scheme:
                    empty = UploadDialog(store, win)
                    empty.show()
                    wait_dialog(empty)
                    if empty.files.count() or empty.clean.isVisibleTo(empty) or empty.privacy.isVisibleTo(empty):
                        raise ValueError('Empty uploads view exposed inapplicable actions.')
                    capture(empty, 'uploads-empty')
                    messages.append(f'{scheme}, {dpr*100:g}%: empty dialog {empty.width()}x{empty.height()} logical')
                    empty.close()
                win.open_folder(source)
                deadline = time.monotonic() + 40
                while not (win.screen.frame and win.screen.frame.tiles):
                    app.processEvents()
                    if time.monotonic() > deadline:
                        raise RuntimeError('Bundled Watch failed to show its synthetic recording.')
                    time.sleep(.005)
                from .player import Picture
                if not isinstance(win.screen.frame.tiles.get('front'), Picture):
                    raise ValueError('Bundled decoder returned an unreadable tile.')
                render(win.transport.timeline, tmp/'prepared.mp4', Options('upload'), store)
                master = render(win.transport.timeline, tmp/'check.master.mp4', Options('master'), store)
                with av.open(str(master.path)) as src:
                    stream = src.streams.video[0]
                    boundaries = [(f.pts*f.time_base, (f.pts+f.duration)*f.time_base) for f in src.decode(stream)]
                    if boundaries != [(Fraction(i, 36), Fraction(i+1, 36)) for i in range(5)]:
                        raise ValueError('The packaged master did not preserve all five exact 36 fps intervals.')
                dialog = UploadDialog(store, win)
                dialog.show()
                wait_dialog(dialog)
                if dialog.files.count() != 1 or dialog.privacy.currentData() != 'private':
                    raise ValueError('The prepared upload or its Private default is missing.')
                capture(dialog, 'uploads-prepared')
                dialog.close()
                messages.append(f'{sys.platform} {app.platformName()}: native Watch, MP4, exact FFV1 (5/36 s), '
                                'and offline Private uploads UI OK')
            finally:
                win.close()
    except (av.FFmpegError, OSError, RuntimeError, ValueError, ImportError, sqlite3.Error, subprocess.SubprocessError):
        # A windowed executable has no terminal; CI needs the actual failure.
        with report.open('x', encoding='utf-8') as fp:
            fp.write('\n'.join(messages) + '\n' + traceback.format_exc())
        return 1
    with report.open('x', encoding='utf-8') as fp:
        fp.write('\n'.join(messages) + '\n')
    return 0
