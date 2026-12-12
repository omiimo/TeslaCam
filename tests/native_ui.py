"""Render real desktop widgets in an isolated light/dark process. No account or real footage."""

import argparse
import os
import tempfile
import time
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from threading import Event
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialog, QLabel, QMessageBox, QPushButton, QScrollArea

from teslacam.desktop import DesktopWindow
from teslacam.export_ui import ExportDialog
from teslacam.outputs import Store
from teslacam.upload_ui import UploadDialog
from teslacam.watch import application
from teslacam.youtube import Receipt
from tests.media import STAMP, six


def image(widget):
    q = widget.grab().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    return np.frombuffer(q.constBits(), dtype=np.uint8).reshape(q.height(), q.bytesPerLine())[:, :q.width()*4
                          ].reshape(q.height(), q.width(), 4)[:, :, :3].copy()


def luminance(rgb):
    c = np.array(rgb, dtype=float)/255
    c = np.where(c <= .04045, c/12.92, ((c+.055)/1.055)**2.4)
    return c @ np.array([.2126, .7152, .0722])


def contrast(a, b):
    hi, lo = sorted((float(luminance(a)), float(luminance(b))), reverse=True)
    return (hi+.05)/(lo+.05)


def text_contrast(widget):
    pixels = image(widget)
    pad = round(widget.devicePixelRatioF() * (5 if not isinstance(widget, QLabel) else 0))
    if pad:
        pixels = pixels[pad:-pad, pad:-pad]
    if isinstance(widget, QComboBox):
        pixels = pixels[:, :int(.8*pixels.shape[1])]
    if isinstance(widget, QCheckBox):
        pixels = pixels[:, round(28*widget.devicePixelRatioF()):]
    return sampled_contrast(pixels)


def sampled_contrast(pixels):
    colors, counts = np.unique(pixels.reshape(-1, 3), axis=0, return_counts=True)
    background = colors[np.argmax(counts)]
    return max(contrast(color, background) for color in colors[counts >= 3])


def until(app, predicate, why):
    deadline = time.monotonic()+12
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError(why)


class SyntheticLibrary:
    def __init__(self):
        self.rows = []
        self.release = Event()

    def library(self):
        return self.rows

    def transfer(self, key, *, progress, **_):
        progress(4, 8, 'Transferring the prepared copy')
        if not self.release.wait(10):
            raise RuntimeError('Test transfer did not release')
        self.rows = [(key, self.receipt.path, self.receipt)]
        return self.receipt


