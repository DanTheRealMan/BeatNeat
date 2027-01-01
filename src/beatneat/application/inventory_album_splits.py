"""Compare only the album facts in an explicit selection of Library snapshots.

InventoryRecord holds normalized scalar labels, not every native credit or release ID.
The separate AlbumTags reader can discard invalid identifiers, so combining it with these
records would not establish release agreement either. This adapter never opens the files,
database or a server; it describes the last supplied scans, not the current bytes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.domain.album_details import MAX_ALBUM_DETAIL_SONGS
from beatneat.domain.library import metadata_inspection_current
from beatneat.domain.media_server_album_splits import (
    AlbumField,
    AlbumFieldEvidence,
    AlbumSplitTrack,
    explain_album_split,
)
from beatneat.domain.pipeline import MetadataState
from beatneat.domain.tag_editor import TagValue
from beatneat.domain.track_list import TrackReference

if TYPE_CHECKING:
    from beatneat.db.repositories import InventoryRecord


@dataclass(frozen=True, slots=True)
class InventoryAlbumSplit:
    """Separate absent and stale records from failed reads and known missing tags."""

    fields: tuple[AlbumFieldEvidence, ...]
    absent: tuple[int, ...]
    stale: tuple[int, ...]
    agreements: tuple[AlbumField, ...]


def _labels(record: InventoryRecord) -> Mapping[str, TagValue] | None:
    values = {
        name: (value,)
        for name, value in (
            ("album", record.album),
            ("album_artist", record.album_artist),
            ("date", record.date),
        )
        if value is not None and value.strip()
    }
    # A record claiming both "no tags" and positive album facts contradicts itself.
    return None if record.status != "ok" and values else values


def inventory_album_split(
    selection: Sequence[TrackReference], records: Mapping[int, InventoryRecord]
) -> InventoryAlbumSplit:
    """Use only the chosen ID/path pairs in InventoryRepository.get_by_ids results."""
    if not 2 <= len(selection) <= MAX_ALBUM_DETAIL_SONGS:
        raise ValueError(f"Choose between 2 and {MAX_ALBUM_DETAIL_SONGS} songs.")
    if len({Path(ref.path) for ref in selection}) != len(selection):
        raise ValueError("Choose each file only once.")

    absent: list[int] = []
    stale: list[int] = []
    tracks: list[AlbumSplitTrack] = []
    for ref in sorted(selection, key=lambda item: item.inventory_id):
        key = ref.inventory_id
        record = records.get(key)
        tags: Mapping[str, TagValue] | None = None
        if record is None:
            absent.append(key)
        elif record.id != key or str(record.path) != ref.path:
            stale.append(key)
        elif record.metadata_state == MetadataState.READ and record.status in {
            "ok",
            "no_id3",
            "no_tags",
        }:
            if not metadata_inspection_current(record.metadata_inspection_version, record.path):
                stale.append(key)
            else:
                tags = _labels(record)
        tracks.append(AlbumSplitTrack(key, tags, identifiers=None))

    # Keep every selected song in the comparison; separate the rows we could not bind from
    # genuine read failures. A lone known value among unknowns is not an agreement.
    unbound = set(absent + stale)
    fields = tuple(
        replace(field, unreadable=tuple(i for i in field.unreadable if i not in unbound))
        for field in explain_album_split(tracks).fields
        if field.name in {"album", "album_artist", "date"}
    )
    agreements = tuple(
        field.name
        for field in fields
        if len(field.groups) == 1 and len(field.groups[0].inventory_ids) == len(selection)
    )
    return InventoryAlbumSplit(fields, tuple(absent), tuple(stale), agreements)
