"""Aligned switches within the workshop's own short comparison WAV, on the player thread."""

from __future__ import annotations

import wave
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from beatneat.audio.playback import BackendSnapshot


class ComparisonStream:
    """A frame clock shared by the two stretches, including across small device reads."""

    def __init__(self, path: Path, *, width: int = 2) -> None:
        with wave.open(str(path), "rb") as song:
            self.rate = song.getframerate()
            self.channels = song.getnchannels()
            self.frames = song.getnframes()
            if (
                song.getsampwidth() != 3
                or self.channels not in (1, 2)
                or self.rate > 48000
                or self.frames > 4 * 31 * self.rate
            ):
                raise wave.Error
            self._pcm = song.readframes(self.frames)
            if len(self._pcm) != self.frames * self.channels * 3:
                raise wave.Error
        self.width = width
        self.position = 0
        self._fade = b""

    def seek(self, seconds: float) -> None:
        self.position = max(0, min(round(seconds * self.rate), self.frames))
        self._fade = b""

    def switch(self, by_seconds: float) -> None:
        """Blend five milliseconds from the very next frame still to be sent to the device."""
        target = self.position + round(by_seconds * self.rate)
        length = min(round(self.rate * 0.005), self.frames - self.position, self.frames - target)
        if length < 2 or target < 0:
            self.seek(target / self.rate)
            return
        old = self.read(length)
        self.position = target
        self._fade = b""
        new = bytearray(self.read(length))
        kind: Literal["h", "i"] = "h" if self.width == 2 else "i"
        left, right = memoryview(old).cast(kind), memoryview(new).cast(kind)
        for i, start in enumerate(left):
            fraction = (i // self.channels) / (length - 1)
            right[i] = round(start + fraction * (right[i] - start))
        self.position = target
        self._fade = bytes(new)

    def read(self, frames: int) -> bytes:
        end = min(self.frames, self.position + frames)
        first = self.position * self.channels * 3
        raw = self._pcm[first : end * self.channels * 3]
        self.position = end
        data = bytearray(len(raw) // 3 * self.width)
        # Prefer all 24 bits in a signed 32-bit sample. Some devices only take 16 bits.
        for byte in range(min(self.width, 3)):
            data[self.width - byte - 1 :: self.width] = raw[2 - byte :: 3]
        if self._fade:
            count = min(len(data), len(self._fade))
            data[:count], self._fade = self._fade[:count], self._fade[count:]
        return bytes(data)


class ComparisonOutput:
    """Push the aligned PCM into one sink. A relative switch never seeks a hardware player."""

    def __init__(self, path: Path) -> None:
        from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices

        device = QMediaDevices.defaultAudioOutput()
        self.stream = ComparisonStream(path, width=4)
        fmt = QAudioFormat()
        fmt.setSampleRate(self.stream.rate)
        fmt.setChannelCount(self.stream.channels)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int32)
        if not device.isFormatSupported(fmt):
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            self.stream.width = 2
        self._sink = QAudioSink(device, fmt)
        self._stride = fmt.bytesPerFrame()
        self._capacity = self._stride * self.stream.rate // 12
        self._sink.setBufferSize(self._capacity)
        self._out = self._sink.start()
        if self._out is None:
            raise wave.Error
        self._playing = False
        self._paused = False
        self._pending = b""

    def play(self) -> None:
        if self._paused:
            self._sink.resume()
        self._playing, self._paused = True, False
        self.pump()

    def pause(self) -> None:
        self._sink.suspend()
        self._playing, self._paused = False, True

    def pump(self) -> None:
        if not self._playing:
            return
        free = self._sink.bytesFree()
        room = min(free, self._capacity - (self._sink.bufferSize() - free))
        if room < self._stride:
            return
        if not self._pending:
            self._pending = self.stream.read(room // self._stride)
        if self._pending:
            sent = self._out.write(self._pending)
            if sent < 0:
                raise wave.Error
            self._pending = self._pending[sent:]

    def snapshot(self) -> BackendSnapshot:
        from beatneat.audio.playback import BackendSnapshot

        queued = self._sink.bufferSize() - self._sink.bytesFree() + len(self._pending)
        position = max(0, self.stream.position - queued / self._stride) / self.stream.rate
        duration = self.stream.frames / self.stream.rate
        if position >= duration:
            return BackendSnapshot("ended", duration, duration)
        return BackendSnapshot(
            "playing" if self._playing else "paused" if self._paused else "ready",
            position,
            duration,
        )

    def close(self) -> None:
        self._sink.stop()
