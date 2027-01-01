"""Bounded, read-only structural and technical media-integrity auditing."""

from __future__ import annotations

import json
import os
import stat
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO, Literal, Protocol

from beatneat.application.volume_reachability import unreachable_failure
from beatneat.audio.formats import (
    MP2,
    MP3,
    MP4,
    StructureAudit,
    media_backend,
    media_format_for_path,
)
from beatneat.audio.id3_reader import InspectionResult
from beatneat.audio.media import (
    MP4_MEDIA_SUFFIXES,
    ContentMismatch,
    content_mismatch,
    inspect_media,
    sniff_stream,
)
from beatneat.audio.mp4_samples import Mp4LayoutError, mp4_audio_samples_inside_media
from beatneat.audio.mp4_writer import mp4_media_payload_digest
from beatneat.audio.unreadable_audio import sniff_bytes
from beatneat.db.engine import SessionFactory
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.domain.audit_currency import AUDIT_VERSION as _AUDIT_VERSION
from beatneat.domain.audit_currency import audit_version_current as audit_version_current
from beatneat.domain.duration import (
    DURATION_MISMATCH_CODE,
    LEADING_FRAME_FINDING_CODE,
    duration_mismatch,
    header_duration_is_unreliable,
)
from beatneat.domain.unreadable_audio import FINDING_KINDS, finding_summary

# The audit versions and which saved verdicts today's audit stands behind (0.8.63: moved to
# ``domain/audit_currency``, shared by every reader of a saved verdict).
AUDIT_VERSION = _AUDIT_VERSION
DURATION_HEADER_CODE = "duration_header_wrong"


_PREFIX_LIMIT = 1_048_576
_SUFFIX_LIMIT = 262_144
# 0.7.90 (part B): the bytes read at the start (and after an ID3 tag) to tell the container.
_SNIFF_WINDOW = 64
_REPARSE_POINT_ATTRIBUTE = 0x400
# A leading frame is judged only in front of at least this many frames of the same stream, and
# against the average bitrate of at most the sampled limit of them (0.7.20).
_LEADING_FRAME_FOLLOWERS = 8
_LEADING_FRAME_SAMPLE = 1_000
# A VBR header in the first frame gives readers the real frame count, whatever its bitrate.
_VBR_HEADER_MARKERS = (b"Xing", b"Info", b"VBRI")
# 0.7.40: the MP4 box walk reads only box headers and the few bytes of each track's handler and
# first sample description, never media data, and stops after this many boxes or tracks.
_MP4_BOX_LIMIT = 2_048
_MP4_TRACK_LIMIT = 64
# Still pictures, as an enhanced podcast has them beside its chapters.
_MP4_PICTURES = frozenset({b"jpeg", b"png "})
_MP4_VIDEO_CODECS = {
    b"avc1": "H.264",
    b"avc3": "H.264",
    b"hvc1": "H.265/HEVC",
    b"hev1": "H.265/HEVC",
    b"mp4v": "MPEG-4 Visual",
    b"vp09": "VP9",
    b"av01": "AV1",
    b"s263": "H.263",
    b"jpeg": "Motion JPEG",
}

type AudioIntegritySeverity = Literal["attention", "fail"]
type AudioIntegrityState = Literal["pass", "attention", "fail"]
# 0.7.40: an MP4/M4A with a video track is a video renamed as audio (FrostWire's
# "..._H264_AAC_360p.m4a" rips); see the 0.7.40 entry in docs/changelog/0.1.0-0.7.69.md.
MP4_VIDEO_SEVERITY: AudioIntegritySeverity = "attention"
# MPEG audio layers an ID3-tagged stream may carry (0.7.41: the format registry decides; MP3 is
# Layer III only).
_LAYER_III: frozenset[int] = frozenset({3})


