import os
import tempfile
import time
import unittest
from fractions import Fraction as F
from pathlib import Path

from teslacam.catalog import discover
from teslacam.decode import RATE
from teslacam.player import DecodeQueue, Picture, Transport
from teslacam.timeline import Timeline
from teslacam.watch import Window
from tests.media import STAMP, clip, desktop_test_app, six


def wait_frame(queue):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        frame = queue.take()
        if frame:
            return frame
        time.sleep(.001)
    raise AssertionError('Decoder did not supply a frame set in 10 seconds.')


class WatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = desktop_test_app()

    def test_native_mixed_rate_flash_audio_seeks_missing_and_transitions(self):
        native = bool(os.environ.get('TESLACAM_NATIVE_TEST'))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'SavedClips' / STAMP
            six(folder, native, duration=2)
            clip(folder, '2030-04-15_09-30-02', camera='back', rate=24)
            clip(folder, '2030-04-15_09-30-08', camera='left_pillar', rate=30)
            before = {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in folder.iterdir()}
            tl = Timeline(discover(tmp).selections()[0])
            self.assertEqual(tl.gaps, [(3, 3, 8)])
            queue = DecodeQueue(tl, 1060)
            try:
                # Exercise full-speed sequential decode, not just independent seeks.
                started = time.monotonic()
                count, peak, beep, silence = 0, F(0), 0, 0
                while True:
                    frame = wait_frame(queue)
                    if frame.media >= 2:
                        self.assertEqual(set(frame.tiles), {'back'})
                        break
                    self.assertEqual(len(frame.tiles), 6)
                    for cam, picture in frame.tiles.items():
                        self.assertIsInstance(picture, Picture)
                        tr = tl.locate(frame.media)[0].active[cam]
                        tick, end = tr.sample(frame.wall)
                        self.assertEqual(picture.wall_pts, tr.offset + tick * tr.base)
                        self.assertLess(frame.wall - picture.wall_pts, end - picture.wall_pts)
                        peak = max(peak, frame.wall - picture.wall_pts)
                        if F(1, 2) <= frame.wall <= F(7, 10):
                            color = picture.image.pixelColor(5, 5)
                            self.assertGreater(min(color.red(), color.green(), color.blue()), 235)
                    if F(55, 100) <= frame.media < F(7, 10):
                        beep += max(memoryview(frame.pcm).cast('h'), default=0)
                    if F(1, 10) <= frame.media < F(4, 10):
                        silence = max(silence, max(memoryview(frame.pcm).cast('h'), default=0))
                    count += 1
                elapsed = time.monotonic() - started
                self.assertGreater(beep, 500)
                self.assertLess(silence, 20)
                print(f'Watch: {tl.layout.width}x{tl.layout.height}; {count} synchronized sets / '
                      f'2 media seconds in {elapsed:.3f}s; maximum sample age {float(peak)*1000:.2f}ms.')
                for pos, cams, wall in [(F(7, 2), 1, F(17, 2)), (F(31, 48), 6, F(31, 48)),
                                        (F(2), 1, F(2)), (F(0), 6, F(0))]:
                    queue.seek(pos)
                    frame = wait_frame(queue)
                    self.assertEqual((frame.media, frame.wall, len(frame.tiles)), (pos, wall, cams))
                    self.assertEqual(len(frame.pcm)//4, round(frame.until * RATE) - round(pos * RATE))
            finally:
                queue.close()
            self.assertEqual(before, {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in folder.iterdir()})
            if native:
                self.assertLess(elapsed, 2, 'Native-size lookahead cannot keep up on this host.')

    def test_media_clock_freezes_all_lanes_during_starvation_and_resumes_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/'RecentClips'
            clip(folder, camera='front', rate=24)
            clip(folder, camera='back', rate=36)
            clip(folder, '2030-04-15_09-30-10', camera='left_pillar', rate=30)
            tl = Timeline(discover(tmp).selections()[0])
            now = [0.]
            t = Transport(tl, 840, now=lambda: now[0])
            try:
                t.toggle()
                deadline = time.monotonic() + 8
                while not t.running:
                    self.assertLess(time.monotonic(), deadline)
                    t.tick()
                    time.sleep(.002)
                take = t.decoder.take
                t.decoder.take = lambda: None
                now[0] += 2
                self.assertIsNone(t.tick())
                frozen = t.position
                now[0] += 10
                self.assertIsNone(t.tick())
                self.assertEqual(t.position, frozen)
                self.assertFalse(t.running)
                t.decoder.take = take
                saw_gap = False
                while t.playing:
                    self.assertLess(time.monotonic(), deadline)
                    frame = t.tick()
                    if frame and t.running:
                        seg, wall = tl.locate(t.position)
                        for cam, pic in frame.tiles.items():
                            tr = seg.active[cam]
                            tick, _ = tr.sample(wall)
                            self.assertEqual(pic.wall_pts, tr.offset + tick*tr.base)
                        if wall >= 10:
                            self.assertEqual(set(frame.tiles), {'left_pillar'})
                            saw_gap = True
                    now[0] += .008
                    time.sleep(.001)
                self.assertTrue(saw_gap)
                self.assertEqual(t.position, tl.duration)
            finally:
                t.close()

    def test_window_real_controls_and_synthetic_preview(self):
        def until(predicate):
            timeout = time.monotonic() + 8
            while time.monotonic() < timeout:
                self.app.processEvents()
                if predicate():
                    return
                time.sleep(.005)
            self.fail('Timed out waiting for the player window.')

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'SavedClips' / STAMP
            six(folder, native=bool(os.environ.get('TESLACAM_NATIVE_TEST')))
            clip(folder, '2030-04-15_09-30-05', camera='back')
            win = Window()
            win.show()
            try:
                win.open_folder(tmp)
                until(lambda: win.transport and win.screen.frame)
                self.assertFalse(win.mute.isChecked())
                win.play_button.click()
                until(lambda: win.transport.position >= F(1, 5))
                win.play_button.click()
                until(lambda: win.screen.frame and not win.transport.playing)
                win.seek(F(1, 2))
                until(lambda: win.screen.frame and win.screen.frame.media == F(1, 2))
                if path := os.environ.get('TESLACAM_WATCH_SCREENSHOT'):
                    self.assertTrue(win.grab().save(path))
                win.mute.click()
                self.assertTrue(win.transport.muted)
                win.full.click()
                self.assertTrue(win.isFullScreen())
                win.leave_fullscreen()
                win.seek(F(11, 10))
                until(lambda: win.screen.frame and win.screen.frame.media == F(11, 10))
                self.assertEqual(set(win.screen.frame.tiles), {'back'})
                win.before.click()
                until(lambda: win.screen.frame and win.screen.frame.media == 0)
            finally:
                win.close()

    def test_selected_recording_can_prepare_from_empty_upload_library(self):
        from unittest.mock import patch
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPushButton
        from teslacam.desktop import DesktopWindow
        from teslacam.outputs import Store
        from teslacam.upload_ui import UploadDialog
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            clip(root/'clips'/'RecentClips')
            win = DesktopWindow()
            win.show()
            try:
                win.open_folder(root/'clips')
                deadline = time.monotonic()+8
                while not win.transport:
                    self.assertLess(time.monotonic(), deadline)
                    self.app.processEvents()
                    time.sleep(.005)
                timer = QTimer()
                timer.setInterval(10)
                def choose_prepare():
                    dialog = self.app.activeModalWidget()
                    if not isinstance(dialog, UploadDialog):
                        return
                    if time.monotonic() > deadline:
                        dialog.reject()
                    elif not dialog.busy:
                        for b in dialog.findChildren(QPushButton):
                            if b.isVisibleTo(dialog) and b.property('primary') and 'prepare' in b.text().lower():
                                b.click()
                                return
                timer.timeout.connect(choose_prepare)
                store = Store(root/'state'/'desktop.db')
                with patch.object(win, 'store', return_value=store), patch.object(win, 'open_export', return_value=None) as export:
                    timer.start()
                    win.open_uploads()
                    timer.stop()
                    export.assert_called_once_with('upload')
            finally:
                win.close()
