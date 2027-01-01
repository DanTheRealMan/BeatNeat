"""Make and prove a copy of a song without its first or last seconds (0.9.1).

:func:`plan_trim` reads a file and says exactly what a cut would do, or refuses it with a plain
reason; nothing is written and nothing is decoded. :func:`write_trimmed` writes the new file beside
it and proves it:

* **MP3** (``audio/mp3_trim``): whole frames go, the kept frames stay byte for byte, the header
  hides the rest. Nothing is encoded again.
* **FLAC** (``audio/flac_trim``): cut to the sample and encoded again without loss.
* **WAV and AIFF** (``audio/pcm_trim``): the sample data is cut, every other chunk stays.
* The chapter marks move with the music (0.9.12).
* Every other format is refused: not supported yet.

**The proof.** The original is decoded once from its start to its end: it must decode without a
complaint and to the length the plan was made for. The new file is decoded too. Its samples must be
the original's kept samples: the very same for FLAC, WAV and AIFF, and for MP3 the same within a
decoder's own rounding (:data:`MP3_TOLERANCE`; ffmpeg gives identical samples). Then every tag and
picture is compared with the original's; only the planned changes may differ (``audio/trim_tags``).

A failed check removes the staged copy. The original is only read.
"""

from __future__ import annotations

import array
import hashlib
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any, Final, Literal

from mutagen.id3 import ID3UnsupportedVersionError

from beatneat.audio import flac_trim, mp3_trim, pcm_trim, tag_preservation, trim_tags
from beatneat.audio.chapters import read_chapters, require_chapters
from beatneat.audio.decoded_audio import (
    DecodedAudio,
    DecodeUnavailableError,
    SampleFormat,
    audio_complaints,
    decode_audio,
)
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.lossless_codec import CompletedRun, run_streaming
from beatneat.audio.mpeg_stream_continuity import stream_continuity
from beatneat.audio.song_sound import FLAC_DAMAGED
from beatneat.audio.trim_tags import MoveChapters, TagChange, TimedTagError
from beatneat.domain.audio_trim import TrimRequest
from beatneat.domain.chapters import CUT_UNREADABLE, Chapter, after_cut, cut_texts
from beatneat.media_reads import read_song_bytes

type TrimFormat = Literal["mp3", "flac", "wav", "aiff"]
TRIM_FORMATS: Final[dict[str, TrimFormat]] = {
    ".mp3": "mp3",
    ".flac": "flac",
    ".wav": "wav",
    ".wave": "wav",
    ".aif": "aiff",
    ".aiff": "aiff",
}
# The largest MP3 read into memory.
MAX_MP3_BYTES: Final = 512 * 1024 * 1024
# A trim that leaves less than this is a mistake.
MINIMUM_KEPT_SECONDS: Final = 1.0
# A decoder adds its samples in floating point; 2e-6 of full scale is 114 dB below it.
MP3_TOLERANCE: Final = 2e-6
_COMPARE_BYTES: Final = 1024 * 1024 * 1024


