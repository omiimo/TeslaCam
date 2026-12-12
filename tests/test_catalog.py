import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path

from teslacam.catalog import discover
from teslacam.layout import Layout
from teslacam.timeline import Timeline
from tests.media import STAMP, clip


class CatalogTests(unittest.TestCase):
    def test_partial_sources_event_days_offsets_and_gaps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'TeslaCam'
            event = root / 'SavedClips' / STAMP
            clip(event, start=.25, duration=.5)
            clip(event, camera='left_repeater', duration=1)
            (event / f'{STAMP}-back.mp4').write_bytes(b'broken')
            clip(event, '2030-04-15_09-30-05', camera='right_pillar')
            clip(root / 'RecentClips', camera='back')
            clip(root / 'SentryClips' / '2030-04-15' / STAMP)
            catalog = discover(tmp)
            self.assertEqual(len(catalog.files), 6)
            self.assertEqual(len(catalog.selections()), 6)
            view = next(s for s in catalog.selections() if s.source == 'SavedClips' and s.kind == 'Event')
            tl = Timeline(view)
            self.assertEqual(tl.duration, 2)
            self.assertEqual(tl.gaps, [(1, 1, 5)])
            self.assertNotIn('front', tl.locate(0)[0].active)
            seg, wall, samples, _ = tl.samples(F(1, 4))
            self.assertTrue(seg.active['back'].error)
            self.assertEqual(samples['front'][0].base * samples['front'][1], wall)
            self.assertNotIn('front', tl.locate(F(3, 4))[0].active)
            self.assertEqual(set(tl.locate(1)[0].active), {'right_pillar'})
            self.assertEqual(discover(event).root, root)
            self.assertEqual(discover(root / 'RecentClips').files[0].event, STAMP)

    def test_layout_preserves_native_dimensions_and_alignment(self):
        layout = Layout({'front': (2896, 1876), 'back': (1448, 938)})
        self.assertEqual((layout.width, layout.height), (5792, 2814))
        self.assertEqual(layout.tile('back', 1448, 938), (2172, 1876, 1448, 938))
        layout = Layout({'front': (3840, 2160), 'left_pillar': (2304, 1536)})
        self.assertEqual(layout.tile('left_pillar', 2304, 1536).w, 2304)
        self.assertGreaterEqual(layout.width, 3840 + 2 * 2304)