def run(scheme, directory):
    app = application()
    if app.platformName() not in ('windows', 'cocoa'):
        raise AssertionError('Use the native Windows or Cocoa Qt backend for UI evidence.')
    wanted = Qt.ColorScheme.Dark if scheme == 'dark' else Qt.ColorScheme.Light
    app.styleHints().setColorScheme(wanted)
    until(app, lambda: app.styleHints().colorScheme() == wanted, 'Host color scheme not applied')
    win = DesktopWindow()
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    target_dpr = float(os.environ.get('QT_SCALE_FACTOR', '1'))
    screen = min(app.screens(), key=lambda s: abs(s.devicePixelRatio()-target_dpr))
    win.setScreen(screen)
    win.move(screen.availableGeometry().topLeft()+QPoint(16, 16))
    win.show()
    app.processEvents()
    dpr = win.devicePixelRatioF()
    width, height = round(978/dpr), round(750/dpr)
    win.resize(width, height)
    app.processEvents()
    values, borders = {}, {}

    def snap(widget, name):
        if directory:
            path = directory/f'{name}-{scheme}-{round(100*dpr)}.png'
            assert widget.grab().save(str(path))

    def reading(widget, name, minimum=4.5):
        ratio = text_contrast(widget)
        assert ratio >= minimum, f'{name}: rendered text contrast only {ratio:.2f}:1'
        values[name] = round(ratio, 2)

    def focus_border(dialog, button, label):
        QApplication.setActiveWindow(dialog)
        button.setFocus(Qt.FocusReason.TabFocusReason)
        app.processEvents()
        assert button.hasFocus(), f'{label} did not receive keyboard focus'
        pixels = image(dialog)
        g = button.mapTo(dialog, QPoint(0, button.height()//2))
        y, x = round(g.y()*dpr), round(g.x()*dpr)
        ratio = contrast(pixels[y, x+round(1*dpr)], pixels[y, x-round(3*dpr)])
        assert ratio >= 3, f'{label}: rendered focus border {ratio:.2f}:1'
        borders[label] = round(ratio, 2)

    def boundary(dialog, widget, label, indicator=False):
        r = widget.indicator_rect() if indicator else widget.rect()
        g = widget.mapTo(dialog, QPoint(r.left(), r.center().y()))
        pixels = image(dialog)
        y, x = round(g.y()*dpr), round(g.x()*dpr)
        outside = pixels[y, x-round(2*dpr)]
        ratio = max(contrast(color, outside) for color in pixels[y, x:x+max(2, round(2*dpr))])
        assert ratio >= 3, f'{label}: control boundary {ratio:.2f}:1'
        borders[label] = round(ratio, 2)

    def check_layout(dialog):
        app.processEvents()
        assert dialog.width() <= width and dialog.height() <= height, (dialog.size(), width, height)
        for w in dialog.findChildren(QPushButton) + dialog.findChildren(QComboBox):
            if not w.isVisibleTo(dialog):
                continue
            for scroll in dialog.findChildren(QScrollArea):
                if scroll.widget() and scroll.widget().isAncestorOf(w):
                    scroll.ensureWidgetVisible(w, 2, 2)
                    app.processEvents()
                    assert scroll.horizontalScrollBar().maximum() == 0, f'Horizontal overflow: {w}'
                    pos = w.mapTo(scroll.viewport(), QPoint(0, 0))
                    assert pos.y() >= -1 and pos.y()+w.height() <= scroll.viewport().height()+1, str(w)
            pos = w.mapTo(dialog, QPoint(0, 0))
            assert pos.x() >= 0 and pos.x()+w.width() <= dialog.width() and pos.y() >= 0, str(w)
            if isinstance(w, QPushButton) and w.text():
                assert w.width() >= w.fontMetrics().horizontalAdvance(w.text().replace('&', ''))+5, w.text()
        for scroll in dialog.findChildren(QScrollArea):
            scroll.verticalScrollBar().setValue(0)
        app.processEvents()

    def controls(dialog):
        return [b for b in dialog.findChildren(QPushButton) if b.isVisibleTo(dialog) and b.isEnabled()]

    def action(dialog):
        matches = [w for w in controls(dialog) if w.property('primary') or w.objectName() == 'primary']
        assert len(matches) == 1, [w.text() for w in matches]
        return matches[0]

    def inspect_modal(trigger, label, verify):
        from PySide6.QtCore import QTimer
        outcome = []
        def inspect():
            box = app.activeModalWidget()
            if not isinstance(box, QDialog):
                return
            try:
                check_layout(box)
                texts = [w for w in box.findChildren(QLabel) if w.isVisibleTo(box) and len(w.text()) > 10]
                assert texts, 'Dialog message is missing'
                ratio = min(text_contrast(w) for w in texts)
                assert ratio >= 4.5, (label, ratio)
                values[label] = round(ratio, 2)
                verify(box, ' '.join(w.text() for w in texts))
                outcome.append(None)
            except AssertionError as exc:
                outcome.append(exc)
            finally:
                box.reject()
        QTimer.singleShot(100, inspect)
        trigger()
        assert outcome and outcome[0] is None, (label, outcome)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        store = Store(root/'local.sqlite3')
        fake = SyntheticLibrary()
        with patch('teslacam.upload_ui.YouTube', return_value=fake):
            dialog = UploadDialog(store, win, can_prepare=False)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        dialog.show()
        until(app, lambda: not dialog.busy, 'Empty dialog did not load')
        check_layout(dialog)
        for idx, w in enumerate(dialog.findChildren(QLabel)):
            if w.isVisibleTo(dialog) and len(w.text()) >= 8 and w.pixmap().isNull():
                reading(w, f'empty text {idx}')
        cta = action(dialog)
        focus_border(dialog, cta, 'empty CTA')
        reading(cta, 'empty CTA')
        snap(dialog, 'uploads-empty')
        assert not dialog.files.isVisibleTo(dialog) and not dialog.clean.isVisibleTo(dialog)
        dialog.account_toggle.click()
        check_layout(dialog)
        reading(dialog.import_json, 'account setup action')
        inspect_modal(dialog.setup.click, 'setup guide', lambda box, msg: None)
        dialog.close()

        fake.receipt = Receipt('fixture', 'C:\\Synthetic exports\\April drive-upload.mp4', 8, '0'*64, '[]',
                               'UC'+'a'*22, 'private', 'April drive', 'synthetic', 'transferred', 8, 8,
                               'Ab3_-456789', 'processing', '2030-04-15', None, None, None, 0)
        def rows(receipt):
            fake.rows = [('fixture', fake.receipt.path, receipt)]
        rows(None)
        with patch('teslacam.upload_ui.YouTube', return_value=fake):
            dialog = UploadDialog(store, win, can_prepare=True)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        dialog.show()
        until(app, lambda: not dialog.busy, 'Prepared dialog did not load')
        check_layout(dialog)
        reading(dialog.title, 'title field')
        reading(dialog.privacy, 'privacy field')
        reading(dialog.upload, 'transfer action')
        boundary(dialog, dialog.close_button, 'secondary button')
        focus_border(dialog, dialog.title, 'editable title')
        QTest.keyClick(dialog.title, Qt.Key.Key_Tab)
        assert app.focusWidget() is dialog.privacy, 'Tab from title did not reach visibility'
        dialog.privacy.showPopup()
        app.processEvents()
        view = dialog.privacy.view()
        r = view.visualRect(view.currentIndex()).adjusted(3, 2, -3, -2)
        bucket = image(view.viewport())[round(r.y()*dpr):round((r.y()+r.height())*dpr),
                                        round(r.x()*dpr):round((r.x()+r.width())*dpr)]
        values['selected popup row'] = round(sampled_contrast(bucket), 2)
        assert values['selected popup row'] >= 4.5
        dialog.privacy.hidePopup()
        snap(dialog, 'uploads-prepared')
        assert action(dialog) is dialog.upload and dialog.privacy.currentData() == 'private'
        dialog.upload.click()
        until(app, lambda: dialog.busy and dialog.bar.value() > 0, 'No visible transfer progress')
        assert dialog.bar.isVisibleTo(dialog)
        reading(dialog.status, 'transfer progress')
        fake.release.set()
        until(app, lambda: not dialog.busy, 'Simulated transfer did not finish')
        assert not dialog.clean.isEnabled()
        rows(replace(fake.receipt, processing='succeeded', processed_at='2030-04-15'))
        dialog.reload()
        until(app, lambda: not dialog.busy, 'Processed receipt did not load')
        check_layout(dialog)
        assert dialog.played.isEnabled() and not dialog.clean.isEnabled()
        snap(dialog, 'uploads-processed')
        def safe_default(box, text):
            assert box.defaultButton() == box.button(QMessageBox.StandardButton.Cancel)
        inspect_modal(dialog.played.click, 'playback confirmation', safe_default)
        rows(replace(fake.receipt, processing='succeeded', processed_at='2030-04-15', owner_checked_at='2030-04-16'))
        dialog.reload()
        until(app, lambda: not dialog.busy, 'Owner-checked receipt did not load')
        assert dialog.clean.isEnabled() and action(dialog) is not dialog.clean
        def exact_path(box, text):
            safe_default(box, text)
            assert fake.receipt.path in text and 'backup' in text
        inspect_modal(dialog.clean.click, 'Trash confirmation', exact_path)
        dialog.close()
        six(root/'clips'/'SavedClips'/STAMP)
        win.open_folder(root/'clips')
        until(app, lambda: win.screen.frame is not None, 'Watch did not show synthetic tiles')
        check_layout(win)
        reading(win.heading, 'event heading')
        reading(win.status, 'transport status')
        focus_border(win, win.play_button, 'Play')
        snap(win, 'watch')
        export = ExportDialog(win.transport.timeline, Fraction(0), store, win, initial_profile='upload')
        export.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        export.show()
        until(app, export.save.isEnabled, 'Export preview failed')
        check_layout(export)
        reading(export.description, 'format description')
        reading(export.detail, 'export summary')
        boundary(export, export.location, 'unchecked box', indicator=True)
        snap(export, 'export')
        export.profile.setCurrentIndex(export.profile.findData('master'))
        until(app, export.save.isEnabled, 'Master preview failed')
        assert not export.location.isEnabled()
        reading(export.location, 'disabled location option')
        export.reject()
        win.close()
    print(f'{app.platformName()} {scheme} {dpr*100:g}%: {width}x{height} logical; '
          f'text {min(values.values()):.2f}:1 min; focus {min(borders.values()):.2f}:1 min; '
          f'{len(values)} rendered text samples. {values}; {borders}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scheme', choices=['light', 'dark'], required=True)
    parser.add_argument('--capture-dir', type=Path)
    opts = parser.parse_args()
    run(opts.scheme, opts.capture_dir)
