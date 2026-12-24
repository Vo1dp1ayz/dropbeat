"""Dropbeat's own music player: decodes songs with ffmpeg, levels their volume, runs them through the equalizer,
crossfades between songs, and passes the result through a limiter on its way to the speakers.
It behaves like Qt's QMediaPlayer (same calls and signals), which can't change the sound."""
import shutil
import subprocess
import threading
from pathlib import Path

import numpy as np
from mutagen.mp3 import MP3
from PySide6.QtCore import QIODevice, QObject, QTimer, QUrl, Signal
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices, QMediaPlayer

from . import loudness
from .eq import Equalizer, Limiter

RATE = 44100
FRAME_BYTES = 2 * 4  # stereo, 32-bit float


class _Track:
    """One song being decoded into memory (decoding is much faster than playing, so it stays ahead)."""

    def __init__(self, path: str, tag=None, leveling: bool = True):
        self.path, self.tag = path, tag
        try:
            seconds = MP3(path).info.length
        except Exception:
            seconds = 600
        self.duration_ms = int(seconds * 1000)
        self.data = np.zeros((int((seconds + 5) * RATE), 2), np.float32)
        self.decoded = 0
        self.done = False
        self.pos = 0  # next frame to play
        lufs = loudness.cached(Path(path))
        self.measured = lufs is not None
        self.gain = 10 ** (loudness.gain_db(lufs) / 20) if leveling else 1.0
        self._g = self.gain  # the gain actually used right now; glides toward self.gain
        self._leveling = leveling
        self.proc = None
        self._lock = threading.Lock()
        threading.Thread(target=self._decode, daemon=True).start()

    def _decode(self):
        ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        proc = subprocess.Popen([ffmpeg, "-v", "error", "-i", self.path, "-f", "f32le", "-ac", "2", "-ar", str(RATE), "-"],
                                stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.proc = proc
        leftover = b""
        while True:
            block = proc.stdout.read(RATE * FRAME_BYTES // 4)
            if not block or self.proc is None:
                break
            block = leftover + block
            usable = len(block) - len(block) % FRAME_BYTES
            leftover = block[usable:]
            frames = np.frombuffer(block[:usable], np.float32).reshape(-1, 2)
            with self._lock:
                end = self.decoded + len(frames)
                if end > len(self.data):
                    grown = np.zeros((max(end, len(self.data) * 2), 2), np.float32)
                    grown[:self.decoded] = self.data[:self.decoded]
                    self.data = grown
                self.data[self.decoded:end] = frames
                self.decoded = end
        proc.wait()
        if self.proc is None:
            return
        self.done = True
        if not self.measured:
            # first time this song plays: measure it now and save it, so leveling knows it from now on
            lufs = loudness.measure(self.data[:self.decoded:2], RATE // 2)
            if lufs is not None:
                loudness.remember(Path(self.path), lufs)
                self.measured = True
                if self._leveling:
                    self.gain = 10 ** (loudness.gain_db(lufs) / 20)

    def remaining(self) -> int:
        return (self.decoded if self.done else len(self.data)) - self.pos

    def take(self, n: int) -> np.ndarray:
        """Up to n frames from the current spot, with this song's leveling applied."""
        start = self.pos
        n = max(0, min(n, self.decoded - start))
        self.pos = start + n
        chunk = self.data[start:start + n]
        if self._g != self.gain and n:
            # glide to a new gain over about half a second instead of jumping
            step = (self.gain - self._g) * min(1.0, n / (RATE * 0.5))
            ramp = np.linspace(self._g, self._g + step, n, dtype=np.float32)
            self._g = self.gain if abs(self.gain - (self._g + step)) < 1e-4 else self._g + step
            return chunk * ramp[:, None]
        return chunk * self._g if self._g != 1.0 else chunk

    def close(self):
        proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            proc.kill()


class _Feed(QIODevice):
    """What the speakers read from."""

    def __init__(self, player: "EqPlayer"):
        super().__init__()
        self.player = player

    def isSequential(self):
        return True

    def bytesAvailable(self):
        return 1 << 20

    def readData(self, maxlen):
        return self.player._read(maxlen // FRAME_BYTES)

    def writeData(self, data):
        return -1


class EqPlayer(QObject):
    positionChanged = Signal(int)
    durationChanged = Signal(int)
    playbackStateChanged = Signal(object)
    mediaStatusChanged = Signal(object)
    aboutToFinish = Signal()        # a few seconds before a crossfade could start: time to queue the next song
    advanced = Signal(object)       # a crossfade finished and the queued song is now the current one (its tag)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.eq = Equalizer(RATE)
        self.limiter = Limiter(RATE, threshold_db=-0.5)
        self.leveling = True
        self.crossfade_s = 0
        fmt = QAudioFormat()
        fmt.setSampleRate(RATE)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.Float)
        self.sink = QAudioSink(QMediaDevices.defaultAudioOutput(), fmt, self)
        self.sink.setBufferSize(RATE * FRAME_BYTES // 5)  # 0.2 s: equalizer changes are heard quickly
        self.sink.stateChanged.connect(self._sink_state)
        self.feed = _Feed(self)
        self.feed.open(QIODevice.ReadOnly)
        self._volume = 0.8
        self._source = QUrl()
        self._state = QMediaPlayer.StoppedState
        self.cur: _Track | None = None
        self.next: _Track | None = None
        self._fade_len = 0
        self._emitted = 0       # frames handed to the speakers since the sink started
        self._origin = 0        # value of _emitted at the current song's frame 0
        self._asked_next = False
        self._ended_sent = False
        self._tick = QTimer(self)
        self._tick.setInterval(200)
        self._tick.timeout.connect(self._on_tick)

    # ----- QMediaPlayer-like calls -----

    def source(self) -> QUrl:
        return self._source

    def setSource(self, url: QUrl):
        self._stop_sink()
        for t in (self.cur, self.next):
            if t:
                t.close()
        self.cur = self.next = None
        self._source = url
        self._asked_next = self._ended_sent = False
        self.eq.reset()
        self.limiter.reset()
        self._set_state(QMediaPlayer.StoppedState)
        if url.isEmpty():
            self.durationChanged.emit(0)
            return
        self.cur = _Track(url.toLocalFile(), leveling=self.leveling)
        self.durationChanged.emit(self.cur.duration_ms)

    def play(self):
        if not self.cur:
            return
        if self._state == QMediaPlayer.PausedState:
            self.sink.resume()
        elif self._state == QMediaPlayer.StoppedState:
            if self.cur.done and self.cur.remaining() <= 0:
                self.cur.pos = 0
            self._start_sink()
        self._sink_volume()
        self._ended_sent = False
        self._set_state(QMediaPlayer.PlayingState)
        self._tick.start()

    def pause(self):
        if self._state == QMediaPlayer.PlayingState:
            self.sink.suspend()
            self._set_state(QMediaPlayer.PausedState)

    def stop(self):
        self._stop_sink()
        if self.cur:
            self.cur.pos = 0
        self._drop_next()
        self._set_state(QMediaPlayer.StoppedState)
        self.positionChanged.emit(0)

    def playbackState(self):
        return self._state

    def duration(self) -> int:
        return self.cur.duration_ms if self.cur else 0

    def position(self) -> int:
        if not self.cur:
            return 0
        if self._state in (QMediaPlayer.PlayingState, QMediaPlayer.PausedState):
            played = self.sink.processedUSecs() * RATE // 1_000_000 - self._origin
            frame = max(0, min(played, self.cur.pos))
        else:
            frame = self.cur.pos
        return int(frame * 1000 // RATE)

    def setPosition(self, ms: int):
        if not self.cur:
            return
        self.cur.pos = max(0, int(ms * RATE / 1000))
        self._drop_next()
        self.eq.reset()
        self.limiter.reset()
        self._ended_sent = False
        if self._state == QMediaPlayer.PlayingState:
            self._start_sink()
        elif self._state == QMediaPlayer.PausedState:
            self._start_sink()   # get ready at the new spot, but stay paused
            self.sink.suspend()
        self.positionChanged.emit(int(self.cur.pos * 1000 // RATE))

    def setVolume(self, volume: float):
        self._volume = max(0.0, min(1.0, volume))
        self._sink_volume()

    def volume(self) -> float:
        return self._volume

    # ----- equalizer, leveling, crossfade -----

    def set_eq(self, enabled: bool, gains: list[float]):
        self.eq.enabled = enabled
        self.eq.set_gains(gains)

    def set_leveling(self, on: bool):
        self.leveling = on
        for t in (self.cur, self.next):
            if t:
                lufs = loudness.cached(Path(t.path))
                t._leveling = on
                t.gain = 10 ** (loudness.gain_db(lufs) / 20) if on else 1.0

    def queue_next(self, path: str, tag=None):
        """The song to crossfade into when this one ends."""
        self._drop_next()
        self.next = _Track(path, tag, leveling=self.leveling)

    def forget_next(self, paths: set[str]):
        """Don't crossfade into the queued song if it's one of these (they were deleted)."""
        if self.next and self.next.path in paths:
            self._drop_next()

    # ----- inside -----

    def _drop_next(self):
        if self.next:
            self.next.close()
        self.next = None
        self._fade_len = 0
        self._asked_next = False

    def _sink_volume(self):
        # people hear volume on a curve, so the slider feels even from quiet to loud
        self.sink.setVolume(QAudio.convertVolume(self._volume, QAudio.LogarithmicVolumeScale,
                                                 QAudio.LinearVolumeScale))

    def _start_sink(self):
        self.sink.stop()
        self._emitted = 0
        self._origin = -self.cur.pos
        self.limiter.reset()
        self.sink.start(self.feed)

    def _stop_sink(self):
        self._tick.stop()
        self.sink.stop()

    def _set_state(self, state):
        if state != self._state:
            self._state = state
            self.playbackStateChanged.emit(state)

    def _read(self, frames: int) -> bytes:
        cur = self.cur
        if cur is None:
            return b""
        frames = max(1, frames)
        if cur.decoded - cur.pos <= 0 and not cur.done:
            out = np.zeros((min(frames, 1024), 2), np.float32)  # still decoding the start
            self._emitted += len(out)
            return out.tobytes()
        fade = int(self.crossfade_s * RATE)
        nxt = self.next
        rem = cur.remaining() if cur.done else None
        if nxt is not None and fade > 0 and rem is not None and rem <= fade and nxt.decoded > 0:
            # crossfade: the old song fades out while the new one fades in (equal-power curves)
            if self._fade_len == 0:
                self._fade_len = max(1, rem)
            n = min(frames, rem) if rem > 0 else 0
            a = cur.take(n)
            n = len(a)
            t = (self._fade_len - rem + np.arange(n)) / self._fade_len
            b = nxt.take(n)
            if len(b) < n:
                b = np.concatenate([b, np.zeros((n - len(b), 2), np.float32)])
            if nxt.pos == len(b) and n:  # the new song's first frames are going out now
                self._next_origin = self._emitted
            mix = a * np.cos(t * np.pi / 2)[:, None] + b * np.sin(t * np.pi / 2)[:, None]
            if cur.remaining() <= 0:
                # the old song is finished: the new one takes over
                cur.close()
                self.cur, self.next = nxt, None
                self._origin = getattr(self, "_next_origin", self._emitted)
                self._fade_len = 0
                self._asked_next = False
                self._source = QUrl.fromLocalFile(nxt.path)
                self.advanced.emit(nxt.tag)
                self.durationChanged.emit(nxt.duration_ms)
            chunk = mix if n else np.zeros((0, 2), np.float32)
            if not len(chunk):
                return self._read(frames)
        else:
            chunk = cur.take(frames)
            if not len(chunk):
                return b""  # end of the song
        out = self.limiter.process(self.eq.process(np.asarray(chunk, np.float32)))
        self._emitted += len(out)
        return np.clip(out, -1.0, 1.0).tobytes()

    def _sink_state(self, state):
        cur = self.cur
        if state == QAudio.IdleState and cur and cur.done and cur.remaining() <= 0 and not self._ended_sent:
            self._ended_sent = True
            self._stop_sink()
            self._set_state(QMediaPlayer.StoppedState)
            self.mediaStatusChanged.emit(QMediaPlayer.EndOfMedia)

    def _on_tick(self):
        self.positionChanged.emit(self.position())
        cur = self.cur
        if (self.crossfade_s and cur and cur.done and not self._asked_next and self.next is None
                and cur.remaining() <= (self.crossfade_s + 4) * RATE):
            self._asked_next = True
            self.aboutToFinish.emit()
