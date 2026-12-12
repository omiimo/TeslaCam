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
from .outputs import MASTER_SUFFIX, digest_file, export_name_matches, inside_source, protected_root, publish_new, safe_destination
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

    def __init__(self, spec, spans):
        self.rate, self.layout, self.fmt = spec
        self.spans = spans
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
        if (local * self.rate).denominator != 1:
            if any(a < local + F(count, self.rate) and local < b for a, b in self.spans[tr]):
                raise ValueError('A skipped gap would shift original front audio by a fractional sample. '
                                 'Export the individual event instead.')
            return data.tobytes()
        if self.track is not tr:
            self.close()
            self.src = av.open(str(tr.rec.path))
            stream = self.src.streams.audio[0]
            self.frames = self.src.decode(stream)
            self.track = tr
        start = int(local * self.rate)
        while True:
            if self.block is None:
                decoded = next(self.frames, None)
                if decoded is None:
                    break
                if (decoded.pts is None or decoded.sample_rate != self.rate or
                        decoded.format.packed.name != self.fmt or decoded.layout.name != self.layout):
                    raise ValueError('Master audio format or timing changed inside a clip.')
                sample = decoded.pts * decoded.time_base * self.rate
                valid = decoded.duration * decoded.time_base * self.rate
                if sample.denominator != 1 or valid.denominator != 1 or not 0 < valid <= decoded.samples:
                    raise ValueError('Inexact source audio sample timestamp or duration.')
                arr = decoded.to_ndarray()
                arr = arr.T if decoded.format.is_planar else arr.reshape(-1, self.channels)
                # The last decoded AAC block may contain padding after its actual
                # presented packet duration. Do not copy padding or trim to a rounded movie header.
                self.block = int(sample), arr[:int(valid)]
            a, arr = self.block
            b = a + len(arr)
            lo, hi = max(start, a), min(start + count, b)
            if lo < hi:
                data[lo-start:hi-start] = arr[lo-a:hi-a]
            if b > start + count:
                break
            self.block = None
        return data.tobytes()


def presented_audio(src, stream, tr, check):
    spans = []
    for pkt in src.demux(stream):
        check()
        if not pkt.size or pkt.is_discard:
            continue
        if pkt.is_corrupt or pkt.pts is None or not pkt.duration:
            raise ValueError('Cannot prove original front audio packet timing.')
        a = pkt.pts * pkt.time_base
        b = a + pkt.duration * pkt.time_base
        if (a*stream.rate).denominator != 1 or (b*stream.rate).denominator != 1 or b <= a:
            raise ValueError('Front audio packets are not on the original sample grid.')
        first, last = tr.offset+a, tr.offset+b-F(1, stream.rate)
        if not any(start <= first <= last < end for start, end in tr.ranges):
            raise ValueError('Front audio contains samples outside its video. Master would omit samples.')
        if spans and a < spans[-1][1]:
            raise ValueError('Overlapping front audio samples cannot occupy one master track.')
        if spans and a == spans[-1][1]:
            spans[-1] = spans[-1][0], b
        else:
            spans.append((a, b))
    if not spans:
        raise ValueError('No presented samples in the front audio stream.')
    return spans


def formats(tl, opts, check):
    master = opts.profile == 'master'
    colors, audio, spans = set(), set(), {}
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
                    spans[tr] = presented_audio(src, a, tr, check)
                    audio.add((a.rate, a.layout.name, a.format.packed.name))
                else:
                    audio.add((RATE, 'stereo', 's16'))
    if len(colors) != 1:
        raise ValueError('No readable camera video or incompatible source color descriptions.')
    if len(audio) > 1 or (audio and next(iter(audio))[2] not in ('flt', 's16', 's32')):
        raise ValueError('Cannot preserve changing or unsupported front audio formats in a master.')
    return next(iter(colors)), next(iter(audio)) if audio and (master or opts.audio) else None, spans


def checked_tick(t, base):
    tick = t / base
    if tick.denominator != 1:
        raise ValueError('The media clock cannot represent this source presentation time exactly.')
    return int(tick)


