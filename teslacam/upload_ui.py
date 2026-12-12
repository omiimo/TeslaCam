"""Optional, explicit YouTube actions. Opening this dialog reads only local receipts."""

import sqlite3
import webbrowser
from pathlib import Path
from threading import Event

from PySide6.QtCore import QEvent, QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QBoxLayout, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

from .theme import fit_dialog, heading, primary
from .youtube import DEFAULT_TITLE, PRIVACY, YouTube
from .youtube_auth import UploadError


class _Signals(QObject):
    progress = Signal(object, object, str)
    finished = Signal(object, str, bool)


class _Work(QRunnable):
    def __init__(self, service, operation, stop, signals):
        super().__init__()
        self.service, self.operation, self.stop, self.signals = service, operation, stop, signals

    def progress(self, done, total, text):
        self.signals.progress.emit(done, total, text)

    def run(self):
        success = False
        try:
            message = self.operation(self.stop, self.progress) if self.operation else ''
            success = True
        except UploadError as exc:
            message = str(exc)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            # Never display raw network, OAuth, vault or SQLite exceptions.
            message = 'The action could not be verified. Check the local receipt before retrying.'
        try:
            rows = self.service.library()
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            rows = None
            message = (message + ' Could not read the local export and upload receipts.').strip()
        self.signals.finished.emit(rows, message, success)


def _label(text=''):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return label


