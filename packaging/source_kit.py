"""Assemble a small source-only Mac kit from committed, explicitly named text blobs."""

import argparse
import subprocess
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PREFIX = 'TeslaCam-Mac-Source/'
FILES = (
    'DESKTOP_GUIDE.md', 'requirements-build.txt', 'requirements-desktop.txt', 'teslacam_desktop.py',
    'packaging/MAC_BUILD.md', 'packaging/THIRD_PARTY.txt', 'packaging/TeslaCam.spec',
    'packaging/build_desktop.py', 'packaging/requirements-macos-arm64.lock',
    'teslacam/__init__.py', 'teslacam/bundle_smoke.py', 'teslacam/catalog.py', 'teslacam/decode.py',
    'teslacam/desktop.py', 'teslacam/export.py', 'teslacam/export_ui.py', 'teslacam/layout.py',
    'teslacam/names.py', 'teslacam/outputs.py', 'teslacam/player.py', 'teslacam/theme.py',
    'teslacam/timeline.py', 'teslacam/upload_ui.py', 'teslacam/watch.py',
    'teslacam/youtube.py', 'teslacam/youtube_auth.py', 'tests/__init__.py', 'tests/master_oracle.py',
    'tests/media.py', 'tests/native_ui.py', 'tests/test_catalog.py', 'tests/test_export.py',
    'tests/test_watch.py', 'tests/test_youtube.py',
)


def build(path):
    head = subprocess.check_output(['git', 'rev-parse', '--verify', 'HEAD^{commit}'], cwd=ROOT, text=True).strip()
    blobs = {name: subprocess.check_output(['git', 'cat-file', 'blob', f'{head}:{name}'], cwd=ROOT)
             for name in FILES}
    blobs['REVISION.txt'] = (head + '\n').encode()
    with ZipFile(path, 'x') as out:
        for name, data in blobs.items():
            data.decode('utf-8')
            entry = ZipInfo(PREFIX+name)
            entry.external_attr = 0o100644 << 16
            out.writestr(entry, data, compress_type=ZIP_DEFLATED)
    with ZipFile(path) as check:
        if check.namelist() != [PREFIX+n for n in blobs] or any(check.read(PREFIX+n) != b for n, b in blobs.items()):
            raise ValueError('Source-kit inventory or content mismatch.')
    print(f'{len(blobs)} verified text entries; revision {head}; {path.stat().st_size:,} bytes')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='A new ZIP path; existing files are not replaced.')
    build(parser.parse_args().output)
