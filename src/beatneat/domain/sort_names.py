"""Exact artist sorts and their release evidence for one confirmed write."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from beatneat.domain.album_frames import ALBUM_ARTIST_SORT, names_various_artists
from beatneat.domain.artist_credit import primary_artist_credit
from beatneat.domain.artist_names import loose_spelling_key, split_featured_credit
from beatneat.domain.release_identity import VARIOUS_ARTISTS_ID, canonical_uuid

type SortStatus = Literal[
    "ready", "present", "needs_research", "unsupported", "mismatch", "no_release"
]
SORT_LOOKUP_UNAVAILABLE = "MusicBrainz couldn't be reached."
PROTECTED_SORT = "An older tag or several possible sort names are kept."
_REASONS = {
    "no_release": "No release was approved.",
    "ready": "From the approved MusicBrainz release.",
    "present": "Both sort names are already filled.",
    "needs_research": "Needs research first. The saved release lacks a matching sort name.",
    "unsupported": "Sort names are not supported for this file.",
    "mismatch": "The saved credits do not match this song.",
}


def valid_spelling(value: object) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= 500
        and value.strip() == value
        and value.isprintable()
    )


def stale_album_artist_values(values: tuple[str, ...]) -> bool:
    """Only an entire set of compilation placeholders can become one free slot."""
    return bool(values) and all(
        isinstance(value, str) and valid_spelling(value.strip()) and names_various_artists(value)
        for value in values
    )


def _main_artist_key(credit: str) -> str:
    # Review also recognizes a guest inside brackets or a "duet with" credit.
    featured = split_featured_credit(credit)
    return loose_spelling_key(primary_artist_credit(featured.primary if featured else credit))


def sort_belongs_to_old_artist(
    old: str | None,
    new: str | None,
    existing: str,
    original_ids: tuple[str, ...],
    written_ids: tuple[str, ...],
) -> bool:
    """A guest or spelling edit never frees the main artist's sort slot."""
    if not old or not new or _main_artist_key(old) == _main_artist_key(new):
        return False
    if original_ids and original_ids == written_ids:
        return False
    if loose_spelling_key(existing) == loose_spelling_key(new):
        return False

    def words(value: str) -> list[str]:
        return sorted(loose_spelling_key(word) for word in re.findall(r"[^\W_]+", value))

    return words(existing) != words(new)


@dataclass(frozen=True, slots=True)
class SortNames:
    """Role spellings in the proposed values or in the exact prior values of a sort plan."""

    artist_sort: str | None = None
    album_artist_sort: str | None = None

    def __post_init__(self) -> None:
        if self.artist_sort is None and self.album_artist_sort is None:
            raise ValueError("At least one sort name is required.")
        for name in (self.artist_sort, self.album_artist_sort):
            if name is not None and not valid_spelling(name):
                raise ValueError("A sort name must be printable text of up to 500 characters.")

    def fields(self) -> frozenset[str]:
        return frozenset(
            name
            for name, value in (
                ("artist_sort", self.artist_sort),
                (ALBUM_ARTIST_SORT, self.album_artist_sort),
            )
            if value is not None
        )

    def document(self) -> dict[str, str | None]:
        return {"artist_sort": self.artist_sort, "album_artist_sort": self.album_artist_sort}

    @classmethod
    def from_document(cls, raw: object) -> SortNames:
        if not isinstance(raw, dict) or set(raw) != {"artist_sort", "album_artist_sort"}:
            raise ValueError("Invalid sort name fields.")
        return cls(raw["artist_sort"], raw["album_artist_sort"])


