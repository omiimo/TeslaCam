"""Private desktop export registry. Legacy CLI history is never upload provenance."""

import ctypes
import hashlib
import json
import os
import sqlite3
import stat
import sys
import unicodedata
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .timeline import file_identity

MASTER_SUFFIX = '.master.mp4'


def export_name_matches(path, profile):
    return (path.suffix.lower() == '.mp4'
            and path.name.lower().endswith(MASTER_SUFFIX) == (profile == 'master'))


def no_links(path):
    path = Path(path).absolute()
    if '..' in path.parts:
        raise ValueError('Choose a direct path without parent traversal.')
    for part in (path, *path.parents):
        if part.is_symlink() or part.is_junction():
            raise ValueError('Choose a direct path, not a link or junction.')
        if part.exists() and getattr(part.lstat(), 'st_file_attributes', 0) & 0x400:
            raise ValueError('Reparse points are not safe export or cleanup targets.')
    return path


def protected_root(root):
    root = Path(root).resolve()
    if sys.platform == 'win32' and ctypes.windll.kernel32.GetDriveTypeW(str(root.anchor)) == 2:
        return Path(root.anchor)
    if sys.platform == 'darwin' and len(root.parts) >= 3 and root.parts[1].casefold() == 'volumes':
        return Path(*root.parts[:3])
    if root.name.lower() == 'teslacam' and root.parent == Path(root.anchor):
        return root.parent
    return root


def inside_source(path, source_root):
    def normalized(p):
        return tuple(unicodedata.normalize('NFC', part).casefold() for part in p.parts)
    root = normalized(source_root)
    return normalized(path)[:len(root)] == root


def safe_destination(path, source_root):
    path = no_links(path)
    if not path.parent.is_dir():
        raise ValueError('Choose an existing destination folder.')
    path = path.parent.resolve(strict=True) / path.name
    if inside_source(path, source_root):
        raise ValueError('Choose a destination outside the recording folder or input drive.')
    if os.name == 'nt' and (path.is_reserved() or ':' in str(path)[len(path.anchor):]):
        raise ValueError('Choose an ordinary local output filename.')
    return path


def publish_new(temp, final):
    """Same-directory atomic publication, never replacing an existing file."""
    if os.name == 'nt':
        os.rename(temp, final)
    elif sys.platform == 'darwin':
        lib = ctypes.CDLL(None, use_errno=True)
        if lib.renamex_np(os.fsencode(temp), os.fsencode(final), 4) != 0:  # RENAME_EXCL
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(final))
    else:
        os.link(temp, final)
        temp.unlink()


@dataclass(frozen=True)
class Output:
    id: str
    path: Path
    profile: str
    size: int
    digest: str
    source_root: Path
    options: dict
    identity: tuple


def digest_file(fp, check=lambda: None):
    sha = hashlib.sha256()
    while chunk := fp.read(1024 * 1024):
        check()
        sha.update(chunk)
    return sha.hexdigest()


@contextmanager
def open_verified(output):
    if output.profile != 'upload' or not export_name_matches(output.path, 'upload'):
        raise ValueError('Only a registered upload MP4 is eligible.')
    path = safe_destination(output.path, output.source_root)
    with path.open('rb') as fp:
        def verify():
            st = os.fstat(fp.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or not st.st_ino
                    or (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns) != output.identity
                    or file_identity(no_links(path)) != output.identity):
                raise ValueError('The export was replaced, moved, linked or changed. Refusing this file.')
        verify()
        if digest_file(fp) != output.digest:
            raise ValueError('The file contents no longer match the validated upload export.')
        fp.seek(0)
        yield fp
        verify()


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS desktop_exports (
                id TEXT PRIMARY KEY, path TEXT NOT NULL, profile TEXT NOT NULL,
                digest TEXT NOT NULL, identity TEXT NOT NULL, source_root TEXT NOT NULL,
                options TEXT NOT NULL, sources TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')

    def record(self, path, profile, digest, timeline, options):
        if profile not in ('master', 'upload', 'mp4') or not export_name_matches(path, profile):
            raise ValueError('The export profile does not match the output filename.')
        key = uuid4().hex
        sources = [[str(t.rec.path), t.identity] for t in timeline.tracks]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('''INSERT INTO desktop_exports
                       (id,path,profile,digest,identity,source_root,options,sources)
                       VALUES (?,?,?,?,?,?,?,?)''', (key, str(path), profile, digest,
                       json.dumps(file_identity(path)), str(protected_root(timeline.selection.root)),
                       json.dumps(options), json.dumps(sources)))
        return self.get(key)

    @staticmethod
    def _output(row):
        key, path, profile, digest, identity, root, options = row
        identity = tuple(json.loads(identity))
        return Output(key, Path(path), profile, identity[2], digest, Path(root), json.loads(options), identity)

    COLUMNS = 'id,path,profile,digest,identity,source_root,options'

    def get(self, export_id):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(f'SELECT {self.COLUMNS} FROM desktop_exports WHERE id=?', (export_id,)).fetchone()
        if not row:
            raise ValueError('No matching app-created export receipt.')
        return self._output(row)

    def uploads(self):
        with closing(sqlite3.connect(self.path)) as db:
            return [self._output(row) for row in db.execute(
                f"SELECT {self.COLUMNS} FROM desktop_exports WHERE profile='upload' ORDER BY rowid DESC")]
