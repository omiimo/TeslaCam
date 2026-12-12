"""Source-resolution exports on the union of source sample times, not a screen capture."""

import hashlib
import json
import math
import os
import shutil
import tempfile
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from fractions import Fraction as F
from pathlib import Path

import av
import numpy as np
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from .decode import AudioCursor, RATE, VideoCursor
from .layout import CAMERAS
from .outputs import digest_file, inside_source, protected_root, publish_new, safe_destination
from .timeline import file_identity


@dataclass(frozen=True)
class Options:
    profile: str = 'mp4'
    audio: bool | None = None
    location: bool = False

    def __post_init__(self):
        if self.audio is None:
            object.__setattr__(self, 'audio', self.profile != 'upload')


@dataclass(frozen=True)
class Progress:
    stage: str
    fraction: float


def estimate(timeline, options):
    pixels = timeline.layout.width * timeline.layout.height
    input_size = sum(tr.identity[2] for tr in timeline.tracks if tr.identity)
    # An estimate, not a guarantee: lossless size depends heavily on scene motion.
    return int(max(input_size, float(timeline.duration) * pixels *
                   (4 if options.profile == 'master' else .2)))


def metadata_at(timeline, seg):
    folders = {tr.rec.path.parent for tr in seg.active.values()}
    meta = timeline.selection.metadata.get(next(iter(folders)), {}) if len(folders) == 1 else {}
    return tuple(str(meta.get(k, '')).strip() for k in ('street', 'city', 'est_lat', 'est_lon'))


def plane_view(frame, i):
    plane = frame.planes[i]
    return np.frombuffer(plane, np.uint8).reshape(plane.height, plane.line_size)[:, :plane.width]


def fingerprint(digest, frame):
    for i in range(3):
        digest.update(np.ascontiguousarray(plane_view(frame, i)))


