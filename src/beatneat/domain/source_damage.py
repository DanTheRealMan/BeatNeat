"""Damaged sources retained for manual review (0.7.40).

The audio-integrity audit (``application/audio_integrity.py``) reports findings with a code and a
severity; any *fail* finding makes the audit ``fail``. Library-wide almost every failed audit is a
truncated final MPEG frame (``truncated_final_frame``), which Repair Frames and Full Auto trim
safely. The rest are genuinely damaged sources: a truncated MP4 download, an MP3 without an MPEG
audio header, a file whose bit rate, length or channels cannot be read, and (0.7.41) a truncated
FLAC, Ogg Vorbis, APE or WMA copy or one whose container structure fails its checks. BeatNeat
never writes such a source automatically (Full Auto refuses it, Approve All and multi-row approvals
skip it) and lists it for manual review with a plain-language account of the damage, whether or
not research found a proposal for it.

This module is the one definition of that rule, shared by the inventory and Review projections, the
Library filter (``db/repositories.py`` mirrors it in SQL with the same constants), Full Auto's
source-health classification, the automation interfaces and the desktop.

The rule: a source is **damaged** when its audit state is ``fail`` and it has at least one
fail-severity finding that is neither the repairable ``truncated_final_frame`` nor one of the
findings that only say the audit could not judge the current bytes
(:data:`AUDIT_INCOMPLETE_FINDING_CODES`: the file changed, was unavailable, or is a link). Attention
findings (a low bit rate, an unusual sample rate, a very short file, a header length note) never
make a source damaged on their own: they are listed as context. A failed audit whose only fail
findings are a truncated final frame or (0.8.x, part D) a wrong duration header is
**repairable**; a failed audit with only audit-incomplete
fail findings stays plain **fail** (scan and audit the file again).

0.8.63: a saved verdict from an older audit version that today's audit no longer stands behind
(``domain/audit_currency``) is **outdated**, whatever it said: "Checked by an older version:
check again", never Damaged, Repairable or Pass. Callers pass the effective state
(``audit_currency.effective_integrity_state``); its findings are kept as what the older audit
said, but they never make the source damaged.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from beatneat.domain.audit_currency import OUTDATED_STATE
from beatneat.domain.unreadable_audio import KIND_TEXT

# The repairable failures: the partial last MPEG frame Repair Frames (and Full Auto, under the
# Safety setting) trims without touching any complete frame, and (0.8.x, part D) an MP3 header
# that gives readers a wrong playing time, which Repair duration header (and Full Auto, under
# ``duration_header_handling``) rewrites without touching any audio frame.
TRUNCATED_FRAME_CODE = "truncated_final_frame"
DURATION_HEADER_CODE = "duration_header_wrong"
REPAIRABLE_FINDING_CODES: frozenset[str] = frozenset({TRUNCATED_FRAME_CODE, DURATION_HEADER_CODE})
# Fail findings that describe the audit run or the path rather than the bytes: rescanning or
# auditing the file again resolves them, so they never classify a source as damaged.
AUDIT_INCOMPLETE_FINDING_CODES: frozenset[str] = frozenset(
    {
        "stale_inventory",
        "changed_during_audit",
        "unavailable",
        # 0.8.x (unreleased): the storage did not answer (a NAS outage; "nothing was recorded
        # and the file is audited again when it answers"). Before, an audit during an outage
        # called the file damaged, and the duplicates audit refused its group
        # ``kept_copy_damaged`` (found looking into same-audio twins in an incoming folder).
        "unreachable",
        "indirect_path",
        "not_regular",
    }
)
# Every fail-severity code that does not make a source damaged (the SQL filter's exclusion list).
NON_DAMAGE_FAIL_CODES: frozenset[str] = REPAIRABLE_FINDING_CODES | AUDIT_INCOMPLETE_FINDING_CODES

type SourceIntegrityClass = Literal[
    "not_checked", "pass", "attention", "repairable", "damaged", "fail", "outdated"
]

# Short labels for the Library Integrity column and the Review badge.
SOURCE_INTEGRITY_LABELS: dict[str, str] = {
    "not_checked": "Not checked",
    "pass": "Pass",  # nosec B105 # an integrity verdict, not a password
    "attention": "Attention",
    "repairable": "Repairable (lossless repair)",
    "damaged": "Damaged (manual review)",
    "fail": "Fail",
    # 0.8.63: a saved verdict today's audit does not stand behind (domain/audit_currency).
    "outdated": "Checked by an older version: check again",
}

DAMAGED_SOURCE_BADGE = "Damaged source"
# 0.8.63: what an outdated verdict means and how to make it current, in plain words.
OUTDATED_LABEL = SOURCE_INTEGRITY_LABELS["outdated"]
OUTDATED_GUIDANCE = (
    "An older version of the integrity check looked at this file, and "
    "today's check judges some files differently. Check it again: Home > "
    "Check again, Tools > Audio files > Integrity check, or select it in "
    "Library and choose Check audio integrity. The check changes nothing "
    "in the file."
)
DAMAGED_SOURCE_GUIDANCE = (
    "Replace this file with a good copy (from the original CD, a purchase, "
    "a download of the audio itself or a backup), then scan and check it again. BeatNeat doesn't "
    "write to a damaged file automatically: Full Auto refuses it, and Approve All "
    "and approvals of several rows skip it."
)

_NUMBER = r"(\d+(?:[.,]\d+)?)"
_KBPS = re.compile(_NUMBER + r"\s*kbps", re.IGNORECASE)
_SECONDS = re.compile(r"only\s+" + _NUMBER + r"\s*seconds", re.IGNORECASE)
_KHZ = re.compile(_NUMBER + r"\s*kHz", re.IGNORECASE)
_MISMATCH = re.compile(r"differ by\s+" + _NUMBER + r"\s*seconds\s*\(([^)]+)\)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SourceDamage:
    """A source's integrity class and plain-language account of its audit findings."""

    classification: SourceIntegrityClass
    findings: tuple[str, ...] = ()

    @property
    def damaged(self) -> bool:
        return self.classification == "damaged"

    @property
    def label(self) -> str:
        return SOURCE_INTEGRITY_LABELS[self.classification]

    @property
    def summary(self) -> str | None:
        """The damage in one plain-language paragraph, only for a damaged source."""

        return " ".join(self.findings) if self.damaged and self.findings else None


