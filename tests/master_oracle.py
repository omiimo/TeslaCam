"""Verify a published master against decoded sources, independent of the export scheduler."""

import hashlib
import json
import math
from bisect import bisect_right
from datetime import timedelta
from fractions import Fraction as F
from itertools import pairwise

import av
import numpy as np

from teslacam.layout import CAMERAS


def planes(frame):
    for p in frame.planes:
        yield np.frombuffer(p, np.uint8).reshape(p.height, p.line_size)[:, :p.width]


def digest(array):
    return hashlib.sha256(np.ascontiguousarray(array)).digest()


def verify_master(case, timeline, path):
    video = {cam: {} for cam in CAMERAS}
    boundaries, audio = set(), []
    origin = min(r.stamp for r in timeline.selection.files)
    for r in timeline.selection.files:
        offset = (r.stamp-origin) // timedelta(seconds=1)
        with av.open(str(r.path)) as src:
            for f in src.decode(video=0):
                begin, end = offset + f.pts*f.time_base, offset + (f.pts+f.duration)*f.time_base
                case.assertGreater(end, begin)
                boundaries.update((begin, end))
                video[r.camera][begin] = (end, f.width, f.height, tuple(digest(p) for p in planes(f)))
        if r.camera == 'front':
            with av.open(str(r.path)) as src:
                if src.streams.audio:
                    for f in src.decode(audio=0):
                        valid = f.duration*f.time_base*f.sample_rate
                        case.assertEqual(valid.denominator, 1)
                        arr = f.to_ndarray()
                        arr = arr.T if f.format.is_planar else arr.reshape(-1, len(f.layout.channels))
                        audio.append((offset+f.pts*f.time_base, f.sample_rate, arr[:int(valid)].copy()))

    starts = {cam: sorted(samples) for cam, samples in video.items()}
    total, tile_checks, count = F(0), 0, 0
    runs, gaps = [], []
    with av.open(str(path)) as output:
        stream = output.streams.video[0]
        case.assertEqual(stream.codec_context.name, 'ffv1')
        case.assertEqual(stream.codec_context.codec_tag, 'FFV1')
        timeline_tag = json.loads(output.metadata['teslacam_timeline'])
        case.assertEqual(timeline_tag['wall_origin'], origin.isoformat())
        decoded = iter(output.decode(stream))
        for wall, end in pairwise(sorted(boundaries)):
            active = {}
            for cam, times in starts.items():
                i = bisect_right(times, wall)-1
                if i >= 0 and wall < video[cam][times[i]][0]:
                    active[cam] = video[cam][times[i]]
            if not active:
                gaps.append((total, wall, end))
                continue
            if runs and runs[-1][1] == wall:
                runs[-1] = runs[-1][0], end, runs[-1][2]
            else:
                runs.append((wall, end, total))
            f = next(decoded)
            case.assertEqual(f.pts*f.time_base, total)
            case.assertEqual(f.duration*f.time_base, end-wall)
            image = list(planes(f))
            for cam in CAMERAS:
                if cam in active:
                    _, w, h, expected = active[cam]
                    box = timeline.layout.tile(cam, w, h)
                else:
                    box = timeline.layout.cells[cam]
                for i, p in enumerate(image):
                    div = 2 if i else 1
                    x, y, w, h = (n//div for n in box)
                    crop = p[y:y+h, x:x+w]
                    if cam in active:
                        case.assertEqual(digest(crop), expected[i], f'{cam}, wall {wall}, plane {i}')
                    else:
                        case.assertTrue(np.all(crop == (128 if i else 16)), f'Stale {cam} at {wall}')
            tile_checks += len(active)
            count += 1
            total += end-wall
        case.assertIsNone(next(decoded, None), 'unexpected trailing frame')
        case.assertEqual((stream.start_time, stream.duration*stream.time_base), (0, total))
        case.assertEqual([(F(g['media_seconds']), F(g['wall_start_seconds']), F(g['wall_end_seconds']))
                          for g in timeline_tag['gaps']], gaps)
        case.assertEqual(bool(output.streams.audio), bool(audio))

    samples = 0
    if audio:
        rate = audio[0][1]
        placed = []
        samples = math.floor(total*rate)
        for begin, source_rate, data in audio:
            case.assertEqual(source_rate, rate)
            for wall, end, media in runs:
                lo, hi = max(0, math.ceil((wall-begin)*rate)), min(len(data), math.ceil((end-begin)*rate))
                if hi <= lo:
                    continue
                at = (media + begin-wall)*rate + lo
                case.assertEqual(at.denominator, 1)
                placed.append((int(at), data[lo:hi]))
                samples = max(samples, int(at)+hi-lo)
        ref = np.zeros((samples, audio[0][2].shape[1]), dtype=audio[0][2].dtype)
        for at, data in placed:
            ref[at:at+len(data)] = data
        with av.open(str(path)) as out:
            stream = out.streams.audio[0]
            case.assertEqual(stream.duration*stream.time_base, F(samples, rate))
            case.assertEqual(stream.start_time, 0)
            seen = 0
            for f in out.decode(stream):
                case.assertEqual(f.sample_rate, rate)
                case.assertEqual(f.pts*f.time_base, F(seen, rate))
                case.assertEqual(f.duration*f.time_base, F(f.samples, rate))
                block = f.to_ndarray().reshape(f.samples, -1)
                # Byte comparison also checks float representation and channel order.
                case.assertEqual(block.tobytes(), ref[seen:seen+f.samples].tobytes())
                seen += f.samples
            case.assertEqual(seen, samples)
    print(f'Master: {count} frame intervals, {tile_checks} active-tile comparisons, '
          f'end={total}s, PCM={samples} sample frames, gaps={len(gaps)}.')
    return count, total, samples
