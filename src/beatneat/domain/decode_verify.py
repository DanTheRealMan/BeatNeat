"""The full-decode verification audit's rules (0.8.37 part RP).

The integrity audit (``application/audio_integrity``) checks a file's structure and reads a bounded
part of it; damage inside the audio frames (bit errors, dropouts, a FLAC whose samples no longer
match its MD5 signature) shows only when every frame is decoded. The full-decode verification
(``audio/decode_verify`` measures one file, ``automation/decode_verify_runs`` runs it over the
Library) decodes each file from its first frame to its last with ffmpeg, the decoder of the
duplicate quality analysis, and records what it measured (:class:`DecodeMeasurement`):

* the decoder's error messages (with CRC checks on) and the non-conformant frames it only warned
  about (an old encoder's overreads, counted apart, never damage);
* for a FLAC file whose STREAMINFO carries an MD5 signature, whether the decoded samples match it;
* dropouts (10 ms frames of near digital silence, at most half a second, between loud passages)
  and zero runs (stretches of exact digital zeros of at least 10 ms between loud passages, which a
  decoder writes for a frame it could not read);
* the decoded length against the length the header gives.

:func:`verdict` turns a measurement into the file's verdict under the sensitivity setting
(``decode_verify_sensitivity``): **verified** (nothing found), **attention** (something worth a
look that is not damage on its own), **damaged** (the audio is not intact: replace it from a
backup), **undecodable** (ffmpeg decoded no audio at all) or **decoder_missing** (nothing was
measured, so nothing was judged: no result). Each finding is said in plain words
(:class:`Finding`), never as a code a person must look up. Pure functions; no I/O.

0.8.64 (``decode-verify-v2``): the decoder's warnings are counted by kind (``warning_kinds``; today
one kind, ``overread``: an MP3 frame whose last Huffman part is a few bits short, as some encoders
write it all through a file; their number says nothing about damage) and its errors by kind
(``error_kinds``). An MPEG Layer III file's bit reservoir is checked frame by frame
(``audio/mpeg_stream_continuity``): a frame whose audio data starts before the previous frame's
ended (``stream_breaks``) marks a place where frames are missing, joined from elsewhere or
damaged, which the decoder plays as a jump in the music and need not report. Enough such breaks
make the finding **Plays with glitches** (:data:`GLITCH_LABEL`): information (worth a look), never
damage, whatever the sensitivity. A result of the earlier version (``decode-verify-v1``) stays
current; only an MP3 whose earlier result logged warnings (:func:`due_for_glitch_check`) is due
again, so the stream check reaches the files of the old encoders without decoding the whole Library
again.

0.8.64 (checksums): the same walk studies an MP3's frame checksums (``crc_frames``,
``crc_placeholders``, ``crc_wrong``). When the encoder left the checksum 0x0000 in (nearly) every
protected frame (:data:`CRC_PLACEHOLDER_SHARE`) of a stream walked whole, ffmpeg's CRC mismatch
lines do not count as decoder errors (it cannot tell an empty checksum from a wrong one, and its
number of lines is not the number of frames). What counts instead is the walk's own finding: the
frames whose checksum is there and wrong (``crc_wrong``), each one an error, beside every other
kind of decoder error. What is ignored: the empty checksums, so a frame damaged under an empty
checksum shows only if it causes another error or a break, as in an MP3 without checksums. A
stream walked in part excuses nothing. A result never studied that has CRC mismatch errors is due
again (:func:`due_for_crc_check`), whatever its version.

0.8.64 (what was not checked): ``stream_state`` says when the stream check covered a file in part
or not at all (too large, too slow, no frames to follow, not readable); the judgement then carries
a **note** (:data:`STREAM_UNCHECKED_CODE`), which is said in words and changes no verdict; such a
file is never counted as checked for glitches.

0.8.64 (a failed run is no result): a decoder that could not start, crashed, ran out of time or
could not read the file to its end says nothing about the audio. Its measurement is ``incomplete``
(the reason in ``error``), and without ffmpeg it is ``decoder_missing``: neither is ever stored, and
an earlier result of the same bytes stays. A file ffmpeg says holds no audio it can decode (a line
about the input, its audio stream or that stream's decoder) is its finding. A stored
``decoder_missing`` row of an earlier release is no result either (:data:`NO_RESULT`): its file is
due again and counts as never checked.

0.9.10 (a proven file is whole): when the checksum of all samples in a FLAC file is right and its
decoded length is full (``audio_quality.samples_proven``), its audio is intact. The decoder's
errors are then a **note** (often bytes after the audio), and digital silence is part of the
recording: worth a look at most, never damage. This holds under every sensitivity.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from beatneat.domain.audio_quality import samples_proven

VERIFY_VERSION: Final = "decode-verify-v3"
# 0.8.64: the version before the warning kinds and the stream check. Its results stay current
# (CURRENT_VERSIONS); due_for_glitch_check says which of them are measured again.
EARLIER_VERSION: Final = "decode-verify-v1"
# An older Verified result with no readable header may have missed a short decode in
# WavPack, Matroska or WebM. The store selects those alone for another header check.
BEFORE_DECLARED_LENGTH: Final = ("decode-verify-v2", EARLIER_VERSION)
CURRENT_VERSIONS: Final[tuple[str, ...]] = (VERIFY_VERSION, *BEFORE_DECLARED_LENGTH)
# 0.8.64: an earlier result is due again for the stream check when it is an MP3 whose decode
# logged at least this many warnings (all of them overreads). In the 0.8.64
# sample both MP3s whose stream jumps, and every MP3 with a stream break at all, had warnings;
# none of the MP3s without warnings had a break. About 7,000 of the Library's 113,000 MP3s.
RECHECK_MIN_WARNINGS: Final = 1
# 0.8.64: an MP3 plays with glitches when its stream breaks at least this often, at least this
# many times a minute (the two damaged files of the sample: 130 breaks in 6.5 minutes and 34 in
# 2.2 minutes; no intact file had more than 2).
GLITCH_MIN_BREAKS: Final = 3
GLITCH_MIN_BREAKS_PER_MINUTE: Final = 0.5
GLITCH_CODE: Final = "glitches"
GLITCH_LABEL: Final = "Plays with glitches"
# The break positions a measurement keeps (the finding names the first three).
MAX_BREAK_SECONDS: Final = 20
# 0.8.64: a stream whose encoder left its checksums empty: at least this many protected frames,
# and at least this share of them storing 0x0000 where the right checksum is another value
# (every such frame in all 18 sampled files; none in the 13 other sampled files with checksums).
CRC_MIN_FRAMES: Final = 10
CRC_PLACEHOLDER_SHARE: Final = 0.95
CRC_MISMATCH_KIND: Final = "crc_mismatch"
# 0.8.64: a run that failed (never stored).
NOT_COMPLETED_CODE: Final = "not_completed"
# 0.8.64: the note that the stream check did not cover the whole file, and its words by state.
STREAM_UNCHECKED_CODE: Final = "stream_unchecked"
_UNCHECKED_TEXT: Final[Mapping[str, str]] = {
    "too_large": "not checked for glitches: the file is too large to check",
    "too_slow": "not checked for glitches: the check took too long and was stopped",
    "unwalkable": "not checked for glitches: no MP3 frames the check can follow",
    "unread": "not checked for glitches: the file could not be read again after the decode",
}
type Verdict = Literal["verified", "attention", "damaged", "undecodable", "decoder_missing"]
type Sensitivity = Literal["strict", "standard", "lenient"]
type Severity = Literal["damage", "attention", "note"]
type Md5State = Literal["match", "mismatch", "absent", "not_flac"]
VERDICTS: Final[tuple[Verdict, ...]] = (
    "verified",
    "attention",
    "damaged",
    "undecodable",
    "decoder_missing",
)
SENSITIVITIES: Final[tuple[Sensitivity, ...]] = ("strict", "standard", "lenient")
# The verdicts that mean the audio is not intact (Damaged sources, Replace from backup).
DAMAGE_VERDICTS: Final = frozenset({"damaged", "undecodable"})
# 0.8.64: the verdict of a file nothing was measured of (only an earlier release stored it).
NO_RESULT: Final = "decoder_missing"
# A decode this much shorter than the header (seconds) is always worth a look.
SHORT_ATTENTION_SECONDS: Final = 1.0
VERDICT_LABELS: Final[Mapping[str, str]] = {
    "verified": "Verified",
    "attention": "Worth a look",
    "damaged": "Damaged",
    "undecodable": "Can't be decoded",
    "decoder_missing": "Not checked (no ffmpeg)",
}


@dataclass(frozen=True, slots=True)
class Thresholds:
    """Where a sensitivity draws the line between attention and damage."""

    # Decoder errors: damage at this many or more, and at least this many a minute.
    damage_errors: int
    damage_errors_per_minute: float
    # A decode short of the header by more than this many seconds and this share of its length.
    damage_short_seconds: float
    damage_short_share: float
    # Zero runs: damage at this many or more.
    damage_zero_runs: int


THRESHOLDS: Final[Mapping[str, Thresholds]] = {
    "strict": Thresholds(
        damage_errors=1,
        damage_errors_per_minute=0.0,
        damage_short_seconds=1.0,
        damage_short_share=0.0,
        damage_zero_runs=1,
    ),
    "standard": Thresholds(
        damage_errors=3,
        damage_errors_per_minute=1.0,
        damage_short_seconds=5.0,
        damage_short_share=0.02,
        damage_zero_runs=3,
    ),
    "lenient": Thresholds(
        damage_errors=21,
        damage_errors_per_minute=5.0,
        damage_short_seconds=30.0,
        damage_short_share=0.05,
        damage_zero_runs=10,
    ),
}


@dataclass(frozen=True, slots=True)
class DecodeMeasurement:
    """What one full decode measured (``status``: ``decoded``, ``undecodable``,
    ``decoder_missing`` or, 0.8.64, ``incomplete``: the run failed, see the module)."""

    status: Literal["decoded", "undecodable", "decoder_missing", "incomplete"]
    codec: str | None = None
    header_seconds: float | None = None
    decoded_seconds: float | None = None
    decode_errors: int = 0
    decode_warnings: int = 0
    error_messages: tuple[str, ...] = ()
    md5: Md5State = "not_flac"
    dropouts: int = 0
    zero_runs: int = 0
    longest_zero_run_ms: int = 0
    sample_rate: int | None = None
    channels: int | None = None
    error: str | None = None
    seconds: float | None = None
    version: str = VERIFY_VERSION
    # 0.8.64: the decoder's warnings and errors by kind (``audio/quality_analysis.message_kind``).
    warning_kinds: Mapping[str, int] = field(default_factory=dict)
    error_kinds: Mapping[str, int] = field(default_factory=dict)
    # 0.8.64: the MPEG Layer III stream check (None: not checked: another format, a result of the
    # earlier version, or a stream it could not walk): the frames walked, the breaks in the bit
    # reservoir and where the first of them are (seconds).
    stream_frames: int | None = None
    stream_breaks: int | None = None
    stream_break_seconds: tuple[float, ...] = ()
    # 0.8.64: the checksum study of the same walk (None: no protected frames walked, or another
    # format): protected frames, those storing 0x0000 where the right checksum is another value,
    # those storing another wrong value. ``crc_studied``: False for a stored result measured before
    # the study (its document has no ``crc_frames``).
    crc_frames: int | None = None
    crc_placeholders: int = 0
    crc_wrong: int = 0
    crc_studied: bool = True
    # 0.8.64: how much of the stream the check covered (``audio/mpeg_stream_continuity``: checked,
    # partial, too_large, too_slow, unwalkable, unread; None: another format), the kinds of stream
    # in a row, the frames whose side information does not fit, and the bytes of no frame.
    stream_state: str | None = None
    stream_segments: int = 0
    stream_invalid_frames: int = 0
    stream_skipped_bytes: int = 0
    # The Layer III frame headers among the bytes left out (None: not walked).
    stream_unwalked_headers: int | None = None

    @property
    def minutes(self) -> float:
        """The decoded length in minutes (the header's when nothing decoded), at least 1 s."""

        seconds = self.decoded_seconds or self.header_seconds or 0.0
        return max(seconds, 1.0) / 60.0

    @property
    def errors_per_minute(self) -> float:
        return round(self.decode_errors / self.minutes, 2)

    @property
    def short_seconds(self) -> float:
        """How much shorter the decode is than the header (0 when it is not)."""

        if self.header_seconds is None or self.decoded_seconds is None:
            return 0.0
        return max(0.0, round(self.header_seconds - self.decoded_seconds, 2))

    def document(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "status": self.status,
            "codec": self.codec,
            "header_seconds": self.header_seconds,
            "decoded_seconds": self.decoded_seconds,
            "decode_errors": self.decode_errors,
            "decode_warnings": self.decode_warnings,
            "errors_per_minute": self.errors_per_minute,
            "error_messages": list(self.error_messages),
            "md5": self.md5,
            "dropouts": self.dropouts,
            "zero_runs": self.zero_runs,
            "longest_zero_run_ms": self.longest_zero_run_ms,
            "short_seconds": self.short_seconds,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "error": self.error,
            "seconds": self.seconds,
            "warning_kinds": dict(sorted(self.warning_kinds.items())),
            "error_kinds": dict(sorted(self.error_kinds.items())),
            "stream_frames": self.stream_frames,
            "stream_breaks": self.stream_breaks,
            "stream_break_seconds": list(self.stream_break_seconds[:MAX_BREAK_SECONDS]),
            # A measurement from before the checksum study keeps saying so (no crc_frames).
            **(
                {
                    "crc_frames": self.crc_frames,
                    "crc_placeholders": self.crc_placeholders,
                    "crc_wrong": self.crc_wrong,
                    "stream_state": self.stream_state,
                    "stream_segments": self.stream_segments,
                    "stream_invalid_frames": self.stream_invalid_frames,
                    "stream_skipped_bytes": self.stream_skipped_bytes,
                    "stream_unwalked_headers": self.stream_unwalked_headers,
                }
                if self.crc_studied
                else {}
            ),
        }

    @property
    def completed(self) -> bool:
        """0.8.64: ffmpeg decoded the file to its end (whatever it found)."""

        return self.status == "decoded" and self.error is None

    @property
    def failed(self) -> str | None:
        """0.8.64: why the run says nothing about the audio, or None (see the module)."""

        if self.status == "decoder_missing":
            return self.error or "ffmpeg was not found"
        if self.status == "incomplete" or (self.status == "decoded" and self.error is not None):
            return self.error or "the decode was not completed"
        return None

    @property
    def empty_checksums(self) -> bool:
        """0.8.64: the encoder left the checksums empty (see the module), so CRC mismatches say
        nothing about the audio."""

        frames = self.crc_frames or 0
        # Every frame there is was walked: the whole stream, or all but bytes without any frame
        # header (a stray tag), so ffmpeg has no other frame whose checksum it could mean.
        walked = (
            self.stream_state in {"checked", "partial"}
            and not self.stream_invalid_frames
            and self.stream_unwalked_headers == 0
        )
        return (
            walked
            and frames >= CRC_MIN_FRAMES
            and self.crc_placeholders >= CRC_PLACEHOLDER_SHARE * frames
        )

    @property
    def counted_errors(self) -> int:
        """0.8.64: the errors that count: ffmpeg's, all of them; for a stream whose encoder left
        its checksums empty, ffmpeg's of every other kind and one for each frame whose checksum
        is there and wrong (the walk's own finding, see the module)."""

        if not self.empty_checksums:
            return self.decode_errors
        others = sum(count for kind, count in self.error_kinds.items() if kind != CRC_MISMATCH_KIND)
        return others + self.crc_wrong

    @property
    def counted_errors_per_minute(self) -> float:
        return round(self.counted_errors / self.minutes, 2)

    @property
    def proven(self) -> bool:
        """0.9.10: every sample is there and right (see the module)."""

        return samples_proven(self.md5 == "match", self.decoded_seconds, self.short_seconds)

    @property
    def glitches(self) -> bool:
        """0.8.64: the stream breaks often enough to play with glitches (see the module)."""

        breaks = self.stream_breaks or 0
        return breaks >= GLITCH_MIN_BREAKS and breaks / self.minutes >= GLITCH_MIN_BREAKS_PER_MINUTE

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> DecodeMeasurement:
        status = str(document.get("status") or "undecodable")
        if status not in {"decoded", "undecodable", "decoder_missing", "incomplete"}:
            raise ValueError(f"Unknown decode status {status!r}.")
        md5 = str(document.get("md5") or "not_flac")
        if md5 not in {"match", "mismatch", "absent", "not_flac"}:
            raise ValueError(f"Unknown MD5 state {md5!r}.")
        messages = document.get("error_messages") or ()
        return cls(
            status=status,  # type: ignore[arg-type]
            codec=_text(document.get("codec")),
            header_seconds=_number(document.get("header_seconds")),
            decoded_seconds=_number(document.get("decoded_seconds")),
            decode_errors=int(document.get("decode_errors") or 0),
            decode_warnings=int(document.get("decode_warnings") or 0),
            error_messages=tuple(str(item) for item in messages if isinstance(item, str))[:5],
            md5=md5,  # type: ignore[arg-type]
            dropouts=int(document.get("dropouts") or 0),
            zero_runs=int(document.get("zero_runs") or 0),
            longest_zero_run_ms=int(document.get("longest_zero_run_ms") or 0),
            sample_rate=_integer(document.get("sample_rate")),
            channels=_integer(document.get("channels")),
            error=_text(document.get("error")),
            seconds=_number(document.get("seconds")),
            # A document without a version is the first version's (0.8.37 wrote one always).
            version=str(document.get("version") or EARLIER_VERSION),
            warning_kinds=_kinds(document.get("warning_kinds")),
            error_kinds=_kinds(document.get("error_kinds")),
            stream_frames=_integer(document.get("stream_frames")),
            stream_breaks=_integer(document.get("stream_breaks")),
            stream_break_seconds=tuple(
                number
                for item in (document.get("stream_break_seconds") or ())[:MAX_BREAK_SECONDS]
                if (number := _number(item)) is not None
            )
            if isinstance(document.get("stream_break_seconds"), list)
            else (),
            crc_frames=_integer(document.get("crc_frames")),
            crc_placeholders=_integer(document.get("crc_placeholders")) or 0,
            crc_wrong=_integer(document.get("crc_wrong")) or 0,
            # The study that says how much it covered; a build before that is studied again.
            crc_studied="stream_state" in document,
            stream_state=_text(document.get("stream_state")),
            stream_segments=_integer(document.get("stream_segments")) or 0,
            stream_invalid_frames=_integer(document.get("stream_invalid_frames")) or 0,
            stream_skipped_bytes=_integer(document.get("stream_skipped_bytes")) or 0,
            stream_unwalked_headers=_integer(document.get("stream_unwalked_headers")),
        )


def _kinds(value: object) -> dict[str, int]:
    """A stored ``{kind: count}`` (0.8.64), without anything that is not one."""

    if not isinstance(value, Mapping):
        return {}
    return {
        str(kind)[:40]: count
        for kind, count in list(value.items())[:20]
        if isinstance(count, int) and not isinstance(count, bool) and count > 0
    }


def due_for_glitch_check(version: str, measurement: DecodeMeasurement) -> bool:
    """0.8.64: whether a stored result is measured again for the stream check: an MP3 of the
    earlier version whose decode logged warnings (:data:`RECHECK_MIN_WARNINGS`), unless the
    stream check alone (:func:`due_for_stream_check`) has walked it since. Every other stored
    result of a current version stays current."""

    return (
        version == EARLIER_VERSION
        and measurement.status == "decoded"
        and measurement.codec == "mp3"
        and measurement.decode_warnings >= RECHECK_MIN_WARNINGS
        and measurement.stream_state is None
    )


def due_for_stream_check(measurement: DecodeMeasurement) -> bool:
    """0.8.64: whether the stream check alone (without a decode) takes a stored result: an MP3
    decoded to its end whose stream was never walked, unless its checksums are due for a whole
    decode (:func:`due_for_crc_check`, which walks the stream as well)."""

    return (
        measurement.status == "decoded"
        and measurement.error is None
        and measurement.codec == "mp3"
        and measurement.stream_state is None
        and not due_for_crc_check(measurement)
    )


def due_for_crc_check(measurement: DecodeMeasurement) -> bool:
    """0.8.64: whether a stored result is measured again for the checksum study: a decoded MP3
    with CRC mismatch errors whose checksums were never studied (a result from before the study,
    whatever its version)."""

    if measurement.crc_studied or measurement.status != "decoded" or measurement.codec != "mp3":
        return False
    return bool(measurement.error_kinds.get(CRC_MISMATCH_KIND)) or any(
        "crc mismatch" in message.casefold() for message in measurement.error_messages
    )


def due_again(version: str, measurement: DecodeMeasurement) -> bool:
    """0.8.64: a stored result of a current version that the audit measures again anyway: for
    the stream check (:func:`due_for_glitch_check`; also when it could not read the file) or the
    checksum study (:func:`due_for_crc_check`)."""

    return (
        due_for_glitch_check(version, measurement)
        or measurement.stream_state == "unread"
        or due_for_crc_check(measurement)
    )


def clock(seconds: float) -> str:
    """A position in a track as a player shows it: 0:03, 4:27, 1:02:09."""

    whole = max(0, int(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def glitch_text(measurement: DecodeMeasurement) -> str:
    """0.8.64: the Plays with glitches finding in plain words, saying where in the track."""

    breaks = measurement.stream_breaks or 0
    shown = [clock(value) for value in measurement.stream_break_seconds[:3]]
    where = ""
    if shown:
        more = breaks - len(shown)
        where = ", ".join(shown) + (f" and {more:,} more" if more > 0 else "")
        where = f": {where}"
    return (
        f"plays with glitches (the music jumps at {_plural(breaks, 'place')} where MPEG frames "
        f"are missing or damaged{where})"
    )


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _integer(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


@dataclass(frozen=True, slots=True)
class Finding:
    """One thing the decode found, in plain words; ``severity`` ``damage`` or ``attention``, or
    (0.8.64) ``note``: something that changes no verdict (what was not checked; 0.9.10: the
    decoder's errors in a proven file)."""

    code: str
    severity: Severity
    text: str

    def document(self) -> dict[str, str]:
        return {"code": self.code, "severity": self.severity, "text": self.text}


@dataclass(frozen=True, slots=True)
class Judgement:
    """A measurement's verdict under one sensitivity, and its findings."""

    verdict: Verdict
    findings: tuple[Finding, ...] = field(default=())

    @property
    def summary(self) -> str:
        """One line: the verdict's label and its first findings."""

        label = VERDICT_LABELS[self.verdict]
        if not self.findings:
            return label
        if self.findings[0].code == NOT_COMPLETED_CODE:
            return f"Not checked: {self.findings[0].text}"
        if self.verdict == "verified":  # only notes: nothing found, and not everything checked
            label = "No damage found; "
            return label + "; ".join(finding.text for finding in self.findings[:3])
        return f"{label}: " + "; ".join(finding.text for finding in self.findings[:3])


def _plural(count: int, one: str, many: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else (many or one + 's')}"


def verdict(
    measurement: DecodeMeasurement,
    sensitivity: str = "standard",
    *,
    header_wrong: bool = False,
) -> Judgement:
    """The verdict of ``measurement`` under ``sensitivity`` (see the module).

    ``header_wrong``: the integrity audit found that the file's header gives a wrong length (a
    repairable finding: Repair duration header rewrites it), so a decode shorter than the header
    is the header's fault, not missing audio, and is only worth a look.
    """

    limits = THRESHOLDS.get(sensitivity, THRESHOLDS["standard"])
    if measurement.status == "decoder_missing":
        return Judgement(
            "decoder_missing",
            (
                Finding(
                    "decoder_missing",
                    "attention",
                    "ffmpeg was not found (Settings > Audio and formats > Formats and conversion "
                    "> ffmpeg executable), so the audio was not decoded",
                ),
            ),
        )
    if measurement.failed is not None:
        return Judgement(
            "decoder_missing", (Finding(NOT_COMPLETED_CODE, "attention", measurement.failed),)
        )
    if measurement.status == "undecodable":
        detail = f" ({measurement.error})" if measurement.error else ""
        return Judgement(
            "undecodable",
            (Finding("undecodable", "damage", f"ffmpeg could not decode any audio{detail}"),),
        )
    findings: list[Finding] = []
    if measurement.md5 == "mismatch":
        findings.append(
            Finding(
                "md5_mismatch",
                "damage",
                "the decoded FLAC audio does not match the MD5 signature stored in the file",
            )
        )
    proven = measurement.proven
    # 0.8.64: the CRC mismatches of a stream whose encoder left its checksums empty do not count.
    errors = measurement.counted_errors
    if errors:
        text = (
            f"{_plural(errors, 'decoder error')} "
            f"({measurement.counted_errors_per_minute:g} a minute) while decoding"
        )
        if errors < measurement.decode_errors:
            text += " (not counting the checksums the encoder left empty)"
        damaged = (
            errors >= limits.damage_errors
            and measurement.counted_errors_per_minute >= limits.damage_errors_per_minute
        )
        severity: Severity = "damage" if damaged else "attention"
        findings.append(Finding("decoder_errors", "note" if proven else severity, text))
    short = measurement.short_seconds
    if short > SHORT_ATTENTION_SECONDS:
        header = measurement.header_seconds or 0.0
        damaged = (
            not header_wrong
            and short > limits.damage_short_seconds
            and short >= limits.damage_short_share * header
        )
        text = f"the audio decodes {short:g} s shorter than the header says"
        if header_wrong:
            text += " (the header gives a wrong length: Repair duration header fixes it)"
        findings.append(Finding("decoded_short", "damage" if damaged else "attention", text))
    if measurement.zero_runs:
        damaged = not proven and measurement.zero_runs >= limits.damage_zero_runs
        findings.append(
            Finding(
                "zero_runs",
                "damage" if damaged else "attention",
                f"{_plural(measurement.zero_runs, 'run')} of digital silence inside the music "
                f"(the longest {measurement.longest_zero_run_ms:,} ms)",
            )
        )
    if measurement.dropouts:
        findings.append(
            Finding(
                "dropouts",
                "attention",
                f"{_plural(measurement.dropouts, 'dropout')} (a moment of near silence between "
                "loud passages)",
            )
        )
    if measurement.glitches:
        # 0.8.64: information under every sensitivity (never damage: nothing is held or removed
        # for it), so the rows a sensitivity change judges again stay the ones with findings.
        findings.append(Finding(GLITCH_CODE, "attention", glitch_text(measurement)))
    notes = _stream_notes(measurement)
    if any(finding.severity == "damage" for finding in findings):
        return Judgement("damaged", (*findings, *notes))
    if any(finding.severity == "attention" for finding in findings):
        return Judgement("attention", (*findings, *notes))
    return Judgement("verified", (*findings, *notes))


def _stream_notes(measurement: DecodeMeasurement) -> tuple[Finding, ...]:
    """0.8.64: what the stream check did not cover, in words (no verdict changes for it)."""

    state = measurement.stream_state
    if state == "partial":
        bad = measurement.stream_invalid_frames
        text = (
            f"checked for glitches only in part: {measurement.stream_skipped_bytes:,} bytes "
            "inside the stream are no MP3 frames the check can follow"
        )
        if bad:
            text += f" ({_plural(bad, 'frame')} with impossible side information)"
    elif state is not None and state in _UNCHECKED_TEXT:
        text = _UNCHECKED_TEXT[state]
    else:
        return ()
    return (Finding(STREAM_UNCHECKED_CODE, "note", text),)


def with_stream_findings(stored: Judgement, measurement: DecodeMeasurement) -> Judgement:
    """0.8.64: a decode's judgement as it was saved, with what the stream check alone found in
    ``measurement`` added: Plays with glitches (worth a look) and the note of a stream walked in
    part. The saved verdict and findings stay word for word, whatever sensitivity is chosen now
    and whatever words a later release uses; a verified file with glitches becomes worth a look,
    as :func:`verdict` judges it."""

    stream = {GLITCH_CODE, STREAM_UNCHECKED_CODE}
    kept = tuple(finding for finding in stored.findings if finding.code not in stream)
    added = (
        (Finding(GLITCH_CODE, "attention", glitch_text(measurement)),)
        if measurement.glitches
        else ()
    )
    value: Verdict = "attention" if stored.verdict == "verified" and added else stored.verdict
    return Judgement(value, (*kept, *added, *_stream_notes(measurement)))


def judgement_from_document(document: Sequence[Mapping[str, Any]], verdict_value: str) -> Judgement:
    """A stored judgement (the findings document and the verdict column) read back."""

    findings: list[Finding] = []
    for item in document:
        severity = item.get("severity")
        if severity not in {"damage", "attention", "note"}:
            continue
        findings.append(Finding(str(item.get("code") or ""), severity, str(item.get("text") or "")))
    value = verdict_value if verdict_value in VERDICTS else "attention"
    return Judgement(value, tuple(findings))


def not_fully_checked(judgement: Judgement) -> bool:
    """0.8.64: the stream check did not cover the whole file (its note)."""

    return any(finding.code == STREAM_UNCHECKED_CODE for finding in judgement.findings)


def has_glitches(judgement: Judgement) -> bool:
    """0.8.64: the judgement carries the Plays with glitches finding."""

    return any(finding.code == GLITCH_CODE for finding in judgement.findings)


__all__ = [
    "BEFORE_DECLARED_LENGTH",
    "CRC_MIN_FRAMES",
    "CRC_MISMATCH_KIND",
    "CRC_PLACEHOLDER_SHARE",
    "CURRENT_VERSIONS",
    "DAMAGE_VERDICTS",
    "EARLIER_VERSION",
    "GLITCH_CODE",
    "GLITCH_LABEL",
    "GLITCH_MIN_BREAKS",
    "GLITCH_MIN_BREAKS_PER_MINUTE",
    "MAX_BREAK_SECONDS",
    "NOT_COMPLETED_CODE",
    "RECHECK_MIN_WARNINGS",
    "SENSITIVITIES",
    "STREAM_UNCHECKED_CODE",
    "THRESHOLDS",
    "VERDICTS",
    "VERDICT_LABELS",
    "VERIFY_VERSION",
    "DecodeMeasurement",
    "Finding",
    "Judgement",
    "Thresholds",
    "clock",
    "due_again",
    "due_for_crc_check",
    "due_for_glitch_check",
    "due_for_stream_check",
    "glitch_text",
    "has_glitches",
    "judgement_from_document",
    "not_fully_checked",
    "verdict",
    "with_stream_findings",
]
