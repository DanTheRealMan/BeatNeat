"""Why a file's audio cannot be read, in plain words (0.8.x, unreleased; part Y).

Example: of 272 never-identified files whose fingerprint had failed, 61 stayed
unreadable on the current fingerprint chain. They fall into five kinds, recorded with the failure
(``inventory_records.fingerprint_failure_kind``, migration 0090) by
``application/fingerprint_service`` and named in plain words wherever a person reads them (Library
Details, Review's Why area, Library health and Home, reports and the activity log). The automation
API, MCP and CLI carry the codes.

* ``drm_protected``: Windows Media DRM (an ASF Content Encryption Object or Extended Content
  Encryption Object; 24 WMA files) or an MP4 with FairPlay-protected sample entries (``drms``,
  ``sinf``, an ``.m4p`` file). Nothing but the original licence decodes it.
* ``audio_all_zero``: the decoded audio is digital silence throughout, the frames' audio bytes
  are zero (or one other byte value), or zero bytes fill the file from a first block of about a
  second to its end (0.8.34: 7 MP3s with valid tags and their first 16 KiB of frames).
* ``not_audio``: no audio stream, or the bytes behind the tags are text, a Windows program, a
  database or unknown data (about 22 MP3s).
* ``mostly_undecodable``: the error-tolerant decode covers less than half of the expected length.
* ``damaged_frames``: anything else the fingerprint tool cannot read.

The audio-integrity audit (``application/audio_integrity``) turns the first four into fail
findings with the same codes, so a file with no audio is never rated Pass and
``review.damaged_sources.list`` lists it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal

type UnreadableKind = Literal[
    "drm_protected", "audio_all_zero", "not_audio", "mostly_undecodable", "damaged_frames"
]

UNREADABLE_KINDS: Final[tuple[str, ...]] = (
    "drm_protected",
    "audio_all_zero",
    "not_audio",
    "mostly_undecodable",
    "damaged_frames",
)
# The kinds the integrity audit reports as fail findings (``damaged_frames`` is the audit's own
# frame findings, or none it can see in its bounded samples).
FINDING_KINDS: Final[frozenset[str]] = frozenset(
    {"drm_protected", "audio_all_zero", "not_audio", "mostly_undecodable"}
)
# Below this share of the expected length decoding, a file is mostly undecodable.
MOSTLY_UNDECODABLE_SHARE: Final = 0.5

# A table column's short label.
KIND_LABELS: Final[Mapping[str, str]] = {
    "drm_protected": "Copy-protected (DRM)",
    "audio_all_zero": "All zeros",
    "not_audio": "Not audio",
    "mostly_undecodable": "Mostly unreadable",
    "damaged_frames": "Damaged audio frames",
}
# The sentence a person reads: what is wrong and what to do.
KIND_TEXT: Final[Mapping[str, str]] = {
    "drm_protected": (
        "Copy-protected (DRM) \N{EM DASH} BeatNeat cannot read it. Use another copy or "
        "rip the disc again."
    ),
    "audio_all_zero": (
        "The audio is all zeros: nothing to play. Use another copy, a backup, or rip the disc "
        "again."
    ),
    "not_audio": (
        "Not audio: the file holds no sound (text, a program or other data behind its tags). Use "
        "another copy."
    ),
    "mostly_undecodable": (
        "Mostly unreadable: less than half of its playing time decodes. Use another copy or a "
        "backup."
    ),
    "damaged_frames": (
        "Damaged audio frames: the fingerprint tool cannot read it. Use another copy or a backup."
    ),
}
# What a not-audio file holds, from ``audio/unreadable_audio.sniff_unreadable``'s detail.
CONTENT_WORDS: Final[Mapping[str, str]] = {
    "text": "text",
    "program": "a Windows program",
    "database": "a database",
    "zeros": "only zero bytes",
    "unknown": "unknown data",
    "no_audio_stream": "no audio stream",
}


def is_kind(value: object) -> bool:
    return isinstance(value, str) and value in UNREADABLE_KINDS


def kind_label(kind: str | None) -> str:
    """The short label ("Copy-protected (DRM)"); "" for no kind."""

    return KIND_LABELS.get(kind or "", "")


def kind_text(kind: str | None, decoded_share: float | None = None) -> str:
    """The plain sentence for ``kind`` ("" for no kind); a mostly undecodable file says how much
    of it decodes."""

    if not kind:
        return ""
    text = KIND_TEXT.get(kind, "")
    if kind == "mostly_undecodable" and decoded_share is not None and 0 <= decoded_share < 1:
        percent = max(0, min(99, round(decoded_share * 100)))
        text = (
            f"Mostly unreadable: only {percent} % of its playing time decodes. Use another copy "
            "or a backup."
        )
    return text


def finding_summary(kind: str, decoded_share: float | None = None, detail: str = "") -> str:
    """The integrity finding's stored summary for one kind (at most 500 characters)."""

    text = kind_text(kind, decoded_share)
    if kind == "not_audio" and detail in CONTENT_WORDS:
        text = (
            f"Not audio: the file holds {CONTENT_WORDS[detail]}, not sound. Use another copy."
            if detail != "no_audio_stream"
            else "Not audio: the file has no audio stream. Use another copy."
        )
    return text[:500]


__all__ = [
    "CONTENT_WORDS",
    "FINDING_KINDS",
    "KIND_LABELS",
    "KIND_TEXT",
    "MOSTLY_UNDECODABLE_SHARE",
    "UNREADABLE_KINDS",
    "UnreadableKind",
    "finding_summary",
    "is_kind",
    "kind_label",
    "kind_text",
]
