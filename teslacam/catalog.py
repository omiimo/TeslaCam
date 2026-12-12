"""Read-only recording discovery. Opening a library never opens a database."""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .layout import CAMERAS, SOURCE_FOLDERS

STAMP = r'\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}'
FOLDER = re.compile(rf'(?:{STAMP}|\d{{4}}-\d{{2}}-\d{{2}})$')
FILE = re.compile(rf"({STAMP})-({'|'.join(CAMERAS)})\.mp4$", re.I | re.ASCII)


@dataclass(frozen=True)
class Recording:
    path: Path
    stamp: datetime
    camera: str
    source: str
    event: str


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
            for kind, name in [('Day', rec.stamp.date().isoformat()), ('Event', rec.event)]:
                groups.setdefault((rec.source, kind, name), []).append(rec)
        return [Selection(self.root, s, n, k, tuple(files), self.metadata)
                for (s, k, n), files in sorted(groups.items())]


def discover(folder):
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
                result.files.append(Recording(entry, stamp, match[2].lower(), source, event))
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
