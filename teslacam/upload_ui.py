"""Optional, explicit YouTube actions. Opening this dialog reads only local receipts."""

import webbrowser
import sqlite3
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QVBoxLayout,
)

from .youtube import DEFAULT_TITLE, PRIVACY, YouTube
from .youtube_auth import UploadError


class _Signals(QObject):
    progress = Signal(int, str)
    finished = Signal(object, str)


class _Work(QRunnable):
    def __init__(self, service, operation, stop, signals):
        super().__init__()
        self.service, self.operation, self.stop, self.signals = service, operation, stop, signals

    def progress(self, done, total, text):
        self.signals.progress.emit(round(1000 * done / total), f'{text}  {done:,} / {total:,} bytes')

    def run(self):
        try:
            message = self.operation(self.stop, self.progress) if self.operation else ''
        except UploadError as exc:
            message = str(exc)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            # Never display raw network, OAuth, vault or SQLite exceptions.
            message = 'The action could not be verified. Check the local receipt before retrying.'
        try:
            rows = self.service.library()
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            rows = []
            message = (message + ' Could not read the local export and upload receipts.').strip()
        self.signals.finished.emit(rows, message)


def _label(text=''):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def _button(text, slot, layout):
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.clicked.connect(slot)
    layout.addWidget(button)
    return button


def _row(layout):
    row = QHBoxLayout()
    layout.addLayout(row)
    return row


def _stage(r):
    if r is None:
        return 'Prepared locally'
    if r.trashed_at:
        return 'Local copy trashed · receipt retained'
    if r.integrity_issue:
        return 'File integrity warning · cleanup blocked'
    if r.video_id:
        if r.processing == 'succeeded':
            return 'Owner checked playback' if r.owner_checked_at else 'Processing succeeded'
        return 'Transferred · processing ' + r.processing
    return {'opening': 'Session initiation interrupted', 'lost': 'Session credential missing',
            'active': 'Transfer in progress or paused', 'expired': 'Session expired',
            'uncertain': 'Completion unconfirmed',
            'uncertain-unavailable': 'Session unavailable · completion unconfirmed'}.get(r.phase, 'Unknown receipt state')


