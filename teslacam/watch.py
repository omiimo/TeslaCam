"""The library stays beside a single car-shaped viewport; controls live outside the footage."""

import sys
from fractions import Fraction as F
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
    QPushButton, QSizePolicy, QSlider, QSplitter, QStackedWidget, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from .catalog import discover
from .layout import CAMERAS
from .player import MEDIA_ERRORS, Picture, Transport
from .timeline import Timeline
from .theme import heading, install, primary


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
        self.setMinimumSize(230, 120)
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
            font = QFont(self.font())
            font.setWeight(QFont.Weight.DemiBold)
            p.setFont(font)
            name = p.fontMetrics().elidedText(cam.replace('_', ' ').title(), Qt.TextElideMode.ElideRight,
                                             max(1, int(cell.width())-16))
            label = QRectF(cell.x()+3, cell.y()+3, p.fontMetrics().horizontalAdvance(name)+10,
                           p.fontMetrics().height()+3)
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


class CameraMap(QWidget):
    """Orientation diagram for the empty library, not pretend footage."""

    def __init__(self):
        super().__init__()
        self.setAccessibleName('Camera layout: front centered above rear, repeaters and pillars on either side.')
        self.setMinimumHeight(98)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def sizeHint(self):
        return QSize(340, 168)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = min(self.width()-4, 2.24*(self.height()-4), 390)
        h = w/2.24
        p.translate((self.width()-w)/2, (self.height()-h)/2)
        pal = self.palette()
        for x, y, sw, sh, name in [(0, 0, 1, 1, 'Left'), (1, 0, 2, 2, 'Front'), (3, 0, 1, 1, 'Right'),
                                    (0, 1, 1, 1, 'Pillar'), (3, 1, 1, 1, 'Pillar'), (1.5, 2, 1, 1, 'Rear')]:
            box = QRectF(w*x/4+2, h*y/3+2, w*sw/4-4, h*sh/3-4)
            center = name == 'Front'
            p.setBrush(pal.highlight() if center else pal.alternateBase())
            p.setPen(pal.highlight().color() if center else pal.mid().color())
            p.drawRoundedRect(box, 4, 4)
            p.setPen(pal.highlightedText().color() if center else pal.text().color())
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, name)


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        version = QApplication.applicationVersion()
        self.setWindowTitle(f'TeslaCam · {version}' if version else 'TeslaCam')
        bounds = self.screen().availableGeometry()
        self.resize(min(1240, bounds.width()-24), min(760, bounds.height()-60))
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
        self.top = QHBoxLayout()
        self.top.addWidget(heading('TeslaCam'))
        self.top.addStretch()
        self.library_button = QPushButton('Recordings')
        self.library_button.setCheckable(True)
        self.library_button.setAccessibleName('Show or hide recording library')
        self.library_button.toggled.connect(self.toggle_library)
        self.library_button.hide()
        self.top.addWidget(self.library_button)
        self.change_folder = QPushButton('Change folder…')
        self.change_folder.clicked.connect(self.choose)
        self.change_folder.hide()
        self.top.addWidget(self.change_folder)
        page.addLayout(self.top)
        self.stage = QStackedWidget()
        page.addWidget(self.stage, 1)
        self.welcome = QWidget()
        self.welcome.setObjectName('sheet')
        welcome = QVBoxLayout(self.welcome)
        welcome.setContentsMargins(24, 16, 24, 16)
        welcome.setSpacing(9)
        welcome.addStretch(1)
        self.map = CameraMap()
        welcome.addWidget(self.map, 2)
        self.welcome_title = heading('Watch your recordings')
        self.welcome_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        welcome.addWidget(self.welcome_title)
        self.welcome_copy = QLabel('Open a TeslaCam drive or clip folder to play the cameras together. '
                                   'No export or sign-in needed.')
        self.welcome_copy.setWordWrap(True)
        self.welcome_copy.setProperty('muted', True)
        self.welcome_copy.setMaximumWidth(490)
        self.welcome_copy.setAlignment(Qt.AlignmentFlag.AlignCenter)
        welcome.addWidget(self.welcome_copy, 0, Qt.AlignmentFlag.AlignHCenter)
        welcome.addSpacing(5)
        self.open_button = QPushButton('Open recording folder…')
        primary(self.open_button)
        self.open_button.clicked.connect(self.choose)
        welcome.addWidget(self.open_button, 0, Qt.AlignmentFlag.AlignHCenter)
        welcome.addStretch(1)
        self.stage.addWidget(self.welcome)
        self.split = QSplitter()
        self.stage.addWidget(self.split)
        self.library = QTreeWidget()
        self.library.setHeaderLabel('Recordings')
        self.library.setAccessibleName('Events and full days')
        self.library.setMinimumWidth(150)
        self.library.itemSelectionChanged.connect(self.selected)
        self.split.addWidget(self.library)
        main = QWidget()
        play = QVBoxLayout(main)
        play.setContentsMargins(12, 0, 0, 0)
        play.setSpacing(8)
        self.viewer_header = QHBoxLayout()
        self.heading = heading('Watch', 2)
        self.viewer_header.addWidget(self.heading, 1)
        play.addLayout(self.viewer_header)
        self.screen = Screen()
        play.addWidget(self.screen, 1)
        self.bar = TimelineBar()
        self.bar.sliderReleased.connect(lambda: self.seek_fraction(self.bar.value()))
        self.bar.actionTriggered.connect(self.slider_action)
        play.addWidget(self.bar)
        self.transport_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        row = QHBoxLayout()
        self.play_button = QPushButton('Play')
        primary(self.play_button)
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
        self.transport_row.addLayout(row, 1)
        audio_view = QHBoxLayout()
        audio_view.addWidget(self.mute)
        audio_view.addWidget(self.full)
        self.transport_row.addLayout(audio_view)
        play.addLayout(self.transport_row)
        self.split.addWidget(main)
        self.split.setSizes([205, 970])
        self.split.setStretchFactor(1, 1)
        self.footer = QHBoxLayout()
        self.status = QLabel('Original recordings stay on your drive.')
        self.status.setProperty('muted', True)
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
        self.open_button.setFocus()

    def toggle_library(self, visible):
        if self.width() < 850 and self.stage.currentWidget() is self.split:
            self.library.setVisible(visible)
            if visible:
                self.library.setFocus()

    def adapt(self):
        viewing = self.stage.currentWidget() is self.split
        compact = self.width() < 850
        self.change_folder.setVisible(viewing and not self.isFullScreen())
        self.library_button.setVisible(viewing and compact and not self.isFullScreen())
        self.library.setVisible(viewing and not self.isFullScreen() and (not compact or self.library_button.isChecked()))
        narrow = self.width() - (self.library.width() if self.library.isVisible() else 0) < 595
        self.transport_row.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        self.map.setVisible(self.height() > 385)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'transport_row'):
            self.adapt()

    def show_stage(self, viewing):
        self.stage.setCurrentWidget(self.split if viewing else self.welcome)
        self.adapt()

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
        self.show_stage(bool(self.catalog and self.catalog.files))
        self.screen.message, self.screen.detail = message, ''
        self.welcome_title.setText(message)
        self.welcome_copy.setText('Reading local files. The originals will not be changed.')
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
            label = selection.name.replace('_', ' · ', 1)
            self.heading.setText(f'{selection.kind}   {label}')
            self.load('Reading camera timestamps…', lambda check: Timeline(selection, check))

    def loaded(self, token, result, error):
        if token != self.token:
            return
        if error:
            self.screen.message = 'Cannot open recording'
            self.screen.detail = error
            self.welcome_title.setText(self.screen.message)
            self.welcome_copy.setText(error)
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
                self.show_stage(False)
                self.welcome_title.setText(self.screen.message)
                self.welcome_copy.setText(self.screen.detail)
                self.status.setText(self.screen.detail)
            if result.warnings:
                QMessageBox.warning(self, 'Some entries could not be read', '\n'.join(result.warnings[:12]))
        self.screen.update()

    def use_timeline(self, timeline):
        self.show_stage(True)
        self.screen.timeline = self.bar.timeline = timeline
        self.screen.message = 'Buffering'
        self.transport = Transport(timeline, round(self.screen.width() * self.devicePixelRatioF()))
        self.mute.setChecked(False)
        self.mute.setText('Mute')
        self.controls(True)
        if self.width() < 850 and self.library_button.isChecked():
            self.library_button.setChecked(False)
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
        self.adapt()

    def leave_fullscreen(self):
        if self.isFullScreen():
            self.fullscreen()

    def closeEvent(self, event):
        self.retire()
        self.pool.clear()
        self.pool.waitForDone()
        super().closeEvent(event)


def application():
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName('TeslaCam')
    app.setOrganizationName('TeslaCam Desktop')
    if getattr(sys, 'frozen', False):
        revision = (Path(sys._MEIPASS)/'notices'/'build-revision.txt').read_text(encoding='ascii').strip()
        sha, _, state = revision.partition(' ')
        app.setApplicationVersion(sha[:8]+(' '+state if state else ''))
    install(app)
    return app
