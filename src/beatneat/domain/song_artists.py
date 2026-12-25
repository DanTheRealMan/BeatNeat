"""Separate credited artists for a song. The display credit remains a single string."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Final
from unicodedata import category

from beatneat.domain.release_identity import VARIOUS_ARTISTS_ID, canonical_uuid
from beatneat.domain.sort_names import valid_spelling
from beatneat.domain.various_artists import is_various_artists_name

MAX_ARTISTS: Final = 32
ID3V23_REASON: Final = (
    "This file's tag version can't hold a list that servers read. Nothing was added."
)
ID3V24_NOTE: Final = (
    "Some old car stereos and older Windows versions show such files without title or artist."
)
# The tag before a confirmed change to ID3v2.4, as people read it. A new tag has no version yet.
_SWITCH_FROM: Final = {"id3v23": "ID3v2.3", "untagged": None}
ID3V24_NAME: Final = "ID3v2.4"
_REASONS = {
    "ready": "From the approved MusicBrainz recording.",
    "cleared": "The separate artists belong to the previous credit.",
    "protected": "The existing list of artists is kept.",
    "present": "Already filled.",
    "needs_research": "Needs research first. The complete recording credit is missing.",
    "guest_title": "The guest is in the title, by your setting.",
    "missing_id": "MusicBrainz has no ID for one of the artists.",
    "changed": "The credit changed since your approval.",
    "unsupported": "Separate artists are not supported for this file.",
    "mismatch": "The artist credit or IDs do not match the approved recording.",
    "single": "Only collaborations need a separate list.",
    "id3v23": ID3V23_REASON,
    "id3v23_kept": (
        "This tag holds older data without an exact place in ID3v2.4. "
        "Its version stays and nothing was added."
    ),
    "id3v23_backup": (
        "Changing the tag to ID3v2.4 needs full backups, and yours are off. Nothing was added."
    ),
    "unsafe": "An older tag or several possible credits are kept.",
    "secondary": "Another tag in the file also holds the artist.",
    "kept_artist": "You kept the artist, so the list stays as it is.",
    "invalid": "The artist credit cannot be stored as a separate list.",
}
# The tag version is the only thing in the way of the list.
ID3V23_STATUSES: Final = frozenset({"id3v23", "id3v23_kept", "id3v23_backup"})
_LISTS = ("artist_ids", "values", "previous", "previous_ids", "main_names", "existing")


def valid_artist_text(text: object, *, limit: int = 500) -> bool:
    """Keep written forms such as Persian half-spaces, but require one line of text."""
    return (
        isinstance(text, str)
        and 0 < len(text) <= limit
        and text.strip() == text
        and not any(category(char) in {"Cc", "Cs", "Zl", "Zp"} for char in text)
    )


def valid_names(names: tuple[str, ...]) -> bool:
    return 2 <= len(names) <= MAX_ARTISTS and all(
        valid_artist_text(n) and not is_various_artists_name(n) for n in names
    )


def valid_ids(ids: tuple[str, ...]) -> bool:
    return (
        len(ids) <= MAX_ARTISTS
        and all(isinstance(i, str) and canonical_uuid(i) == i for i in ids)
        and VARIOUS_ARTISTS_ID not in ids
        and len(set(ids)) == len(ids)
    )


@dataclass(frozen=True, slots=True)
class SongArtistPlan:
    """An ordered, all-or-nothing list. Only a proved earlier credit frees an occupied field."""

    status: str
    native: str = "unsupported"
    display: str | None = None
    artist_ids: tuple[str, ...] = ()
    values: tuple[str, ...] = ()
    recording_id: str | None = None
    release_id: str | None = None
    previous: tuple[str, ...] = ()
    previous_ids: tuple[str, ...] = ()
    previous_decision: str | None = None
    main_names: tuple[str, ...] = ()
    existing: tuple[str, ...] = ()
    # Set only when this list also moves the file's tag to ID3v2.4, by the person's own choice.
    switch_from: str | None = field(default=None, metadata={"omit_if_none": True})

    def __post_init__(self) -> None:
        if (
            not isinstance(self.status, str)
            or self.status not in _REASONS
            or self.native not in ("id3v23", "id3v24", "vorbis", "mp4", "unsupported")
            or any(not isinstance(getattr(self, k), tuple) for k in _LISTS)
            or not valid_ids(self.artist_ids)
            or not valid_ids(self.previous_ids)
            or any(
                i is not None and canonical_uuid(i) != i
                for i in (self.release_id, self.recording_id)
            )
            or (self.display is not None and not valid_artist_text(self.display, limit=4096))
            or (self.previous_decision is not None and not valid_spelling(self.previous_decision))
            or (
                self.existing
                and (
                    len(self.existing) > MAX_ARTISTS
                    or not all(map(valid_artist_text, self.existing))
                )
            )
        ):
            raise ValueError("Invalid song artist evidence.")
        if (
            bool(self.values) != (self.status == "ready")
            or (self.status == "cleared" and not self.previous)
            or bool(self.previous) != bool(self.previous_decision)
            or len(self.previous) != len(self.previous_ids)
            or (
                self.previous
                and (
                    not valid_names(self.previous)
                    or (
                        self.artist_ids == self.previous_ids
                        and self.native != "id3v23"
                        and (not self.values or self.values == self.previous)
                    )
                )
            )
            or (
                self.main_names
                and (
                    len(self.main_names) != len(self.values)
                    or not all(map(valid_artist_text, self.main_names))
                )
            )
            or (
                self.values
                and (
                    not valid_names(self.values)
                    or len(self.values) != len(self.artist_ids)
                    or not self.display
                    or not self.recording_id
                    or not self.release_id
                )
            )
            or (
                (self.values or self.previous)
                and (
                    self.native == "unsupported"
                    or (
                        self.native == "id3v23"
                        and self.status != "cleared"
                        and self.switch_from is None
                    )
                    or self.existing
                    or self.status not in ("ready", "cleared")
                )
            )
        ):
            raise ValueError("Invalid separate song artists.")
        if self.switch_from is not None and (
            self.switch_from not in _SWITCH_FROM
            or self.native != "id3v23"
            or not self.values
            or (self.previous and self.switch_from != "id3v23")
        ):
            raise ValueError("Only an added list can change the tag version.")

    @property
    def reason(self) -> str:
        if self.native == "id3v23" and self.status == "cleared":
            return "The old list was removed. This file's tag version can't hold a new one."
        reason = _REASONS[self.status]
        if self.status in {"protected", "unsafe"} and self.existing:
            return "Separate artists stay as they are: " + "; ".join(self.existing)
        if self.previous and self.values:
            reason = "Replace the previous credit's separate artists. " + reason
        for name, main in zip(self.values, self.main_names, strict=False):
            if name != main:
                reason += f" {main} is credited as {name}."
        if self.switch_from is not None:
            reason += f" The tag becomes {ID3V24_NAME}."
        return reason

    def changes(self) -> dict[str, dict[str, list[str] | None]]:
        if not self.values and not self.previous:
            return {}
        changes: dict[str, dict[str, list[str] | None]] = {
            "song_artists": {
                "current": list(self.previous) or None,
                "planned": list(self.values) or None,
            }
        }
        if self.switch_from is not None:
            before = _SWITCH_FROM[self.switch_from]
            changes["tag_version"] = {
                "current": [before] if before else None,
                "planned": [ID3V24_NAME],
            }
        return changes

    def document(self) -> dict[str, object]:
        """Every field, and the version change only when there is one (older plans have none)."""
        return {
            item.name: list(value)
            if isinstance(value := getattr(self, item.name), tuple)
            else value
            for item in fields(self)
            if item.name != "switch_from" or self.switch_from is not None
        }

    @classmethod
    def from_document(cls, raw: object) -> SongArtistPlan:
        names = {item.name for item in fields(cls)}
        if (
            not isinstance(raw, dict)
            or raw.keys() - {"switch_from"} != names - {"switch_from"}
            or ("switch_from" in raw and raw["switch_from"] is None)
        ):
            raise ValueError("Invalid separate song artists.")
        data = dict(raw)
        for key in _LISTS:
            if not isinstance(data[key], list):
                raise ValueError("Expected a list of song artist details.")
            data[key] = tuple(data[key])
        return cls(**data)
