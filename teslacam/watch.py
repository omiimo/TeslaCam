"""The library stays beside a single car-shaped viewport; controls live outside the footage."""

import sys
from fractions import Fraction as F
from threading import Event

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
    QPushButton, QSlider, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .catalog import discover
from .layout import CAMERAS
from .player import MEDIA_ERRORS, Picture, Transport
from .timeline import Timeline


def duration(t):
    s = int(t)
    return (f'{s//3600}:{s//60%60:02}:{s%60:02}' if s >= 3600 else f'{s//60}:{s%60:02}')


class JobSignals(QObject):
    result = Signal(int, object, str)


class LoadJob(QRunnable):
    def __init__(self, signals, token, operation):
        super().__init__()
        self.signals, self.token, self.operation = signals, token, operation

    def run(self):
        try:
            result = self.operation()
        except MEDIA_ERRORS as exc:
            self.signals.result.emit(self.token, None, str(exc))
        else:
            self.signals.result.emit(self.token, result, '')


class Screen(QWidget):
    def __init__(self):
        super().__init__()
        self.timeline = self.frame = None
        self.message = 'Choose a recording folder'
        self.detail = 'Open a TeslaCam drive, clip folder or event to watch it here.'
        self.setMinimumSize(360, 220)
        self.setAccessibleName('Synchronized camera view')

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor('#10171b'))
        if self.timeline is None:
            p.setPen(QColor('#edf2f2'))
            p.setFont(QFont(self.font().family(), 19, QFont.Weight.DemiBold))
            p.drawText(self.rect().adjusted(12, -36, -12, 0), Qt.AlignmentFlag.AlignCenter, self.message)
            p.setFont(self.font())
            p.setPen(QColor('#b5c3c6'))
            p.drawText(self.rect().adjusted(22, 38, -22, 0), Qt.AlignmentFlag.AlignCenter |
                       Qt.TextFlag.TextWordWrap, self.detail)
            return
        layout = self.timeline.layout
        scale = min(self.width() / layout.width, self.height() / layout.height)
        p.translate((self.width() - layout.width * scale) / 2, (self.height() - layout.height * scale) / 2)

        def rect(r):
            return QRectF(r.x*scale, r.y*scale, r.w*scale, r.h*scale)

        seg = self.timeline.locate(self.frame.media)[0] if self.frame else None
        for cam in CAMERAS:
            cell = rect(layout.cells[cam])
            tile = self.frame.tiles.get(cam) if self.frame else None
            p.fillRect(cell.adjusted(1, 1, -1, -1), QColor('#1e292e'))
            if isinstance(tile, Picture):
                tr = seg.active[cam]
                p.drawImage(rect(layout.tile(cam, tr.width, tr.height)), tile.image)
            else:
                p.setPen(QColor('#f6b995' if tile else '#bccacb'))
                p.drawText(cell, Qt.AlignmentFlag.AlignCenter, 'Unreadable' if tile else
                           'Not recorded' if self.frame else self.message)
            p.setFont(QFont(self.font().family(), 9, QFont.Weight.DemiBold))
            name = cam.replace('_', ' ').title()
            label = QRectF(cell.x()+5, cell.y()+4, p.fontMetrics().horizontalAdvance(name)+12, 20)
            p.fillRect(label, QColor(15, 23, 26, 195))
            p.setPen(QColor('#ffffff'))
            p.drawText(label, Qt.AlignmentFlag.AlignCenter, name)
        if self.frame and seg:
            moment = self.timeline.datetime_at(self.frame.wall)
            folders = {tr.rec.path.parent for tr in seg.active.values()}
            meta = self.timeline.selection.metadata.get(next(iter(folders)), {}) if len(folders) == 1 else {}
            for key, title, text in [('info', moment.strftime('%H:%M:%S'), moment.strftime('%d %b %Y')),
                                     ('location', 'Location', str(meta.get('city') or 'Not provided'))]:
                box = rect(layout.cells[key]).adjusted(8, 3, -8, -3)
                p.setPen(QColor('#edf3f3'))
                p.setFont(QFont(self.font().family(), 12, QFont.Weight.DemiBold))
                p.drawText(box.adjusted(0, -16, 0, 0), Qt.AlignmentFlag.AlignCenter, title)
                p.setPen(QColor('#bfcbcd'))
                p.setFont(self.font())
                p.drawText(box.adjusted(0, 22, 0, 0), Qt.AlignmentFlag.AlignCenter,
                           p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(1, int(box.width()))))