class AudioTrimError(ValueError):
    """The trim was refused or failed a check; the original is unchanged."""

    def __init__(self, message: str, *, code: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


@dataclass(frozen=True, slots=True)
class TrimPlan:
    """What the cut does to one file."""

    format: TrimFormat
    sample_rate: int
    channels: int
    kept_samples: int
    estimated_bytes: int
    method: dict[str, Any]
    tag_changes: tuple[TagChange, ...]
    notes: tuple[str, ...]
    keep_artist_list_version: bool = False
    # The chapter marks of the new file, and what the cut did to those of the song.
    chapters: tuple[Chapter, ...] = ()
    chapter_notes: tuple[str, ...] = ()

    @property
    def kept_seconds(self) -> float:
        return self.kept_samples / self.sample_rate

    @property
    def kept_milliseconds(self) -> int:
        return round(self.kept_seconds * 1000)

    def document(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "kept_samples": self.kept_samples,
            "estimated_bytes": self.estimated_bytes,
            "cut": dict(self.method),
            "tag_changes": [change.document() for change in self.tag_changes],
            **({"keep_artist_list_version": True} if self.keep_artist_list_version else {}),
            "notes": [*self.notes, *self.chapter_notes],
        }


@dataclass(frozen=True, slots=True)
class _Source:
    """What the format's own reader found."""

    sample_rate: int
    channels: int
    total_samples: int
    sample_format: SampleFormat
    method: dict[str, Any]
    estimated_bytes: int
    mp3: tuple[bytes, mp3_trim.Mp3Stream, mp3_trim.Mp3Cut] | None = None
    flac: flac_trim.FlacSource | None = None
    pcm: pcm_trim.PcmSource | None = None
    extra_changes: tuple[TagChange, ...] = ()
    notes: tuple[str, ...] = ()


def plan_trim(
    path: Path, request: TrimRequest, *, keep_artist_list_version: bool = False
) -> TrimPlan:
    """What the cut does to ``path``, or :class:`AudioTrimError` with the plain reason."""

    return _plan(path, request, keep_artist_list_version)[1]


def _plan(
    path: Path, request: TrimRequest, keep_artist_list_version: bool
) -> tuple[_Source, TrimPlan]:
    kind = TRIM_FORMATS.get(path.suffix.casefold())
    if kind is None:
        name = path.suffix.lstrip(".").upper() or "This kind of file"
        raise AudioTrimError(f"{name} is not supported yet.", code="unsupported_format")
    if request.kept_samples < MINIMUM_KEPT_SECONDS * request.sample_rate:
        raise AudioTrimError("Less than a second would be left.", code="too_short")
    seconds = request.kept_samples / request.sample_rate
    move = _move(request)
    try:
        source = _read(path, kind, request)
    except (mp3_trim.Mp3TrimError, flac_trim.FlacTrimError, pcm_trim.PcmTrimError) as error:
        raise AudioTrimError(str(error), code=error.code) from error
    try:
        before = tag_preservation.capture(path)
        tail = trim_tags.ape_snapshot(path) if kind == "mp3" else None
        items = before.items if tail is None else (*before.items, *tail.items)
        notes: tuple[str, ...] = ()
        for snapshot in (before,) if tail is None else (before, tail):
            notes += trim_tags.require_no_moved_times(
                snapshot, cuts_start=request.cuts_start, kept_seconds=seconds
            )
        changes = trim_tags.plan_changes(items, round(seconds * 1000), chapters=True)
        try:
            moved = move(read_chapters(path))
        except ValueError as error:
            raise AudioTrimError(CUT_UNREADABLE, code="chapters") from error
        trim_tags.rehearse(
            path,
            path.suffix.casefold(),
            changes,
            round(seconds * 1000),
            keep_artist_list_version=keep_artist_list_version,
            move=move,
        )
    except AudioTrimError:
        raise
    except TimedTagError as error:
        raise AudioTrimError(str(error), code=error.code) from error
    except OSError:
        raise
    except Exception as error:  # a tag reader's own error is this one file's refusal
        text = str(error).replace(repr(str(path)), "").strip(" :.")[:200]
        # The tag's version is a reason a person understands; the reader's other words are not.
        known = isinstance(error, ID3WriteError | ID3UnsupportedVersionError)
        said = known and "codec can't" not in text
        plain = text if said else ""
        raise AudioTrimError(
            "The file's tags cannot be read safely: "
            f"{plain or 'a part of them is damaged or of an unknown kind'}.",
            code="tags_unreadable",
            details={"tag_error": f"{type(error).__name__}: {text}"},
        ) from error
    return source, TrimPlan(
        format=kind,
        sample_rate=source.sample_rate,
        channels=source.channels,
        kept_samples=request.kept_samples,
        estimated_bytes=source.estimated_bytes,
        method=source.method,
        tag_changes=(*changes, *source.extra_changes),
        keep_artist_list_version=keep_artist_list_version,
        notes=tuple(dict.fromkeys((*notes, *source.notes))),
        chapters=moved.chapters,
        chapter_notes=tuple(cut_texts(moved)),
    )


def _move(request: TrimRequest) -> MoveChapters:
    """What the cut does to the chapter marks of the song."""

    rate = request.sample_rate
    return partial(
        after_cut,
        from_ms=request.keep_from * 1000 / rate,
        to_ms=request.keep_to * 1000 / rate,
        length_ms=request.total_samples * 1000 / rate,
    )


def _read(path: Path, kind: TrimFormat, request: TrimRequest) -> _Source:
    size = path.stat().st_size
    if kind == "mp3":
        source = _read_mp3(path, size, request)
    elif kind == "flac":
        flac = flac_trim.read_source(path)
        _require_length(request, flac.sample_rate, flac.total_samples)
        source = _Source(
            flac.sample_rate,
            flac.channels,
            flac.total_samples,
            flac.sample_format,
            {"method": "lossless_encode", "bits_per_sample": flac.bits_per_sample},
            max(1, size * request.kept_samples // flac.total_samples),
            flac=flac,
        )
    else:
        pcm = pcm_trim.read_source(path, kind)
        _require_length(request, pcm.sample_rate, pcm.total_samples)
        removed = (pcm.total_samples - request.kept_samples) * pcm.frame_bytes
        source = _Source(
            pcm.sample_rate,
            pcm.channels,
            pcm.total_samples,
            pcm.sample_format,
            {"method": "sample_data", "bits_per_sample": pcm.bits_per_sample},
            size - removed,
            pcm=pcm,
        )
    return source


def _read_mp3(path: Path, size: int, request: TrimRequest) -> _Source:
    if size > MAX_MP3_BYTES:
        raise AudioTrimError(
            f"The MP3 is larger than {MAX_MP3_BYTES // (1024 * 1024)} MB.", code="too_large"
        )
    data = read_song_bytes(path)
    stream = mp3_trim.read_stream(data)
    _require_length(request, stream.sample_rate, stream.total_samples)
    walked = stream_continuity(data)
    if walked is None or walked.breaks or walked.crc_wrong or walked.invalid_frames:
        raise AudioTrimError(
            "Parts of the recording are missing or garbled inside the file. Replace or repair it "
            "first, then trim.",
            code="damaged",
        )
    cut = mp3_trim.plan_cut(stream, request.keep_from, request.keep_to)
    kept = mp3_trim.kept_bytes(data, stream, cut)
    outside = len(data) - (stream.frames[-1].end - stream.layout.audio_start)
    changes: tuple[TagChange, ...] = ()
    if stream.lame is not None and any(stream.lame[11:19]):
        changes = (
            TagChange(
                "Loudness in the MP3 header",
                "removed",
                "The encoder measured it over the whole file.",
                (),
            ),
        )
    notes = []
    if cut.replaced_frames:
        notes.append(
            f"The first {cut.replaced_frames} frame(s) could not be played: their data was "
            "before the recording began. Silence takes their place."
        )
    return _Source(
        stream.sample_rate,
        stream.channels,
        stream.total_samples,
        "f32le",
        cut.document(),
        outside + len(kept) + 2_000 * (cut.lead_in_frames + 1),
        mp3=(data, stream, cut),
        extra_changes=changes,
        notes=tuple(notes),
    )


def _require_length(request: TrimRequest, sample_rate: int, total_samples: int) -> None:
    if (request.sample_rate, request.total_samples) != (sample_rate, total_samples):
        raise AudioTrimError(
            "The cut was planned for audio of another length or sample rate. Look for the cut "
            "again.",
            code="plan_mismatch",
            details={"sample_rate": sample_rate, "total_samples": total_samples},
        )


def write_trimmed(
    path: Path,
    staged: Path,
    request: TrimRequest,
    *,
    ffmpeg: str,
    compression_level: int = 8,
    is_cancelled: Callable[[], bool] | None = None,
    keep_artist_list_version: bool = False,
) -> dict[str, Any]:
    """Write the cut file to ``staged`` (which must not exist) and prove it (see the module)."""

    if staged.exists():
        raise AudioTrimError("The staging name is taken.", code="staging_exists")
    try:
        source, plan = _plan(path, request, keep_artist_list_version)
        reference = _decode(path, source, ffmpeg, request, is_cancelled)
        _require_clean_source(source, reference)
        _write(path, staged, source, request, plan, ffmpeg, compression_level, is_cancelled)
        result = _decode(staged, source, ffmpeg, None, is_cancelled)
        difference = _compare(path, staged, source, request, reference, result, ffmpeg)
        _require_tags_kept(path, staged, request, plan)
    except (mp3_trim.Mp3TrimError, flac_trim.FlacTrimError, pcm_trim.PcmTrimError) as error:
        staged.unlink(missing_ok=True)
        raise AudioTrimError(str(error), code=error.code) from error
    except DecodeUnavailableError as error:
        staged.unlink(missing_ok=True)
        raise AudioTrimError(str(error), code="decode_unavailable") from error
    except ID3WriteError as error:
        staged.unlink(missing_ok=True)
        raise AudioTrimError(str(error)[:300], code="tags_not_preserved") from error
    except BaseException:
        staged.unlink(missing_ok=True)  # the staged copy made here, never the original
        raise
    return {
        "plan": plan.document(),
        "decode_before": reference.audio.document(),
        "decode_after": result.audio.document(),
        "kept_sha256": reference.kept_sha256,
        "samples_identical": difference == 0.0,
        "largest_difference": difference,
        "tags_preserved": True,
        "fingerprint_duration_seconds": round(result.audio.seconds, 2),
    }


# -- writing -------------------------------------------------------------------------------------


def _write(
    path: Path,
    staged: Path,
    source: _Source,
    request: TrimRequest,
    plan: TrimPlan,
    ffmpeg: str,
    compression_level: int,
    is_cancelled: Callable[[], bool] | None,
) -> None:
    audio = None
    if source.mp3 is not None:
        data, stream, cut = source.mp3
        audio = mp3_trim.build_cut(data, stream, cut)
        layout = stream.layout
        with staged.open("xb") as handle:
            handle.write(data[: layout.audio_start] + audio + data[layout.audio_end :])
            handle.flush()
            os.fsync(handle.fileno())
    elif source.flac is not None:
        flac_trim.write_trimmed(
            path,
            staged,
            source.flac,
            request.keep_from,
            request.keep_to,
            ffmpeg=ffmpeg,
            compression_level=compression_level,
            is_cancelled=is_cancelled,
        )
    elif source.pcm is not None:
        pcm_trim.write_trimmed(
            path,
            staged,
            source.pcm,
            request.keep_from,
            request.keep_to,
            is_cancelled=is_cancelled,
        )
    trim_tags.apply_changes(
        staged,
        path.suffix.casefold(),
        plan.tag_changes,
        plan.kept_milliseconds,
        keep_artist_list_version=plan.keep_artist_list_version,
        move=_move(request),
    )
    if audio is not None:
        _require_frames(staged, audio)
    elif source.pcm is not None:
        _require_chunks(path, staged, source.pcm, request)


def _require_frames(staged: Path, audio: bytes) -> None:
    """The header frame, the lead-in frames and every kept frame, byte for byte, and nothing
    else between the tags."""

    stream = mp3_trim.read_stream(written := read_song_bytes(staged))
    layout = stream.layout
    if written[layout.audio_start : layout.audio_end] != audio:
        raise AudioTrimError(
            "The new file's frames are not the planned ones.", code="verification_failed"
        )
    walked = stream_continuity(written)
    if walked is None or walked.breaks or walked.state != "checked":
        raise AudioTrimError(
            "The new file's frames do not follow one another.", code="verification_failed"
        )


def _require_chunks(
    path: Path, staged: Path, source: pcm_trim.PcmSource, request: TrimRequest
) -> None:
    written = pcm_trim.read_source(staged, source.container)
    if written.total_samples != request.kept_samples or (
        pcm_trim.other_chunks(path, source.container)
        != pcm_trim.other_chunks(staged, source.container)
    ):
        raise AudioTrimError(
            "The new file's other chunks are not the original's.", code="verification_failed"
        )


def _require_tags_kept(path: Path, staged: Path, request: TrimRequest, plan: TrimPlan) -> None:
    suffix = path.suffix.casefold()
    try:
        require_chapters(staged, plan.chapters)
    except ValueError as error:
        raise AudioTrimError(str(error), code="tags_not_preserved") from error
    if suffix == ".flac":
        trim_tags.require_same_blocks(path, staged, plan.tag_changes, _move(request))
        return
    scope = trim_tags.scope_of(plan.tag_changes)
    after = tag_preservation.capture(staged, suffix)
    tag_preservation.require_preserved(
        tag_preservation.capture(path), after, scope, label="trimmed"
    )
    left = list(after.items)
    if suffix == ".mp3":
        tail = trim_tags.ape_snapshot(staged)
        tag_preservation.require_preserved(
            trim_tags.ape_snapshot(path), tail, scope, label="trimmed"
        )
        left += tail.items
        if tag_preservation.id3v1_trailer(path) != tag_preservation.id3v1_trailer(staged):
            raise AudioTrimError("The old ID3v1 tag changed.", code="tags_not_preserved")
    removed = {
        key for change in plan.tag_changes if change.action == "removed" for key in change.keys
    }
    if any(item.key in removed for item in left):
        raise AudioTrimError(
            "A value of the old audio is still in the new file.", code="tags_not_preserved"
        )


# -- the proof -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Decode:
    audio: DecodedAudio
    kept_sha256: str


def _decode(
    path: Path,
    source: _Source,
    ffmpeg: str,
    kept: TrimRequest | None,
    is_cancelled: Callable[[], bool] | None,
    collect: bytearray | None = None,
) -> _Decode:
    """Decode the whole file; the digest of the samples ``kept`` keeps (None: all)."""

    width = source.channels * {"s16le": 2, "s24le": 3, "s32le": 4, "f32le": 4}[source.sample_format]
    start = 0 if kept is None else kept.keep_from * width
    stop = None if kept is None else kept.keep_to * width
    digest = hashlib.sha256()
    position = 0

    def taking(
        command: Sequence[str],
        *,
        timeout: float,
        on_stdout: Callable[[bytes], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> CompletedRun:
        def consume(chunk: bytes) -> None:
            nonlocal position
            last = len(chunk) if stop is None else max(0, stop - position)
            piece = chunk[max(0, start - position) : last]
            digest.update(piece)
            if collect is not None:
                collect.extend(piece)
            position += len(chunk)
            if on_stdout is not None:
                on_stdout(chunk)

        done = run_streaming(command, timeout=timeout, on_stdout=consume, is_cancelled=is_cancelled)
        return replace(done, stderr=audio_complaints(done.stderr))

    audio = decode_audio(
        path,
        ffmpeg=ffmpeg,
        sample_format=source.sample_format,
        channels=source.channels,
        sample_rate=source.sample_rate,
        local_audio_only=True,
        is_cancelled=is_cancelled,
        runner=taking,
    )
    return _Decode(audio, digest.hexdigest())


def _require_clean_source(source: _Source, reference: _Decode) -> None:
    decoded = reference.audio
    details = {"decode_before": decoded.document()}
    if not decoded.clean:
        raise AudioTrimError(
            "The file does not decode without errors. Replace or repair it first, then trim.",
            code="damaged",
            details=details,
        )
    if decoded.sample_frames != source.total_samples:
        raise AudioTrimError(
            "The file decodes to another length than its header gives. Repair it first, then trim.",
            code="length_mismatch",
            details=details,
        )
    if source.flac is not None and source.flac.md5 not in {None, decoded.md5}:
        raise AudioTrimError(
            FLAC_DAMAGED,
            code="damaged",
            details=details,
        )


def _compare(
    path: Path,
    staged: Path,
    source: _Source,
    request: TrimRequest,
    reference: _Decode,
    result: _Decode,
    ffmpeg: str,
) -> float:
    """The largest difference between the kept samples and the new file's (0: identical)."""

    decoded = result.audio
    details = {"decode_after": decoded.document(), "expected_samples": request.kept_samples}
    if not decoded.clean or decoded.sample_frames != request.kept_samples:
        raise AudioTrimError(
            "The new file does not decode cleanly to the planned length.",
            code="verification_failed",
            details=details,
        )
    if result.kept_sha256 == reference.kept_sha256:
        return 0.0
    if source.mp3 is not None and decoded.byte_count <= _COMPARE_BYTES:
        before, after = bytearray(), bytearray()
        _decode(path, source, ffmpeg, request, None, before)
        _decode(staged, source, ffmpeg, None, None, after)
        difference = _largest_difference(before, after)
        if difference <= MP3_TOLERANCE:
            return difference
        details["largest_difference"] = difference
    raise AudioTrimError(
        "The new file does not play exactly the kept part of the original.",
        code="samples_differ",
        details=details,
    )


def _largest_difference(before: bytearray, after: bytearray) -> float:
    first, second = array.array("f"), array.array("f")
    first.frombytes(before)
    second.frombytes(after)
    if len(first) != len(second):
        return float("inf")
    return max((abs(a - b) for a, b in zip(first, second, strict=True)), default=0.0)


__all__ = [
    "MAX_MP3_BYTES",
    "MINIMUM_KEPT_SECONDS",
    "MP3_TOLERANCE",
    "TRIM_FORMATS",
    "AudioTrimError",
    "TrimFormat",
    "TrimPlan",
    "plan_trim",
    "write_trimmed",
]