@dataclass(frozen=True, slots=True)
class SortNamePlan:
    """Bind both spellings and the precise artist IDs to the confirmed manifest."""

    status: SortStatus
    values: SortNames | None = None
    release_id: str | None = None
    recording_id: str | None = None
    artist_id: str | None = None
    album_artist_id: str | None = None
    artist_reason: str | None = None
    album_artist_reason: str | None = None
    cleared_album_artist_sort: str | None = None
    # Bind repetitions and surrounding whitespace exactly, even though Review shows one name.
    cleared_album_artist_values: tuple[str, ...] = ()
    # Native slots belonging to a different artist, separate from compilation cleanup.
    previous: SortNames | None = field(default=None, metadata={"omit_if_none": True})

    def __post_init__(self) -> None:
        if self.previous is not None and (
            not isinstance(self.previous, SortNames)
            or (self.previous.album_artist_sort and self.cleared_album_artist_sort)
            or self.status in {"unsupported", "present"}
        ):
            raise ValueError("Invalid previous sort names.")
        if self.cleared_album_artist_sort is not None and not (
            valid_spelling(self.cleared_album_artist_sort)
            and names_various_artists(self.cleared_album_artist_sort)
        ):
            raise ValueError("Only the album write's stale Various Artists sort can be cleared.")
        originals = self.cleared_album_artist_values
        if not isinstance(originals, tuple) or (
            originals
            and (
                not stale_album_artist_values(originals)
                or self.cleared_album_artist_sort != originals[0].strip()
            )
        ):
            raise ValueError("The original album sorts must all be Various Artists.")
        if not isinstance(self.status, str) or self.status not in _REASONS:
            raise ValueError("Unknown sort name status.")
        if (self.status == "ready") != (self.values is not None):
            raise ValueError("Only a ready sort name plan can contain changes.")
        if self.values is not None and not isinstance(self.values, SortNames):
            raise ValueError("Invalid sort name values.")
        for item in (self.release_id, self.recording_id, self.artist_id, self.album_artist_id):
            if item is not None and canonical_uuid(item) != item:
                raise ValueError("Invalid MusicBrainz ID in the sort name plan.")
        if self.values is not None and (not self.release_id or not self.recording_id):
            raise ValueError("Sort names need both a release and a recording.")
        for name, artist_id, reason in (
            (
                self.values.artist_sort if self.values is not None else None,
                self.artist_id,
                self.artist_reason,
            ),
            (
                self.values.album_artist_sort if self.values is not None else None,
                self.album_artist_id,
                self.album_artist_reason,
            ),
        ):
            if reason is not None and not valid_spelling(reason):
                raise ValueError("Invalid explanation for a missing sort name.")
            if (name is None) != (artist_id is None) or artist_id == VARIOUS_ARTISTS_ID:
                raise ValueError("Each sort name needs one matching artist ID.")
            if name is not None and reason is not None:
                raise ValueError("An artist cannot be both skipped and included.")

    @property
    def reason(self) -> str:
        return _REASONS[self.status]

    def changes(self) -> dict[str, dict[str, str | None]]:
        changes = {}
        for name, old, new in (
            (
                "artist_sort",
                self.previous.artist_sort if self.previous else None,
                self.values.artist_sort if self.values is not None else None,
            ),
            (
                "album_artist_sort",
                self.cleared_album_artist_sort
                or (self.previous.album_artist_sort if self.previous else None),
                self.values.album_artist_sort if self.values is not None else None,
            ),
        ):
            if old is not None or new is not None:
                changes[name] = {"current": old, "planned": new}
        return changes

    @property
    def needs_research(self) -> bool:
        """A partial plan can still lack evidence for its other role."""
        return self.status == "needs_research" or any(
            reason
            and (reason.startswith("Needs research first.") or reason == SORT_LOOKUP_UNAVAILABLE)
            for reason in (self.artist_reason, self.album_artist_reason)
        )

    def document(self) -> dict[str, object]:
        return {
            "status": self.status,
            "values": self.values.document() if self.values is not None else None,
            "release_id": self.release_id,
            "recording_id": self.recording_id,
            "artist_id": self.artist_id,
            "album_artist_id": self.album_artist_id,
            "artist_reason": self.artist_reason,
            "album_artist_reason": self.album_artist_reason,
            "cleared_album_artist_sort": self.cleared_album_artist_sort,
            "cleared_album_artist_values": list(self.cleared_album_artist_values),
            **({"previous": self.previous.document()} if self.previous else {}),
        }

    @classmethod
    def from_document(cls, raw: object) -> SortNamePlan:
        keys = set(cls.__dataclass_fields__) - {"previous"}
        if not isinstance(raw, dict) or set(raw) not in (
            keys,
            keys | {"previous"},
            keys - {"cleared_album_artist_values"},
            keys - {"cleared_album_artist_sort", "cleared_album_artist_values"},
        ):
            raise ValueError("Invalid sort name plan.")
        data = dict(raw)
        if "previous" in data:
            data["previous"] = SortNames.from_document(data["previous"])
        if "cleared_album_artist_values" in data:
            originals = data["cleared_album_artist_values"]
            if not isinstance(originals, list):
                raise ValueError("Invalid original album sort list.")
            data["cleared_album_artist_values"] = tuple(originals)
        if data["values"] is not None:
            data["values"] = SortNames.from_document(data["values"])
        return cls(**data)