class TimelineBar(QSlider):
    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal)
        self.setRange(0, 1_000_000)
        self.timeline = None
        self.setAccessibleName('Recording timeline')

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.timeline:
            p = QPainter(self)
            p.setPen(QColor('#bd6931'))
            for pos, _, _ in self.timeline.gaps:
                x = 7 + float(pos/self.timeline.duration) * (self.width()-14)
                p.drawLine(QPointF(x, 0), QPointF(x, 5))


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('TeslaCam')
        self.resize(1240, 760)
        self.catalog = self.transport = None
        self.token, self.abort = 0, Event()
        self.signals = JobSignals()
        self.signals.result.connect(self.loaded)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        root = QWidget()
        self.setCentralWidget(root)
        page = QVBoxLayout(root)
        page.setContentsMargins(18, 12, 18, 12)
        page.setSpacing(12)
        top = QHBoxLayout()
        title = QLabel('TeslaCam')
        title.setObjectName('brand')
        top.addWidget(title)
        top.addStretch()
        self.open_button = QPushButton('Open recording folder…')
        self.open_button.setObjectName('primary')
        self.open_button.clicked.connect(self.choose)
        top.addWidget(self.open_button)
        page.addLayout(top)
        self.split = QSplitter()
        page.addWidget(self.split, 1)
        self.library = QTreeWidget()
        self.library.setHeaderLabel('Recordings')
        self.library.setAccessibleName('Events and full days')
        self.library.setMinimumWidth(140)
        self.library.itemSelectionChanged.connect(self.selected)
        self.split.addWidget(self.library)
        main = QWidget()
        play = QVBoxLayout(main)
        play.setContentsMargins(12, 0, 0, 0)
        play.setSpacing(8)
        self.heading = QLabel('Watch')
        self.heading.setObjectName('heading')
        play.addWidget(self.heading)
        self.screen = Screen()
        play.addWidget(self.screen, 1)
        self.bar = TimelineBar()
        self.bar.sliderReleased.connect(lambda: self.seek_fraction(self.bar.value()))
        self.bar.actionTriggered.connect(self.slider_action)
        play.addWidget(self.bar)
        row = QHBoxLayout()
        self.play_button = QPushButton('Play')
        self.play_button.setObjectName('play')
        self.play_button.clicked.connect(self.toggle)
        self.before, self.after = QPushButton('−5 s'), QPushButton('+5 s')
        self.before.clicked.connect(lambda: self.skip(-5))
        self.after.clicked.connect(lambda: self.skip(5))
        self.clock = QLabel('0:00 / 0:00')
        self.mute = QPushButton('Mute')
        self.mute.setCheckable(True)
        self.mute.clicked.connect(self.mute_changed)
        self.full = QPushButton('Full screen')
        self.full.clicked.connect(self.fullscreen)
        for button in [self.play_button, self.before, self.after, self.clock]:
            row.addWidget(button)
        row.addStretch()
        row.addWidget(self.mute)
        row.addWidget(self.full)
        play.addLayout(row)
        self.split.addWidget(main)
        self.split.setSizes([205, 970])
        self.split.setStretchFactor(1, 1)
        self.footer = QHBoxLayout()
        self.status = QLabel('Watch reads your originals. No export or account needed.')
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.footer.addWidget(self.status, 1)
        page.addLayout(self.footer)
        self.controls(False)
        for key, fn in [('Space', self.toggle), ('Left', lambda: self.skip(-5)),
                        ('Right', lambda: self.skip(5)), ('F', self.fullscreen),
                        ('M', self.mute.click), ('Escape', self.leave_fullscreen),
                        (QKeySequence.StandardKey.Open, self.choose)]:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(fn)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(10)

    def controls(self, enabled):
        for w in [self.play_button, self.before, self.after, self.bar, self.mute]:
            w.setEnabled(enabled)

    def choose(self):
        path = QFileDialog.getExistingDirectory(self, 'Open recording drive or folder')
        if path:
            self.open_folder(path)

    def open_folder(self, path):
        self.catalog = None
        self.library.clear()
        self.load('Reading recording folders…', lambda check: discover(path, check))

    def retire(self):
        self.abort.set()
        self.abort = Event()
        self.token += 1
        if self.transport:
            self.transport.close()
        self.transport = self.bar.timeline = self.screen.timeline = self.screen.frame = None
        self.screen.update()
        self.controls(False)

    def load(self, message, operation):
        self.retire()
        self.screen.message, self.screen.detail = message, ''
        self.status.setText(message)
        cancel = self.abort

        def check():
            if cancel.is_set():
                raise InterruptedError('Selection changed.')
        self.pool.clear()
        self.pool.start(LoadJob(self.signals, self.token, lambda: operation(check)))

    def selected(self):
        item = self.library.currentItem()
        selection = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        if selection:
            self.heading.setText(selection.label)
            self.load('Reading camera timestamps…', lambda check: Timeline(selection, check))

    def loaded(self, token, result, error):
        if token != self.token:
            return
        if error:
            self.screen.message = 'Cannot open recording'
            self.screen.detail = error
            self.status.setText(error)
        elif isinstance(result, Timeline):
            self.use_timeline(result)
        else:
            self.catalog = result
            days, sources, first = {}, {}, None
            selections = result.selections()
            for s in selections:
                if s.source not in sources:
                    sources[s.source] = QTreeWidgetItem(self.library, [s.source])
                    sources[s.source].setFlags(sources[s.source].flags() & ~Qt.ItemFlag.ItemIsSelectable)
                if s.kind == 'Day':
                    item = QTreeWidgetItem(sources[s.source], [s.name + ' · Full day'])
                    days[s.source, s.name] = item
                else:
                    date = min(day for r in s.files for day in r.days)
                    label = s.name.partition('_')[2].replace('-', ':') or s.name
                    item = QTreeWidgetItem(days[s.source, date], [label])
                    first = first or item
                item.setData(0, Qt.ItemDataRole.UserRole, s)
            self.library.expandToDepth(1)
            if first:
                self.library.setCurrentItem(first)
            else:
                self.screen.message = 'No camera recordings found'
                self.screen.detail = 'Choose a SavedClips, SentryClips, RecentClips or event folder.'
                self.status.setText(self.screen.detail)
            if result.warnings:
                QMessageBox.warning(self, 'Some entries could not be read', '\n'.join(result.warnings[:12]))
        self.screen.update()

    def use_timeline(self, timeline):
        self.screen.timeline = self.bar.timeline = timeline
        self.screen.message = 'Buffering'
        self.transport = Transport(timeline, round(self.screen.width() * self.devicePixelRatioF()))
        self.mute.setChecked(False)
        self.mute.setText('Mute')
        self.controls(True)
        self.bar.setToolTip('\n'.join(f'{duration(p)}: skipped {duration(b-a)} of missing footage'
                                      for p, a, b in timeline.gaps) or 'No recording gaps')

    def tick(self):
        t = self.transport
        if not t:
            return
        try:
            frame = t.tick()
        except MEDIA_ERRORS as exc:
            self.retire()
            self.screen.message, self.screen.detail = 'Playback stopped', str(exc)
            self.status.setText(f'{exc}  ·  Reopen the recording to retry.')
            return
        if self.screen.frame is not frame:
            self.screen.frame = frame
            self.screen.update()
        self.screen.message = 'End' if t.position >= t.timeline.duration else 'Buffering'
        self.play_button.setText('Pause' if t.playing else 'Replay' if t.position == t.timeline.duration else 'Play')
        if not self.bar.isSliderDown():
            self.bar.setValue(round(t.position / t.timeline.duration * self.bar.maximum()))
        self.clock.setText(f'{duration(t.position)} / {duration(t.timeline.duration)}')
        state = ('Buffering' if not frame and t.position != t.timeline.duration else
                 'Playing' if t.playing else 'End' if not frame else 'Paused')
        notes = [state, f'{len(t.timeline.selection.files)} camera files']
        if t.timeline.gaps:
            notes += [f'{len(t.timeline.gaps)} timeline gap(s) skipped']
        if t.timeline.overlaps:
            notes += ['Overlapping clips: newest shown']
        errors = [v for v in frame.tiles.values() if isinstance(v, str)] if frame else []
        if errors:
            notes += [f'Unreadable: {errors[0]}']
        if t.warning or (frame and frame.audio_error):
            notes += [t.warning or frame.audio_error]
        self.status.setText('   ·   '.join(notes))

    def slider_action(self, action):
        if not self.bar.isSliderDown() and action != QSlider.SliderAction.SliderMove.value:
            self.seek_fraction(self.bar.sliderPosition())

    def seek_fraction(self, value):
        if self.transport:
            self.seek(F(value, self.bar.maximum()) * self.transport.timeline.duration)

    def seek(self, pos):
        self.transport.seek(pos)
        self.screen.frame = None
        self.screen.update()

    def toggle(self):
        if self.transport:
            self.transport.toggle()
            self.tick()

    def skip(self, amount):
        if self.transport:
            self.seek(self.transport.position + amount)

    def mute_changed(self, muted):
        if self.transport:
            self.transport.mute(muted)
            self.mute.setText('Unmute' if muted else 'Mute')

    def fullscreen(self):
        full = not self.isFullScreen()
        self.library.setVisible(not full)
        self.full.setText('Exit full screen' if full else 'Full screen')
        self.showFullScreen() if full else self.showNormal()

    def leave_fullscreen(self):
        if self.isFullScreen():
            self.fullscreen()

    def closeEvent(self, event):
        self.retire()
        self.pool.clear()
        self.pool.waitForDone()
        super().closeEvent(event)


