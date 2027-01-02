"""Cut a FLAC or WAV that holds a whole album into its songs, to the sample (0.9.13).

FLAC and WAV are lossless, so ffmpeg encodes exactly the samples ``[start, end)`` of the big file
again and nothing is lost. The cut is made by sample numbers and never by times. It starts reading
a little before the song, so a long album isn't decoded from its beginning for every song. If that
way in doesn't give the planned samples, the song is cut once more from the start of the file.

:class:`JoinedSongs` is the proof. It decodes every new file, one after the other, into one running
checksum. Only when that is the checksum of the big file's own samples do the songs, joined
together, hold exactly what the big file holds. A WAV's samples are read without ffmpeg; a FLAC is
decoded and has to agree with the checksum that it carries itself.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from beatneat.audio.decoded_audio import audio_complaints, decode_timeout
from beatneat.audio.flac_media import FlacStructureError, audit_flac_structure, read_flac_layout
from beatneat.audio.lossless_codec import (
    LosslessCodecCancelled,
    LosslessCodecError,
    PcmDigest,
    StreamingRunner,
    read_flac_streaminfo,
    run_streaming,
)
from beatneat.audio.pcm_trim import PcmSource, PcmTrimError, read_shape
from beatneat.media_reads import read_slot

SUPPORTED_BITS: Final = frozenset({16, 24})
SPLIT_SUFFIXES: Final = frozenset({".flac", ".wav", ".wave"})
JOINED_SAMPLES: Final = "joined_identical_pcm"
_BLOCK_SAMPLES: Final = 4_096
_READ_BYTES: Final = 1024 * 1024
# Where the reading starts before a song. One FLAC block has 65,535 samples at most.
_LEAD_SECONDS: Final = 2


class AlbumSplitError(ValueError):
    """The file can't be split safely. Nothing was changed."""


class PcmReader(Protocol):
    """What the checks need of ``FfmpegCodec``."""

    def pcm_digest(
        self,
        path: Path,
        *,
        sample_bits: int,
        is_cancelled: Callable[[], bool] | None = None,
        also: Callable[[bytes], None] | None = None,
    ) -> PcmDigest: ...


@dataclass(frozen=True, slots=True)
class AlbumAudio:
    """The shape of the big file's samples, from its own header."""

    sample_rate: int
    channels: int
    bits_per_sample: int
    total_samples: int
    # A FLAC's own checksum of its samples; None: it has none, or the file is a WAV.
    md5: str | None = None
    wav: PcmSource | None = None

    @property
    def frame_bytes(self) -> int:
        return self.channels * self.bits_per_sample // 8

    @property
    def seconds(self) -> float:
        return self.total_samples / self.sample_rate


def read_album_audio(path: Path) -> AlbumAudio:
    """The file's shape after its structure checks. Nothing is decoded and ffmpeg isn't needed."""

    wave = path.suffix.casefold() in {".wav", ".wave"}
    found = _wav(path) if wave else _flac(path)
    if found.bits_per_sample not in SUPPORTED_BITS:
        raise AlbumSplitError(
            f"BeatNeat can't split a file with {found.bits_per_sample} bits yet. 16 and 24 bits "
            "work."
        )
    if not found.total_samples:
        raise AlbumSplitError("The file doesn't say how long it is, so it can't be cut exactly.")
    return found


def _wav(path: Path) -> AlbumAudio:
    try:
        facts = read_shape(path, "wav")
    except PcmTrimError as error:
        raise AlbumSplitError(str(error)) from error
    return AlbumAudio(
        facts.sample_rate,
        facts.channels,
        facts.bits_per_sample,
        facts.total_samples,
        wav=facts,
    )


def _flac(path: Path) -> AlbumAudio:
    size = path.stat().st_size
    try:
        with path.open("rb") as stream:
            read_flac_layout(stream, size)
            stream.seek(0)
            audit = audit_flac_structure(stream, size)
        info = read_flac_streaminfo(path)
    except (FlacStructureError, LosslessCodecError) as error:
        raise AlbumSplitError(f"The FLAC can't be read: {error}") from error
    if audit.findings:
        raise AlbumSplitError(f"The file is damaged. {audit.findings[0].summary}")
    return AlbumAudio(
        info.sample_rate,
        info.channels,
        info.bits_per_sample,
        info.total_samples,
        md5=info.md5 if info.md5.strip("0") else None,
    )


def samples_checksum(
    path: Path,
    audio: AlbumAudio,
    codec: PcmReader,
    *,
    is_cancelled: Callable[[], bool] | None = None,
) -> str:
    """The checksum of all samples of the big file, read or decoded from its start to its end."""

    if audio.wav is not None:
        return _wav_checksum(path, audio.wav, is_cancelled)
    try:
        found = codec.pcm_digest(path, sample_bits=audio.bits_per_sample, is_cancelled=is_cancelled)
    except LosslessCodecCancelled:
        raise
    except LosslessCodecError as error:
        raise AlbumSplitError(f"The big file can't be decoded without errors: {error}") from error
    if found.byte_count != audio.total_samples * audio.frame_bytes:
        raise AlbumSplitError(
            "The file is damaged: it holds another number of samples than it says."
        )
    if audio.md5 is not None and found.md5 != audio.md5:
        raise AlbumSplitError(
            "The file is damaged: its audio doesn't agree with the checksum that it carries."
        )
    return found.md5


@read_slot()
def _wav_checksum(path: Path, facts: PcmSource, is_cancelled: Callable[[], bool] | None) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    left = facts.total_samples * facts.frame_bytes
    with path.open("rb") as stream:
        stream.seek(facts.samples_at)
        while left:
            if is_cancelled is not None and is_cancelled():
                raise LosslessCodecCancelled("The split was cancelled.")
            block = stream.read(min(left, _READ_BYTES))
            if not block:
                raise AlbumSplitError("The file ended while it was read.")
            digest.update(block)
            left -= len(block)
    return digest.hexdigest()


