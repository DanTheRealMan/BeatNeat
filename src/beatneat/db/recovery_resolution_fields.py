"""The journal fields of a recovery entry's resolution, shared by the three journals (0.8.61).

A recovery-required file, cover or batch Apply is closed append-only by a resolution in the
payload of its latest ``RECOVERY_REQUIRED`` event (``recovery_resolution``):

* ``superseded`` (file and cover journals, 0.7.43 onwards): a later write or inventory snapshot
  proves the entry obsolete; ``superseded_by_kind`` (0.8.61) names what superseded an Apply past
  its intent: a tag write (``metadata``), a cover write (``artwork``) or a truncated-frame repair
  (``repair``);
* ``settled_partial`` (batch journal, 0.7.30): every member committed or never started;
* ``marked_resolved`` (all three, 0.8.61): the user checked the entry's files in Activity's
  Check and resolve and recorded it as resolved. ``resolution_facts`` is the digest of the facts
  they saw (``application/recovery_check``); nothing else changes and no file is written. Undo
  appends the entry's earlier payload again, so the entry needs attention as before.

A stopped Rename (``filename_recovery_events``) also knows ``playlist_saved_elsewhere`` (0.9.11):
another program saved one of its playlists meanwhile. Its songs and its other playlists were
settled, and that playlist stays.
"""

from __future__ import annotations

from typing import Final

RESOLUTION_FACTS_KEY: Final = "resolution_facts"
MARKED_RESOLVED: Final = "marked_resolved"
SUPERSEDED: Final = "superseded"
SETTLED_PARTIAL: Final = "settled_partial"
PLAYLIST_SAVED_ELSEWHERE: Final = "playlist_saved_elsewhere"
FILE_RESOLUTIONS: Final = frozenset({SUPERSEDED, MARKED_RESOLVED})
SUPERSEDING_KINDS: Final = frozenset({"metadata", "artwork", "repair"})
# The payload keys a manual resolution adds; its Undo removes exactly these.
MARKED_RESOLUTION_KEYS: Final = frozenset({"recovery_resolution", RESOLUTION_FACTS_KEY})


def validate_resolution_facts(value: object) -> None:
    """A facts digest: 64 lowercase hexadecimal characters."""

    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ValueError("A recovery resolution's facts digest is malformed.")


def is_closed(payload: object, *, batch: bool = False) -> bool:
    """Whether a recovery-required entry's latest payload closes it (no attention needed)."""

    if not isinstance(payload, dict):
        return False
    resolution = payload.get("recovery_resolution")
    if batch:
        return resolution in {SETTLED_PARTIAL, MARKED_RESOLVED}
    return resolution in {SUPERSEDED, MARKED_RESOLVED}


__all__ = [
    "FILE_RESOLUTIONS",
    "MARKED_RESOLUTION_KEYS",
    "MARKED_RESOLVED",
    "PLAYLIST_SAVED_ELSEWHERE",
    "RESOLUTION_FACTS_KEY",
    "SETTLED_PARTIAL",
    "SUPERSEDED",
    "SUPERSEDING_KINDS",
    "is_closed",
    "validate_resolution_facts",
]