def text_panel(size, title, lines):
    w, h = size
    if w < 64 or h < 36:
        return None
    image = QImage(w, h, QImage.Format.Format_RGB888)
    image.fill(QColor('#152024'))
    p = QPainter(image)
    try:
        inset = max(3, w//30)
        p.setPen(QColor('#f0f4f3'))
        font = QFont()
        font.setPixelSize(max(8, h//10))
        font.setBold(True)
        p.setFont(font)
        p.drawText(QRect(inset, inset, w-2*inset, h//3), Qt.AlignmentFlag.AlignCenter, title)
        font.setPixelSize(max(7, h//15))
        font.setBold(False)
        p.setFont(font)
        p.drawText(QRect(inset, h//3, w-2*inset, h*2//3-inset),
                   Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, '\n'.join(lines))
    finally:
        p.end()
    rgb = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w*3]
    return av.VideoFrame.from_ndarray(rgb.reshape(h, w, 3), format='rgb24').reformat(format='yuv420p')


def place(canvas, frame, rect):
    for i in range(3):
        x, y = rect.x >> bool(i), rect.y >> bool(i)
        src = plane_view(frame, i)
        plane_view(canvas, i)[y:y+src.shape[0], x:x+src.shape[1]] = src


class Composition:
    def __init__(self, tl, opts, stack):
        self.tl, self.opts = tl, opts
        self.readers = {cam: VideoCursor() for cam in CAMERAS}
        for r in self.readers.values():
            stack.callback(r.close)
        self.cache = {}

    def panel(self, canvas, key, title, lines):
        cell = self.tl.layout.cells[key]
        identity = title, tuple(lines)
        if key not in self.cache or self.cache[key][0] != identity:
            self.cache[key] = identity, text_panel((cell.w, cell.h), title, lines)
        panel = self.cache[key][1]
        if panel:
            place(canvas, panel, cell)

    def frame(self, seg, wall, samples, colors):
        layout, master = self.tl.layout, self.opts.profile == 'master'
        output = av.VideoFrame(layout.width, layout.height, 'yuv420p')
        for i in range(3):
            plane_view(output, i).fill(128 if i else (0 if colors[0] == 2 else 16))
        output.color_range, output.colorspace = colors[:2]
        for cam in CAMERAS:
            if cam not in samples:
                if not master:
                    self.panel(output, cam, cam.replace('_', ' ').title(),
                               ['Unreadable' if cam in seg.active else 'Not recorded'])
                continue
            track, tick = samples[cam]
            frame = self.readers[cam].read(track, tick)
            if ((frame.width, frame.height) != (track.width, track.height)
                    or frame.rotation or frame.interlaced_frame or frame.format.name != 'yuv420p'
                    or (frame.color_range, frame.colorspace) != colors[:2]):
                raise ValueError(f'{track.rec.path.name}: changing or unsupported frame format, rotation or color.')
            place(output, frame, layout.tile(cam, frame.width, frame.height))
        if not master:
            moment = self.tl.datetime_at(wall)
            self.panel(output, 'info', moment.strftime('%H:%M:%S'),
                       [moment.strftime('%d %b %Y'), self.tl.selection.source])
            if self.opts.location:
                self.panel(output, 'location', 'Location',
                           [v for v in metadata_at(self.tl, seg) if v] or ['Not provided'])
        return output


class OriginalPCM:
    """Interleave decoded samples without changing value, sample rate or channels."""

    def __init__(self, spec):
        self.rate, self.layout, self.fmt = spec
        self.dtype = {'flt': np.float32, 's16': np.int16, 's32': np.int32}[self.fmt]
        self.channels = len(av.AudioLayout(self.layout).channels)
        self.src = self.track = self.block = None

    def close(self):
        if self.src:
            self.src.close()
        self.src = self.track = self.block = None

    def read(self, tr, local, count):
        data = np.zeros((count, self.channels), self.dtype)
        if tr is None or not tr.audio:
            self.close()
            return data.tobytes()
        if self.track is not tr:
            self.close()
            self.src = av.open(str(tr.rec.path))
            stream = self.src.streams.audio[0]
            self.bounds = (stream.start_time * stream.time_base * self.rate,
                           (stream.start_time+stream.duration) * stream.time_base * self.rate)
            if any(bound.denominator != 1 for bound in self.bounds):
                raise ValueError('Master audio edit boundaries are not on its original sample grid.')
            self.frames = self.src.decode(stream)
            self.track = tr
        local *= self.rate
        if local.denominator != 1:
            raise ValueError('Master audio cannot be aligned to its original sample grid.')
        start = int(local)
        while True:
            if self.block is None:
                decoded = next(self.frames, None)
                if decoded is None:
                    break
                if (decoded.pts is None or decoded.sample_rate != self.rate or
                        decoded.format.packed.name != self.fmt or decoded.layout.name != self.layout):
                    raise ValueError('Master audio format or timing changed inside a clip.')
                sample = decoded.pts * decoded.time_base * self.rate
                if sample.denominator != 1:
                    raise ValueError('Inexact source audio sample timestamp.')
                arr = decoded.to_ndarray()
                arr = arr.T if decoded.format.is_planar else arr.reshape(-1, self.channels)
                self.block = int(sample), arr
            a, arr = self.block
            b = a + len(arr)
            lo, hi = max(start, a, int(self.bounds[0])), min(start + count, b, int(self.bounds[1]))
            if lo < hi:
                data[lo-start:hi-start] = arr[lo-a:hi-a]
            if b > start + count:
                break
            self.block = None
        return data.tobytes()


def formats(tl, opts, check):
    master = opts.profile == 'master'
    colors, audio = set(), set()
    if tl.overlaps and master:
        raise ValueError('Overlapping recordings cannot both occupy a master tile. Export an event instead.')
    for tr in tl.tracks:
        check()
        if tr.error:
            if master:
                raise ValueError(f'Cannot preserve an unreadable source: {tr.error}')
            continue
        if file_identity(tr.rec.path) != tr.identity:
            raise ValueError('A source changed after indexing. Reopen the recording.')
        with av.open(str(tr.rec.path)) as src:
            v = src.streams.video[0]
            c = v.codec_context
            if (tr.format != 'yuv420p' or (tr.width | tr.height) & 1
                    or v.sample_aspect_ratio not in (None, 1)
                    or c.color_trc in (16, 18)):
                raise ValueError('Export supports even-sized, square-pixel SDR YUV 4:2:0 (8-bit) cameras only.')
            colors.add((c.color_range, c.colorspace, c.color_primaries, c.color_trc))
            if master and (len(src.streams.video) != 1 or len(src.streams.audio) > 1
                           or (tr.rec.camera != 'front' and tr.audio)):
                raise ValueError('Master supports one video per camera and at most one front audio track.')
            if tr.audio and tr.rec.camera == 'front':
                a = src.streams.audio[0]
                if master:
                    if a.duration is None or a.start_time is None or len(tr.ranges) != 1:
                        raise ValueError('Cannot prove the original front audio timing for this master.')
                    a0 = tr.offset + a.start_time * a.time_base
                    a1 = a0 + a.duration * a.time_base
                    if a0 < tr.ranges[0][0] or a1 > tr.ranges[0][1]:
                        raise ValueError('Front audio extends beyond its video. Master would omit samples.')
                    audio.add((a.rate, a.layout.name, a.format.packed.name))
                else:
                    audio.add((RATE, 'stereo', 's16'))
    if len(colors) != 1:
        raise ValueError('No readable camera video or incompatible source color descriptions.')
    if len(audio) > 1 or (audio and next(iter(audio))[2] not in ('flt', 's16', 's32')):
        raise ValueError('Cannot preserve changing or unsupported front audio formats in a master.')
    return next(iter(colors)), next(iter(audio)) if audio and (master or opts.audio) else None


def checked_tick(t, base):
    tick = t / base
    if tick.denominator != 1:
        raise ValueError('This FFV1/Matroska master cannot represent all source presentation times '
                         'exactly on its 1 ms clock. Keep the originals or choose the high-quality MP4.')
    return int(tick)


class AudioPackets:
    """Keep PCM packet starts exact on both the sample grid and Matroska's clock."""

    def __init__(self, stream, spec, master, mux):
        self.stream, self.mux = stream, mux
        self.rate, self.layout, self.fmt = spec
        self.stride = av.AudioFormat(self.fmt).bytes * len(av.AudioLayout(self.layout).channels)
        quantum = self.rate // math.gcd(self.rate, 1000)
        self.chunk = self.stride * quantum * max(1, round(self.rate / (50 * quantum))) if master else 0
        self.buffer, self.sent = bytearray(), 0

    def _emit(self, data):
        n = len(data) // self.stride
        block = av.AudioFrame(format=self.fmt, layout=self.layout, samples=n)
        block.planes[0].update(data)
        block.sample_rate, block.pts, block.time_base = self.rate, self.sent, F(1, self.rate)
        self.sent += n
        for pkt in self.stream.encode(block):
            self.mux(pkt)

    def write(self, data):
        if not self.chunk:
            self._emit(data)
            return
        self.buffer.extend(data)
        while len(self.buffer) >= self.chunk:
            self._emit(self.buffer[:self.chunk])
            del self.buffer[:self.chunk]

    def finish(self):
        if self.buffer:
            self._emit(self.buffer)
        for pkt in self.stream.encode(None):
            self.mux(pkt)


def render(tl, destination, opts, store, progress=lambda p: None, check=lambda: None):
    master = opts.profile == 'master'
    if opts.profile not in ('master', 'mp4', 'upload') or (master and (not opts.audio or opts.location)):
        raise ValueError('Invalid export profile or master options.')
    root = protected_root(tl.selection.root)
    path = safe_destination(Path(destination), root)
    if path.suffix.lower() != ('.mkv' if master else '.mp4') or path.exists():
        raise ValueError('Choose an unused filename with the correct extension. Nothing will be overwritten.')
    if inside_source(store.path.resolve(), root):
        raise ValueError('Desktop state would be written inside the recording source.')
    if shutil.disk_usage(path.parent).free < estimate(tl, opts) + 32*1024**2:
        raise ValueError('Not enough estimated free space. Choose another destination.')
    check()
    progress(Progress('Checking source formats', 0))
    colors, spec = formats(tl, opts, check)
    if master and spec and (tl.duration * spec[0]).denominator != 1:
        raise ValueError('The selected master duration does not end on an original audio sample boundary.')
    timescale = math.lcm(1000, *(tr.base.denominator for tr in tl.tracks if not tr.error))
    if timescale > 2**31-1:
        raise ValueError('Incompatible camera time bases cannot share an exact MP4 clock.')
    base = F(1, 1000 if master else timescale)
    timing = {'wall_origin': tl.origin.isoformat(), 'first_sample_seconds': str(tl.segments[0].wall),
              'gaps': [{'media_seconds': str(p), 'wall_start_seconds': str(a), 'wall_end_seconds': str(b)}
                       for p, a, b in tl.gaps]}
    fd, filename = tempfile.mkstemp(prefix='.teslacam-', suffix='.partial', dir=path.parent)
    os.close(fd)
    temp = Path(filename)
    temp_id = file_identity(temp)[:2]
    try:
        v_digest, a_digest = hashlib.sha256(), hashlib.sha256()
        stamps = []
        with ExitStack() as stack:
            comp = Composition(tl, opts, stack)
            sound = OriginalPCM(spec) if spec and master else AudioCursor()
            stack.callback(sound.close)
            mux_options = {} if master else {'movflags': '+faststart', 'video_track_timescale': str(timescale)}
            out = stack.enter_context(av.open(str(temp), 'w', format='matroska' if master else 'mp4',
                                               options=mux_options))
            if master:
                out.add_attachment('teslacam-timeline.json', 'application/json', json.dumps(timing).encode())
            v = out.add_stream('ffv1' if master else 'libx264', rate=30)
            v.width, v.height = tl.layout.width, tl.layout.height
            v.pix_fmt = 'yuv420p'
            v.time_base = v.codec_context.time_base = base
            c = v.codec_context
            c.color_range, c.colorspace, c.color_primaries, c.color_trc = colors
            c.thread_count, c.max_b_frames = 4, 0
            v.options = {'level': '3'} if master else {'crf': '16', 'preset': 'medium', 'tune': 'zerolatency'}
            if spec:
                rate, channels, fmt = spec
                codec = {'flt': 'pcm_f32le', 's16': 'pcm_s16le', 's32': 'pcm_s32le'}[fmt] if master else 'aac'
                a = out.add_stream(codec, rate=rate)
                a.layout = channels
                if not master:
                    a.bit_rate = 192000
                audio_packets = AudioPackets(a, spec, master, out.mux)
            pos = F(0)
            pending = {}

            def mux_video(packets):
                for pkt in packets:
                    key = checked_tick(pkt.pts * pkt.time_base, base)
                    pkt.duration = pending.pop(key)
                    out.mux(pkt)

            while pos < tl.duration:
                check()
                seg, wall, samples, end = tl.samples(pos)
                pts, next_pts = checked_tick(pos, base), checked_tick(end, base)
                if not stamps or len(stamps) % 60 == 0:
                    if shutil.disk_usage(path.parent).free < 16*1024**2:
                        raise ValueError('Destination is almost full. Free space and retry.')
                    progress(Progress('Rendering from original cameras', .72*float(pos/tl.duration)))
                frame = comp.frame(seg, wall, samples, colors)
                frame.pts, frame.time_base = pts, base
                frame.duration = pending[pts] = next_pts - pts
                if master:
                    fingerprint(v_digest, frame)
                mux_video(v.encode(frame))
                stamps.append(pts)
                if spec:
                    s0, s1 = round(pos*rate), round(end*rate)
                    front = seg.active.get('front')
                    local = wall - front.offset if front else F(0)
                    # Preserve the sample phase across video boundaries that do
                    # not coincide with a PCM sample. Only selection cuts matter.
                    for start in range(s0, s1, rate):
                        check()
                        count = min(s1-start, rate)
                        pcm = sound.read(front, local + F(start, rate) - pos, count)
                        if master:
                            a_digest.update(pcm)
                        audio_packets.write(pcm)
                pos = end
            mux_video(v.encode(None))
            if pending:
                raise ValueError('Encoder dropped one or more original sample times.')
            if spec:
                audio_packets.finish()
        validate(temp, tl, base, stamps, master, colors, v_digest, spec, a_digest, check, progress)
        for tr in tl.tracks:
            if tr.identity and file_identity(tr.rec.path) != tr.identity:
                raise ValueError('A source changed during export. Reopen and retry.')
        progress(Progress('Recording output identity', .98))
        with temp.open('rb') as fp:
            digest = digest_file(fp, check)
        check()
        identity = file_identity(temp)
        safe_destination(path, root)
        publish_new(temp, path)
        if file_identity(path) != identity:
            raise ValueError('Published file identity changed; no trusted receipt was created.')
        output = store.record(path, opts.profile, digest, tl, {**asdict(opts), 'selection': tl.selection.label,
                              'kind': tl.selection.kind, 'width': tl.layout.width, 'height': tl.layout.height,
                              'video_codec': 'ffv1' if master else 'libx264', 'crf': None if master else 16,
                              'audio_codec': codec if spec else None, 'video_time_base': str(base), **timing})
        progress(Progress('Export ready', 1))
        return output
    finally:
        if temp.exists() and file_identity(temp)[:2] == temp_id:
            temp.unlink()


def validate(path, tl, base, stamps, master, colors, expected_video, spec, expected_audio, check, progress):
    actual_video, actual_audio = hashlib.sha256(), hashlib.sha256()
    with av.open(str(path)) as src:
        v = src.streams.video[0]
        c = v.codec_context
        if ((v.width, v.height) != (tl.layout.width, tl.layout.height)
                or bool(src.streams.audio) != bool(spec)
                or c.name != ('ffv1' if master else 'h264')
                or (c.color_range, c.colorspace, c.color_primaries, c.color_trc) != colors):
            raise ValueError('Export validation failed: unexpected dimensions, color, codec or audio tracks.')
        count = 0
        for frame in src.decode(v):
            check()
            if (count >= len(stamps) or frame.is_corrupt or
                    frame.pts * frame.time_base != stamps[count] * base):
                raise ValueError('Export validation failed: the presentation timeline changed.')
            if master:
                end = stamps[count+1]*base if count+1 < len(stamps) else tl.duration
                if (frame.pts+frame.duration)*frame.time_base != end:
                    raise ValueError('Master frame duration changed.')
                fingerprint(actual_video, frame)
            count += 1
            if count % 60 == 1:
                progress(Progress('Validating decoded export', .72 + .24*count/len(stamps)))
        if (count != len(stamps) or (master and actual_video.digest() != expected_video.digest())
                or src.duration is None or abs(F(src.duration, av.time_base)-tl.duration) >
                (0 if master else F(1, 1000))):
            raise ValueError('Export validation failed: duration, decoded pixels or frame count changed.')
    if spec:
        with av.open(str(path)) as src:
            count = 0
            for block in src.decode(audio=0):
                check()
                if master:
                    expected = F(count, spec[0])
                    if block.pts * block.time_base != expected:
                        raise ValueError('Master audio timestamps changed.')
                    actual_audio.update(block.to_ndarray().tobytes())
                count += block.samples
            if count < round(tl.duration*spec[0]) or (master and actual_audio.digest() != expected_audio.digest()):
                raise ValueError('Export audio validation failed.')
