import sqlite3
from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QMessageBox, QPushButton

from .outputs import Store, inside_source, protected_root
from .watch import Window


class DesktopWindow(Window):
    def __init__(self):
        super().__init__()
        self.export_button = QPushButton('Export…')
        self.export_button.setAccessibleName('Export recording')
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(lambda: self.open_export())
        self.uploads_button = QPushButton('YouTube uploads…')
        self.uploads_button.clicked.connect(self.open_uploads)
        self.viewer_header.addWidget(self.export_button)
        self.top.addWidget(self.uploads_button)
        self.setTabOrder(self.open_button, self.uploads_button)
        self.setTabOrder(self.library, self.play_button)
        self.setTabOrder(self.full, self.export_button)

    def controls(self, enabled):
        super().controls(enabled)
        if hasattr(self, 'export_button'):
            self.export_button.setEnabled(enabled)

    def store(self):
        directory = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
        if self.catalog and inside_source(directory.resolve(), protected_root(self.catalog.root)):
            raise ValueError('Desktop state is on the selected input drive. Choose a copied recording folder.')
        return Store(directory / 'desktop.sqlite3')

    def pause(self):
        if self.transport and self.transport.playing:
            self.toggle()

    def open_export(self, profile='mp4'):
        from .export_ui import ExportDialog
        self.pause()
        try:
            dialog = ExportDialog(self.transport.timeline, self.transport.position, self.store(), self,
                                  initial_profile=profile)
            dialog.exec()
            output = dialog.output
            dialog.deleteLater()
            return output
        except (OSError, sqlite3.Error, ValueError) as exc:
            QMessageBox.warning(self, 'Cannot open export', str(exc))

    def open_uploads(self):
        from .upload_ui import UploadDialog
        self.pause()
        try:
            store = self.store()
            while True:
                dialog = UploadDialog(store, self, can_prepare=self.transport is not None)
                dialog.exec()
                next_step = dialog.next_step
                dialog.deleteLater()
                if next_step == 'prepare' and self.transport and self.open_export('upload'):
                    continue
                if next_step == 'library':
                    (self.library if self.library.isVisible() else self.open_button).setFocus()
                break
        except (OSError, sqlite3.Error, ValueError) as exc:
            QMessageBox.warning(self, 'Cannot open YouTube uploads', str(exc))