def video_timescale(tracks):
    scale = 1
    for tr in tracks:
        if tr.error:
            continue
        divisor = tr.base.denominator
        for pts, end in zip(tr.pts, tr.ends):
            divisor = math.gcd(divisor, pts, end)
            if divisor == 1:
                break
        scale = math.lcm(scale, tr.base.denominator // divisor)
    if scale > 2**31-1:
        raise ValueError('These camera sample times need a clock beyond the MP4 muxer limit.')
    return scale


def master_audio_length(tl, rate, spans):
    # Do not extend the movie with silence to round a fractional video end.
    # Do preserve a real, whole source sample whose start precedes that end.
    count = math.floor(tl.duration * rate)
    if F(count, rate) < tl.duration:
        seg, wall = tl.locate(F(count, rate))
        front = seg.active.get('front')
        if front in spans and any(a <= wall-front.offset < b for a, b in spans[front]):
            count += 1
    return count


def render(tl, destination, opts, store, progress=lambda p: None, check=lambda: None):
    master = opts.profile == 'master'
    if opts.profile not in ('master', 'mp4', 'upload') or (master and (not opts.audio or opts.location)):
        raise ValueError('Invalid export profile or master options.')
    root = protected_root(tl.selection.root)
    path = safe_destination(Path(destination), root)
    if not export_name_matches(path, opts.profile) or path.exists():
        raise ValueError(f'Choose an unused {MASTER_SUFFIX if master else ".mp4"} filename. '
                         f'{MASTER_SUFFIX} is reserved for masters. Nothing will be overwritten.')
    if inside_source(store.path.resolve(), root):
        raise ValueError('Desktop state would be written inside the recording source.')
    if shutil.disk_usage(path.parent).free < estimate(tl, opts) + 32*1024**2:
        raise ValueError('Not enough estimated free space. Choose another destination.')
    check()
    progress(Progress('Checking source formats', 0))
    colors, spec, spans = formats(tl, opts, check)
    timescale = video_timescale(tl.tracks)
    base = F(1, timescale)
    audio_length = (master_audio_length(tl, spec[0], spans) if master else round(tl.duration*spec[0])) if spec else 0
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
            sound = OriginalPCM(spec, spans) if spec and master else AudioCursor()
            stack.callback(sound.close)
            mux_options = {'movflags': '+use_metadata_tags' if master else '+faststart',
                           'video_track_timescale': str(timescale)}
            if master:
                audio_end = F(audio_length, spec[0]) if spec else F(0)
                movie_scale = math.lcm(tl.duration.denominator, audio_end.denominator)
                if movie_scale > 2**31-1:
                    raise ValueError('Exact track ends exceed the allowed master movie clock.')
                mux_options['movie_timescale'] = str(movie_scale)
            out = stack.enter_context(av.open(str(temp), 'w', format='mp4', options=mux_options))
            if master:
                out.metadata['teslacam_timeline'] = json.dumps(timing, separators=(',', ':'))
                if spec:
                    out.metadata['teslacam_audio_layout'] = spec[1]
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
                    boundary = math.ceil if master else round
                    s0, s1 = min(audio_length, boundary(pos*rate)), min(audio_length, boundary(end*rate))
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
                        block = av.AudioFrame(format=fmt, layout=channels, samples=count)
                        block.planes[0].update(pcm)
                        block.sample_rate, block.pts, block.time_base = rate, start, F(1, rate)
                        for pkt in a.encode(block):
                            out.mux(pkt)
                pos = end
            mux_video(v.encode(None))
            if pending:
                raise ValueError('Encoder dropped one or more original sample times.')
            if spec:
                for pkt in a.encode(None):
                    out.mux(pkt)
        validate(temp, tl, base, stamps, master, colors, v_digest, spec, a_digest, audio_length, check, progress)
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


def validate(path, tl, base, stamps, master, colors, expected_video, spec, expected_audio, audio_length,
             check, progress):
    actual_video, actual_audio = hashlib.sha256(), hashlib.sha256()
    with av.open(str(path)) as src:
        v = src.streams.video[0]
        c = v.codec_context
        if ((v.width, v.height) != (tl.layout.width, tl.layout.height)
                or bool(src.streams.audio) != bool(spec)
                or c.name != ('ffv1' if master else 'h264')
                or (c.color_range, c.colorspace, c.color_primaries, c.color_trc) != colors):
            raise ValueError('Export validation failed: unexpected dimensions, color, codec or audio tracks.')
        # AVFormatContext.duration is only a microsecond estimate, even in an exact
        # file. The MP4 sample table gives the actual rational start and final end.
        if master and (c.codec_tag != 'FFV1' or v.start_time != 0 or v.duration is None
                       or v.duration*v.time_base != tl.duration):
            raise ValueError('Master video track start, end or FFV1 sample entry changed.')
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
                or (not master and (src.duration is None or abs(F(src.duration, av.time_base)-tl.duration) >
                                    F(1, 1000)))):
            raise ValueError('Export validation failed: duration, decoded pixels or frame count changed.')
    if spec:
        with av.open(str(path)) as src:
            a = src.streams.audio[0]
            # ISO PCM omits the chnl box for a single channel. Preserve the
            # source's mono designation explicitly; never infer a channel order.
            layout_matches = a.layout.name == spec[1] or (a.layout.name == '1 channels' and spec[1] == 'mono')
            if master and (a.start_time != 0 or a.duration is None or a.duration*a.time_base != F(audio_length, spec[0])
                           or a.rate != spec[0] or not layout_matches or a.format.packed.name != spec[2]
                           or src.metadata.get('teslacam_audio_layout') != spec[1]):
                raise ValueError('Master PCM sample format or exact track extent changed.')
            count = 0
            for block in src.decode(audio=0):
                check()
                if master:
                    expected = F(count, spec[0])
                    if block.pts * block.time_base != expected:
                        raise ValueError('Master audio timestamps changed.')
                    actual_audio.update(block.to_ndarray().tobytes())
                count += block.samples
            if count < audio_length or (master and (count != audio_length or
                                                   actual_audio.digest() != expected_audio.digest())):
                raise ValueError('Export audio validation failed.')