def audit_findings(document: object) -> tuple[tuple[str, str, str], ...]:
    """The ``(code, severity, summary)`` triples of a stored findings document.

    Accepts the persisted JSON text or an already decoded list; anything malformed is ignored
    rather than trusted, exactly as the SQL filter ignores it.
    """

    raw = document
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return ()
    if not isinstance(raw, list):
        return ()
    triples: list[tuple[str, str, str]] = []
    for finding in raw:
        if not isinstance(finding, Mapping):
            continue
        code = finding.get("code")
        severity = finding.get("severity")
        summary = finding.get("summary")
        if isinstance(code, str) and isinstance(severity, str):
            triples.append((code, severity, summary if isinstance(summary, str) else ""))
    return tuple(triples)


def repair_codes(document: object) -> tuple[str, ...]:
    """Only the repairable failures, never free text from a file."""

    return tuple(
        code
        for code, severity, _ in audit_findings(document)
        if severity == "fail" and code in REPAIRABLE_FINDING_CODES
    )


def is_damage_finding(code: str, severity: str) -> bool:
    """Whether one finding makes a failed source damaged (fail severity, not repairable/audit)."""

    return severity == "fail" and code not in NON_DAMAGE_FAIL_CODES


def classify_source_integrity(state: str | None, findings_document: object) -> SourceDamage:
    """Classify one stored audit (``audio_integrity_state`` + ``audio_integrity_findings``)."""

    findings = audit_findings(findings_document)
    classification: SourceIntegrityClass
    if state == OUTDATED_STATE:
        # 0.8.63: the older audit's findings are context, never damage.
        classification = "outdated"
    elif state == "fail":
        if any(is_damage_finding(code, severity) for code, severity, _summary in findings):
            classification = "damaged"
        elif any(
            severity == "fail" and code in REPAIRABLE_FINDING_CODES
            for code, severity, _summary in findings
        ):
            classification = "repairable"
        else:
            classification = "fail"
    elif state in {"pass", "attention"}:
        classification = "pass" if state == "pass" else "attention"
    else:
        classification = "not_checked"
    # Damage first, then the other fail findings, then attention notes, each in audit order.
    ordered = sorted(
        findings,
        key=lambda item: (
            0 if is_damage_finding(item[0], item[1]) else 1 if item[1] == "fail" else 2
        ),
    )
    return SourceDamage(
        classification=classification,
        findings=tuple(
            dict.fromkeys(plain_finding_text(code, summary) for code, _sev, summary in ordered)
        ),
    )


