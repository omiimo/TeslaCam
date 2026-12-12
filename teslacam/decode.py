"""Small per-stream cursors. No container or decoder is shared concurrently."""

from fractions import Fraction as F

import av

from .timeline import file_identity


class VideoCursor:
    def __init__(self):
        self.src = self.track = self.frame = None

    def close(self):
        if self.src is not None:
            self.src.close()
        self.src = self.track = self.frame = None

    def read(self, track, tick):
        if self.track is not track:
            self.close()
            if file_identity(track.rec.path) != track.identity:
                raise ValueError(f'{track.rec.path.name} changed. Reopen the recording.')
            self.src = av.open(str(track.rec.path), 'r')
            self.track = track
            stream = self.src.streams.video[0]
            stream.thread_count = 2
            if tick > track.pts[0]:
                self.src.seek(tick, stream=stream, backward=True)
            self.frames = self.src.decode(stream)
        if self.frame is not None and self.frame.pts == tick:
            return self.frame
        for frame in self.frames:
            if frame.pts == tick and not frame.is_corrupt:
                self.frame = frame
                return frame
            if frame.pts is None or frame.pts >= tick:
                break
        raise ValueError(f'{track.rec.path.name}: cannot decode sample at {float(tick * track.base):.3f}s.')


RATE = 48000
SAMPLE_BYTES = 4  # Signed 16-bit stereo for the sound device only.


class AudioCursor:
    def __init__(self):
        self.src = self.track = self.buffer = None

    def close(self):
        if self.src is not None:
            self.src.close()
        self.src = self.track = self.buffer = None

    def _blocks(self, stream):
        resampler = av.AudioResampler(format='s16', layout='stereo', rate=RATE)
        for decoded in self.src.decode(stream):
            for block in resampler.resample(decoded):
                yield block
        yield from resampler.resample(None)

    def read(self, track, local, count):
        pcm = bytearray(count * SAMPLE_BYTES)
        if not track or not track.audio or track.error:
            self.close()
            return bytes(pcm)
        if self.track is not track:
            self.close()
            self.src = av.open(str(track.rec.path), 'r')
            stream = self.src.streams.audio[0]
            # Include codec/resampler preroll without decoding from the beginning.
            if local > 1:
                self.src.seek(int((local - 1) / stream.time_base), stream=stream, backward=True)
            self.track = track
            self.blocks = self._blocks(stream)
        start = round(local * RATE)
        while True:
            if self.buffer is None:
                self.buffer = next(self.blocks, None)
            if self.buffer is None:
                break
            block = self.buffer
            if block.pts is None:
                raise ValueError('Front audio has no presentation timestamps.')
            a = round(block.pts * F(block.time_base) * RATE)
            b = a + block.samples
            lo, hi = max(start, a), min(start + count, b)
            if lo < hi:
                pcm[(lo-start)*4:(hi-start)*4] = memoryview(block.planes[0])[(lo-a)*4:(hi-a)*4]
            if b > start + count:
                break
            self.buffer = None
        return bytes(pcm)