class _FileText(QLabel):
    """Keep long filenames, paths and fingerprints from dictating the dialog width."""
    def __init__(self):
        super().__init__()
        self.value = ''
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def display(self, text, description=None):
        self.value = text
        self.setToolTip(description or text)
        self.setAccessibleName(text)
        self.setAccessibleDescription(description or text)
        self._elide()

    def _elide(self):
        self.setText(self.fontMetrics().elidedText(self.value, Qt.TextElideMode.ElideMiddle,
                                                  max(0, self.contentsRect().width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and hasattr(self, 'value'):
            self._elide()


def _button(text, slot):
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.clicked.connect(slot)
    return button


def _link(text, slot):
    button = QToolButton()
    button.setText(text)
    button.setAutoRaise(True)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    button.clicked.connect(slot)
    return button


def _disclosure(text, page):
    button = QToolButton()
    button.setText(text)
    button.setAutoRaise(True)
    button.setCheckable(True)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    button.setArrowType(Qt.ArrowType.RightArrow)
    page.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
    panel = QWidget()
    box = QVBoxLayout(panel)
    box.setContentsMargins(14, 0, 0, 5)
    box.setSpacing(8)
    page.addWidget(panel)
    panel.hide()
    def toggle(opened):
        button.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow)
        panel.setVisible(opened)
    button.toggled.connect(toggle)
    return button, panel, box


def _row(box, *buttons):
    row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
    row.setAlignment(Qt.AlignmentFlag.AlignLeft)
    row.setSpacing(8)
    for button in buttons:
        row.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
    box.addLayout(row)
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
    def __init__(self, store, parent=None, *, can_prepare=False):
        super().__init__(parent)
        self.can_prepare, self.next_step = can_prepare, None
        self.service = YouTube(store)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.signals = _Signals(self)
        self.signals.progress.connect(self._progress)
        self.signals.finished.connect(self._finished)
        self.busy, self.can_pause, self.rows = False, False, {}
        self.loaded = self.list_error = False
        self.activity = self.selected_key = self.opened_video = self.primary_action = None
        self.shown_actions = ()
        self.setWindowTitle('YouTube uploads')
        shell = QVBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.viewport().setBackgroundRole(QPalette.ColorRole.Window)
        content = QWidget()
        content.setBackgroundRole(QPalette.ColorRole.Window)
        page = QVBoxLayout(content)
        page.setContentsMargins(22, 18, 22, 12)
        page.setSpacing(9)
        self.scroll.setWidget(content)
        shell.addWidget(self.scroll, 1)

        self.headline = heading('Reading local uploads')
        self.headline.setWordWrap(True)
        self.intro = _label()
        page.addWidget(self.headline)
        page.addWidget(self.intro)
        self.file_panel = QWidget()
        fields = QFormLayout(self.file_panel)
        fields.setContentsMargins(0, 6, 0, 2)
        fields.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        fields.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.files = QComboBox()
        self.files.setAccessibleName('Upload file or receipt')
        self.files.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.files.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.files.setLabelDrawingMode(QComboBox.LabelDrawingMode.UseDelegate)
        self.files.view().setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.path = _FileText()
        self.file_label = QLabel('Upload file')
        self.file_label.setBuddy(self.files)
        choice = QVBoxLayout()
        choice.setSpacing(0)
        choice.addWidget(self.files)
        choice.addWidget(self.path)
        fields.addRow(self.file_label, choice)
        self.title = QLineEdit(DEFAULT_TITLE)
        self.title.setMaxLength(100)
        fields.addRow('&Title', self.title)
        self.privacy = QComboBox()
        for value in PRIVACY:
            self.privacy.addItem(value.title(), value)
        fields.addRow('&Visibility', self.privacy)
        self.fields = fields
        page.addWidget(self.file_panel)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName('Transfer acknowledged by YouTube')
        self.acknowledgement = _label()
        self.status = _label()
        page.addWidget(self.acknowledgement)
        page.addWidget(self.bar)
        page.addWidget(self.status)

        self.prepare = _button('Prepare an upload…' if can_prepare else 'Open recording library…', self.handoff)
        self.upload = _button('Upload as Private', self.transfer)
        self.recover = _button('Verify Studio video ID…', self.recover_video)
        self.check = _button('Check processing', self.check_processing)
        self.watch = _button('Play on YouTube', self.play_video)
        self.played = _button('Confirm playback quality…', self.confirm_playback)
        self.clean = _button('Move local copy to Trash…', self.confirm_trash)
        self.studio = _button('Open YouTube Studio', lambda: self.open_url('https://studio.youtube.com/'))
        self.pause = _button('Pause transfer', self.stop_work)
        self.done_button = _button('Done', self.accept)
        self.retry = _button('Retry local list', self.reload)
        actions = QVBoxLayout()
        actions.setContentsMargins(0, 3, 0, 4)
        actions.setSpacing(7)
        page.addLayout(actions)
        self.lead_row = _row(actions)
        self.other_row = _row(actions)
        self.action_buttons = (self.prepare, self.upload, self.recover, self.check, self.watch, self.played,
                               self.clean, self.studio, self.pause, self.done_button, self.retry)
        for button in self.action_buttons:
            button.setParent(content)
            button.hide()

        self.details_toggle, self.details_panel, details = _disclosure('File details', page)
        self.location, self.digest = _FileText(), _FileText()
        self.detail = _label()
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse |
                                           Qt.TextInteractionFlag.TextSelectableByKeyboard)
        details.addWidget(self.location)
        details.addWidget(self.digest)
        details.addWidget(self.detail)
        self.refresh = _link('Refresh local list', self.reload)
        self.recheck = _link('Check processing again', self.check_processing)
        detail_row = _row(details, self.refresh, self.recheck)

        self.account_toggle, self.account_panel, account = _disclosure('Account and setup', page)
        self.account_toggle.toggled.connect(lambda opened: fit_dialog(self, 620, 420)
                                            if opened and self.height() < 380 else None)
        account.addWidget(_label('Use your own Google Desktop client. Import its JSON, then sign in '
                                 'to the YouTube channel that will own the video.'))
        self.import_json = _button('Import Desktop JSON…', self.choose_client)
        self.sign = _button('Sign in…', self.sign_in)
        account_row = _row(account, self.import_json, self.sign)
        self.setup = _link('Setup instructions…', self.instructions)
        self.forget = _link('Sign out locally', self.sign_out)
        help_row = _row(account, self.setup, self.forget)
        self.adaptive_rows = (self.other_row, detail_row, account_row, help_row)
        page.addStretch(1)

        footer = QHBoxLayout()
        footer.setContentsMargins(18, 2, 18, 12)
        footer.addStretch()
        self.close_button = _button('Close', self.reject)
        footer.addWidget(self.close_button)
        shell.addLayout(footer)
        self.files.currentIndexChanged.connect(self._selection)
        self.privacy.currentIndexChanged.connect(self._controls)
        fit_dialog(self, 620, 420)
        self.reload()

    def _selected(self):
        return self.rows.get(self.files.currentData(), ('', '', None))

    def handoff(self):
        if self.busy or self.rows or not self.loaded or self.list_error:
            return
        self.next_step = 'prepare' if self.can_prepare else 'library'
        self.accept()

    def _selection(self, *_):
        key, path, r = self._selected()
        if self.selected_key != key:
            self.details_toggle.setChecked(False)
            if self.selected_key is not None:
                self.status.clear()
        if self.selected_key != key or r:
            self.title.setText(r.title if r else DEFAULT_TITLE)
            self.privacy.blockSignals(True)
            self.privacy.setCurrentIndex(PRIVACY.index(r.privacy) if r else 0)
            self.privacy.blockSignals(False)
        self.selected_key = key
        self.path.display(Path(path).name, path)
        self.files.setAccessibleDescription(path)
        self.files.setToolTip(path)
        self.location.display(path)
        self.details_toggle.setText('Receipt details' if r else 'File details')
        self.digest.setVisible(bool(r))
        self.detail.setVisible(bool(r))
        if r:
            self.digest.display('SHA-256: ' + r.digest)
            lines = [f'{r.size:,} bytes · Requested visibility: {r.privacy.title()}', f'Owner channel: {r.channel}']
            if r.watch_url:
                lines.append(r.watch_url)
            for label, stamp in [('Transferred', r.transferred_at), ('Processing succeeded', r.processed_at),
                                 ('Owner checked playback', r.owner_checked_at), ('Moved to Trash', r.trashed_at)]:
                if stamp:
                    lines.append(f'{label}: {stamp}')
            self.detail.setText('\n'.join(lines))
        self._acknowledged(r.acknowledged if r else 0, r.size if r else 0)
        self._controls()

    def _step(self, key, r):
        """One next action, plus only the alternatives valid for this selected receipt."""
        if self.activity == 'transfer':
            return ('Transfer in progress', 'You can pause and resume this same upload later.', self.pause, ())
        if self.activity == 'signin':
            return ('Sign in to your channel', 'Finish consent in your system browser, or cancel here.', self.pause, ())
        if not self.loaded:
            return 'Reading local uploads', 'Looking for prepared files and retained receipts on this computer.', None, ()
        if self.list_error:
            return 'Upload list unavailable', 'Retry to read your local files and receipts.', self.retry, ()
        if not key:
            hint = ('Export your selected recording as an MP4 for YouTube. Nothing is sent during preparation.'
                    if self.can_prepare else 'Choose a recording in the library, then export an MP4 for YouTube. '
                    'You don’t need an account to prepare it.')
            return 'Prepare your first upload', hint, self.prepare, ()
        if not r:
            return ('Ready to upload', 'Choose the YouTube title and who can watch. '
                    'For first-time sign-in, open Account and setup below.', self.upload, ())
        if r.trashed_at:
            return ('Local copy moved to Trash', 'Your upload receipt is retained on this computer.',
                    self.done_button, (self.watch,) if r.watch_url else ())
        if r.watch_url and r.transferred_at:
            if r.processing == 'succeeded' and r.processed_at:
                if r.owner_checked_at:
                    return ('Playback quality confirmed',
                            'Keep the local MP4, or move just this verified copy to Trash. Either choice keeps the receipt.'
                            if r.can_trash else 'Keep the local copy. Its file identity is not eligible for cleanup.',
                            self.done_button, (self.clean, self.watch) if r.can_trash else (self.watch,))
                review = ((self.played, (self.watch,)) if self.opened_video == (key, r.video_id)
                          else (self.watch, (self.played,)))
                return ('Ready for playback review', 'YouTube finished processing. Play the video at your desired '
                        'resolution and check the picture and sound before confirming.', *review)
            if r.processing == 'processing':
                return ('YouTube is processing your video', 'Keep the local copy. Check again later to see '
                        'when the video is ready for playback review.', self.check, ())
            if r.processing in ('failed', 'terminated', 'unavailable'):
                title = {'failed': 'YouTube processing failed', 'terminated': 'YouTube stopped processing',
                         'unavailable': 'Processing status unavailable'}[r.processing]
                return (title, 'Keep the local copy. Check processing again with the original '
                        'owner channel; cleanup is not available.', self.check, ())
            return ('Transfer complete', 'YouTube returned a video ID. Check whether processing has finished.',
                    self.check, ())
        if r.can_recover:
            if r.phase in ('active', 'opening', 'uncertain'):
                return ('Upload completion unconfirmed', 'The video may already be on YouTube. Check the same '
                        'session and resume only missing bytes. No new upload will start.', self.upload,
                        (self.studio, self.recover))
            return ('Upload completion unconfirmed', 'Find this video in your YouTube Studio, then verify its ID '
                    'here. No replacement upload will be started.', self.recover, (self.studio,))
        if r.can_restart:
            return ('Transfer incomplete', 'The old session never attempted the final byte. You can explicitly '
                    'restart this registered copy.', self.upload, ())
        if not r.video_id and r.phase == 'active':
            return ('Transfer paused', 'Resume to check what YouTube received and send only the remaining bytes.',
                    self.upload, ())
        return ('Receipt needs attention', 'Keep the local copy. No new upload or cleanup is available for this receipt.',
                self.done_button, ())

    def _show_actions(self, lead, others):
        actions = ((lead,) if lead else ()) + others
        if actions != self.shown_actions:
            for button in self.shown_actions:
                self.lead_row.removeWidget(button)
                self.other_row.removeWidget(button)
                button.hide()
            for i, button in enumerate(actions):
                (self.other_row if i else self.lead_row).addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
                button.show()
            self.shown_actions = actions
            order = (self.files, self.title, self.privacy, *actions, self.details_toggle, self.detail, self.refresh,
                     self.recheck, self.account_toggle, self.import_json, self.sign, self.setup, self.forget,
                     self.close_button)
            for first, second in zip(order, order[1:]):
                QWidget.setTabOrder(first, second)
        for button in self.action_buttons:
            button.setEnabled(button in actions and (not self.busy or (button is self.pause and not self.stop.is_set())))
        next_primary = lead if lead and lead.isEnabled() else None
        if self.primary_action is not next_primary:
            if self.primary_action:
                primary(self.primary_action, False)
                self.primary_action.setDefault(False)
            self.primary_action = next_primary
            if next_primary:
                primary(next_primary)
                next_primary.setDefault(next_primary in (self.prepare, self.done_button))

    def _controls(self, *_):
        key, _, r = self._selected()
        idle = not self.busy
        self.upload.setText(('Restart transfer…' if r.can_restart else
                             'Check and resume session' if r.can_recover else 'Resume transfer')
                            if r else 'Upload as ' + self.privacy.currentText())
        self.pause.setText('Cancel sign-in' if self.activity == 'signin' else 'Pause transfer')
        self.done_button.setText('Keep local copy and close' if r and r.owner_checked_at and not r.trashed_at else 'Done')
        title, hint, lead, others = self._step(key, r)
        self.headline.setText(title)
        if r and r.integrity_issue and not r.trashed_at:
            hint += ' The registered file failed an identity check; cleanup is blocked.'
        self.intro.setText(hint)
        prepared = bool(key) and not r and self.activity not in ('transfer', 'signin')
        self.file_panel.setVisible(bool(key) and self.activity != 'signin')
        self.files.setVisible(len(self.rows) > 1)
        self.path.setVisible(len(self.rows) == 1)
        self.fields.setRowVisible(self.title, prepared)
        self.fields.setRowVisible(self.privacy, prepared)
        for w in (self.title, self.privacy, self.setup, self.import_json, self.sign, self.forget,
                  self.files, self.refresh, self.recheck):
            w.setEnabled(idle)
        show_progress = self.activity == 'transfer' or bool(idle and r and r.phase == 'active' and not r.can_recover)
        self.bar.setVisible(show_progress)
        self.acknowledgement.setVisible(show_progress and bool(self.acknowledgement.text()))
        self.status.setVisible(bool(self.status.text()) and self.loaded)
        self.details_toggle.setVisible(bool(key))
        self.details_panel.setVisible(bool(key) and self.details_toggle.isChecked())
        self.recheck.setVisible(bool(r and r.watch_url and self.check is not lead))
        self._show_actions(lead, others)
        self.close_button.setVisible(lead is not self.done_button)
        self.close_button.setEnabled(idle)
        self._adapt_rows()

    def _adapt_rows(self):
        if not hasattr(self, 'adaptive_rows'):
            return
        width = self.scroll.viewport().width() - 65
        for row in self.adaptive_rows:
            buttons = [row.itemAt(i).widget() for i in range(row.count()) if not row.itemAt(i).widget().isHidden()]
            needed = sum(b.sizeHint().width() for b in buttons) + max(0, len(buttons)-1)*row.spacing()
            row.setDirection(QBoxLayout.Direction.TopToBottom if needed > width else QBoxLayout.Direction.LeftToRight)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._adapt_rows()

    def _start(self, message, operation=None, *, activity='action', pausable=False):
        if self.busy:
            return
        self.activity = activity
        self.busy, self.can_pause, self.stop = True, pausable, Event()
        self.status.setText(message)
        self._controls()
        if pausable and self.isVisible():
            self.pause.setFocus(Qt.FocusReason.OtherFocusReason)
        self.pool.start(_Work(self.service, operation, self.stop, self.signals))

    def reload(self):
        self._start('Reading local receipts…', activity='load')

    def _finished(self, rows, message, success):
        key = self.files.currentData()
        first, activity = not self.loaded, self.activity
        if activity == 'playback' and success:
            _, _, r = self._selected()
            self.opened_video = (key, r.video_id)
        self.loaded, self.list_error = True, rows is None
        self.rows = {entry[0]: entry for entry in rows or ()}
        if first and not self.rows and not self.list_error:
            fit_dialog(self, 620, 285)
        self.files.blockSignals(True)
        self.files.clear()
        for export_id, path, receipt in self.rows.values():
            self.files.addItem(f'{Path(path).name} — {_stage(receipt)}', export_id)
            for role in (Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.AccessibleDescriptionRole):
                self.files.setItemData(self.files.count()-1, path, role)
        self.files.setCurrentIndex(max(0, self.files.findData(key)) if rows and key else (0 if rows else -1))
        self.files.blockSignals(False)
        self.busy, self.activity = False, None
        self._selection()
        self.status.setText(message)
        self.status.setVisible(bool(message))
        if activity == 'import-client' and success and self.account_toggle.isChecked():
            target = self.sign
        elif first and key is None and self.rows:
            target = self.files if len(self.rows) > 1 else self.title if not self._selected()[2] else self.primary_action
        else:
            target = self.primary_action
        if target and (first or activity != 'load') and self.isVisible():
            target.setFocus(Qt.FocusReason.OtherFocusReason)

    def _acknowledged(self, done, total):
        self.bar.setValue(round(1000 * done / total) if total else 0)
        self.acknowledgement.setText(f'{done:,} of {total:,} bytes acknowledged by YouTube' if total else '')

    def _progress(self, done, total, text):
        if self.activity != 'transfer':
            return
        self._acknowledged(done, total)
        self.acknowledgement.show()
        self.status.setText(text)

    def instructions(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('YouTube account setup')
        page = QVBoxLayout(dialog)
        page.addWidget(heading('Set up your own Desktop client'))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sheet = QWidget()
        sheet.setObjectName('sheet')
        content = QVBoxLayout(sheet)
        for title, body in (
            ('1. Enable the API', 'In your personal Google Cloud project, enable YouTube Data API v3.'),
            ('2. Choose the audience', 'Configure Google Auth Platform branding and audience. '
             'In Testing, add yourself as a test user.'),
            ('3. Download a Desktop client', 'Create an OAuth client of type Desktop app, not Web. Download '
             'its JSON. Back in TeslaCam, choose Import Desktop JSON, then Sign in.'),
            ('4. Authorize your channel', 'The system browser asks for upload and read-only access and returns '
             'to localhost. Unverified projects may be limited to Private. Credentials go to the OS vault; '
             'keep the original downloaded JSON private.'),
        ):
            content.addWidget(heading(title, 2))
            content.addWidget(_label(body))
        scroll.setWidget(sheet)
        page.addWidget(scroll, 1)
        row = _row(page)
        close = _button('Back', dialog.reject)
        cloud = _button('Open Google Cloud Console', dialog.accept)
        primary(cloud)
        row.addWidget(close)
        row.addWidget(cloud)
        fit_dialog(dialog, 600, 500)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.open_url('https://console.cloud.google.com/')

    def choose_client(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Import personal Google Desktop OAuth JSON', '',
                                              'OAuth client JSON (*.json)')
        if path:
            def operation(*_):
                self.service.import_client(path)
                return 'Desktop client saved in the native vault. Sign in to your YouTube channel.'
            self._start('Importing client into the native vault…', operation, activity='import-client')

    def sign_in(self):
        self._start('Complete sign-in and consent in your system browser…',
                    lambda stop, _: 'Signed in to owner channel ' + self.service.sign_in(stop.is_set),
                    activity='signin', pausable=True)

    def sign_out(self):
        def operation(*_):
            self.service.sign_out()
            return 'Signed out locally. The client, resumable sessions and receipts are retained.'
        self._start('Removing local account authorization…', operation)

    def _yes(self, heading, text):
        box = QMessageBox(QMessageBox.Icon.Question, heading, text,
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self)
        box.setOption(QMessageBox.Option.DontUseNativeDialog, True)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return box.exec() == QMessageBox.StandardButton.Yes

    def transfer(self):
        key, path, r = self._selected()
        if self.busy or not key or not self.upload.isEnabled():
            return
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
            self.service.transfer(key, privacy=privacy, title=title, restart=restart,
                                  progress=progress, stop=stop)
            return ''
        self._start('Verifying the registered copy…', operation, activity='transfer', pausable=True)

    def recover_video(self):
        key, _, r = self._selected()
        if self.busy or not r or not r.can_recover:
            return
        video_id, ok = QInputDialog.getText(self, 'Recover an existing upload',
                                            'Video ID from your own YouTube Studio (11 characters):')
        if ok:
            def operation(*_):
                r = self.service.recover(key, video_id.strip())
                return 'Verified existing upload: ' + r.watch_url
            self._start('Checking the owner, upload marker and original file size…', operation)

    def check_processing(self):
        key, _, r = self._selected()
        if self.busy or not r or not r.watch_url or not r.transferred_at:
            return
        def operation(*_):
            self.service.check_processing(key)
            return ''
        self._start('Checking owner-only processing details…', operation)

    def open_url(self, url, *, activity='browser'):
        def operation(*_):
            if not webbrowser.open(url, new=1):
                raise UploadError('Could not open the system browser.')
            return 'Opened in your system browser.'
        self._start('Opening your system browser…', operation, activity=activity)

    def play_video(self):
        _, _, r = self._selected()
        if not self.busy and r and r.watch_url and self.watch.isEnabled():
            self.open_url(r.watch_url, activity='playback')

    def confirm_playback(self):
        key, _, r = self._selected()
        if self.busy or not r or not self.played.isEnabled():
            return
        if self._yes('Confirm owner playback review?', 'As the owner, have you played this video '
                     'at several points on YouTube, selected the desired resolution, and checked '
                     'picture quality, timing and the intended audio or mute?\n\n'
                     + r.watch_url + '\n\nThis records your review. It does not remove any file.'):
            def operation(*_):
                self.service.confirm_playback(key, r.video_id, confirmed=True)
                return ''
            self._start('Saving playback review…', operation)

    def confirm_trash(self):
        key, path, r = self._selected()
        if self.busy or not r or not r.can_trash:
            return
        if self._yes('Move this exact upload copy to Trash?',
                     'Move only this app-created MP4 to the system Recycle Bin / Trash?\n\n'
                     + path + '\n\nThe receipt, originals and other exports stay in place. '
                     'Trash may still use disk space until you empty it. YouTube playback '
                     'is not an original-quality backup.'):
            def operation(*_):
                self.service.trash_copy(key, confirmed_path=path)
                return ''
            self._start('Rechecking identity and full file hash before cleanup…', operation)

    def stop_work(self):
        self.stop.set()
        self.status.setText('Waiting for the current operation to pause safely…')
        self._controls()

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
