"""Build on native Windows x64 or Apple Silicon. Never used by app users."""

import argparse
import hashlib
import importlib.metadata as md
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BUILD = REPO / 'build' / 'desktop'
DIST = REPO / 'dist'
SOURCE = 'ffmpeg-8.0.1'
SOURCE_SHA256 = '05ee0b03119b45c0bdb4df654b96802e909e0a752f72e4fe3794f487229e5a41'


def source_revision():
    if (REPO/'.git').exists():
        rev = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=REPO, text=True).strip()
        if subprocess.check_output(['git', 'status', '--porcelain'], cwd=REPO):
            return rev + ' (local changes)'
    elif (REPO/'REVISION.txt').is_file():
        rev = (REPO/'REVISION.txt').read_text(encoding='ascii').strip()
    else:
        return 'unversioned source'
    if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', rev):
        raise ValueError('Invalid source revision stamp.')
    return rev


def sources():
    archive = BUILD / (SOURCE + '.tar.xz')
    if not archive.is_file():
        urllib.request.urlretrieve(f'https://ffmpeg.org/releases/{archive.name}', archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SOURCE_SHA256:
        raise ValueError(f'FFmpeg source checksum mismatch. Remove {archive} before retrying.')
    with tarfile.open(archive, 'r:xz') as tar:
        tar.extractall(BUILD, filter='data')
    return BUILD / SOURCE


def mac_tools(src):
    dest = BUILD / 'native-ffmpeg'
    env = {**os.environ, 'MACOSX_DEPLOYMENT_TARGET': '14.0'}
    subprocess.run([str(src/'configure'), f'--prefix={dest}', '--disable-autodetect', '--disable-network',
                    '--disable-shared', '--enable-static', '--disable-doc', '--disable-debug',
                    '--disable-everything', '--disable-ffplay', '--enable-ffmpeg', '--enable-ffprobe',
                    '--enable-protocol=file,pipe', '--enable-demuxer=mov,matroska',
                    '--enable-parser=h264,hevc,aac', '--enable-decoder=h264,hevc,aac,ffv1,pcm_s16le,pcm_s32le,pcm_f32le',
                    '--enable-encoder=rawvideo,pcm_s16le', '--enable-muxer=null,rawvideo',
                    '--enable-filter=scale,format,aresample'], check=True, cwd=src, env=env)
    subprocess.run(['make', '-j', str(os.cpu_count() or 2), 'install'], cwd=src, check=True, env=env)
    return dest / 'bin'


def gather_notices(notice, src, tool, version):
    (notice/'build-revision.txt').write_text(source_revision()+'\n', encoding='ascii')
    shutil.copy2(REPO/'packaging'/'THIRD_PARTY.txt', notice)
    for path in [*src.glob('COPYING*'), src/'LICENSE.md', src/'CREDITS']:
        shutil.copy2(path, notice/('FFmpeg-' + path.name))
    for p in (tool.parent.parent/'LICENSE', tool.parent.parent/'README.txt'):
        if p.is_file():
            shutil.copy2(p, notice/('FFmpeg-provider-' + p.name))
    (notice/'ffmpeg-build.txt').write_text(version, encoding='utf-8')
    import sysconfig
    dirs = (Path(sys.base_prefix), Path(sysconfig.get_path('stdlib')))
    python_license = next((p for d in dirs for p in (d/'LICENSE.txt', d/'LICENSE') if p.is_file()), None)
    if python_license:
        shutil.copy2(python_license, notice/'Python-LICENSE.txt')
    else:
        urllib.request.urlretrieve(f'https://raw.githubusercontent.com/python/cpython/v{platform.python_version()}/LICENSE',
                                   notice/'Python-LICENSE.txt')
    for dist in md.distributions():
        name = dist.metadata['Name']
        out = notice/name
        out.mkdir(exist_ok=True)
        (out/'distribution.txt').write_text(
            '\n'.join(f'{key}: {dist.metadata.get_all(key, [])}' for key in
                      ('Name', 'Version', 'License', 'License-Expression', 'Project-URL', 'Home-page')),
            encoding='utf-8')
        for item in dist.files or []:
            if ('.dist-info' in str(item) and any(k in str(item).lower()
                    for k in ('license', 'copying', 'notice', 'authors'))):
                path = Path(dist.locate_file(item))
                if path.is_file():
                    target = out / Path(*item.parts[1:])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, target)
    return notice


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ffmpeg-dir', type=Path, help='Directory containing native standalone ffmpeg and ffprobe')
    options = parser.parse_args()
    mac = sys.platform == 'darwin'
    if (platform.system(), platform.machine().lower()) not in {('Darwin', 'arm64'), ('Windows', 'amd64')}:
        parser.error('Build using native Windows x64 or Apple Silicon Python, not cross-compilation.')
    if sys.version_info[:2] != (3, 12):
        parser.error('Use the tested Python 3.12 build environment.')
    BUILD.mkdir(parents=True, exist_ok=True)
    src = sources()
    directory = options.ffmpeg_dir
    if directory is None and mac:
        directory = mac_tools(src)
    if directory is None:
        found = shutil.which('ffmpeg')
        if not found:
            parser.error('Builder needs standalone FFmpeg tools; provide --ffmpeg-dir.')
        directory = Path(found).resolve().parent
    directory = directory.resolve(strict=True)
    tools = [directory / (name if mac else name+'.exe') for name in ('ffmpeg', 'ffprobe')]
    versions = []
    for helper in tools:
        versions.append(subprocess.check_output([str(helper), '-version'], text=True, encoding='utf-8'))
        if mac:
            subprocess.run(['lipo', '-verify_arch', 'arm64', str(helper)], check=True)
            deps = subprocess.check_output(['otool', '-L', str(helper)], text=True).splitlines()[1:]
            if any(not line.strip().startswith(('/System/Library/', '/usr/lib/')) for line in deps):
                raise ValueError(f'{helper.name} references non-system libraries; use the default static build.')
    with tempfile.TemporaryDirectory(dir=BUILD, prefix='notices-') as staged:
        notices = gather_notices(Path(staged), src, tools[0], '\n'.join(versions))
        env = {**os.environ, 'TESLACAM_BUILD_TOOLS': str(directory), 'TESLACAM_BUILD_NOTICES': str(notices)}
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--log-level=WARN',
                        '--workpath', str(BUILD/'freeze'), '--distpath', str(DIST),
                        str(REPO/'packaging'/'TeslaCam.spec')], cwd=REPO, check=True, env=env)
    if mac:
        artifact = DIST / 'TeslaCam-macOS-arm64.zip'
        subprocess.run(['codesign', '--verify', '--deep', '--strict', str(DIST/'TeslaCam.app')], check=True)
        subprocess.run(['ditto', '-c', '-k', '--sequesterRsrc', '--keepParent', str(DIST/'TeslaCam.app'),
                        str(artifact)], check=True)
    else:
        shutil.copy2(REPO/'DESKTOP_GUIDE.md', DIST/'TeslaCam')
        artifact = Path(shutil.make_archive(str(DIST/'TeslaCam-Windows-x64'), 'zip', DIST, 'TeslaCam'))
    print(artifact)


if __name__ == '__main__':
    main()