class CancellationSignal(Protocol):
    def is_cancelled(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class AudioIntegrityFinding:
    """One color-independent, non-path diagnostic observation."""

    code: str
    severity: AudioIntegritySeverity
    summary: str

    def __post_init__(self) -> None:
        if not self.code or len(self.code) > 64 or not self.code.replace("_", "").isalnum():
            raise ValueError("Audio-integrity finding code is invalid.")
        if self.severity not in {"attention", "fail"}:
            raise ValueError("Audio-integrity finding severity is invalid.")
        if not self.summary or len(self.summary) > 500:
            raise ValueError("Audio-integrity finding summary is invalid.")


@dataclass(frozen=True, slots=True)
class AudioIntegrityResult:
    """Current source-bound result for one inventory record."""

    inventory_record_id: int
    path: Path
    state: AudioIntegrityState
    summary: str
    findings: tuple[AudioIntegrityFinding, ...]
    checked_at: datetime
    structural_frames_confirmed: int
    bytes_read: int
    # 0.8.64: the audit judged the file through every read it needed (the bounded samples, and
    # the parser's tag and technical reads, without an I/O error) and the file stayed the same
    # throughout. A repair receipt releases a full copy of the original only then. Not saved.
    fully_judged: bool = False


@dataclass(frozen=True, slots=True)
class AudioIntegrityBatchResult:
    """Bounded batch outcome suitable for worker/UI transport."""

    results: tuple[AudioIntegrityResult, ...]
    stale_results: int
    cancelled: bool
    # 0.7.93: files whose storage location did not answer (a network
    # outage); nothing was recorded for them, so their earlier audit stands.
    unreachable_results: int = 0

    @property
    def passed(self) -> int:
        return sum(item.state == "pass" for item in self.results)

    @property
    def attention(self) -> int:
        return sum(item.state == "attention" for item in self.results)

    @property
    def failed(self) -> int:
        return sum(item.state == "fail" for item in self.results)


class AudioIntegrityAuditService:
    """Audit exact inventory snapshots without writing media or retaining audio bytes."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        inspector: Callable[[Path], InspectionResult] = inspect_media,
        expected_files: Mapping[int, tuple[int, int]] | None = None,
    ) -> None:
        """``expected_files`` (0.8.64): for a record, the device and file number of the file the
        caller proved (a repair receipt's audit). Another file at its name is not audited, and
        nothing is saved for it."""

        self._session_factory = session_factory
        self._inspector = inspector
        self._expected_files = dict(expected_files or {})

    def audit(
        self,
        records: Sequence[InventoryRecord],
        cancellation: CancellationSignal,
        *,
        started: Callable[[int, int, Path], None] | None = None,
        progress: Callable[[int, int, Path], None] | None = None,
    ) -> AudioIntegrityBatchResult:
        """Audit distinct snapshots and persist only still-current results."""

        if not records:
            raise ValueError("Choose at least one file.")
        if len({record.id for record in records}) != len(records):
            raise ValueError("Audio-integrity audit selections must be distinct.")
        results: list[AudioIntegrityResult] = []
        stale_results = 0
        unreachable_results = 0
        total = len(records)
        for index, record in enumerate(records, start=1):
            if cancellation.is_cancelled():
                break
            if started is not None:
                started(index, total, record.path)
            expected = self._expected_files.get(record.id)
            if expected is None:
                result = inspect_audio_integrity(record, inspector=self._inspector)
            else:
                result = inspect_audio_integrity(
                    record, inspector=self._inspector, expected_file=expected
                )
                if any(finding.code == "changed_during_audit" for finding in result.findings):
                    # 0.8.64: not the proven file, or it changed while it was read: not saved.
                    stale_results += 1
                    if progress is not None:
                        progress(index, total, record.path)
                    continue
            if any(finding.code == UNREACHABLE_CODE for finding in result.findings):
                # 0.7.93: a file read during a NAS outage is no failed
                # source; nothing is recorded and the next audit reads it again.
                unreachable_results += 1
                if progress is not None:
                    progress(index, total, record.path)
                continue
            if self.persist(record, result):
                results.append(result)
            else:
                stale_results += 1
            if progress is not None:
                progress(index, total, record.path)
        return AudioIntegrityBatchResult(
            results=tuple(results),
            stale_results=stale_results,
            cancelled=cancellation.is_cancelled(),
            unreachable_results=unreachable_results,
        )

    def persist(self, record: InventoryRecord, result: AudioIntegrityResult) -> bool:
        """Save one audit as today's verdict while the file is still the inventory's snapshot
        (False: it changed since, and nothing is saved). 0.8.63: shared with the "check these
        again" job (``automation/integrity_recheck_runs``)."""

        with self._session_factory() as session:
            saved = InventoryRepository(session).save_audio_integrity_if_current(
                inventory_record_id=record.id,
                expected_size_bytes=record.size_bytes,
                expected_modified_time_ns=record.modified_time_ns,
                state=result.state,
                summary=result.summary,
                findings_document=findings_document(result),
                audit_version=AUDIT_VERSION,
                checked_at=result.checked_at,
            )
            session.commit()
        return saved


def findings_document(result: AudioIntegrityResult) -> str:
    """The findings JSON an audit is saved with."""

    return json.dumps(
        [asdict(finding) for finding in result.findings],
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def judge_in_memory(
    record: InventoryRecord,
    *,
    inspector: Callable[[Path], InspectionResult] = inspect_media,
) -> tuple[str, str] | None:
    """0.8.63: today's verdict of one file, ``(state, findings JSON)``, judged from its bytes
    read-only and in memory: nothing is saved, so a preview or a plan that asks changes
    nothing. Used where a saved verdict is outdated (``domain/audit_currency``) and a decision
    needs today's. None when the audit could not judge the bytes (the file changed since the
    scan, was unavailable, its storage did not answer, or the audit failed): the caller then
    treats the verdict as unknown."""

    from beatneat.domain.source_damage import AUDIT_INCOMPLETE_FINDING_CODES

    try:
        result = inspect_audio_integrity(record, inspector=inspector)
    except Exception:  # an audit that cannot run leaves the verdict unknown
        return None
    if any(finding.code in AUDIT_INCOMPLETE_FINDING_CODES for finding in result.findings):
        return None
    return result.state, findings_document(result)


# 0.7.98 part B (example: hundreds of audio files of every extension were 0 bytes after a
# failed copy): the finding a 0-byte file gets, by the audit or at the scan.
ZERO_LENGTH_CODE = "zero_length"
ZERO_LENGTH_SUMMARY = (
    "The file has no bytes (zero length): its audio is lost. Restore it from a backup or another "
    "copy (see Review > Damaged sources). Use Verify a manifest to check a backup."
)


def _zero_length() -> AudioIntegrityFinding:
    return _finding(ZERO_LENGTH_CODE, "fail", ZERO_LENGTH_SUMMARY)


def zero_length_audit_document() -> tuple[str, str, str]:
    """The stored audit of a 0-byte file: (state, summary, findings JSON) at the current audit
    version (0.7.98 part B: a scan records it for every 0-byte Library file it sees)."""

    finding = _zero_length()
    document = json.dumps(
        [asdict(finding)], ensure_ascii=False, separators=(",", ":"), sort_keys=True
    )
    return "fail", "Fail · 1 audit finding", document


def inspect_audio_integrity(
    record: InventoryRecord,
    *,
    inspector: Callable[[Path], InspectionResult] = inspect_media,
    expected_file: tuple[int, int] | None = None,
) -> AudioIntegrityResult:
    """Inspect bounded file regions, parser evidence, and duration consistency.

    ``expected_file`` (0.8.64): the device and file number the caller proved. Another file at the
    name is reported as changed, unread (the open file and the name are then bound to it)."""

    checked_at = datetime.now(UTC)
    findings: list[AudioIntegrityFinding] = []
    frames_confirmed = 0
    bytes_read = 0
    leading_rates: tuple[int, float, int] | None = None
    mp4_layout: _Mp4Layout | None = None
    # 0.7.41: FLAC, Ogg Vorbis, APE and WMA have their own bounded structure check; MP3, MP2
    # and M4A/MP4 keep the checks below.
    media_format = media_format_for_path(record.path) or MP3
    # 0.7.90 (part B): an MP3/MP2 name over another container (MP4/AAC ...) is audited as the
    # container its bytes are (sniffed from the open file below) and reported (attention: its
    # audio is not damaged; its name is wrong and no writer writes it until it is renamed).
    sniff_content = bool(media_format.mpeg_layers)
    mismatch: ContentMismatch | None = None
    is_mp4 = record.path.suffix.casefold() in MP4_MEDIA_SUFFIXES
    audit_structure = (
        media_backend(media_format).audit_structure
        if media_format.backend_module is not None
        else None
    )
    layers = media_format.mpeg_layers or _LAYER_III
    structure: StructureAudit | None = None
    prefix = b""
    prefix_run: tuple[int, int] | None = None
    try:
        before = record.path.lstat()
    except OSError as exc:
        findings.append(
            _unreachable()
            if unreachable_failure(record.path, exc)
            else _finding("unavailable", "fail", "The file is unavailable for audit.")
        )
        return _result(record, checked_at, findings, frames_confirmed, bytes_read)
    if stat.S_ISLNK(before.st_mode) or bool(
        getattr(before, "st_file_attributes", 0) & _REPARSE_POINT_ATTRIBUTE
    ):
        findings.append(
            _finding("indirect_path", "fail", "Symbolic links and reparse points are not audited.")
        )
        return _result(record, checked_at, findings, frames_confirmed, bytes_read)
    if not stat.S_ISREG(before.st_mode):
        findings.append(_finding("not_regular", "fail", "The source is not a regular file."))
        return _result(record, checked_at, findings, frames_confirmed, bytes_read)
    if before.st_size != record.size_bytes or before.st_mtime_ns != record.modified_time_ns:
        findings.append(
            _finding(
                "stale_inventory",
                "fail",
                "The file changed since inventory; scan it again before relying on this audit.",
            )
        )
        return _result(record, checked_at, findings, frames_confirmed, bytes_read)
    if expected_file is not None and (before.st_dev, before.st_ino) != expected_file:
        findings.append(_changed_during_audit())
        return _result(record, checked_at, findings, frames_confirmed, bytes_read)
    if before.st_size == 0:
        # 0.7.98 part B: lost audio of every extension (``empty_file`` before).
        findings.append(_zero_length())
        return _result(record, checked_at, findings, frames_confirmed, bytes_read)

    try:
        with record.path.open("rb") as handle:
            if not _same_source_identity(before, os.fstat(handle.fileno())):
                findings.append(_changed_during_audit())
                return _result(record, checked_at, findings, frames_confirmed, bytes_read)
            if sniff_content:
                content, sniffed = sniff_stream(handle, window=_SNIFF_WINDOW)
                bytes_read += sniffed
                handle.seek(0)
                mismatch = content_mismatch(record.path, content=content) if content else None
            if mismatch is not None:
                findings.append(
                    _finding(
                        "extension_content_mismatch", "attention", mismatch.message(record.path)
                    )
                )
                if mismatch.readable_as is not None:
                    media_format = mismatch.readable_as
                    # 0.7.97 part B: Layer II under .mp3 is audited as MP2.
                    layers = media_format.mpeg_layers or layers
                    is_mp4 = media_format is MP4
                    audit_structure = (
                        media_backend(media_format).audit_structure
                        if media_format.backend_module is not None and not is_mp4
                        else None
                    )
            if is_mp4:
                prefix = _read_exact_window(handle, 0, min(before.st_size, _PREFIX_LIMIT))
                suffix_start = max(0, before.st_size - _SUFFIX_LIMIT)
                suffix = _read_exact_window(handle, suffix_start, before.st_size - suffix_start)
                bytes_read += len(prefix) + len(suffix)
                mp4_layout = _mp4_layout(handle, before.st_size)
                bytes_read += mp4_layout.bytes_read
            elif audit_structure is not None:
                structure = audit_structure(handle, before.st_size)
                bytes_read += structure.bytes_read
            else:
                prefix, suffix, sampled = _read_mpeg_samples(handle, before.st_size, findings)
                bytes_read += sampled
    except OSError as exc:
        findings.append(
            _unreachable()
            if unreachable_failure(record.path, exc)
            else _finding("read_failed", "fail", "The file could not be read completely.")
        )
        return _result(record, checked_at, findings, frames_confirmed, bytes_read)

    try:
        after = record.path.lstat()
    except OSError:
        after = None
    if not _same_source_identity(before, after):
        findings.append(_changed_during_audit())
        return _result(record, checked_at, findings, frames_confirmed, bytes_read)

    if is_mp4:
        try:
            mp4_media_payload_digest(record.path)
        except Exception:
            if _stale_mdat_size(record.path, mp4_layout):
                # 0.8.x (unreleased): the mdat header declares more than the file holds, but
                # every audio sample lies within the file: the audio is complete (audio taken
                # out of a video download keeps the video's mdat size). A note, not damage.
                findings.append(
                    _finding("mp4_media_size_stale", "attention", _stale_mdat_summary(mp4_layout))
                )
            else:
                findings.append(
                    _finding("mp4_structure_invalid", "fail", _mp4_structure_summary(mp4_layout))
                )
        video = _mp4_video_finding(mp4_layout)
        if video is not None:
            findings.append(video)
    elif structure is not None:
        findings.extend(
            _finding(item.code, item.severity, item.summary) for item in structure.findings
        )
        frames_confirmed += structure.frames_confirmed
    else:
        # 0.7.97 part B (ruling dj; Marty Stuart 104082): MPEG Layer II audio under
        # an .mp3 name (the sniff's 64 bytes cannot confirm a second Layer II frame), told from
        # the prefix already read: reported like any other content mismatch and audited as MP2
        # (Layer II or III).
        if (
            prefix
            and mismatch is None
            and media_format is MP3
            and _find_frame_run(prefix, 0, len(prefix), layers=layers) is None
            and _find_frame_run(prefix, 0, len(prefix), layers=MP2.mpeg_layers) is not None
        ):
            mismatch = content_mismatch(record.path, content="mpeg_layer_2")
            if mismatch is not None:
                findings.append(
                    _finding(
                        "extension_content_mismatch", "attention", mismatch.message(record.path)
                    )
                )
                layers = MP2.mpeg_layers
        if prefix:
            prefix_run = _find_frame_run(prefix, 0, len(prefix), layers=layers)
            if prefix_run is None:
                findings.append(
                    _finding(
                        "mpeg_header_missing",
                        "fail",
                        "No consecutive MPEG Layer III audio frames were found near the start.",
                    )
                )
            else:
                frames_confirmed += prefix_run[1]
                leading_rates = _leading_frame_bitrates(prefix, prefix_run[0], layers=layers)

        tail_end = len(suffix)
        if tail_end >= 128 and suffix[-128:-125] == b"TAG":
            tail_end -= 128
        tail_run = _find_frame_run(suffix, 0, tail_end, layers=layers)
        if tail_run is None:
            findings.append(
                _finding(
                    "tail_unconfirmed",
                    "attention",
                    "The bounded tail sample did not confirm consecutive MPEG audio frames.",
                )
            )
        else:
            frames_confirmed += tail_run[1]
            tail_problem = _walk_tail_frames(suffix, tail_run[0], tail_end, layers=layers)
            if tail_problem is not None:
                findings.append(tail_problem)

    # 0.8.x (unreleased; part Y, v9): copy-protected, all-zero and not-audio files, from the
    # bounded samples already read.
    findings.extend(
        _unreadable_sample_findings(record.path, prefix, suffix, findings)
        if (is_mp4 or (structure is None and mismatch is None))
        else _unreadable_structure_findings(findings)
    )
    inspection = inspector(record.path)
    header_problem = (
        _mpeg_header_problem(prefix, prefix_run, inspection.technical)
        if media_format is MP3
        and not is_mp4
        and structure is None
        and mismatch is None
        and inspection.status != "error"
        else None
    )
    try:
        final_identity = record.path.lstat()
    except OSError:
        final_identity = None
    if not _same_source_identity(before, final_identity):
        findings.append(_changed_during_audit())
        return _result(record, checked_at, findings, frames_confirmed, bytes_read)
    if inspection.status == "error":
        findings.append(
            _finding("parser_failed", "fail", "The audio parser could not validate this file.")
        )
    technical = inspection.technical
    if header_problem is not None:
        # 0.8.x (part D, v8): the header is wrong; the findings it causes are not damage.
        findings.append(_finding(DURATION_HEADER_CODE, "fail", header_problem))
    if header_problem is None and (
        technical.duration_seconds is None or technical.duration_seconds <= 0
    ):
        findings.append(
            _finding("duration_missing", "fail", "A positive audio duration could not be read.")
        )
    elif technical.duration_seconds is not None and 0 < technical.duration_seconds < 10:
        findings.append(
            _finding(
                "very_short_audio",
                "attention",
                f"Audio duration is only {technical.duration_seconds:.1f} seconds.",
            )
        )
    # 0.7.20: the length the frames after the first one imply, when the first frame's bitrate
    # makes the header (Mutagen) duration unreliable. See _leading_frame_bitrates.
    frame_implied_seconds: float | None = None
    leading_finding: AudioIntegrityFinding | None = None
    # 0.7.85: the reader counted the stream's frames (its header gave only an estimate).
    counted = getattr(technical, "header_duration_seconds", None) is not None
    if (
        leading_rates is not None
        and not counted
        and technical.duration_seconds is not None
        and technical.duration_seconds > 0
    ):
        first_kbps, average_kbps, sampled = leading_rates
        estimate = technical.duration_seconds * first_kbps / average_kbps
        if header_duration_is_unreliable(technical.duration_seconds, estimate):
            frame_implied_seconds = estimate
            leading_finding = _finding(
                LEADING_FRAME_FINDING_CODE,
                "attention",
                f"The first MPEG frame declares {first_kbps} kbps but the {sampled} frames "
                f"after it average {average_kbps:.0f} kbps; a duration read from the file "
                f"header is about {average_kbps / first_kbps:.1f} times the real length "
                f"(about {estimate:.1f} s).",
            )
    if technical.bitrate is None or technical.bitrate <= 0:
        # 0.7.58: the readers take the rate from the audio itself (sample bytes over playing
        # time) when a header field is 0, so a header without an average never fails a valid
        # stream; missing here means no audio data could be accounted for either.
        if header_problem is None:
            findings.append(
                _finding(
                    "bitrate_missing",
                    "fail",
                    "Audio bitrate is unavailable: neither the stream header nor the audio data "
                    "gives one.",
                )
            )
    elif leading_finding is not None and leading_rates is not None:
        # 0.7.21: the header reports the bogus first frame's bitrate ("32 kbps" in front of a
        # ~180 kbps stream), so quality is judged on the average of the frames after it.
        average_bitrate = leading_rates[1] * 1000
        if average_bitrate < 96_000:
            findings.append(
                _finding(
                    "low_bitrate",
                    "attention",
                    f"Bitrate is {average_bitrate / 1000:.0f} kbps (the average of the frames "
                    "after the first); review audio quality.",
                )
            )
    elif technical.bitrate < 96_000:
        findings.append(
            _finding(
                "low_bitrate",
                "attention",
                f"Bitrate is {technical.bitrate / 1000:.0f} kbps; review audio quality.",
            )
        )
    if technical.sample_rate is None or technical.sample_rate <= 0:
        findings.append(
            _finding("sample_rate_missing", "fail", "Audio sample rate is unavailable.")
        )
    elif technical.sample_rate not in media_format.typical_sample_rates and header_problem is None:
        findings.append(
            _finding(
                "unusual_sample_rate",
                "attention",
                f"Sample rate is {technical.sample_rate / 1000:.1f} kHz.",
            )
        )
    if technical.channels is None or not 1 <= technical.channels <= media_format.max_channels:
        findings.append(
            _finding(
                "channels_invalid", "fail", "A valid mono/stereo channel count is unavailable."
            )
        )
    if leading_finding is not None:
        findings.append(leading_finding)
    if (
        header_problem is None
        and technical.duration_seconds is not None
        and technical.duration_seconds > 0
        and record.fingerprint_duration_seconds is not None
        and record.fingerprint_duration_seconds > 0
    ):
        delta = abs(technical.duration_seconds - record.fingerprint_duration_seconds)
        ratio = delta / record.fingerprint_duration_seconds
        if counted and delta >= 10 and ratio >= 0.05:
            # 0.7.85: fpcalc reports the decoder's estimate for a stream without a frame count
            # (the header's kind of estimate: 643 s for a file that plays 220 s); the counted
            # length is the audio's. Not damage.
            findings.append(
                _finding(
                    "fingerprint_duration_estimate",
                    "attention",
                    f"The fingerprint tool reports {record.fingerprint_duration_seconds:.1f} s, an "
                    "estimate like the file header's "
                    f"{float(technical.header_duration_seconds or 0):.1f} s; the stream's frames "
                    f"count {technical.duration_seconds:.1f} s.",
                )
            )
        elif delta >= 10 and ratio >= 0.05:
            severity: AudioIntegritySeverity = (
                "fail" if delta >= 30 and ratio >= 0.15 else "attention"
            )
            summary = (
                f"Parsed and fingerprint durations differ by {delta:.1f} seconds ({ratio:.1%})."
            )
            if frame_implied_seconds is not None and not header_duration_is_unreliable(
                frame_implied_seconds, record.fingerprint_duration_seconds
            ):
                # 0.7.20: the first frame inflated (or shrank) only the header length; the
                # decoded length agrees with the frames after it. The audio is not damaged,
                # so the mismatch is Attention and Full Auto does not route the file to
                # source recovery. A mismatch the first frame does not explain stays Fail.
                severity = "attention"
                summary += (
                    " The first frame's bitrate explains it: the frames after it put the "
                    f"audio at about {frame_implied_seconds:.1f} s."
                )
            findings.append(_finding("fingerprint_duration_mismatch", severity, summary))
        if duration_mismatch(
            technical.duration_seconds,
            record.fingerprint_duration_seconds,
            header_estimate=getattr(technical, "header_duration_seconds", None),
        ) and (
            frame_implied_seconds is None
            or header_duration_is_unreliable(
                frame_implied_seconds, record.fingerprint_duration_seconds
            )
        ):
            # 0.7.92: the decoded audio runs far longer than the file's own
            # length (4:19 against 17:15): damaged, or several recordings joined behind one
            # song's header. Held for a listen (duration_mismatch_hold).
            findings.append(
                _finding(
                    DURATION_MISMATCH_CODE,
                    "fail",
                    f"The decoded audio runs {record.fingerprint_duration_seconds:.1f} s while the "
                    f"file's own length is {technical.duration_seconds:.1f} s: the file is damaged "
                    "or several recordings joined; listen to it before anything is written.",
                )
            )
    # 0.8.x (unreleased; part Y, v9): what the fingerprint service found when it failed.
    recorded = _recorded_failure_finding(record, findings)
    if recorded is not None:
        findings.append(recorded)
    return _result(
        record,
        checked_at,
        findings,
        frames_confirmed,
        bytes_read,
        # 0.8.64: the MPEG samples were read (an error returns early) and the parser says it
        # read everything it needed.
        fully_judged=inspection.reads_complete and not is_mp4 and structure is None,
    )


def _unreadable_sample_findings(
    path: Path, head: bytes, tail: bytes, findings: Sequence[AudioIntegrityFinding]
) -> list[AudioIntegrityFinding]:
    """0.8.x (unreleased; part Y): a fail finding when the samples show copy protection or no
    audio behind an MP3's tags. Frames whose audio bytes are all zero are judged by the
    fingerprint attempt (its decode), not by these samples alone: the audit only reports
    ``audio_all_zero`` once a fingerprint failure recorded it (``_recorded_failure_finding``)."""

    if not head:
        return []
    sniff = sniff_bytes(path, head, tail)
    if (
        sniff.kind is None
        or sniff.kind == "audio_all_zero"
        or any(item.code == sniff.kind for item in findings)
    ):
        return []
    return [_finding(sniff.kind, "fail", finding_summary(sniff.kind, None, sniff.detail))]


def _unreadable_structure_findings(
    findings: Sequence[AudioIntegrityFinding],
) -> list[AudioIntegrityFinding]:
    """0.8.x (unreleased; part Y): a WMA whose structure check found Windows Media DRM is
    copy-protected (fail): BeatNeat cannot read its audio."""

    if any(item.code == "asf_drm_protected" for item in findings) and not any(
        item.code == "drm_protected" for item in findings
    ):
        return [_finding("drm_protected", "fail", finding_summary("drm_protected"))]
    return []


def _recorded_failure_finding(
    record: InventoryRecord, findings: Sequence[AudioIntegrityFinding]
) -> AudioIntegrityFinding | None:
    """0.8.x (unreleased; part Y): the finding of the kind the fingerprint service recorded with
    this snapshot's failure (``fingerprint_failure_kind``), unless the samples found it too."""

    kind = getattr(record, "fingerprint_failure_kind", None)
    if kind not in FINDING_KINDS or any(item.code == kind for item in findings):
        return None
    share = getattr(record, "fingerprint_decoded_share", None)
    return _finding(str(kind), "fail", finding_summary(str(kind), share))


def _mpeg_header_problem(
    prefix: bytes, prefix_run: tuple[int, int] | None, technical: object
) -> str | None:
    """0.8.x (part D): what is wrong with an MP3's header whose frames run from the start, in
    plain words, or None.

    * a VBR (Xing/Info/VBRI) header without a frame count gives readers no length (0 s), and one
      without a byte count no bit rate;
    * the length a reader takes from the header (``header_duration_seconds``: an estimate the
      frame count replaced) is far from the frames' length;
    * the sample rate a reader takes is not the first frames' (bytes before the audio that look
      like a frame header).
    """

    from beatneat.audio.mpeg_duration import parse_frame_header, read_vbr_header

    if not prefix or prefix_run is None:
        return None
    first = parse_frame_header(prefix, prefix_run[0])
    if first is None or first.layer != 3:
        return None
    duration = getattr(technical, "duration_seconds", None)
    estimate = getattr(technical, "header_duration_seconds", None)
    bitrate = getattr(technical, "bitrate", None)
    rate = getattr(technical, "sample_rate", None)
    vbr = read_vbr_header(prefix[prefix_run[0] : prefix_run[0] + first.length], first)
    repair = (
        " The audio itself is complete: Repair duration header rewrites the header without "
        "changing it."
    )
    if vbr is not None and not vbr.frames and (duration is None or duration <= 0):
        return (
            f"The file's {vbr.kind} header has no frame count, so no playing time can be read."
            + repair
        )
    if vbr is not None and not vbr.bytes and (bitrate is None or bitrate <= 0):
        return (
            f"The file's {vbr.kind} header has no byte count, so no bit rate can be read." + repair
        )
    if (
        estimate is not None
        and duration is not None
        and duration > 0
        and header_duration_is_unreliable(estimate, duration)
    ):
        return (
            f"The file's header gives a playing time of {estimate:.1f} s; its frames play "
            f"{duration:.1f} s." + repair
        )
    if rate and rate != first.sample_rate:
        return (
            f"Readers take a sample rate of {rate / 1000:.1f} kHz from the start of the file; its "
            f"frames are {first.sample_rate / 1000:.1f} kHz." + repair
        )
    return None


def _result(
    record: InventoryRecord,
    checked_at: datetime,
    findings: Sequence[AudioIntegrityFinding],
    frames_confirmed: int,
    bytes_read: int,
    *,
    fully_judged: bool = False,
) -> AudioIntegrityResult:
    state: AudioIntegrityState = (
        "fail"
        if any(finding.severity == "fail" for finding in findings)
        else "attention"
        if findings
        else "pass"
    )
    summary = (
        "Pass · structural, parser, and technical checks found no anomaly"
        if state == "pass"
        else f"{state.title()} · {len(findings)} audit "
        f"{'finding' if len(findings) == 1 else 'findings'}"
    )
    return AudioIntegrityResult(
        inventory_record_id=record.id,
        path=record.path,
        state=state,
        summary=summary,
        findings=tuple(findings),
        checked_at=checked_at,
        structural_frames_confirmed=frames_confirmed,
        bytes_read=bytes_read,
        fully_judged=fully_judged,
    )


def _finding(code: str, severity: AudioIntegritySeverity, summary: str) -> AudioIntegrityFinding:
    return AudioIntegrityFinding(code=code, severity=severity, summary=summary)


# 0.7.93: the file's storage location did not answer.
UNREACHABLE_CODE = "unreachable"


def _unreachable() -> AudioIntegrityFinding:
    return _finding(
        UNREACHABLE_CODE,
        "fail",
        "The file's storage location did not answer (a network outage); nothing was recorded "
        "and the file is audited again when it answers.",
    )


def _changed_during_audit() -> AudioIntegrityFinding:
    return _finding("changed_during_audit", "fail", "The file changed while it was being audited.")


def _same_source_identity(before: os.stat_result, after: os.stat_result | None) -> bool:
    return bool(
        after is not None
        and after.st_size == before.st_size
        and after.st_mtime_ns == before.st_mtime_ns
        and after.st_dev == before.st_dev
        and after.st_ino == before.st_ino
        and stat.S_ISREG(after.st_mode)
        and not getattr(after, "st_file_attributes", 0) & _REPARSE_POINT_ATTRIBUTE
    )


def _read_exact_window(handle: BinaryIO, offset: int, count: int) -> bytes:
    handle.seek(offset)
    data = handle.read(count)
    if len(data) != count:
        raise OSError("Short bounded source read")
    return data


def _read_mpeg_samples(
    handle: BinaryIO, file_size: int, findings: list[AudioIntegrityFinding]
) -> tuple[bytes, bytes, int]:
    """Sample audio, not embedded artwork, with a fixed structural I/O ceiling.

    Validate the declared ID3 boundary before seeking; neither head nor tail may
    borrow frame-like bytes from the skipped tag. Parser/technical validation is
    still independent, and this is deliberately not a full audio decode.
    """

    header = _read_exact_window(handle, 0, min(10, file_size))
    bytes_read = len(header)
    audio_start = _id3v2_audio_start(header, file_size, findings)
    if audio_start is None:
        return b"", b"", bytes_read
    if header.startswith(b"ID3") and header[5] & 0x10:
        footer = _read_exact_window(handle, audio_start - 10, 10)
        bytes_read += len(footer)
        # ID3v2.4 section 3.4: footer mirrors the header except for its marker.
        if footer != b"3DI" + header[3:]:
            findings.append(
                _finding(
                    "id3_footer_invalid", "fail", "The ID3v2 footer does not match its header."
                )
            )
            return b"", b"", bytes_read
    prefix = _read_exact_window(handle, audio_start, min(file_size - audio_start, _PREFIX_LIMIT))
    bytes_read += len(prefix)
    suffix_start = max(audio_start, file_size - _SUFFIX_LIMIT)
    if file_size <= audio_start + len(prefix):
        suffix = prefix[suffix_start - audio_start :]
    else:
        suffix = _read_exact_window(handle, suffix_start, file_size - suffix_start)
        bytes_read += len(suffix)
    return prefix, suffix, bytes_read


def _id3v2_audio_start(
    prefix: bytes,
    file_size: int,
    findings: list[AudioIntegrityFinding],
) -> int | None:
    if not prefix.startswith(b"ID3"):
        return 0
    if len(prefix) < 10:
        findings.append(_finding("id3_header_truncated", "fail", "The ID3v2 header is truncated."))
        return None
    flag_mask = {2: 0xC0, 3: 0xE0, 4: 0xF0}.get(prefix[3])
    if flag_mask is None or prefix[4] == 255 or prefix[5] & ~flag_mask:
        findings.append(
            _finding(
                "id3_header_invalid", "fail", "The ID3v2 version or header flags are unsupported."
            )
        )
        return None
    size_bytes = prefix[6:10]
    if any(value & 0x80 for value in size_bytes):
        findings.append(_finding("id3_size_invalid", "fail", "The ID3v2 size is malformed."))
        return None
    tag_size = sum(value << shift for value, shift in zip(size_bytes, (21, 14, 7, 0), strict=True))
    audio_start = 10 + tag_size + (10 if prefix[5] & 0x10 else 0)
    if audio_start >= file_size:
        findings.append(
            _finding("id3_bounds_invalid", "fail", "The ID3v2 tag extends beyond the file.")
        )
        return None
    return audio_start


def _find_frame_run(
    data: bytes, start: int, end: int, *, layers: frozenset[int] = _LAYER_III
) -> tuple[int, int] | None:
    search_end = min(end, len(data))
    for position in range(max(0, start), max(0, search_end - 7)):
        first = _mpeg_frame_length(data[position : position + 4], layers=layers)
        if first is None or position + first + 4 > search_end:
            continue
        second = _mpeg_frame_length(data[position + first : position + first + 4], layers=layers)
        if second is not None and position + first + second <= search_end:
            return position, 2
    return None


def _leading_frame_bitrates(
    data: bytes, start: int, *, layers: frozenset[int] = _LAYER_III
) -> tuple[int, float, int] | None:
    """The first frame's bitrate and the average of the frames after it (0.7.20).

    Without a Xing/Info/VBRI header, Mutagen (the inventory's duration) and other header readers
    estimate the length from the first frame's bitrate as if the whole file had it: a 32 kbps
    first frame in front of a ~180 kbps stream reads about six times too long (example:
    "Danger" 2692.9 s against 477.8 s decoded). The frames after it are averaged, so
    a variable-bitrate stream is judged too. Returns ``(first_kbps, average_kbps, frames)`` for
    at least eight following frames of the same stream, or None; the caller decides whether the
    difference makes the header duration unreliable. Nothing is repaired.
    """

    first = _mpeg_frame_fields(data[start : start + 4], layers=layers)
    if first is None:
        return None
    first_length, first_kbps = first
    if any(marker in data[start + 4 : start + first_length] for marker in _VBR_HEADER_MARKERS):
        return None
    position = start + first_length
    signature: tuple[int, int] | None = None
    rates: list[int] = []
    while len(rates) < _LEADING_FRAME_SAMPLE and position + 4 <= len(data):
        header = data[position : position + 4]
        fields = _mpeg_frame_fields(header, layers=layers)
        frame_signature = (header[1] & 0x1E, header[2] & 0x0C)
        if (
            fields is None
            or position + fields[0] > len(data)
            or (signature is not None and frame_signature != signature)
        ):
            break
        signature = frame_signature
        rates.append(fields[1])
        position += fields[0]
    if len(rates) < _LEADING_FRAME_FOLLOWERS:
        return None
    # Every Layer III frame of one stream lasts equally long, so the plain mean is the average
    # bitrate over time.
    return first_kbps, sum(rates) / len(rates), len(rates)


def _walk_tail_frames(
    data: bytes, start: int, end: int, *, layers: frozenset[int] = _LAYER_III
) -> AudioIntegrityFinding | None:
    tag_start = _apev2_trailer_start(data, end)
    if tag_start is not None:
        if tag_start < start:
            return _finding(
                "tail_unconfirmed", "attention", "The sampled frame sequence is inside metadata."
            )
        # Tag payload cannot supply missing bytes of a truncated final audio frame.
        end = tag_start
    position = start
    confirmed = 0
    while position + 4 <= end:
        frame_length = _mpeg_frame_length(data[position : position + 4], layers=layers)
        if frame_length is None:
            break
        if position + frame_length > end:
            if confirmed >= 2 and _mpeg_layer(data[position : position + 4]) == 2:
                # 0.7.41: Repair Frames trims Layer III frames only; a cut-short final Layer II
                # frame (about 24 ms) is noted, and players skip it.
                return _finding(
                    "mp2_truncated_final_frame",
                    "attention",
                    "A final MPEG Layer II frame header declares bytes beyond the available "
                    "audio tail.",
                )
            if confirmed >= 2:
                return _finding(
                    "truncated_final_frame",
                    "fail",
                    "A final MPEG frame header declares bytes beyond the available audio tail.",
                )
            break
        confirmed += 1
        position += frame_length
    remaining = end - position
    if confirmed >= 2 and remaining and (tag_start is not None or any(data[position:end])):
        return _finding(
            "trailing_audio_bytes",
            "attention",
            "The audio tail contains bytes that do not continue the confirmed frame sequence.",
        )
    return None


def _apev2_trailer_start(data: bytes, end: int) -> int | None:
    if not 32 <= end <= len(data) or data[end - 32 : end - 24] != b"APETAGEX":
        return None
    size = int.from_bytes(data[end - 20 : end - 16], "little")
    flags = int.from_bytes(data[end - 12 : end - 8], "little")
    start = end - size - (32 if flags & (1 << 31) else 0)
    return start if _is_exact_apev2_trailer(data, start, end) else None


def _is_exact_apev2_trailer(
    data: bytes, start: int, end: int, *, maximum_bytes: int = _SUFFIX_LIMIT
) -> bool:
    """Recognize one complete bounded trailer at the confirmed MPEG boundary.

    A marker or tolerant tag parser is not sufficient integrity proof. Require the
    whole declared tag, matching optional header, exact item extents and no gap or
    overlap with audio. Locators are validated as text, never opened. Unsupported or
    malformed tails retain the existing finding; no media bytes are changed.
    """

    if not 0 <= start <= end <= len(data) or not 32 <= end - start <= maximum_bytes:
        return False
    footer_start = end - 32
    footer = data[footer_start:end]
    if footer[:8] != b"APETAGEX" or any(footer[24:]):
        return False
    version = int.from_bytes(footer[8:12], "little")
    size = int.from_bytes(footer[12:16], "little")
    count = int.from_bytes(footer[16:20], "little")
    flags = int.from_bytes(footer[20:24], "little")
    has_header = bool(flags & (1 << 31))
    # Bit 30 is HAS_NO_FOOTER in interoperable readers/writers; bit 29 is IS_HEADER.
    # Neither is valid on this footer. Unknown/reserved flag bits remain fail-closed.
    if version != 2000 or flags & ~((1 << 31) | 7) or flags & 6 == 6:
        return False
    if size < 32 or size + (32 if has_header else 0) != end - start:
        return False
    position = start
    if has_header:
        header = data[start : start + 32]
        expected = footer[:20] + (flags | (1 << 29)).to_bytes(4, "little") + footer[24:]
        if header != expected:
            return False
        position += 32
    # Each item requires an eight-byte descriptor, >=2 key bytes and a terminator.
    if count > min(4096, (footer_start - position) // 11):
        return False
    keys: set[bytes] = set()
    for _ in range(count):
        if position + 11 > footer_start:
            return False
        value_size = int.from_bytes(data[position : position + 4], "little")
        item_flags = int.from_bytes(data[position + 4 : position + 8], "little")
        if item_flags & ~7 or item_flags & 6 == 6:
            return False
        key_start = position + 8
        key_end = data.find(b"\0", key_start, min(key_start + 256, footer_start))
        if key_end < key_start + 2:
            return False
        key = data[key_start:key_end]
        folded = key.lower()
        if (
            any(value < 32 or value > 126 for value in key)
            or folded in {b"id3", b"tag", b"oggs", b"mp+"}
            or folded in keys
        ):
            return False
        keys.add(folded)
        value_start = key_end + 1
        position = value_start + value_size
        if position > footer_start:
            return False
        if (item_flags >> 1) & 3 != 1:
            try:
                data[value_start:position].decode("utf-8")
            except UnicodeDecodeError:
                return False
    return position == footer_start


@dataclass(frozen=True, slots=True)
class _Mp4Layout:
    """What a bounded MP4 box walk saw (0.7.40): the tracks and a top-level box past the end.

    ``tracks`` holds each track's handler type (``soun``, ``vide`` ...) and the type of its first
    sample description (``mp4a``, ``avc1`` ...). The pictures of chapters are no video (0.9.12): a
    track of JPEG or PNG pictures that an audio track names as its chapters has the type ``chap``.
    ``truncated`` is the first top-level box whose declared size runs past the end of the file:
    ``(type, declared size, bytes present)``.
    """

    tracks: tuple[tuple[bytes, bytes | None], ...] = ()
    truncated: tuple[bytes, int, int] | None = None
    bytes_read: int = 0


class _Mp4BoxWalk:
    """Read ISO-BMFF box headers inside bounds without ever reading media data."""

    def __init__(self, handle: BinaryIO) -> None:
        self._handle = handle
        self.boxes = 0
        self.bytes_read = 0
        self.truncated: tuple[bytes, int, int] | None = None

    def read(self, offset: int, count: int) -> bytes:
        data = _read_exact_window(self._handle, offset, count)
        self.bytes_read += len(data)
        return data

    def children(
        self, start: int, end: int, *, top_level: bool = False
    ) -> list[tuple[bytes, int, int]]:
        """``(type, payload start, payload end)`` of each complete box in ``[start, end)``."""

        found: list[tuple[bytes, int, int]] = []
        position = start
        while position + 8 <= end and self.boxes < _MP4_BOX_LIMIT:
            self.boxes += 1
            size, box_type = struct.unpack(">I4s", self.read(position, 8))
            header = 8
            if size == 1:
                if position + 16 > end:
                    break
                size = struct.unpack(">Q", self.read(position + 8, 8))[0]
                header = 16
            elif size == 0:
                size = end - position
            if size < header:
                break
            if position + size > end:
                if top_level and self.truncated is None:
                    self.truncated = (box_type, size, end - position)
                break
            found.append((box_type, position + header, position + size))
            position += size
        return found

    def child(self, box_type: bytes, start: int, end: int) -> tuple[int, int] | None:
        for kind, payload_start, payload_end in self.children(start, end):
            if kind == box_type:
                return payload_start, payload_end
        return None


def _mp4_track_number(walk: _Mp4BoxWalk, tkhd: tuple[int, int] | None) -> int:
    if tkhd is None or tkhd[1] - tkhd[0] < 24:
        return 0
    head = walk.read(tkhd[0], 24)
    return int(struct.unpack_from(">I", head, 20 if head[0] == 1 else 12)[0])


def _mp4_chapter_tracks(walk: _Mp4BoxWalk, start: int, end: int) -> tuple[int, ...]:
    """The numbers of the tracks that an audio track names as its chapters."""

    chap = walk.child(b"chap", start, end)
    if chap is None:
        return ()
    count = min((chap[1] - chap[0]) // 4, _MP4_TRACK_LIMIT)
    return struct.unpack(f">{count}I", walk.read(chap[0], count * 4))


def _mp4_layout(handle: BinaryIO, file_size: int) -> _Mp4Layout:
    """Walk the MP4 boxes (headers only) for the track kinds and a truncated top-level box.

    Reads a few bytes per box: the top-level boxes, and inside ``moov`` each ``trak``'s
    ``mdia/hdlr`` handler type and ``mdia/minf/stbl/stsd`` first sample-description type. A
    malformed or absent ``moov`` leaves the tracks unknown; nothing is decoded or changed.
    """

    walk = _Mp4BoxWalk(handle)
    tracks: list[tuple[bytes, bytes | None]] = []
    numbers: list[int] = []
    chapters: set[int] = set()
    try:
        top = walk.children(0, file_size, top_level=True)
        moov = next(((start, end) for kind, start, end in top if kind == b"moov"), None)
        if moov is not None:
            for kind, start, end in walk.children(*moov):
                if kind != b"trak" or len(tracks) >= _MP4_TRACK_LIMIT:
                    continue
                parts = {name: (first, last) for name, first, last in walk.children(start, end)}
                mdia = parts.get(b"mdia")
                if mdia is None:
                    continue
                handler: bytes | None = None
                sample_entry: bytes | None = None
                for sub_kind, sub_start, sub_end in walk.children(*mdia):
                    if sub_kind == b"hdlr" and sub_end - sub_start >= 12:
                        # version/flags (4), pre_defined (4), handler_type (4)
                        handler = walk.read(sub_start + 8, 4)
                    elif sub_kind == b"minf":
                        stbl = walk.child(b"stbl", sub_start, sub_end)
                        stsd = None if stbl is None else walk.child(b"stsd", *stbl)
                        if stsd is not None and stsd[1] - stsd[0] >= 16:
                            # version/flags (4), entry_count (4), first entry size (4) + type (4)
                            entry = walk.read(stsd[0], 16)
                            if struct.unpack(">I", entry[4:8])[0] > 0:
                                sample_entry = entry[12:16]
                if handler is not None:
                    tracks.append((handler, sample_entry))
                    numbers.append(_mp4_track_number(walk, parts.get(b"tkhd")))
                    if handler == b"soun" and b"tref" in parts:
                        chapters.update(_mp4_chapter_tracks(walk, *parts[b"tref"]))
    except (OSError, struct.error):
        pass
    tracks = [
        (b"chap", entry)
        if handler == b"vide" and entry in _MP4_PICTURES and number in chapters
        else (handler, entry)
        for (handler, entry), number in zip(tracks, numbers, strict=False)
    ] + tracks[len(numbers) :]
    return _Mp4Layout(tracks=tuple(tracks), truncated=walk.truncated, bytes_read=walk.bytes_read)


def _stale_mdat_size(path: Path, layout: _Mp4Layout | None) -> bool:
    """Whether the only fault is a ``mdat`` declaring more bytes than present while every audio
    sample lies within the file.

    Example: two pairs of same-audio twins in one incoming folder, audio extracted
    from YouTube 360p H.264+AAC downloads, were audited as damaged ("mdat box declares 5,675,573
    bytes but only 2,352,839 are present"), so the duplicates audit refused their groups
    ``kept_copy_damaged``; ffmpeg decoded every one completely (196.07 s, 8,444 frames).

    0.8.63: the proof is the MP4 container repair's (``mp4_audio_samples_inside_media``): every
    sample of the one audio track inside the media data present. The first track's furthest
    sample against the file's length let an intact first track hide a cut-off second one; a
    layout that check cannot prove (more than one audio track, among others) stays damaged.
    """

    if layout is None or layout.truncated is None or layout.truncated[0] != b"mdat":
        return False
    try:
        return mp4_audio_samples_inside_media(path)
    except (Mp4LayoutError, OSError):
        return False


def _stale_mdat_summary(layout: _Mp4Layout | None) -> str:
    if layout is None or layout.truncated is None:
        return "The MP4 media-data box declares more bytes than the file holds."
    _box, declared, present = layout.truncated
    return (
        f"The MP4 media-data ('mdat') box declares {declared:,} bytes but {present:,} are "
        "present; every audio sample lies within the file, so the audio is complete (audio "
        "taken out of a video download often keeps the video's size)."
    )


def _mp4_structure_summary(layout: _Mp4Layout | None) -> str:
    """The mp4_structure_invalid summary, naming a truncated box when the walk found one."""

    if layout is None or layout.truncated is None:
        return "The MP4 container or its media-data payload is structurally invalid."
    box_type, declared, present = layout.truncated
    label = (
        "media-data ('mdat')"
        if box_type == b"mdat"
        else "'" + box_type.decode("latin-1", errors="replace") + "'"
    )
    share = present / declared if declared else 0.0
    return (
        f"The MP4 container is truncated: its {label} box declares {declared:,} bytes but only "
        f"{present:,} are present ({share:.0%}); the file is an incomplete copy or download."
    )


def _mp4_video_codecs(layout: _Mp4Layout) -> list[str]:
    """The codec of each video track (handler ``vide``) a box walk found, in track order."""

    return [
        _MP4_VIDEO_CODECS.get(entry or b"")
        or (entry or b"").decode("latin-1", errors="replace").strip()
        or "unknown codec"
        for handler, entry in layout.tracks
        if handler == b"vide"
    ]


def mp4_video_tracks(handle: BinaryIO, file_size: int) -> tuple[str, ...] | None:
    """0.8.61: the codecs of the video tracks an open MP4/M4A file holds (empty: audio only), or
    None when its track list could not be read (no ``moov`` box, or none of its tracks named).

    The audit's own bounded box walk (:func:`_mp4_layout`: box headers and each track's handler
    and first sample description, never media data); a track whose handler is ``vide`` is a video
    track, as the ``mp4_contains_video`` finding says. The Duplicates comparison leaves such files
    out (``application/video_tracks``)."""

    layout = _mp4_layout(handle, file_size)
    if not layout.tracks:
        return None
    return tuple(_mp4_video_codecs(layout))


def _mp4_video_finding(layout: _Mp4Layout | None) -> AudioIntegrityFinding | None:
    """Name the video track(s) an MP4/M4A carries (a video renamed as audio), or None."""

    if layout is None:
        return None
    codecs = _mp4_video_codecs(layout)
    if not codecs:
        return None
    named = ", ".join(dict.fromkeys(codecs))
    plural = "tracks" if len(codecs) > 1 else "track"
    return _finding(
        "mp4_contains_video",
        MP4_VIDEO_SEVERITY,
        f"Not an audio-only file: an MP4 video {plural} ({named}) was found.",
    )


def _mpeg_frame_length(header: bytes, *, layers: frozenset[int] = _LAYER_III) -> int | None:
    fields = _mpeg_frame_fields(header, layers=layers)
    return None if fields is None else fields[0]


def _mpeg_layer(header: bytes) -> int | None:
    """The MPEG audio layer (1-3) a frame header declares, else None."""

    if len(header) < 2 or header[0] != 0xFF or header[1] & 0xE0 != 0xE0:
        return None
    layer_bits = (header[1] >> 1) & 0x03
    return None if layer_bits == 0 else 4 - layer_bits


def _mpeg_frame_fields(
    header: bytes, *, layers: frozenset[int] = _LAYER_III
) -> tuple[int, int] | None:
    """The frame length in bytes and the bitrate in kbps of one Layer III (or II) header.

    0.7.41: ``layers`` admits Layer II frames for MP2 sources; MP3 sources stay Layer III only.
    """

    if len(header) < 4 or header[0] != 0xFF or header[1] & 0xE0 != 0xE0:
        return None
    version_bits = (header[1] >> 3) & 0x03
    layer = _mpeg_layer(header)
    bitrate_index = (header[2] >> 4) & 0x0F
    sample_index = (header[2] >> 2) & 0x03
    padding = (header[2] >> 1) & 0x01
    if version_bits == 1 or layer not in layers or bitrate_index in {0, 15} or sample_index == 3:
        return None
    if layer == 2:
        bitrate_table = (
            (32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384)
            if version_bits == 3
            else (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
        )
    else:
        bitrate_table = (
            (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
            if version_bits == 3
            else (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
        )
    base_rates = (44_100, 48_000, 32_000)
    divisor = 1 if version_bits == 3 else 2 if version_bits == 2 else 4
    sample_rate = base_rates[sample_index] // divisor
    kbps = bitrate_table[bitrate_index - 1]
    coefficient = 144 if version_bits == 3 or layer == 2 else 72
    frame_length = (coefficient * kbps * 1000) // sample_rate + padding
    return (frame_length, kbps) if frame_length >= 24 else None
