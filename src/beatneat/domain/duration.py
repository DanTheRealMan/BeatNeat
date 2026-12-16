"""Local audio length: header versus decoded duration, and Review duration anomalies (0.7.20).

Mutagen estimates an MP3's length from the first frame's bitrate when the file has no
Xing/Info/VBRI header, so a bogus 32 kbps first frame in front of a 192 kbps stream makes the
inventory claim six times the real length. Example: "Cale, J.J. & Eric Clapton - Danger" read
2692.9 s from its header while fpcalc decoded 477.8 s, and research reported a +709 % anomaly
against MusicBrainz. Every local-versus-reference duration comparison uses
:func:`effective_local_duration`, and Review names the kind of a material anomaly
(:func:`review_duration_comparison`).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

# The header duration is unreliable when it differs from the decoded (Chromaprint) duration by
# more than 15 % of the decoded length and by more than ten seconds. Encoder padding, decoder
# delay and fpcalc's rounding stay far below both; a wrong first-frame bitrate is a multiple.
HEADER_DURATION_RELATIVE_TOLERANCE = 0.15
HEADER_DURATION_ABSOLUTE_TOLERANCE_SECONDS = 10.0

DurationKind = Literal["edit", "extended", "medley", "truncated", "header", "mismatch"]

# Short Review labels for each kind (the desktop Duration column and the review reason).
DURATION_KIND_LABELS: dict[str, str] = {
    "edit": "shorter edit",
    "extended": "extended",
    "medley": "medley",
    "truncated": "possibly truncated",
    "header": "unreliable file header",
    # 0.7.92: the decoded audio runs far longer than the header.
    "mismatch": "damaged or concatenated",
}
# 0.7.92: the audit's finding, research's marker word and Full Auto's reason for
# a file whose decoded audio runs materially longer than its header's length.
DURATION_MISMATCH_CODE = "duration_mismatch"

# Audio-integrity finding codes that make a much shorter file look damaged rather than edited.
TRUNCATION_FINDING_CODES = frozenset(
    {
        "truncated_final_frame",
        "tail_unconfirmed",
        "trailing_audio_bytes",
        "fingerprint_duration_mismatch",
        "mpeg_header_missing",
        "parser_failed",
        "duration_missing",
        "mp4_structure_invalid",
    }
)
# The audit's bogus-leading-frame finding (0.7.20): it explains a fingerprint-duration mismatch.
LEADING_FRAME_FINDING_CODE = "leading_frame_bitrate_mismatch"

# The two stored ``duration_integrity`` summary forms: ``duration_integrity_summary`` ("... Local
# duration 377.0 s; expected 259.0 s; difference ...") and the fingerprint identification
# path's ("... local audio is 120.0 s, 60.0 s (33.3%) shorter than the 180.0 s reference.").
_SUMMARY_SECONDS = re.compile(
    r"Local duration (\d+(?:\.\d+)?) s; [^;\d]*?(\d+(?:\.\d+)?) s; difference"
)
_ANOMALY_SECONDS = re.compile(
    r"local audio is (\d+(?:\.\d+)?) s, [^;]*? than the (\d+(?:\.\d+)?) s reference"
)


def header_duration_is_unreliable(
    header_seconds: float | None, decoded_seconds: float | None
) -> bool:
    """Whether the header-derived duration materially disagrees with the decoded duration."""

    if (
        header_seconds is None
        or decoded_seconds is None
        or header_seconds <= 0
        or decoded_seconds <= 0
    ):
        return False
    delta = abs(header_seconds - decoded_seconds)
    return (
        delta > HEADER_DURATION_ABSOLUTE_TOLERANCE_SECONDS
        and delta > decoded_seconds * HEADER_DURATION_RELATIVE_TOLERANCE
    )


def duration_mismatch(
    header_seconds: float | None,
    decoded_seconds: float | None,
    *,
    header_estimate: float | None = None,
) -> bool:
    """0.7.92: the decoded audio runs materially longer than the file's own
    length (by the tolerance of :func:`header_duration_is_unreliable`: more than 15 % of the
    decoded length and more than ten seconds), so the file is damaged or several recordings
    joined behind one song's header (4:19 against 17:15, 5:06 against 20:27, 3:16 against 13:08).

    ``header_seconds`` is the inventory's ``duration_seconds``: the header's length (a Xing or
    Info frame count), or with ``header_estimate`` (0.7.85) the length counted from the frames.
    Then a decoded length that only repeats the header's estimate is no mismatch (fpcalc reports
    that estimate for a stream without a frame count). A header that claims more than the decoded
    audio is the unreliable header (a bogus first frame), never this."""

    if (
        header_seconds is None
        or decoded_seconds is None
        or header_seconds <= 0
        or decoded_seconds <= header_seconds
    ):
        return False
    if not header_duration_is_unreliable(header_seconds, decoded_seconds):
        return False
    return header_estimate is None or header_duration_is_unreliable(
        header_estimate, decoded_seconds
    )


def effective_local_duration(
    header_seconds: float | None,
    decoded_seconds: float | None,
    *,
    header_estimate: float | None = None,
) -> float | None:
    """The local length research compares: the header's, unless the decoded length refutes it.

    ``decoded_seconds`` is the inventory's ``fingerprint_duration_seconds`` (fpcalc decodes the
    audio); ``header_seconds`` is ``duration_seconds`` (Mutagen). While both agree the header
    value is kept, as before 0.7.20.

    0.7.85: ``header_estimate`` is the inventory's ``header_duration_seconds``: when it is set,
    ``header_seconds`` is the stream's counted length (the header gave only an estimate,
    ``audio/mpeg_duration``) and is compared whatever fpcalc reported (fpcalc's duration of such
    a file is the same estimate: 643 s for a file that plays 220 s).
    """

    if header_estimate is not None and header_seconds is not None and header_seconds > 0:
        return header_seconds
    if header_duration_is_unreliable(header_seconds, decoded_seconds):
        return decoded_seconds
    return header_seconds or decoded_seconds


# 0.7.85: a counted length this far from the header's estimate is named in the evidence.
COUNTED_DURATION_NOTE_SECONDS = 2.0


def header_duration_note(
    header_seconds: float | None,
    decoded_seconds: float | None,
    *,
    header_estimate: float | None = None,
) -> str | None:
    """An evidence note that the header duration was set aside, or None when it is reliable.

    0.7.85: with ``header_estimate`` (the counted length's header estimate), the note names
    both lengths when they differ by more than ``COUNTED_DURATION_NOTE_SECONDS``.
    """

    if header_estimate is not None and header_seconds is not None:
        if abs(header_estimate - header_seconds) <= COUNTED_DURATION_NOTE_SECONDS:
            return None
        return (
            f"The file header estimates {header_estimate:.1f} s (no Xing or VBRI frame count); "
            f"its frames count {header_seconds:.1f} s, and the counted length was compared."
        )
    if not header_duration_is_unreliable(header_seconds, decoded_seconds):
        return None
    return (
        f"Header duration {header_seconds:.1f} s disagrees with the decoded "
        f"{decoded_seconds:.1f} s; the decoded length was compared."
    )


def counted_duration_differs(
    duration_seconds: float | None, header_estimate: float | None, *, relative: float = 0.02
) -> bool:
    """0.7.85: the counted length differs from the header's estimate by more than
    ``COUNTED_DURATION_NOTE_SECONDS`` and ``relative`` of the counted length: research and
    Review that compared the estimate may have judged the file by a wrong length."""

    if duration_seconds is None or header_estimate is None or duration_seconds <= 0:
        return False
    delta = abs(header_estimate - duration_seconds)
    return delta > COUNTED_DURATION_NOTE_SECONDS and delta > duration_seconds * relative


def duration_integrity_tolerance_seconds(reference_seconds: float) -> float:
    """Return the material-anomaly threshold shared by every identification path.

    Encoders, decoders, silence trimming, and provider rounding routinely differ by a few
    seconds. Treat the larger of twelve seconds or eight percent as normal variation so a
    one- or two-second delta can never be presented as damaged audio.
    """

    if reference_seconds <= 0:
        raise ValueError("Reference duration must be positive.")
    return max(12.0, reference_seconds * 0.08)


def audit_findings_report_damage(findings: Iterable[tuple[str, str]]) -> bool:
    """Whether audio-integrity ``(code, severity)`` findings suggest damage rather than an edit.

    Next to a leading-frame finding the audit reports a fingerprint-duration mismatch that the
    first frame explains as Attention (0.7.20): a header problem, not damage. A mismatch it
    reports as Fail there is not explained and still counts.
    """

    pairs = set(findings)
    codes = {code for code, _severity in pairs}
    if (
        LEADING_FRAME_FINDING_CODE in codes
        and ("fingerprint_duration_mismatch", "fail") not in pairs
    ):
        codes.discard("fingerprint_duration_mismatch")
    return bool(codes & TRUNCATION_FINDING_CODES)


def is_strong_duration_anomaly(delta_seconds: float, reference_seconds: float) -> bool:
    """A difference beyond both 30 seconds and 20 % of the reference length."""

    return abs(delta_seconds) > max(30.0, reference_seconds * 0.20)


# 0.7.34: a file more than this many times as long as the proposed recording is another
# recording of the song (a live or extended performance, a medley), not that recording.
# Example: Lou Rawls "World of Trouble" (441.6 s, from "The Legendary Lou Rawls") went strong for
# "Black and Blue" (1963), whose recording is 191.5 s. In a review of several thousand strong rows
# with a measured length, about half the files were longer than the proposed recording; only a
# handful were more than 1.4 times as long, and fewer more than 1.5 times (Lou Rawls x2.31,
# Gov't Mule "John the Revelator" x1.81, Brian Auger "Happiness Is Just Around the Bend" x1.64 for
# a 1982 album, Van Halen "You Really Got Me" with "Eruption" x1.64, and a damaged file decoding
# to x4.04). An album version against its
# single edit stays below: Madness "Our House" x1.48, The Silencers "Scottish Rain" x1.34.
MUCH_LONGER_FILE_RATIO = 1.5


def file_much_longer_than_recording(
    local_seconds: float | None, recording_seconds: float | None
) -> bool:
    """The file is more than MUCH_LONGER_FILE_RATIO times as long as the recording (0.7.34).

    The difference must also be a material anomaly (``duration_integrity_tolerance_seconds``),
    so a very short reference never counts by its ratio alone. A shorter file (an edit) or an
    unknown length is never much longer.
    """

    if (
        local_seconds is None
        or recording_seconds is None
        or local_seconds <= 0
        or recording_seconds <= 0
    ):
        return False
    return local_seconds > recording_seconds * MUCH_LONGER_FILE_RATIO and (
        local_seconds - recording_seconds > duration_integrity_tolerance_seconds(recording_seconds)
    )


def duration_summary_seconds(summary: str | None) -> tuple[float, float] | None:
    """The (local, reference) seconds a stored ``duration_integrity`` summary compared."""

    if not summary:
        return None
    match = _SUMMARY_SECONDS.search(summary) or _ANOMALY_SECONDS.search(summary)
    if match is None:
        return None
    return float(match.group(1)), float(match.group(2))


@dataclass(frozen=True, slots=True)
class DurationComparison:
    """The local length of a Review row against its proposal's expected length.

    ``kind`` is None when the lengths agree within the shared tolerance and the header is
    reliable. ``header_seconds`` is set only when the header duration was set aside.
    """

    local_seconds: float
    expected_seconds: float | None
    delta_percent: float | None
    kind: DurationKind | None
    header_seconds: float | None = None


def review_duration_comparison(
    *,
    evidence_summary: str | None,
    header_seconds: float | None,
    decoded_seconds: float | None,
    title_names_more: bool | Callable[[], bool] = False,
    integrity_damage: bool | Callable[[], bool] = False,
    header_estimate: float | None = None,
) -> DurationComparison | None:
    """Classify a Review row's duration from its stored evidence and the current inventory.

    The expected length comes from the proposal's ``duration_integrity`` evidence. The local
    length is the one that evidence compared, except that research stored before 0.7.20 may
    have compared an unreliable header length; the decoded length replaces it. Kinds: a longer
    file is ``extended`` (``medley`` when its title names the proposed title plus another
    title-like segment, ``title_names_more``); a shorter file is an ``edit``, or ``truncated``
    when it is much shorter and the audit reported damage (``integrity_damage``); ``header``
    when the only disagreement is the file header. Returns None without an expected length or
    an unreliable header. Callables defer title and audit checks until that result needs them.
    """

    if (
        header_seconds is not None
        and decoded_seconds is not None
        and duration_mismatch(header_seconds, decoded_seconds, header_estimate=header_estimate)
    ):
        # 0.7.92: damaged or concatenated; neither length is the song's.
        measured = duration_summary_seconds(evidence_summary)
        reference = None if measured is None or measured[1] <= 0 else measured[1]
        return DurationComparison(
            round(decoded_seconds, 1),
            None if reference is None else round(reference, 1),
            None
            if reference is None
            else round(100 * (decoded_seconds - reference) / reference, 1),
            "mismatch",
            round(header_seconds, 1),
        )
    if header_estimate is not None and header_seconds is not None and header_seconds > 0:
        # 0.7.85: ``header_seconds`` is the counted length, ``header_estimate`` the header's.
        header_unreliable = counted_duration_differs(header_seconds, header_estimate)
        unreliable_header = header_estimate if header_unreliable else None
        local: float | None = header_seconds
        true_length: float | None = header_seconds
    else:
        header_unreliable = header_duration_is_unreliable(header_seconds, decoded_seconds)
        unreliable_header = header_seconds if header_unreliable else None
        local = effective_local_duration(header_seconds, decoded_seconds)
        true_length = decoded_seconds
        header_estimate = header_seconds
    measured = duration_summary_seconds(evidence_summary)
    expected: float | None = None
    if measured is not None:
        compared, expected = measured
        if (
            header_unreliable
            and header_estimate is not None
            and true_length is not None
            and abs(compared - header_estimate) < abs(compared - true_length)
        ):
            compared = true_length
        local = compared
    if local is None or local <= 0:
        return None
    if expected is None or expected <= 0:
        if not header_unreliable:
            return None
        return DurationComparison(round(local, 1), None, None, "header", unreliable_header)
    delta = local - expected
    kind: DurationKind | None
    if abs(delta) <= duration_integrity_tolerance_seconds(expected):
        kind = "header" if header_unreliable else None
    elif delta > 0:
        has_other_segment = title_names_more() if callable(title_names_more) else title_names_more
        kind = "medley" if has_other_segment else "extended"
    else:
        kind = "edit"
        if is_strong_duration_anomaly(delta, expected):
            has_damage = integrity_damage() if callable(integrity_damage) else integrity_damage
            if has_damage:
                kind = "truncated"
    return DurationComparison(
        round(local, 1),
        round(expected, 1),
        round(100 * delta / expected, 1),
        kind,
        unreliable_header,
    )


def duration_anomaly_phrase(comparison: DurationComparison | None) -> str | None:
    """A short, human-readable review-reason phrase for a classified duration, or None."""

    if comparison is None or comparison.kind is None:
        return None
    local = comparison.local_seconds
    header = comparison.header_seconds
    if comparison.kind == "mismatch":
        # 0.7.92.
        return (
            f"Duration mismatch (damaged or concatenated): the file header gives {header or 0:.0f} "
            f"s while the decoded audio runs {local:.0f} s; listen to the file before anything "
            "is written."
        )
    if comparison.kind == "header":
        text = (
            f"Duration note (unreliable file header): the header claims {header or 0:.0f} s, "
            f"the audio decodes to {local:.0f} s"
        )
        if comparison.expected_seconds is not None:
            text += f", matching the expected {comparison.expected_seconds:.0f} s"
        return text + "."
    text = (
        f"Duration anomaly ({DURATION_KIND_LABELS[comparison.kind]}): local {local:.0f} s vs "
        f"expected {comparison.expected_seconds or 0:.0f} s "
        f"({comparison.delta_percent or 0:+.0f}%)"
    )
    if header is not None:
        text += f"; the file header claims {header:.0f} s"
    return text + "."
