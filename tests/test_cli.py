import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.media import STAMP


class LegacyTests(unittest.TestCase):
    def test_existing_listing_and_dry_run_without_desktop_packages(self):
        script = Path(__file__).resolve().parents[1]/'tesla_dashcam_composer.py'
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)/'input'
            out = Path(tmp)/'output'
            event = src/'SavedClips'/STAMP
            event.mkdir(parents=True)
            (event/f'{STAMP}-front.mp4').touch()
            # -S removes third-party packages, including Qt and PyAV.
            args = [sys.executable, '-S', str(script), '-i', str(src), '-o', str(out)]
            listing = subprocess.check_output(args+['--list'], text=True, timeout=10)
            self.assertIn('5792 x 2814  |  Mode: event  |  Source: SavedClips', listing)
            dry = subprocess.check_output(args+['--mode', 'day', '--all', '--dry-run'], text=True,
                                          input='n\n', timeout=15)
            self.assertIn(str(out/'SavedClips'/STAMP[:10]/f'Tesla_Dashcam_{STAMP[:10]}.mp4'), dry)
            self.assertFalse(out.exists())