def damaged_source(state: str | None, findings_document: object) -> bool:
    """Whether a stored audit classifies the source as damaged (see the module rule)."""

    return classify_source_integrity(state, findings_document).damaged


def plain_finding_text(code: str, summary: str = "") -> str:
    """One finding in plain language; numbers come from the stored audit summary."""

    phrase = _PLAIN_FINDINGS.get(code)
    if phrase is None:
        text = " ".join(summary.split())
        return text or f"Audit finding {code.replace('_', ' ')}."
    return phrase(summary)


def _fixed(text: str) -> Callable[[str], str]:
    return lambda _summary: text


def _mp4_structure(summary: str) -> str:
    # media-structural-v4 audits since 0.7.40 name a truncated box; older ones say "invalid".
    if summary.startswith("The MP4 container is truncated"):
        return " ".join(summary.split())
    return "The MP4 container is damaged: its structure or media data could not be read."


def _low_bitrate(summary: str) -> str:
    match = _KBPS.search(summary)
    # The audit rounds: 95.6 kb/s is stored as "96 kbps".
    if match is None or float(match.group(1).replace(",", ".")) >= 96:
        return "The bit rate is below the 96 kb/s minimum."
    return f"Bit rate {match.group(1)} kb/s is below the 96 kb/s minimum."


def _very_short(summary: str) -> str:
    match = _SECONDS.search(summary)
    if match is None:
        return "The audio is shorter than 10 seconds."
    return f"Only {match.group(1)} seconds of audio."


def _sample_rate(summary: str) -> str:
    match = _KHZ.search(summary)
    rate = f" {match.group(1)} kHz" if match is not None else ""
    return f"Unusual sample rate{rate} (expected 32, 44.1 or 48 kHz)."


def _mismatch(summary: str) -> str:
    match = _MISMATCH.search(summary)
    if match is None:
        return "The playing time the file claims differs from the audio actually decoded."
    return (
        "The playing time the file claims differs from the audio actually decoded by "
        f"{match.group(1)} s ({match.group(2)})."
    )


def _as_stored(fallback: str) -> Callable[[str], str]:
    def render(summary: str) -> str:
        text = " ".join(summary.split())
        return text or fallback

    return render


