"""Bounded look-ahead; each frame set is presented atomically on one clock."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fractions import Fraction as F
from threading import Condition, Thread
from time import monotonic

import av
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices

from .decode import AudioCursor, RATE, VideoCursor
from .layout import CAMERAS

MEDIA_ERRORS = (OSError, ValueError, RuntimeError, OverflowError, av.FFmpegError)


@dataclass
class Picture:
    image: QImage
    wall_pts: F


@dataclass
class FrameSet:
    media: F
    until: F
    wall: F
    tiles: dict
    pcm: bytes
    audio_error: str


class DisplayCursor(VideoCursor):
    def __init__(self):
        super().__init__()
        self.key = self.result = None

    def picture(self, track, tick, width):
        if self.key != (track, tick, width):
            frame = self.read(track, tick)
            w = min(width, frame.width)
            rgb = frame.reformat(width=w, height=max(1, round(frame.height * w / frame.width)),
                                 format='rgb24', interpolation='FAST_BILINEAR')
            plane = rgb.planes[0]
            image = QImage(memoryview(plane), rgb.width, rgb.height, plane.line_size,
                           QImage.Format.Format_RGB888).copy()
            self.key = track, tick, width
            self.result = Picture(image, track.offset + tick * track.base)
        return self.result


class DecodeQueue:
    CAPACITY = 10

    def __init__(self, timeline, width):
        self.timeline, self.width = timeline, max(320, width)
        self.cv, self.ready = Condition(), deque()
        self.generation, self.target, self.stopped = 0, F(0), False
        self.failure = None
        self.thread = Thread(target=self._run, name='Watch decoder', daemon=True)
        self.thread.start()

    def seek(self, media):
        with self.cv:
            self.generation += 1
            self.target = F(media)
            self.ready.clear()
            self.failure = None
            self.cv.notify()

    def take(self):
        with self.cv:
            if self.failure:
                raise ValueError(self.failure)
            item = self.ready.popleft() if self.ready else None
            self.cv.notify()
            return item

    def close(self):
        with self.cv:
            self.stopped = True
            self.ready.clear()
            self.cv.notify()
        self.thread.join()

    def _run(self):
        gen, pos = -1, F(0)
        viewers = {c: DisplayCursor() for c in CAMERAS}
        sound = AudioCursor()
        broken = {}
        with ThreadPoolExecutor(max_workers=6, thread_name_prefix='Camera') as pool:
            try:
                while True:
                    with self.cv:
                        self.cv.wait_for(lambda: self.stopped or gen != self.generation or
                                         (pos < self.timeline.duration and len(self.ready) < self.CAPACITY))
                        if self.stopped:
                            return
                        reset = gen != self.generation
                        if reset:
                            gen, pos = self.generation, self.target
                    if reset:
                        for cam in CAMERAS:
                            viewers[cam].close()
                            viewers[cam] = DisplayCursor()
                        sound.close()
                        broken.clear()
                    if pos >= self.timeline.duration:
                        continue
                    seg, wall, samples, until = self.timeline.samples(pos)
                    until = min(until, pos + F(1, 10))
                    tiles, work = {}, {}
                    for cam, track in seg.active.items():
                        if track.error or track in broken:
                            tiles[cam] = track.error or broken[track]
                        else:
                            width = round(self.width * track.width / self.timeline.layout.width)
                            work[cam] = pool.submit(viewers[cam].picture, track, samples[cam][1], max(2, width))
                    for cam, fut in work.items():
                        try:
                            tiles[cam] = fut.result()
                        except MEDIA_ERRORS as exc:
                            tiles[cam] = broken[seg.active[cam]] = str(exc)
                    front = seg.active.get('front')
                    audio_error = ''
                    try:
                        count = round(until * RATE) - round(pos * RATE)
                        pcm = sound.read(front, wall - front.offset if front else 0, count)
                    except MEDIA_ERRORS as exc:
                        audio_error, pcm = str(exc), bytes(count * 4)
                    with self.cv:
                        if gen == self.generation and not self.stopped:
                            self.ready.append(FrameSet(pos, until, wall, tiles, pcm, audio_error))
                    pos = until
            except MEDIA_ERRORS as exc:
                with self.cv:
                    self.failure = str(exc)
            finally:
                for viewer in viewers.values():
                    viewer.close()
                sound.close()


class Transport:
    """Audio device time when audible, monotonic time otherwise. Buffer as a group."""

    def __init__(self, timeline, width, now=monotonic):
        self.timeline, self.now = timeline, now
        self.decoder = DecodeQueue(timeline, width)
        self.frames = deque()
        self.current = None
        self.playing = self.running = self.muted = False
        self.position = self.anchor = F(0)
        self.warning = ''
        self.device = self.sink = None
        if any(t.audio for t in timeline.tracks):
            fmt = QAudioFormat()
            fmt.setSampleRate(RATE)
            fmt.setChannelCount(2)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            output = QMediaDevices.defaultAudioOutput()
            if not output.isNull() and output.isFormatSupported(fmt):
                self.sink = QAudioSink(output, fmt)
                self.sink.setBufferSize(RATE * 4 // 8)
            else:
                self.warning = 'No compatible audio output. Playing video only.'

    def _stop_clock(self):
        self.running = False
        if self.device is not None:
            self.sink.reset()
            self.device = None

    def close(self):
        self._stop_clock()
        self.decoder.close()

    def seek(self, media):
        self._stop_clock()
        self.position = max(F(0), min(F(media), self.timeline.duration))
        if self.position == self.timeline.duration:
            self.playing = False
        self.current = None
        self.frames.clear()
        self.decoder.seek(self.position)

    def toggle(self):
        if self.position == self.timeline.duration:
            self.seek(0)
        self.playing = not self.playing
        if not self.playing:
            self.seek(self.position)

    def mute(self, value):
        self.muted = value
        self.seek(self.position)

    def _start_clock(self):
        self.anchor, self.started = self.position, self.now()
        self.sent = round(self.anchor * RATE)
        self.running = True
        if self.sink and not self.muted:
            self.device = self.sink.start()
            if self.device is None:
                self.warning = 'Could not open the sound device. Playing video only.'

    def _feed_sound(self):
        if self.device is None:
            return
        if self.sink.error() not in (QAudio.Error.NoError, QAudio.Error.UnderrunError):
            self.warning = 'Sound device disconnected. Playing video only.'
            self._stop_clock()
            self.sink = None
            return
        free = self.sink.bytesFree() // 4
        for frame in (self.current, *self.frames):
            if not frame or not free:
                continue
            a, b = round(frame.media * RATE), round(frame.until * RATE)
            if not a <= self.sent < b:
                continue
            start = (self.sent - a) * 4
            data = frame.pcm[start:start + free * 4]
            n = self.device.write(data)
            if n < 0:
                raise ValueError('Audio output failed. Mute or reconnect the sound device.')
            self.sent += n // 4
            free -= n // 4

    def tick(self):
        while len(self.frames) < DecodeQueue.CAPACITY:
            new = self.decoder.take()
            if new is None:
                break
            self.frames.append(new)
        if self.current is None and self.frames:
            self.current = self.frames.popleft()
        if not self.current or not self.playing:
            return self.current
        if not self.running:
            if len(self.frames) < 3 and (not self.frames or self.frames[-1].until < self.timeline.duration
                                        ) and self.current.until < self.timeline.duration:
                return self.current
            self._start_clock()
        self._feed_sound()
        if not self.running:
            return self.current
        elapsed = (F(self.sink.processedUSecs(), 1_000_000) if self.device is not None
                   else F(round((self.now() - self.started) * 1_000_000), 1_000_000))
        wanted = self.anchor + max(F(0), elapsed)
        if self.device is not None and self.sink.state() == QAudio.State.IdleState:
            tail = self.frames[-1] if self.frames else self.current
            # The PCM clock has whole samples; a VFR boundary can fall between
            # two of them. Do not deadlock at the end of a drained device buffer.
            if self.sent == round(tail.until * RATE) and abs(wanted-tail.until) < F(2, RATE):
                wanted = tail.until
        while self.frames and self.frames[0].media <= wanted:
            self.current = self.frames.popleft()
        if wanted >= self.current.until:
            end = self.current.until
            self._stop_clock()
            self.position, self.current = end, None
            if end >= self.timeline.duration:
                self.playing = False
        else:
            self.position = wanted
        return self.current
