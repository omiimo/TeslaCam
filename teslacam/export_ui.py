import sqlite3
from contextlib import ExitStack
from fractions import Fraction as F
from pathlib import Path
from threading import Event

import av
from PySide6.QtCore import QObject, QRect, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QProgressBar,
    QPushButton, QVBoxLayout,
)

from .export import Composition, Options, estimate, render


class Signals(QObject):
    update = Signal(int, str, int)
    finished = Signal(int, object, str)


class Work(QRunnable):
    def __init__(self, token, bus, fn):
        super().__init__()
        self.token, self.bus, self.fn = token, bus, fn

    def run(self):
        try:
            result = self.fn()
        except (av.FFmpegError, OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            self.bus.finished.emit(self.token, None, str(exc))
        else:
            self.bus.finished.emit(self.token, result, '')


class Preview(QLabel):
    def sizeHint(self):
        return QSize(640, 310)

    def paintEvent(self, event):
        pixmap = self.pixmap()
        if pixmap.isNull():
            return super().paintEvent(event)
        p = QPainter(self)
        p.fillRect(self.rect(), QColor('#10171b'))
        box = QRect(self.rect().topLeft(), pixmap.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio))
        box.moveCenter(self.rect().center())
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawPixmap(box, pixmap)


def preview(timeline, media, opts):
    seg, wall, samples, _ = timeline.samples(media)
    colors = preview_colors(samples)
    with ExitStack() as stack:
        frame = Composition(timeline, opts, stack).frame(seg, wall, samples, colors)
        w = min(660, frame.width)
        rgb = frame.reformat(width=w, height=max(1, round(w * frame.height/frame.width)), format='rgb24')
        plane = rgb.planes[0]
        return QImage(memoryview(plane), rgb.width, rgb.height, plane.line_size, QImage.Format.Format_RGB888).copy()


def preview_colors(samples):
    # Inspect just the displayed group; render validates every file separately.
    for tr, _ in samples.values():
        with av.open(str(tr.rec.path)) as src:
            c = src.streams.video[0].codec_context
            return c.color_range, c.colorspace, c.color_primaries, c.color_trc
    return 0, 2, 2, 2


