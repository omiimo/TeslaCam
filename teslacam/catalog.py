"""Read-only recording discovery. Opening a library never opens a database."""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path

import av

from .layout import SOURCE_FOLDERS
from .names import FILE, FOLDER


@dataclass(frozen=True)
class Recording:
    path: Path
    stamp: datetime
    camera: str
    source: str
    event: str
    days: tuple[str, ...]


@dataclass
class Selection:
    root: Path
    source: str
    name: str
    kind: str
    files: tuple[Recording, ...]
    metadata: dict[Path, dict]

    @property
    def label(self):
        return f'{self.source}  /  {self.name}'


@dataclass
class Catalog:
    root: Path
    files: list[Recording]
    metadata: dict[Path, dict]
    warnings: list[str]

    def selections(self):
        groups = {}
        for rec in self.files:
            for kind, name in [('Event', rec.event), *(('Day', day) for day in rec.days)]:
                groups.setdefault((rec.source, kind, name), []).append(rec)
        return [Selection(self.root, s, n, k, tuple(files), self.metadata)
                for (s, k, n), files in sorted(groups.items())]


def recording_days(path, stamp):
    """Only headers here; build the sample index for the selected recordings later."""
    try:
        with av.open(str(path), 'r') as src:
            if not src.streams.video:
                raise ValueError('no video')
            v = src.streams.video[0]
            if v.duration is None or v.duration <= 0:
                raise ValueError('unknown duration')
            midnight = stamp.replace(hour=0, minute=0, second=0)
            a = (stamp-midnight).seconds + (v.start_time or 0)*Fraction(v.time_base)
            b = a + v.duration*Fraction(v.time_base)
            first, last = a//86400, -(-b//86400)-1
            if last - first > 366:
                raise ValueError('invalid dashcam clip duration')
            return tuple((midnight + timedelta(days=i)).date().isoformat() for i in range(first, last+1))
    except (OSError, av.FFmpegError, ValueError, OverflowError):
        # Keep damaged clips selectable: indexing reports the specific media error.
        return (stamp.date().isoformat(),)


def discover(folder, check=lambda: None):
    root = Path(folder).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('Choose a drive or recording folder, not a file.')
    protected = next((p.parent if p.parent.name == 'TeslaCam' else p
                      for p in (root, *root.parents) if p.name in SOURCE_FOLDERS), root)
    result = Catalog(protected, [], {}, [])

    def visit(path, source):
        try:
            entries = sorted(path.iterdir())
        except OSError as exc:
            result.warnings.append(f'{path.name}: {exc.strerror}')
            return
        for entry in entries:
            check()
            if entry.is_symlink() or entry.is_junction():
                continue
            match = FILE.fullmatch(entry.name)
            if match and entry.is_file():
                try:
                    stamp = datetime.strptime(match[1], '%Y-%m-%d_%H-%M-%S')
                except ValueError:
                    result.warnings.append(f'Invalid recording date: {entry.name}')
                    continue
                # Flat RecentClips have no event folder; each timestamp is selectable.
                event = path.name if FOLDER.fullmatch(path.name) else match[1]
                result.files.append(Recording(entry, stamp, match[2].lower(), source, event,
                                              recording_days(entry, stamp)))
            elif FOLDER.fullmatch(entry.name) and entry.is_dir():
                visit(entry, source)
            elif entry.name == 'event.json':
                try:
                    with entry.open(encoding='utf-8-sig') as fp:
                        metadata = json.load(fp)
                    if not isinstance(metadata, dict):
                        raise ValueError('expected an object')
                    result.metadata[path] = metadata
                except (OSError, ValueError) as exc:
                    result.warnings.append(f'{path.name}: unreadable event.json ({exc})')

    base = root / 'TeslaCam'
    if base.is_symlink() or base.is_junction() or not base.is_dir():
        base = root
    sources = [base / s for s in SOURCE_FOLDERS if (base / s).is_dir()]
    if sources:
        for path in sources:
            if not (path.is_symlink() or path.is_junction()):
                visit(path, path.name)
    else:
        source = next((p.name for p in (root, *root.parents) if p.name in SOURCE_FOLDERS), 'Recordings')
        visit(root, source)
    return result
