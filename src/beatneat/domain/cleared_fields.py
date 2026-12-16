"""Fields a values row clears (0.7.96, part B; ``reviewer_values_clear``).

Before 0.7.96 a values row (a reviewer's ``review.decisions.record`` or a tranche row) could only
set fields: values refuse empty text, so a stale date on a grouping that should carry no date
(rule (cp): Test Tones, Comedy) could not be removed. A row's
``clear`` names the fields to remove: the date, the genre, the track number (with its total) or
the disc number (with its total). Title and artist can never be cleared (every decision names
them), nor album or album artist (an album write sets them).

The decision keeps the cleared fields (``review_decision_clears``, migration 0077); the write's
manifest carries them (``managed_values.cleared``, only when set, so every other manifest keeps
its identity) with ``None`` for each cleared value; a database guard binds the two; the writers
remove the frames (``None`` already means "absent" for these fields); the journal's tag
before-state lists the cleared fields' frames first; and the write keeps its verified backup
whatever ``backup_strategy`` says, so Undo restores them.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Final

CLEARABLE_FIELDS: Final[tuple[str, ...]] = ("date", "genre", "track", "disc")
# The tag-preservation fields (``audio/tag_preservation.CORE_FIELDS``) each clear removes.
TAG_FIELDS: Final[dict[str, str]] = {
    "date": "date",
    "genre": "genre",
    "track": "track",
    "disc": "disc",
}
# The values-row keys a clear conflicts with (a field cannot be both set and cleared).
VALUE_KEYS: Final[dict[str, tuple[str, ...]]] = {
    "date": ("date",),
    "genre": ("genre",),
    "track": ("track_number", "track_total", "track"),
    "disc": ("disc_number", "disc_total", "disc"),
}


def normalize_clear(value: object) -> tuple[str, ...]:
    """The sorted, distinct fields a ``clear`` list names; refuses anything else."""

    if value is None:
        return ()
    if isinstance(value, str) or not isinstance(value, Iterable):
        raise ValueError("clear is a list of field names (date, genre, track, disc).")
    names: list[str] = []
    for item in value:
        if not isinstance(item, str) or item not in CLEARABLE_FIELDS:
            raise ValueError(
                f"clear names only {', '.join(CLEARABLE_FIELDS)}; title, artist, album and "
                f"album artist cannot be cleared: {item!r}."
            )
        names.append(item)
    if len(names) != len(set(names)):
        raise ValueError("clear names a field twice.")
    return tuple(sorted(names))


def conflicts(clear: Iterable[str], values: Iterable[str]) -> list[str]:
    """The cleared fields a values row also sets."""

    supplied = set(values)
    return [name for name in clear if supplied & set(VALUE_KEYS[name])]


def clears_document(clear: Iterable[str]) -> str:
    """The canonical JSON stored with the decision and compared with the manifest."""

    return json.dumps(sorted(clear), separators=(",", ":"))


def parse_clears_document(text: str | None) -> tuple[str, ...]:
    if not text:
        return ()
    return normalize_clear(json.loads(text))


__all__ = [
    "CLEARABLE_FIELDS",
    "TAG_FIELDS",
    "VALUE_KEYS",
    "clears_document",
    "conflicts",
    "normalize_clear",
    "parse_clears_document",
]
