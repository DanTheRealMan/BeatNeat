"""Which songs are new in the Library, for a recipe that takes them by itself (0.9.11).

A song is new when it came after the recipe was switched on and its tags are finished. A file
that BeatNeat made, and a song that only moved to another folder, are not new. Each song that the
recipe was through with is kept by its path, so that it is never taken twice.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import Final, Literal, NamedTuple

from sqlalchemy import DateTime, bindparam, select, text
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import library_files, normalize_path
from beatneat.db.models import AppSettingModel, InventoryRecordModel, ProviderCacheEntryModel
from beatneat.db.repositories import ProviderCacheRepository, pipeline_outcome
from beatneat.db.settings_repository import SOUND_NEW_SONGS_SINCE_KEY

# ``held``: the song waits for the rest of its album, and is taken when more of it comes.
type SongEnd = Literal["done", "held", "left", "not_new", "removed"]

_THROUGH: Final = "sound-new-songs"
_FINISHED: Final = ("applied", "no_changes")
_AT_ONCE: Final = 400
_MADE: Final = text(
    "SELECT source_path, run_id, json_extract(payload_document, '$.details.target'), "
    "json_extract(payload_document, '$.details.retire_source'), "
    "json_extract(payload_document, '$.details.write_kind') FROM format_conversion_events "
    "WHERE event_type = 'STARTED' AND occurred_at >= :since"
).bindparams(bindparam("since", type_=DateTime(timezone=True)))
_SOUND_RUNS: Final = text(
    "SELECT claimed_run FROM format_conversion_plans "
    'WHERE claimed_run IS NOT NULL AND substr(plan_document, 1, 15) = \'{"kind":"sound"\''
)


class NewSong(NamedTuple):
    key: str
    path: Path


class _Made(NamedTuple):
    """A file that BeatNeat made: from which song, and whether it took that song's place."""

    source: str
    replaced: bool


class NewSongStore:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    def since(self) -> datetime | None:
        """When the recipe was switched on."""

        with self._sessions() as session:
            row = session.get(AppSettingModel, SOUND_NEW_SONGS_SINCE_KEY)
            if row is None:
                return None
            try:
                found = datetime.fromisoformat(row.value)
            except ValueError:
                return None
        return found if found.tzinfo is not None else found.replace(tzinfo=UTC)

    def start(self, now: datetime) -> None:
        """Songs count from now on. For settings that didn't come from this program."""

        with self._sessions.begin() as session:
            row = session.get(AppSettingModel, SOUND_NEW_SONGS_SINCE_KEY)
            if row is None:
                row = AppSettingModel(key=SOUND_NEW_SONGS_SINCE_KEY)
                session.add(row)
            row.value, row.updated_at = now.astimezone(UTC).isoformat(), now

    def fresh(self, since: datetime, limit: int) -> tuple[list[NewSong], list[NewSong]]:
        """New songs that nobody was through with yet, and those that only look new."""

        record = InventoryRecordModel
        known = select(ProviderCacheEntryModel.cache_key).where(
            ProviderCacheEntryModel.provider == _THROUGH
        )
        with self._sessions() as session:
            rows = session.execute(
                select(
                    record.normalized_path,
                    record.path,
                    record.size_bytes,
                    record.modified_time_ns,
                )
                .where(
                    record.discovered_at > since,
                    *library_files(session),
                    pipeline_outcome(session).in_(_FINISHED),
                    record.normalized_path.not_in(known),
                )
                .order_by(record.normalized_path)
                .limit(limit)
            ).all()
            if not rows:
                return [], []
            made = self._made(session, since)
            origins = {made[row[0]].source for row in rows if row[0] in made}
            came = self._came(session, origins)
            there = self._there_before(session, since, [row[2] for row in rows])
        new: list[NewSong] = []
        old: list[NewSong] = []
        for key, path, size, modified in rows:
            made_from = made.get(key)
            before = (size, modified) in there
            if made_from is not None:
                start = came.get(made_from.source)
                before = not made_from.replaced or start is None or start <= since
            (old if before else new).append(NewSong(key, Path(path)))
        return new, old

    @staticmethod
    def _made(session: Session, since: datetime) -> dict[str, _Made]:
        """The files that BeatNeat made since. One that got only another loudness, or other
        tags, is still the song that came."""

        sound = set(session.scalars(_SOUND_RUNS))
        found: dict[str, _Made] = {}
        for source, run_id, target, replaced, kind in session.execute(_MADE, {"since": since}):
            if kind is None and target is not None:
                made = _Made(normalize_path(source), bool(replaced) and run_id not in sound)
                found[normalize_path(target)] = made
        return found

    @staticmethod
    def _came(session: Session, keys: Iterable[str]) -> dict[str, datetime]:
        """When these songs came. One that was replaced is still known."""

        record, found = InventoryRecordModel, dict[str, datetime]()
        for some in batched(sorted(keys), _AT_ONCE):
            for key, came in session.execute(
                select(record.normalized_path, record.discovered_at).where(
                    record.normalized_path.in_(some)
                )
            ):
                found[key] = came if came.tzinfo is not None else came.replace(tzinfo=UTC)
        return found

    @staticmethod
    def _there_before(
        session: Session, since: datetime, sizes: Sequence[int]
    ) -> set[tuple[int, int]]:
        """The size and the time of songs that were there before: a song that only moved to
        another folder, or whose folder got another name, still has both."""

        record, found = InventoryRecordModel, set[tuple[int, int]]()
        for some in batched(sorted(set(sizes)), _AT_ONCE):
            for size, modified in session.execute(
                select(record.size_bytes, record.modified_time_ns).where(
                    record.discovered_at <= since, record.size_bytes.in_(some)
                )
            ):
                found.add((int(size), int(modified)))
        return found

    def waiting_beside(self, songs: Sequence[NewSong]) -> list[NewSong]:
        """The held songs in the folders of these songs, for an album that came in parts."""

        folders = {os.path.dirname(song.key) + os.sep for song in songs}
        entry, found = ProviderCacheEntryModel, list[NewSong]()
        with self._sessions() as session:
            for folder in sorted(folders):
                rows = session.scalars(
                    select(InventoryRecordModel)
                    .join(entry, entry.cache_key == InventoryRecordModel.normalized_path)
                    .where(
                        entry.provider == _THROUGH,
                        entry.payload.contains('"end":"held"', autoescape=True),
                        entry.cache_key >= folder,
                        entry.cache_key < folder[:-1] + chr(ord(os.sep) + 1),
                        *library_files(session),
                    )
                )
                found += [
                    NewSong(row.normalized_path, Path(row.path))
                    for row in rows
                    if os.path.dirname(row.normalized_path) + os.sep == folder
                ]
        return found

    def through(self, ends: Mapping[str, SongEnd], run_id: str | None = None) -> None:
        """The recipe is through with these songs, by their key."""

        with self._sessions.begin() as session:
            cache = ProviderCacheRepository(session)
            for key, end in ends.items():
                cache.upsert(provider=_THROUGH, key=key, payload={"end": end, "run": run_id})


__all__ = ["NewSong", "NewSongStore", "SongEnd"]
