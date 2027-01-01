"""The songs of a measurement's scope that no measurement opens (0.9.10).

Audio leveling, BPM and key, and Mood take the songs of the Library folders that are there. This
counts the others by the rule of ``db/left_out_files``:

* **out of reach**: the last scan could not look (its drive, share or folder did not answer).
  Nothing is known of the song, so no page says "Nothing found" for a scope that has one.
* **gone**: a person deleted or moved the file. A page only names it in a quiet line.

A song that the scan found and could not read is neither: the measurement opens it like the
others and says itself what became of it. No drive is asked and no file is opened.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, NamedTuple, Self

from sqlalchemy import false, func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from beatneat.automation.format_conversion_operations import ConversionScope
from beatneat.db.folded_text import folded_text, text_key
from beatneat.db.inventory_scope import library_files, normalize_path, of_album
from beatneat.db.left_out_files import SavedFolder, SavedFolders, left_out_files
from beatneat.db.models import InventoryRecordModel

# A paused measurement keeps the numbers of the moment that its songs were chosen.
LEFT_OUT_ARGUMENT: Final = "_left_out"


class SongsLeftOut(NamedTuple):
    out_of_reach: int = 0
    gone: int = 0

    def document(self) -> dict[str, int]:
        """As the count and the result of a measurement name them."""

        return {"out_of_reach_count": self.out_of_reach, "gone_count": self.gone}

    @classmethod
    def kept(cls, arguments: Mapping[str, object]) -> Self | None:
        """The numbers that a measurement was started with; None from an earlier version."""

        saved = arguments.get(LEFT_OUT_ARGUMENT)
        if not isinstance(saved, Mapping):
            return None
        return cls(int(saved["out_of_reach_count"]), int(saved["gone_count"]))


def songs_left_out(
    session: Session,
    scope: ConversionScope,
    roots: Sequence[Path],
    *,
    where: Sequence[ColumnElement[bool]] = (),
) -> SongsLeftOut:
    """Count them in ``scope``. ``roots`` are the folders whose songs the measurement takes, and
    ``where`` narrows the scope as the tool does."""

    song = InventoryRecordModel
    narrowed = [*where]
    if scope.suffixes:
        narrowed.append(_named([f".{suffix.lstrip('.').lower()}" for suffix in scope.suffixes]))
    if scope.album is not None:
        narrowed.append(of_album(song, scope.album))
        if scope.album_artist is not None:
            artist = text_key(func.coalesce(song.album_artist, song.artist))
            narrowed.append(artist == folded_text(scope.album_artist))
    lost_songs = [song.status == "unavailable", *narrowed]
    paths: list[str] | None = None
    if scope.paths is not None:
        paths = sorted({normalize_path(path) for path in scope.paths})
    elif scope.album is not None:
        # An index knows the album. Why a song was not found is only in its wide row, so the
        # query below may only look at the album's own.
        paths = list(session.scalars(select(song.normalized_path).where(*lost_songs)))
    if paths is not None:
        chosen = func.json_each(json.dumps(paths)).table_valued("value")
        lost_songs.append(song.normalized_path.in_(select(chosen.c.value)))
    lost = left_out_files(session, folder=scope.folder, where=tuple(lost_songs))
    waiting = 0
    # A chosen song or folder is always in a folder that is there.
    away = SavedFolders.read(session).away if scope.paths is None and scope.folder is None else ()
    if away:
        # Their songs stay as they were until a scan has ended.
        statement = select(func.count(song.id)).where(
            _below(away),
            ~_below([SavedFolder.of(root) for root in roots]),
            *library_files(session),
            *narrowed,
        )
        waiting = int(session.scalar(statement) or 0)
    return SongsLeftOut(lost.unreachable + waiting, lost.gone)


def _below(folders: Sequence[SavedFolder]) -> ColumnElement[bool]:
    return or_(false(), *(folder.rows(InventoryRecordModel) for folder in folders))


def _named(suffixes: Sequence[str] | frozenset[str]) -> ColumnElement[bool]:
    name = func.lower(InventoryRecordModel.filename)
    return or_(*(name.endswith(suffix, autoescape=True) for suffix in sorted(suffixes)))


__all__ = ["LEFT_OUT_ARGUMENT", "SongsLeftOut", "songs_left_out"]