class UploadDialog(QDialog):
    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.service = YouTube(store)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.signals = _Signals(self)
        self.signals.progress.connect(self._progress)
        self.signals.finished.connect(self._finished)
        self.busy, self.can_pause, self.rows = False, False, {}
        self.setWindowTitle('YouTube uploads')
        self.resize(690, 650)
        page = QVBoxLayout(self)
        page.addWidget(_label('Only MP4s prepared with the YouTube export profile appear here. '
                              'Opening this window does not contact Google.'))

        setup = QGroupBox('Personal YouTube account')
        setup_box = QVBoxLayout(setup)
        row = _row(setup_box)
        self.setup = _button('Setup instructions…', self.instructions, row)
        self.import_json = _button('Import Desktop JSON…', self.choose_client, row)
        self.sign = _button('Sign in…', self.sign_in, row)
        self.forget = _button('Sign out locally', self.sign_out, row)
        page.addWidget(setup)

        files = QGroupBox('Prepared uploads and receipts')
        contents = QVBoxLayout(files)
        row = _row(contents)
        self.files = QComboBox()
        self.files.setAccessibleName('Registered upload MP4s and retained receipts')
        self.files.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        row.addWidget(self.files, 1)
        self.refresh = _button('Refresh list', self.reload, row)
        self.path = _label()
        contents.addWidget(self.path)
        form = QFormLayout()
        self.title = QLineEdit(DEFAULT_TITLE)
        self.title.setMaxLength(100)
        form.addRow('YouTube title', self.title)
        self.privacy = QComboBox()
        for value in PRIVACY:
            self.privacy.addItem(value.title(), value)
        form.addRow('Requested visibility', self.privacy)
        contents.addLayout(form)
        row = _row(contents)
        self.upload = _button('Upload', self.transfer, row)
        self.recover = _button('Recover Studio video ID…', self.recover_video, row)
        page.addWidget(files)

        receipt = QGroupBox('Receipt and local cleanup')
        details = QVBoxLayout(receipt)
        self.detail = _label()
        details.addWidget(self.detail)
        row = _row(details)
        self.check = _button('Check processing', self.check_processing, row)
        self.watch = _button('Play on YouTube', self.play_video, row)
        self.studio = _button('Open Studio', lambda: self.open_url('https://studio.youtube.com/'), row)
        row = _row(details)
        self.played = _button('Confirm playback quality…', self.confirm_playback, row)
        self.clean = _button('Move local copy to Trash…', self.confirm_trash, row)
        page.addWidget(receipt)
        self.status = _label()
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setAccessibleName('Server-acknowledged transfer progress')
        page.addWidget(self.bar)
        page.addWidget(self.status)
        row = _row(page)
        row.addStretch()
        self.pause = _button('Pause', self.stop_work, row)
        self.close_button = _button('Close', self.reject, row)
        self.files.currentIndexChanged.connect(self._selection)
        self.privacy.currentIndexChanged.connect(self._controls)
        self.reload()

    def _selected(self):
        return self.rows.get(self.files.currentData(), ('', '', None))

    def _selection(self, *_):
        key, path, r = self._selected()
        self.path.setText(path if key else 'No prepared uploads. Use Export → MP4 for YouTube first.')
        self.title.setText(r.title if r else DEFAULT_TITLE)
        self.privacy.setCurrentIndex(PRIVACY.index(r.privacy) if r else 0)
        if r:
            lines = [_stage(r), f'Owner channel: {r.channel}', f'{r.size:,} bytes · SHA-256: {r.digest}']
            if r.watch_url:
                lines.append(r.watch_url)
            for label, stamp in [('Transferred', r.transferred_at), ('Processing succeeded', r.processed_at),
                                 ('Owner checked playback', r.owner_checked_at), ('Moved to Trash', r.trashed_at)]:
                if stamp:
                    lines.append(f'{label}: {stamp}')
            if r.can_recover:
                lines.append('The transfer may already have completed. Recheck the session or find the video in '
                             'Studio; TeslaCam will not start another upload.')
            self.detail.setText('\n'.join(lines))
        else:
            self.detail.setText('No YouTube receipt yet. No source footage or other exports can be cleaned up.')
        self.bar.setValue(round(1000 * r.acknowledged / r.size) if r else 0)
        self._controls()

    def _controls(self, *_):
        key, _, r = self._selected()
        idle = not self.busy
        for w in (self.setup, self.import_json, self.sign, self.forget, self.files, self.refresh, self.studio):
            w.setEnabled(idle)
        for w in (self.title, self.privacy):
            w.setEnabled(idle and bool(key) and r is None)
        if r and r.can_restart:
            self.upload.setText('Restart incomplete transfer…')
        else:
            self.upload.setText('Resume / check session' if r else 'Upload as ' + self.privacy.currentText())
        self.upload.setEnabled(idle and bool(key) and (r is None or (not r.video_id and
                               (r.can_restart or r.phase in ('opening', 'active', 'uncertain')))))
        self.recover.setEnabled(bool(idle and r and r.can_recover))
        self.check.setEnabled(bool(idle and r and r.watch_url))
        self.watch.setEnabled(bool(idle and r and r.watch_url))
        self.played.setEnabled(bool(idle and r and r.processing == 'succeeded' and not r.owner_checked_at
                                    and not r.trashed_at))
        self.clean.setEnabled(bool(idle and r and r.can_trash))
        self.pause.setVisible(self.busy and self.can_pause)
        self.pause.setEnabled(self.busy and self.can_pause and not self.stop.is_set())
        self.close_button.setEnabled(idle)

    def _start(self, message, operation=None, *, pausable=False):
        if self.busy:
            return
        self.busy, self.can_pause, self.stop = True, pausable, Event()
        self.status.setText(message)
        self._controls()
        self.pool.start(_Work(self.service, operation, self.stop, self.signals))

    def reload(self):
        self._start('Reading local receipts…')

    def _finished(self, rows, message):
        key = self.files.currentData()
        self.rows = {entry[0]: entry for entry in rows}
        self.files.blockSignals(True)
        self.files.clear()
        for export_id, path, receipt in rows:
            self.files.addItem(f'{Path(path).name} — {_stage(receipt)}', export_id)
        self.files.setCurrentIndex(max(0, self.files.findData(key)) if rows and key else (0 if rows else -1))
        self.files.blockSignals(False)
        self.busy = False
        self.status.setText(message or 'Local list ready. No online check was made.')
        self._selection()

    def _progress(self, value, text):
        self.bar.setValue(value)
        self.status.setText(text)

    def instructions(self):
        box = QMessageBox(self)
        box.setWindowTitle('Set up your personal Desktop client')
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText('1. In Google Cloud Console, select a personal project and enable YouTube Data API v3.\n\n'
                    '2. Configure Google Auth Platform (branding and audience). If it is in Testing, '
                    'add your Google account as a test user.\n\n'
                    '3. Create an OAuth client ID for application type “Desktop app” (not Web). '
                    'Download its JSON. Use “Import Desktop JSON…” here, then “Sign in…”.\n\n'
                    '4. In your system browser, choose the channel and grant upload and read-only access. '
                    'The browser returns to localhost. Unverified projects may be restricted to Private.\n\n'
                    'TeslaCam stores the client and refresh credential only in your native vault. '
                    'Your downloaded JSON remains your responsibility; the app never copies or deletes it.')
        cloud = box.addButton('Open Google Cloud Console', QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if box.clickedButton() is cloud:
            self.open_url('https://console.cloud.google.com/')

    def choose_client(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Import personal Google Desktop OAuth JSON', '',
                                              'OAuth client JSON (*.json)')
        if path:
            def operation(*_):
                self.service.import_client(path)
                return 'Desktop client saved in the native vault. Sign in to your YouTube channel.'
            self._start('Importing client into the native vault…', operation)

    def sign_in(self):
        self._start('Complete sign-in and consent in your system browser…',
                    lambda stop, _: 'Signed in to owner channel ' + self.service.sign_in(stop.is_set),
                    pausable=True)

    def sign_out(self):
        def operation(*_):
            self.service.sign_out()
            return 'Signed out locally. The client, resumable sessions and receipts are retained.'
        self._start('Removing local account authorization…', operation)

    def _yes(self, heading, text):
        box = QMessageBox(QMessageBox.Icon.Question, heading, text,
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return box.exec() == QMessageBox.StandardButton.Yes

    def transfer(self):
        key, path, r = self._selected()
        restart = bool(r and r.can_restart)
        privacy, title = self.privacy.currentData(), self.title.text()
        if restart:
            if not self._yes('Restart this incomplete transfer?',
                             f'The previous transfer could not have sent its final byte. Create a new '
                             f'{privacy.title()} upload session for this registered copy?\n\n{path}'):
                return
        elif not r and privacy != 'private':
            audience = 'Anyone can find and watch it.' if privacy == 'public' else 'Anyone with the link can watch it.'
            if not self._yes(f'Upload as {privacy.title()}?', f'{audience}\n\nUpload this copy as '
                             f'{privacy.title()} rather than Private?\n\n{path}'):
                return

        def operation(stop, progress):
            result = self.service.transfer(key, privacy=privacy, title=title, restart=restart,
                                           progress=progress, stop=stop)
            return 'Transfer recorded: ' + result.watch_url + '. Check processing before reviewing playback.'
        self._start('Preparing transfer…', operation, pausable=True)

    def recover_video(self):
        key, _, _ = self._selected()
        video_id, ok = QInputDialog.getText(self, 'Recover an existing upload',
                                            'Video ID from your own YouTube Studio (11 characters):')
        if ok:
            def operation(*_):
                r = self.service.recover(key, video_id.strip())
                return 'Verified existing upload: ' + r.watch_url
            self._start('Checking the owner, upload marker and original file size…', operation)

    def check_processing(self):
        key, _, _ = self._selected()
        self._start('Checking owner-only processing details…', lambda *_:
                    'YouTube processing: ' + self.service.check_processing(key).processing + '.')

    def open_url(self, url):
        def operation(*_):
            if not webbrowser.open(url, new=1):
                raise UploadError('Could not open the system browser.')
            return 'Opened in your system browser.'
        self._start('Opening your system browser…', operation)

    def play_video(self):
        _, _, r = self._selected()
        if r and r.watch_url:
            self.open_url(r.watch_url)

    def confirm_playback(self):
        key, _, r = self._selected()
        if r and self._yes('Confirm owner playback review?', 'As the owner, have you played this video '
                           'at several points on YouTube, selected the desired resolution, and checked '
                           'picture quality, timing and the intended audio or mute?\n\n'
                           + r.watch_url + '\n\nThis records your review. It does not remove any file.'):
            def operation(*_):
                self.service.confirm_playback(key, r.video_id, confirmed=True)
                return 'Owner playback review recorded. No file was removed.'
            self._start('Saving playback review…', operation)

    def confirm_trash(self):
        key, path, r = self._selected()
        if r and self._yes('Move this exact upload copy to Trash?',
                           'Move only this app-created MP4 to the system Recycle Bin / Trash?\n\n'
                           + path + '\n\nThe receipt, originals and other exports stay in place. '
                           'Trash may still use disk space until you empty it. YouTube playback '
                           'is not an original-quality backup.'):
            def operation(*_):
                self.service.trash_copy(key, confirmed_path=path)
                return 'The upload copy was moved to system Trash. Its receipt was retained.'
            self._start('Rechecking identity and full file hash before cleanup…', operation)

    def stop_work(self):
        self.stop.set()
        self.pause.setEnabled(False)
        self.status.setText('Waiting for the current operation to pause safely…')

    def reject(self):
        if self.busy:
            if self.can_pause:
                self.stop_work()
        else:
            super().reject()

    def closeEvent(self, event):
        if self.busy:
            if self.can_pause:
                self.stop_work()
            event.ignore()
        else:
            super().closeEvent(event)