_ID3_MALFORMED = _fixed(
    "The ID3 tag at the start of the file is malformed, so the audio could not be located."
)
_PLAIN_FINDINGS: dict[str, Callable[[str], str]] = {
    "mp4_structure_invalid": _mp4_structure,
    "mp4_contains_video": _as_stored("Not an audio-only file: an MP4 video track was found."),
    "mpeg_header_missing": _fixed("No MPEG audio header found near the start of the file."),
    "tail_unconfirmed": _fixed("The end of the audio could not be confirmed as MPEG audio."),
    "trailing_audio_bytes": _fixed("Unexpected bytes follow the last complete audio frame."),
    "truncated_final_frame": _fixed(
        "The last MP3 frame is cut short (repairable: Repair Frames trims it)."
    ),
    # 0.8.x (part D): the summary names the wrong length the header gives.
    "duration_header_wrong": _as_stored(
        "The file's header gives a wrong playing time (repairable: Repair duration header "
        "rewrites it without changing the audio)."
    ),
    "bitrate_missing": _fixed("No audio bit rate could be read."),
    "low_bitrate": _low_bitrate,
    "duration_missing": _fixed("No playing time could be read."),
    "very_short_audio": _very_short,
    "sample_rate_missing": _fixed("No sample rate could be read."),
    "unusual_sample_rate": _sample_rate,
    "channels_invalid": _fixed("No valid mono or stereo channel count could be read."),
    "parser_failed": _fixed("The audio parser could not read the file."),
    "fingerprint_duration_mismatch": _mismatch,
    "leading_frame_bitrate_mismatch": _fixed(
        "The first MP3 frame declares a wrong bit rate, so the header's playing time is "
        "unreliable; the audio itself plays."
    ),
    "id3_header_truncated": _ID3_MALFORMED,
    "id3_header_invalid": _ID3_MALFORMED,
    "id3_size_invalid": _ID3_MALFORMED,
    "id3_bounds_invalid": _ID3_MALFORMED,
    "id3_footer_invalid": _ID3_MALFORMED,
    "empty_file": _fixed("The file is empty (0 bytes)."),
    # 0.7.98 part B: lost audio of every extension (an audit before 0.7.98 said
    # empty_file).
    "zero_length": _fixed("The file has no bytes (zero length): its audio is lost."),
    "read_failed": _fixed("The file could not be read completely."),
    "unavailable": _fixed("The file was unavailable when it was audited."),
    "stale_inventory": _fixed("The file changed after it was scanned; scan and audit it again."),
    "changed_during_audit": _fixed("The file changed while it was audited; audit it again."),
    "indirect_path": _fixed("Symbolic links and reparse points are not audited."),
    "not_regular": _fixed("The path is not a regular file."),
    "large_id3_tag": _fixed(
        "A very large ID3 tag kept an older audit from sampling the start of the audio."
    ),
    # 0.7.41: the structure checks of the FLAC, Ogg, APE and WMA containers. Their summaries
    # name the exact defect (a missing STREAMINFO, a failed CRC, the seconds missing).
    "flac_structure_invalid": _as_stored("The FLAC stream structure is damaged."),
    "flac_truncated": _as_stored(
        "The FLAC file is incomplete: its last frame or samples are missing."
    ),
    "ogg_structure_invalid": _as_stored("The Ogg Vorbis stream structure is damaged."),
    "ogg_unsupported_codec": _as_stored("The Ogg stream is not Vorbis; only Ogg Vorbis is read."),
    "ogg_truncated": _as_stored("The Ogg file is incomplete: its last page is cut short."),
    "ogg_trailing_bytes": _fixed("Unexpected bytes follow the last Ogg page."),
    "ogg_stray_bytes": _as_stored("Bytes that are not Ogg pages lie between the header pages."),
    "ape_structure_invalid": _as_stored("The Monkey's Audio structure is damaged."),
    "ape_truncated": _as_stored(
        "The Monkey's Audio file is incomplete: its frame data is shorter than declared."
    ),
    "asf_structure_invalid": _as_stored("The WMA (ASF) structure is damaged."),
    "asf_truncated": _as_stored(
        "The WMA file is incomplete: its audio data is shorter than its header declares."
    ),
    "asf_contains_video": _as_stored("Not an audio-only file: an ASF video stream was found."),
    # 0.8.62: the Matroska and WebM structure checks (the summary names the defect).
    "matroska_structure_invalid": _as_stored("The Matroska or WebM structure is damaged."),
    "matroska_truncated": _as_stored(
        "The Matroska or WebM file is incomplete: an element is cut short."
    ),
    "matroska_contains_video": _as_stored(
        "Not an audio-only file: a Matroska video track was found."
    ),
    "matroska_encrypted": _as_stored("A Matroska track is encrypted."),
    "matroska_trailing_bytes": _as_stored("Data follows the Matroska Segment."),
    "matroska_index_damaged": _as_stored("The Matroska seek index (SeekHead or Cues) is damaged."),
    "asf_drm_protected": _as_stored(
        "The WMA is DRM-protected; it may not play outside the original licence."
    ),
    "mp2_truncated_final_frame": _fixed(
        "The last MPEG Layer II frame is cut short (about 24 ms; players skip it)."
    ),
    "ogg_end_of_stream_missing": _fixed(
        "The last Ogg page is not marked as the end of the stream; the file may be incomplete."
    ),
    # 0.7.90 (part B): another container under an MP3/MP2 name (its summary names it and the
    # extension its content needs).
    "extension_content_mismatch": _as_stored(
        "The file's bytes are another format than its extension names."
    ),
    # 0.8.x (unreleased; part Y): audio BeatNeat cannot read (domain/unreadable_audio); the
    # stored summary says what to do (and, for a mostly undecodable file, how much decodes).
    "drm_protected": _as_stored(KIND_TEXT["drm_protected"]),
    "audio_all_zero": _as_stored(KIND_TEXT["audio_all_zero"]),
    "not_audio": _as_stored(KIND_TEXT["not_audio"]),
    "mostly_undecodable": _as_stored(KIND_TEXT["mostly_undecodable"]),
}


def damage_codes(findings: Iterable[tuple[str, str, str]]) -> tuple[str, ...]:
    """The finding codes that make a source damaged, in audit order and without repeats."""

    return tuple(
        dict.fromkeys(
            code for code, severity, _summary in findings if is_damage_finding(code, severity)
        )
    )
