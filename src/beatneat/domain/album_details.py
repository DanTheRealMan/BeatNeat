"""Copy album details (0.9.8): the fields a person may copy from one song to other songs.

``automation/album_details.py`` reads the chosen fields from the song to copy from and previews
them on the other selected songs: tags through the tag editor's preview and transaction, the
cover through the artwork transaction. This module holds only the request shapes.
"""

from __future__ import annotations

from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from beatneat.domain.track_list import MAX_TRACK_LIST_ENTRIES, TrackReference

type AlbumDetailField = Literal[
    "album",
    "album_artist",
    "date",
    "genre",
    "publisher",
    "disc_number",
    "disc_total",
    "track_total",
    "cover",
]
ALBUM_DETAIL_FIELDS: Final[tuple[AlbumDetailField, ...]] = (
    "album",
    "album_artist",
    "date",
    "genre",
    "publisher",
    "disc_number",
    "disc_total",
    "track_total",
    "cover",
)
# Ticked when the person opens Copy album details: everything but the disc number, which differs
# between the discs of one album.
DEFAULT_ALBUM_DETAIL_FIELDS: Final[tuple[AlbumDetailField, ...]] = tuple(
    field for field in ALBUM_DETAIL_FIELDS if field != "disc_number"
)
MAX_ALBUM_DETAIL_SONGS: Final = MAX_TRACK_LIST_ENTRIES


class AlbumDetailsPreviewRequest(BaseModel):
    """``library.tags.album_details.preview``: copy ``fields`` from ``source`` to ``tracks``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: TrackReference
    tracks: tuple[TrackReference, ...] = Field(min_length=1, max_length=MAX_ALBUM_DETAIL_SONGS)
    fields: tuple[AlbumDetailField, ...] = Field(
        default=DEFAULT_ALBUM_DETAIL_FIELDS, min_length=1, max_length=len(ALBUM_DETAIL_FIELDS)
    )
    navidrome_write_now: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        ids = [track.inventory_id for track in self.tracks]
        if len(set(ids)) != len(ids):
            raise ValueError("Choose each song only once.")
        if self.source.inventory_id in ids:
            raise ValueError("Choose the song to copy from apart from the songs to change.")
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("Name each field once.")
        return self


class AlbumDetailsExecuteRequest(BaseModel):
    """``library.tags.album_details.execute``: write one confirmed copy."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    confirmation_id: str = Field(strict=True, pattern=r"^[a-f0-9]{64}$")
    navidrome_write_now: bool = Field(default=False, strict=True)
