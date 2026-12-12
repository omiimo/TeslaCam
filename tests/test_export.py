import os
import tempfile
import time
import unittest
from fractions import Fraction as F
from pathlib import Path

import av
import numpy as np

from teslacam.catalog import discover
from teslacam.export import Options, plane_view, render
from teslacam.layout import CAMERAS
from teslacam.outputs import Store, open_verified
from teslacam.timeline import Timeline
from tests.media import STAMP, clip, desktop_test_app


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        cls.app = desktop_test_app()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / 'recordings'
        self.folder = self.source / 'SavedClips' / STAMP
        self.store = Store(self.root / 'state' / 'desktop.db')

    def timeline(self):
        return Timeline(discover(self.source).selections()[0])

    def test_lossless_decode_every_original_sample_mixed_timing_and_audio(self):
        front = clip(self.folder, size=(192, 128), rate=25, audio=True)
        back = clip(self.folder, camera='back', rate=20, start=.2, duration=.6)
        later = clip(self.folder, '2030-04-15_09-30-05', camera='left_pillar', rate=10)
        tl = self.timeline()
        result = render(tl, self.root/'important.mkv', Options('master'), self.store)
        self.assertFalse(self.store.uploads())
        with av.open(str(result.path)) as output:
            frames = {f.pts * f.time_base: f for f in output.decode(video=0)}
        for cam, path, shift in [('front', front, 0), ('back', back, 0), ('left_pillar', later, 1)]:
            with av.open(str(path)) as source:
                for f in source.decode(video=0):
                    target = frames[shift + f.pts*f.time_base]
                    tile = tl.layout.tile(cam, f.width, f.height)
                    for i in range(3):
                        x, y = tile.x >> bool(i), tile.y >> bool(i)
                        original = plane_view(f, i)
                        actual = plane_view(target, i)[y:y+original.shape[0], x:x+original.shape[1]]
                        np.testing.assert_array_equal(original, actual)
        # A missing rear interval must not hold its last frame.
        tile = tl.layout.tile('back', 96, 64)
        self.assertTrue(np.all(plane_view(frames[F(4, 5)], 0)[tile.y:tile.y+64, tile.x:tile.x+96] == 16))
        with av.open(str(front)) as src, av.open(str(result.path)) as out:
            a = np.concatenate([f.to_ndarray().ravel() for f in src.decode(audio=0)])[:48000]
            b = np.concatenate([f.to_ndarray().ravel() for f in out.decode(audio=0)])
            np.testing.assert_array_equal(a, b[:48000])
            self.assertTrue(np.all(b[48000:] == 0))

    def test_upload_privacy_default_pixels_duration_location_and_provenance(self):
        clip(self.folder, rate=36, audio=True)
        (self.folder/'event.json').write_text('{"city":"Example City","street":"Synthetic road"}')
        tl = self.timeline()
        path = self.root/'upload.mp4'
        receipt = render(tl, path, Options('upload', False, False), self.store)
        with open_verified(self.store.get(receipt.id)) as fp:
            self.assertEqual(len(fp.read()), receipt.size)
        with av.open(str(path)) as src:
            self.assertFalse(src.streams.audio)
            self.assertEqual(len(list(src.decode(video=0))), 36)
        with self.assertRaisesRegex(ValueError, 'unused'):
            render(tl, path, Options(), self.store)
        with self.assertRaisesRegex(ValueError, 'outside'):
            render(tl, self.folder/'upload.mp4', Options(), self.store)
        path.write_bytes(b'changed')
        with self.assertRaises(ValueError), open_verified(receipt):
            pass

    def test_master_preserves_audio_grid_independent_of_camera_boundaries(self):
        front = clip(self.folder, rate=8, audio=True, audio_rate=44100)
        clip(self.folder, camera='left_pillar', rate=25)
        output = render(self.timeline(), self.root/'native-audio.mkv', Options('master'), self.store)
        with av.open(str(front)) as src, av.open(str(output.path)) as master:
            wanted = np.concatenate([f.to_ndarray().ravel() for f in src.decode(audio=0)])[:44100]
            got, samples = [], 0
            for block in master.decode(audio=0):
                self.assertEqual(block.pts*block.time_base, F(samples, 44100))
                samples += block.samples
                got.append(block.to_ndarray().ravel())
            np.testing.assert_array_equal(wanted, np.concatenate(got))

    def test_cancel_and_unsupported_master_never_publish(self):
        clip(self.folder, rate=24)
        tl = self.timeline()
        with self.assertRaisesRegex(ValueError, '1 ms'):
            render(tl, self.root/'not-rounded.mkv', Options('master'), self.store)
        def cancel_on_frame(progress):
            if progress.stage.startswith('Rendering'):
                raise InterruptedError('Cancelled')
        with self.assertRaises(InterruptedError):
            render(tl, self.root/'cancelled.mp4', Options(), self.store, cancel_on_frame)
        self.assertFalse(list(self.root.glob('*.partial')))
        self.assertFalse(list(self.root.glob('*.mkv')))
        self.assertFalse(list(self.root.glob('*.mp4')))

    def test_day_panels_change_by_event_and_privacy_switches(self):
        first = self.folder
        second = first.parent/'2030-04-15_10-00-00'
        clip(first, rate=25, audio=True, size=(192, 128))
        clip(second, second.name, rate=25, size=(192, 128))
        for folder, city in [(first, 'A'), (second, 'B')]:
            (folder/'event.json').write_text('{"city":"'+city+'"}')
        tl = self.timeline()
        for location in (False, True):
            result = render(tl, self.root/f'day-{location}.mp4', Options('mp4', True, location), self.store)
            with av.open(str(result.path)) as src:
                self.assertTrue(src.streams.audio)
                frames = list(src.decode(video=0))
                cell = tl.layout.cells['location']
                def crop(f):
                    return plane_view(f, 0)[cell.y+4:cell.y+cell.h-4, cell.x+4:cell.x+cell.w-4]
                if location:
                    self.assertFalse(np.array_equal(crop(frames[5]), crop(frames[30])))
                else:
                    self.assertLess(int(crop(frames[5]).max()), 20)

    def test_prepare_upload_dialog_previews_and_renders_without_google(self):
        from teslacam.export_ui import ExportDialog
        capture = os.environ.get('TESLACAM_EXPORT_SCREENSHOT')
        clip(self.folder, size=(2896, 1876) if capture else (192, 128), rate=24, audio=True)
        if capture:
            for cam in ('back', 'left_repeater', 'right_repeater'):
                clip(self.folder, camera=cam, size=(1448, 938), rate=24)
        tl = self.timeline()
        dialog = ExportDialog(tl, F(1, 2), self.store)
        dialog.show()
        dialog.profile.setCurrentIndex(1)
        def wait(predicate):
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                self.app.processEvents()
                if predicate():
                    return
                time.sleep(.005)
            self.fail(f'Dialog timed out: {dialog.detail.text()}')
        try:
            wait(dialog.save.isEnabled)
            self.assertFalse(dialog.picture.pixmap().isNull())
            self.assertEqual(dialog.options(), Options('upload'))
            self.assertFalse(dialog.options().audio or dialog.options().location)
            if capture:
                dialog.adjustSize()
                self.assertTrue(dialog.grab().save(capture))
            dialog.start(self.root/'private.mp4', dialog.options())
            wait(lambda: not dialog.busy)
            self.assertEqual(dialog.output.id, self.store.uploads()[0].id)
        finally:
            dialog.reject()

    @unittest.skipUnless(os.environ.get('TESLACAM_NATIVE_TEST'), 'native workload opt-in')
    def test_six_native_sources_to_full_size_mp4_and_master(self):
        for i, cam in enumerate(CAMERAS):
            clip(self.folder, camera=cam, size=(1448, 938) if i else (2896, 1876),
                 rate=20 if i % 2 else 25, duration=.4, audio=not i)
        tl = self.timeline()
        for opts, ext in [(Options('upload'), '.mp4'), (Options('master'), '.mkv')]:
            output = render(tl, self.root/('composite' + ext), opts, self.store)
            with av.open(str(output.path)) as src:
                v = src.streams.video[0]
                self.assertEqual((v.width, v.height), (5792, 2814))
                self.assertEqual(bool(src.streams.audio), opts.profile == 'master')
                self.assertGreater(len(list(src.demux(v))), 10)
