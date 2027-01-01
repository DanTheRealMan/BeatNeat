"""Read a song's own sound, without any filter, and refuse one that says itself that it is damaged.

A conversion is held against this (``audio/format_conversion_codec.py``). A FLAC holds the MD5 of
all its samples. When it is not there, the checksums of its frames count, and a WavPack has one for
each block: FFmpeg names a wrong one of those two only when it is asked to. ALAC, AIFF and the lossy
formats have none that proves the sound, so nothing is claimed. A WAV has none either, but its
samples are in the file as they are: they are read without FFmpeg.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Final

from beatneat.audio.decoded_audio import DecodedAudio, DecodeUnavailableError, decode_audio
from beatneat.audio.lossless_codec import StreamingRunner
from beatneat.audio.pcm_trim import PcmTrimError, read_source
from beatneat.audio.quality_analysis import flac_md5, read_header
from beatneat.media_reads import read_slot

FLAC_DAMAGED: Final = "The FLAC's audio does not match its own checksum: the file is damaged."
WAVPACK_DAMAGED: Final = "The WavPack's audio does not match its own checksum: the file is damaged."
_DEPTHS: Final = (8, 16, 24, 32)
# A WAV of 8 bits counts from 0 to 255, with silence at 128.
_SIGNED: Final = bytes(value ^ 0x80 for value in range(256))
_READ_BYTES: Final = 3 * 1024 * 1024


class SongDamagedError(RuntimeError):
    """The song fails a checksum of its own."""


def read_song(
    song: Path,
    *,
    ffmpeg: str,
    channels: int,
    sample_rate: int,
    runner: StreamingRunner,
    floats: bool = False,
    is_cancelled: Callable[[], bool] | None = None,
    listener: Callable[[bytes], None] | None = None,
) -> DecodedAudio:
    """The song in 32 bits, as :func:`decode_audio` gives it, with its samples unchanged.

    ``floats`` keeps what a lossy song holds above full scale.

    A decode with other complaints than a wrong checksum is no proof of damage: the caller judges
    ``clean``."""

    kind = song.suffix.casefold()
    if (
        kind == ".wav"
        and not floats
        and (read := _read_wav(song, channels, sample_rate, is_cancelled, listener))
    ):
        return read
    md5 = _FlacMd5(song) if kind == ".flac" else None
    checks_frames = kind == ".wv" or (md5 is not None and md5.stored is None)

    def feed(chunk: bytes) -> None:
        if md5 is not None and md5.stored is not None:
            md5.feed(chunk)
        if listener is not None:
            listener(chunk)

    decoded = decode_audio(
        song,
        ffmpeg=ffmpeg,
        sample_format="f32le" if floats else "s32le",
        channels=channels,
        sample_rate=sample_rate,
        local_audio_only=True,
        checks_frames=checks_frames,
        is_cancelled=is_cancelled,
        listener=feed,
        needs_md5=False,
        runner=runner,
    )
    if checks_frames and any("CRC error" in line for line in decoded.error_sample):
        raise SongDamagedError(FLAC_DAMAGED if kind == ".flac" else WAVPACK_DAMAGED)
    if md5 is not None and decoded.clean and md5.wrong:
        raise SongDamagedError(FLAC_DAMAGED)
    return decoded


class _FlacMd5:
    """The MD5 of the samples as the FLAC holds them, beside the one it has ``stored``."""

    def __init__(self, song: Path) -> None:
        self.stored = flac_md5(song)
        bits = read_header(song).bits_per_sample if self.stored is not None else None
        if bits not in _DEPTHS:
            self.stored = None
        self._size = (bits or 0) // 8
        self._rest = b""
        self._md5 = hashlib.md5(usedforsecurity=False)

    def feed(self, chunk: bytes) -> None:
        if self._rest:
            chunk = self._rest + chunk
        whole = len(chunk) - len(chunk) % 4
        self._rest, chunk = chunk[whole:], chunk[:whole]
        size = self._size
        samples = bytearray(whole // 4 * size)
        for byte in range(size):
            samples[byte::size] = chunk[4 - size + byte :: 4]
        self._md5.update(samples)

    @property
    def wrong(self) -> bool:
        return self.stored is not None and self._md5.hexdigest() != self.stored


@read_slot()
def _read_wav(
    song: Path,
    channels: int,
    sample_rate: int,
    is_cancelled: Callable[[], bool] | None,
    listener: Callable[[bytes], None] | None,
) -> DecodedAudio | None:
    """The samples straight from the file. None when it is no plain WAV: FFmpeg reads it then."""

    try:
        facts = read_source(song, "wav")
    except (OSError, PcmTrimError):
        return None
    if (
        facts.bits_per_sample not in _DEPTHS
        or (facts.channels, facts.sample_rate) != (channels, sample_rate)
        or not facts.total_samples
    ):
        return None
    size = facts.bits_per_sample // 8
    left, count = facts.total_samples * facts.frame_bytes, 0
    digest = hashlib.sha256()
    with song.open("rb") as stream:
        stream.seek(facts.samples_at)
        while left and (block := stream.read(min(left, _READ_BYTES))):
            if is_cancelled is not None and is_cancelled():
                raise DecodeUnavailableError("The decode was cancelled.")
            left -= len(block)
            if size == 1:
                block = block.translate(_SIGNED)
            wide = bytearray(len(block) // size * 4)
            for byte in range(size):
                wide[4 - size + byte :: 4] = block[byte::size]
            chunk = bytes(wide)
            digest.update(chunk)
            count += len(chunk)
            if listener is not None:
                listener(chunk)
    return DecodedAudio(
        sha256=digest.hexdigest(),
        md5="",
        byte_count=count,
        channels=channels,
        sample_bytes=4,
        sample_rate=sample_rate,
        error_lines=1 if left else 0,
        error_sample=(),
        returncode=0,
    )
