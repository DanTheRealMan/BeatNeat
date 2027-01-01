"""The Duplicates work queue's groups and the plain words used to explain them."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class CopyPattern:
    id: str
    label: str
    rule: str


PATTERNS: Final[tuple[CopyPattern, ...]] = (
    CopyPattern("identical_files", "Same file twice", "Every copy has the same file bytes."),
    CopyPattern("bitrate", "Higher bit rate", "The kept copy has a higher effective bit rate."),
    CopyPattern(
        "decoder_errors", "Fewer decoder errors", "The kept copy has fewer decoder errors."
    ),
    CopyPattern("complete_audio", "Complete audio", "The kept copy has more complete audio."),
    CopyPattern(
        "not_transcode", "Not a transcode", "The kept copy shows fewer signs of a transcode."
    ),
    CopyPattern(
        "encoding", "VBR or a better encoder", "The encoding comparison favours the kept copy."
    ),
    CopyPattern("location", "Your folder order", "Your folder order favours the kept copy."),
    CopyPattern(
        "folder_fit", "Folder fits its album", "The kept copy's folder fits its tags better."
    ),
    CopyPattern(
        "tag_name_path",
        "Tags, name or path",
        "Reviewed tags, the standard name or the shorter path, then A to Z, decide.",
    ),
    CopyPattern("whole_albums", "Whole albums", "The album rules keep whole albums together."),
    CopyPattern(
        "different_albums",
        "Copies on other albums",
        "Your album settings keep copies that belong to another album.",
    ),
    CopyPattern(
        "format_classes", "Best of each kind", "The best lossless and best lossy copies both stay."
    ),
    CopyPattern(
        "own_copies",
        "Your own copies",
        "You made these copies in the Sound workshop. Your setting leaves them alone.",
    ),
    CopyPattern(
        "other_audio", "Other audio evidence", "Open a group to see which audio evidence decides."
    ),
)


@dataclass(slots=True)
class PatternCount:
    groups: int = 0
    removable_groups: int = 0
    bytes_freed: int = 0

    def document(self, pattern: CopyPattern) -> dict[str, str | int]:
        return {
            "id": pattern.id,
            "label": pattern.label,
            "rule": pattern.rule,
            "groups": self.groups,
            "removable_groups": self.removable_groups,
            "bytes_freed": self.bytes_freed,
        }


PAST_PATTERNS: Final[tuple[CopyPattern, ...]] = (
    CopyPattern(
        "repairable_bitrate",
        "Higher bit rate, repairable finding",
        "The higher-rate copy can be repaired losslessly.",
    ),
    *PATTERNS,
    CopyPattern(
        "unclassified",
        "Ranking reason unavailable",
        "Run Find swaps to classify proposals saved before this comparison recorded reasons.",
    ),
    CopyPattern(
        "different_recording",
        "Another recording",
        "The compared fingerprints support keeping both recordings.",
    ),
)


_STAGE_PATTERNS: Final[dict[str, str]] = {
    "bitrate": "bitrate",
    "integrity.errors": "decoder_errors",
    "completeness": "complete_audio",
    "authenticity": "not_transcode",
    "origin": "not_transcode",
    "encoding": "encoding",
    "location": "location",
    "folder_fit": "folder_fit",
    "tags": "tag_name_path",
    "standard_name": "tag_name_path",
    "path": "tag_name_path",
}


def pattern_from_stage(stage: str | None) -> str:
    """The rail label reflects the comparison that actually eliminated a copy."""
    if stage is None:
        return "other_audio"
    return _STAGE_PATTERNS.get(stage, _STAGE_PATTERNS.get(stage.split(".", 1)[0], "other_audio"))
