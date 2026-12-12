"""Presentation-time index; no transcode, concat lists or media cache."""

from array import array
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from fractions import Fraction as F
from itertools import groupby

import av

from .catalog import Recording, Selection
from .layout import Layout


@dataclass(eq=False)
class Track:
    rec: Recording
    offset: F
    base: F = F(1)
    pts: array = field(default_factory=lambda: array('q'))
    ends: array = field(default_factory=lambda: array('q'))
    ranges: list = field(default_factory=list)
    width: int = 0
    height: int = 0
    format: str = ''
    audio: bool = False
    error: str = ''
    identity: tuple = ()

    def sample(self, wall):
        tick = (wall - self.offset) / self.base
        i = bisect_right(self.pts, tick) - 1
        if i < 0 or self.ends[i] <= tick:
            raise ValueError('No video sample covers this presentation time.')
        return self.pts[i], self.offset + self.ends[i] * self.base


def file_identity(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def probe(rec, offset):
    tr = Track(rec, offset)
    try:
        tr.identity = file_identity(rec.path)
        with av.open(str(rec.path), 'r') as src:
            if not src.streams.video:
                raise ValueError('no video stream')
            v = src.streams.video[0]
            tr.width, tr.height = v.width, v.height
            tr.format = v.format.name if v.format else ''
            tr.base, tr.audio = F(v.time_base), bool(src.streams.audio)
            packets = []
            for p in src.demux(v):
                if not p.size:
                    continue
                if p.pts is None or p.is_corrupt:
                    raise ValueError('damaged packet or missing presentation timestamp')
                packets.append((p.pts, p.duration or 0))
            packets.sort()
            if not packets:
                raise ValueError('empty video stream')
            last_end = ((v.start_time or 0) + v.duration) if v.duration is not None else None
            for i, (start, duration) in enumerate(packets):
                following = packets[i + 1][0] if i + 1 < len(packets) else last_end
                end = start + duration if duration > 0 else following
                if following is not None:
                    end = min(end, following)
                if end is None or end <= start:
                    raise ValueError('unsupported or conflicting sample times')
                tr.pts.append(start)
                tr.ends.append(end)
                if tr.ranges and tr.ranges[-1][1] == start:
                    tr.ranges[-1][1] = end
                else:
                    tr.ranges.append([start, end])
            tr.ranges = [(offset + a * tr.base, offset + b * tr.base) for a, b in tr.ranges]
    except (OSError, av.FFmpegError, ValueError, OverflowError) as exc:
        tr.error = f'{rec.path.name}: {exc}'
        tr.ranges.clear()
    return tr


@dataclass
class Segment:
    media: F
    wall: F
    end: F
    active: dict[str, Track]

    @property
    def duration(self):
        return self.end - self.wall


class Timeline:
    def __init__(self, selection: Selection, check=lambda: None):
        if not selection.files:
            raise ValueError('This selection has no camera files.')
        self.selection = selection
        self.origin = min(rec.stamp for rec in selection.files)
        self.tracks = []
        sizes, events = {}, []
        groups = defaultdict(list)
        day_start = ((datetime.fromisoformat(selection.name) - self.origin) // timedelta(seconds=1)
                     if selection.kind == 'Day' else None)
        for rec in selection.files:
            check()
            offset = F((rec.stamp - self.origin) // timedelta(seconds=1))
            tr = probe(rec, offset)
            self.tracks.append(tr)
            groups[offset].append(tr)
            if not tr.error:
                w, h = sizes.get(rec.camera, (0, 0))
                sizes[rec.camera] = max(w, tr.width), max(h, tr.height)
        for offset, tracks in groups.items():
            good = [span for tr in tracks for span in tr.ranges]
            for tr in tracks:
                # An unreadable group with no measurable duration is a one-second
                # diagnostic marker, not an assertion that it contained a minute.
                ranges = tr.ranges or [(min((a for a, _ in good), default=offset),
                                        max((b for _, b in good), default=offset + 1))]
                for a, b in ranges:
                    if day_start is not None:
                        a, b = max(a, day_start), min(b, day_start+86400)
                    if a < b:
                        events.extend([(F(a), 1, tr), (F(b), 0, tr)])
        self.layout = Layout(sizes or {'front': (2896, 1876)})
        self.segments, self.gaps = [], []
        self.duration = F(0)
        self.overlaps = set()
        active = defaultdict(list)
        last = None
        for wall, changes in groupby(sorted(events, key=lambda e: e[:2]), lambda e: e[0]):
            if last is not None and last < wall:
                visible = {k: v[-1] for k, v in active.items() if v}
                if visible:
                    self.segments.append(Segment(self.duration, last, wall, visible))
                    self.duration += wall - last
                else:
                    self.gaps.append((self.duration, last, wall))
            for _, start, tr in changes:
                lane = active[tr.rec.camera]
                if start:
                    if lane:
                        self.overlaps.add(tr.rec.camera)
                    lane.append(tr)
                else:
                    lane.remove(tr)
            last = wall
        self.starts = [s.media for s in self.segments]
        if not self.segments:
            raise ValueError('No camera samples remain in this calendar day.')

    def locate(self, media):
        if not 0 <= media < self.duration:
            raise ValueError('Time is outside the selection.')
        seg = self.segments[bisect_right(self.starts, media) - 1]
        return seg, seg.wall + media - seg.media

    def samples(self, media):
        seg, wall = self.locate(media)
        samples, end = {}, seg.end
        for camera, tr in seg.active.items():
            if not tr.error:
                tick, until = tr.sample(wall)
                samples[camera] = (tr, tick)
                end = min(end, until)
        return seg, wall, samples, media + end - wall

    def datetime_at(self, wall):
        return self.origin + timedelta(seconds=float(wall))