class ExportDialog(QDialog):
    def __init__(self, timeline, position, store, parent=None):
        super().__init__(parent)
        self.timeline, self.store = timeline, store
        self.pos = position if position < timeline.duration else F(0)
        self.token = 0
        self.busy = False
        self.output = None
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.bus = Signals(self)
        self.bus.finished.connect(self.job_finished)
        self.bus.update.connect(self.progress)
        self.setWindowTitle('Export recording')
        self.setMinimumWidth(530)
        layout = QVBoxLayout(self)
        heading = QLabel(timeline.selection.label)
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setObjectName('heading')
        layout.addWidget(heading)
        self.profile = QComboBox()
        self.profile.setAccessibleName('Export profile')
        for label, key in [('High-quality MP4', 'mp4'), ('MP4 for YouTube', 'upload'),
                           ('Lossless FFV1 master · Matroska', 'master')]:
            self.profile.addItem(label, key)
        layout.addWidget(self.profile)
        self.description = QLabel()
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        row = QHBoxLayout()
        self.audio = QCheckBox('Include front-camera audio')
        self.location = QCheckBox('Show street, city and GPS from event metadata')
        row.addWidget(self.audio)
        row.addWidget(self.location)
        layout.addLayout(row)
        self.picture = Preview()
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.setMinimumHeight(120)
        self.picture.setAccessibleName('Export preview at the current playhead')
        layout.addWidget(self.picture)
        self.detail = QLabel()
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.bar = QProgressBar()
        self.bar.hide()
        layout.addWidget(self.bar)
        controls = QHBoxLayout()
        controls.addStretch()
        self.cancel = QPushButton('Close')
        self.cancel.clicked.connect(self.reject)
        controls.addWidget(self.cancel)
        self.save = QPushButton('Choose destination…')
        self.save.setObjectName('primary')
        self.save.clicked.connect(self.choose)
        controls.addWidget(self.save)
        layout.addLayout(controls)
        self.profile.currentIndexChanged.connect(self.profile_changed)
        self.location.clicked.connect(self.refresh)
        self.audio.clicked.connect(self.refresh)
        self.profile_changed()

    def profile_changed(self):
        key = self.profile.currentData()
        self.audio.setChecked(key != 'upload')
        self.location.setChecked(False)
        self.audio.setEnabled(key != 'master')
        self.location.setEnabled(key != 'master')
        self.description.setText({
            'master': 'Exact decoded pixels, source timing and front audio for supported inputs. '
                      'No labels or borders. Unsupported timing or color is refused, not converted.',
            'mp4': 'Native-size camera tiles in a compressed H.264 MP4. No separate master is needed.',
            'upload': 'Prepare a local copy first. YouTube visibility defaults to Private. '
                      'Nothing is uploaded here. Details already filmed by a camera remain visible.',
        }[key])
        self.refresh()

    def options(self):
        return Options(self.profile.currentData(), self.audio.isChecked(), self.location.isChecked())

    def refresh(self):
        opts = self.options()
        self.token += 1
        self.save.setEnabled(False)
        self.picture.clear()
        self.picture.setText('Loading preview…')
        self.pool.clear()
        self.pool.start(Work(self.token, self.bus, lambda: preview(self.timeline, self.pos, opts)))
        loc = 'included where provided' if opts.location else 'hidden'
        sound = ('included' if any(t.audio and t.rec.camera == 'front' for t in self.timeline.tracks)
                 else 'not recorded') if opts.audio else 'muted'
        l = self.timeline.layout
        self.detail.setText(f'{l.width} × {l.height} px   ·   Front audio: {sound}   ·   App-added location: {loc}'
                            f'\nEstimated space: {estimate(self.timeline, opts)/1024**2:,.0f} MiB (content dependent).')

    def choose(self):
        opts = self.options()
        ext = '.mkv' if opts.profile == 'master' else '.mp4'
        name = f'TeslaCam-{self.timeline.selection.name}-{opts.profile}{ext}'
        path, _ = QFileDialog.getSaveFileName(self, 'Choose a new file outside your recordings',
                                              name, f'Video (*{ext})',
                                              options=QFileDialog.Option.DontConfirmOverwrite)
        if path:
            self.start(Path(path), opts)

    def start(self, path, opts):
        self.token += 1
        token = self.token
        self.abort = Event()
        self.busy = True
        self.save.setEnabled(False)
        for w in (self.profile, self.audio, self.location):
            w.setEnabled(False)
        self.cancel.setText('Cancel export')
        self.bar.setValue(0)
        self.bar.show()

        def check():
            if self.abort.is_set():
                raise InterruptedError('Export cancelled. No output published.')

        def progress(p):
            self.bus.update.emit(token, p.stage, round(100*p.fraction))
        self.pool.start(Work(token, self.bus, lambda: render(self.timeline, path, opts, self.store, progress, check)))

    def progress(self, token, stage, value):
        if token == self.token:
            self.detail.setText(stage)
            self.bar.setValue(value)

    def job_finished(self, token, result, error):
        if token != self.token:
            return
        if not self.busy:
            if error:
                self.picture.setText('Preview unavailable')
                self.detail.setText(error)
            else:
                self.picture.setPixmap(QPixmap.fromImage(result))
                self.save.setEnabled(True)
            return
        self.busy = False
        self.cancel.setText('Close')
        self.cancel.setEnabled(True)
        if error:
            self.detail.setText(error)
            self.profile.setEnabled(True)
            self.audio.setEnabled(self.profile.currentData() != 'master')
            self.location.setEnabled(self.profile.currentData() != 'master')
            self.save.setText('Retry…')
            self.save.setEnabled(True)
        else:
            self.output = result
            self.detail.setText(f'Validated and saved: {result.path}' +
                                ('\nOpen YouTube uploads to sign in and transfer this copy.'
                                 if result.profile == 'upload' else ''))

    def reject(self):
        if self.busy:
            self.abort.set()
            self.cancel.setEnabled(False)
            self.detail.setText('Cancelling export…')
        else:
            self.token += 1
            self.pool.clear()
            self.pool.waitForDone()
            super().reject()