def cut_song(
    source: Path,
    stage: Path,
    audio: AlbumAudio,
    start: int,
    end: int,
    *,
    ffmpeg: str,
    compression_level: int,
    is_cancelled: Callable[[], bool] | None = None,
    runner: StreamingRunner = run_streaming,
) -> None:
    """Encode the samples ``[start, end)`` of ``source`` to ``stage``, which must not exist."""

    if not 0 <= start < end <= audio.total_samples:
        raise AlbumSplitError("The song lies outside the file.")
    if stage.exists():
        raise AlbumSplitError("The hidden name for the new file is taken.")
    lead = max(0, start // audio.sample_rate - _LEAD_SECONDS)
    for begin in dict.fromkeys((lead, 0)):
        problem = _encode(
            source,
            stage,
            audio,
            start,
            end,
            begin,
            ffmpeg=ffmpeg,
            compression_level=compression_level,
            is_cancelled=is_cancelled,
            runner=runner,
        )
        if problem is None:
            return
        if begin:  # only this function's own unfinished file is there
            with suppress(FileNotFoundError):
                stage.unlink()
    raise AlbumSplitError(problem or "ffmpeg could not cut the song.")


def _encode(
    source: Path,
    stage: Path,
    audio: AlbumAudio,
    start: int,
    end: int,
    begin: int,
    *,
    ffmpeg: str,
    compression_level: int,
    is_cancelled: Callable[[], bool] | None,
    runner: StreamingRunner,
) -> str | None:
    """Why the song could not be cut; None when the new file has the planned shape."""

    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-n",
        "-v",
        "error",
        "-xerror",
        *(("-noaccurate_seek", "-ss", str(begin)) if begin else ()),
        "-copyts",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-af",
        # A time stamp of FLAC and WAV audio is the number of a sample. FFmpeg 9.1 encodes the
        # blocks as they come out of the filter, and small ones make the file grow.
        f"asettb=1/{audio.sample_rate},atrim=start_pts={start}:end_pts={end},"
        f"asetpts=PTS-STARTPTS,asetnsamples=n={_BLOCK_SAMPLES}:p=0",
        "-fflags",
        "+bitexact",
        "-flags:a",
        "+bitexact",
        "-c:a",
        "flac",
        "-compression_level",
        str(compression_level),
        # The same size for the encoder. Without it FFmpeg 9.1 takes the first block for its size
        # and refuses a song of fewer than 16 samples.
        "-frame_size",
        str(_BLOCK_SAMPLES),
        "-bits_per_raw_sample",
        str(audio.bits_per_sample),
        "-f",
        "flac",
        str(stage),
    ]
    try:
        done = runner(
            command, timeout=2 * decode_timeout(source), on_stdout=None, is_cancelled=is_cancelled
        )
    except OSError as error:
        raise AlbumSplitError(f"ffmpeg could not start: {error}") from error
    if done.cancelled:
        raise LosslessCodecCancelled("The split was cancelled.")
    if done.timed_out:
        raise AlbumSplitError("ffmpeg did not finish within its time limit.")
    complaints = " ".join(audio_complaints(done.stderr).split())
    if done.returncode or complaints or not stage.is_file():
        return f"ffmpeg could not cut the song: {complaints[:300]}"
    try:
        info = read_flac_streaminfo(stage)
    except LosslessCodecError as error:
        return f"The new file can't be read: {error}"
    if (info.sample_rate, info.channels, info.bits_per_sample, info.total_samples) != (
        audio.sample_rate,
        audio.channels,
        audio.bits_per_sample,
        end - start,
    ):
        return "The new file doesn't have the planned length and format."
    return None


class JoinedSongs:
    """The samples of all new files, one after the other, as another reader decodes them."""

    def __init__(
        self,
        audio: AlbumAudio,
        codec: PcmReader,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> None:
        self._audio = audio
        self._codec = codec
        self._is_cancelled = is_cancelled
        self._digest = hashlib.md5(usedforsecurity=False)
        self.samples = 0

    def add(self, song: Path, *, start: int, end: int) -> str:
        """Decode the next song. Gives the SHA-256 of its samples."""

        if start != self.samples:
            raise AlbumSplitError("The songs have to be checked one after the other.")
        own = hashlib.sha256()

        def take(chunk: bytes) -> None:
            self._digest.update(chunk)
            own.update(chunk)

        found = self._codec.pcm_digest(
            song,
            sample_bits=self._audio.bits_per_sample,
            is_cancelled=self._is_cancelled,
            also=take,
        )
        if (
            found.byte_count != (end - start) * self._audio.frame_bytes
            or read_flac_streaminfo(song).md5 != found.md5
        ):
            raise AlbumSplitError("The new file doesn't hold the planned samples.")
        self.samples = end
        return own.hexdigest()

    def require(self, checksum: str) -> None:
        """Refuse unless all songs, joined together, are exactly the samples of the big file."""

        if self.samples != self._audio.total_samples or self._digest.hexdigest() != checksum:
            raise AlbumSplitError(
                "The new songs, joined together, are not exactly the audio of the big file. "
                "Nothing was changed."
            )


__all__ = [
    "JOINED_SAMPLES",
    "SPLIT_SUFFIXES",
    "SUPPORTED_BITS",
    "AlbumAudio",
    "AlbumSplitError",
    "JoinedSongs",
    "cut_song",
    "read_album_audio",
    "samples_checksum",
]
