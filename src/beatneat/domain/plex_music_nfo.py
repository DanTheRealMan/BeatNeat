"""Write the Kodi-style music metadata fields recommended by Plex.

These are output-only XML documents. Plex's music NFO announcement and the linked Kodi
templates specify the format starting point; they do not guarantee field-by-field import.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar, Final, cast
from xml.etree.ElementTree import Element, SubElement, indent, tostring  # nosec B405

from beatneat.domain.release_identity import canonical_uuid

PLEX_NFO_SUPPORT_NOTE: Final = (
    "Plex reads local NFO files from 1.43.5, but doesn't promise to import every field. "
    "BeatNeat writes the fields documented for this format."
)
MAX_NFO_BYTES: Final = 16 * 1024
_MAX_TEXT_LENGTH: Final = 1024
_INVALID_TEXT: Final = re.compile(r"[\x00-\x1F\uD800-\uDFFF\uFFFE\uFFFF]")


@dataclass(frozen=True, slots=True)
class ArtistNfo:
    """The display name and optional explicit sort name and MusicBrainz artist ID."""

    filename: ClassVar[str] = "artist.nfo"
    name: str
    sort_name: str | None = None
    musicbrainz_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _checked_text(self.name, "artist name"))
        if self.sort_name is not None:
            object.__setattr__(self, "sort_name", _checked_text(self.sort_name, "artist sort name"))
        object.__setattr__(
            self, "musicbrainz_id", _checked_id(self.musicbrainz_id, "MusicBrainz artist ID")
        )

    def to_bytes(self) -> bytes:
        root = Element("artist")
        _field(root, "name", self.name)
        _field(root, "sortname", self.sort_name)
        _field(root, "musicBrainzArtistID", self.musicbrainz_id)
        return _document(root)


@dataclass(frozen=True, slots=True)
class AlbumNfo:
    """One album with one unambiguous album-artist credit."""

    filename: ClassVar[str] = "album.nfo"
    title: str
    artist: ArtistNfo
    release_id: str | None = None
    release_group_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "title", _checked_text(self.title, "album title"))
        object.__setattr__(
            self, "release_id", _checked_id(self.release_id, "MusicBrainz release ID")
        )
        object.__setattr__(
            self,
            "release_group_id",
            _checked_id(self.release_group_id, "MusicBrainz release-group ID"),
        )

    def to_bytes(self) -> bytes:
        root = Element("album")
        _field(root, "title", self.title)
        _field(root, "musicbrainzalbumid", self.release_id)
        _field(root, "musicbrainzreleasegroupid", self.release_group_id)
        credit = SubElement(root, "albumArtistCredits")
        _field(credit, "artist", self.artist.name)
        _field(credit, "musicBrainzArtistID", self.artist.musicbrainz_id)
        return _document(root)


def _checked_text(value: str, field: str) -> str:
    if not isinstance(value, str) or len(value) > _MAX_TEXT_LENGTH or _INVALID_TEXT.search(value):
        raise ValueError(f"The {field} cannot be written as NFO text.")
    text = value.strip()
    if not text:
        raise ValueError(f"The {field} is missing.")
    return text


def _checked_id(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    identifier = canonical_uuid(value)
    if identifier is None:
        raise ValueError(f"The {field} is invalid.")
    return identifier


def _field(parent: Element, name: str, value: str | None) -> None:
    if value is not None:
        SubElement(parent, name).text = value


def _document(root: Element) -> bytes:
    indent(root, space="  ")
    data = cast(bytes, tostring(root, encoding="utf-8", xml_declaration=True)) + b"\n"
    if len(data) > MAX_NFO_BYTES:
        raise ValueError("The NFO document is too large.")
    return data