STYLE = """
QMainWindow { background: #ecf1f0; } QWidget { color: #17272b; }
QLabel#brand { font-size: 23px; font-weight: 700; }
QLabel#heading { font-size: 16px; font-weight: 600; }
QPushButton { background: #f9fbfa; border: 1px solid #aebfbe; padding: 6px 12px; border-radius: 4px; }
QPushButton:hover { background: #dce8e7; } QPushButton:pressed, QPushButton:checked { background: #bed4d2; }
QPushButton:focus, QTreeWidget:focus, QSlider:focus { border: 2px solid #217573; }
QPushButton:disabled { color: #778385; background: #e6eae9; }
QPushButton#primary, QPushButton#play:enabled { color: white; background: #225d5e; border-color: #225d5e; }
QPushButton#primary:hover, QPushButton#play:hover { background: #174949; }
QTreeWidget { background: #f8faf9; border: 1px solid #c0ccca; padding: 3px; }
QTreeWidget::item { min-height: 27px; } QTreeWidget::item:selected { background: #c9e2dd; color: #153a39; }
QHeaderView::section { padding: 7px; background: #e3ebe9; border: 0px; }
QSlider::groove:horizontal { height: 5px; background: #bdccca; }
QSlider::sub-page:horizontal, QSlider::handle:horizontal { background: #286766; }
QSlider::handle:horizontal { width: 13px; margin: -4px 0; border-radius: 5px; }
"""


def application():
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName('TeslaCam')
    app.setOrganizationName('TeslaCam Desktop')
    app.setStyle('Fusion')
    app.setPalette(app.style().standardPalette())
    app.setStyleSheet(STYLE)
    return app
