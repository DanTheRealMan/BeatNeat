"""Published Plex observations for an exact inventory scope. No Plex I/O happens here."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import Final
from uuid import uuid4

_STORE: Final = "plex-review-facts-v1.sqlite3"
_SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS refreshes (
    key TEXT PRIMARY KEY,
    comparison_id TEXT NOT NULL,
    server_id TEXT NOT NULL,
    library_key TEXT NOT NULL,
    configuration TEXT NOT NULL,
    cursor INTEGER NOT NULL DEFAULT 0,
    published_at TEXT
);
CREATE TABLE IF NOT EXISTS plex_facts (
    refresh TEXT NOT NULL REFERENCES refreshes(key) ON DELETE CASCADE,
    inventory_id INTEGER NOT NULL,
    normalized_path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    modified_time_ns INTEGER NOT NULL,
    rating_key TEXT NOT NULL,
    guid TEXT,
    rating REAL,
    plays INTEGER NOT NULL,
    playlist_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (refresh, inventory_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS marked_groups (
    refresh TEXT NOT NULL REFERENCES refreshes(key) ON DELETE CASCADE,
    group_id TEXT NOT NULL,
    PRIMARY KEY (refresh, group_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS playlist_reads (
    refresh TEXT NOT NULL REFERENCES refreshes(key) ON DELETE CASCADE,
    playlist_key TEXT NOT NULL,
    PRIMARY KEY (refresh, playlist_key)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS playlist_membership (
    refresh TEXT NOT NULL,
    playlist_key TEXT NOT NULL,
    inventory_id INTEGER NOT NULL,
    PRIMARY KEY (refresh, playlist_key, inventory_id),
    FOREIGN KEY (refresh, playlist_key) REFERENCES playlist_reads(refresh, playlist_key)
        ON DELETE CASCADE
) WITHOUT ROWID;
"""


@dataclass(frozen=True, slots=True)
class PlexFactIdentity:
    inventory_id: int
    normalized_path: str
    size_bytes: int
    modified_time_ns: int


@dataclass(frozen=True, slots=True)
class PlexFact:
    identity: PlexFactIdentity
    rating_key: str
    guid: str | None
    rating: float | None
    plays: int
    playlist_count: int = 0


@dataclass(frozen=True, slots=True)
class PlexFactsScope:
    comparison_id: str
    server_id: str
    library_key: str
    configuration: str

    def parameters(self) -> tuple[str, str, str, str]:
        return self.comparison_id, self.server_id, self.library_key, self.configuration


@dataclass(frozen=True, slots=True)
class PlexFactsRefresh:
    key: str
    cursor: int


@dataclass(frozen=True, slots=True)
class PlexMarkedGroups:
    comparison_id: str | None = None
    observed_at: str | None = None
    group_ids: frozenset[str] = frozenset()


class PlexFactsStore:
    """A derived cache. Stop leaves checkpoints. Only a complete refresh replaces the view."""

    def __init__(self, cache_dir: Path) -> None:
        self._path = cache_dir / _STORE

    @contextmanager
    def _open(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        if write:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self._path)
        else:
            connection = sqlite3.connect(self._path.absolute().as_uri() + "?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        with closing(connection), connection:
            if write:
                connection.execute("PRAGMA foreign_keys = ON")
                connection.executescript(_SCHEMA)
                connection.execute("BEGIN IMMEDIATE")
            else:
                connection.execute("BEGIN")
            yield connection

    def open_refresh(self, scope: PlexFactsScope) -> PlexFactsRefresh:
        with self._open(write=True) as db:
            pending = db.execute(
                "SELECT key, cursor FROM refreshes WHERE published_at IS NULL "
                "AND comparison_id = ? AND server_id = ? AND library_key = ? AND configuration = ?",
                scope.parameters(),
            ).fetchone()
            if pending is not None:
                return PlexFactsRefresh(pending["key"], pending["cursor"])
            db.execute("DELETE FROM refreshes WHERE published_at IS NULL")
            key = uuid4().hex
            db.execute(
                "INSERT INTO refreshes (key, comparison_id, server_id, library_key, configuration) "
                "VALUES (?, ?, ?, ?, ?)",
                (key, *scope.parameters()),
            )
            return PlexFactsRefresh(key, 0)

    def checkpoint(
        self, refresh: PlexFactsRefresh, facts: Iterable[PlexFact], cursor: int
    ) -> PlexFactsRefresh:
        if cursor <= refresh.cursor:
            raise ValueError("Invalid Plex read checkpoint.")
        with self._open(write=True) as db:
            pending = db.execute(
                "UPDATE refreshes SET cursor = ? WHERE key = ? AND published_at IS NULL "
                "AND cursor = ?",
                (cursor, refresh.key, refresh.cursor),
            )
            if pending.rowcount != 1:
                raise ValueError("The Plex read changed. Start a new refresh.")
            db.executemany(
                "INSERT OR REPLACE INTO plex_facts "
                "(refresh, inventory_id, normalized_path, size_bytes, modified_time_ns, "
                "rating_key, guid, rating, plays) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    (
                        refresh.key,
                        fact.identity.inventory_id,
                        fact.identity.normalized_path,
                        fact.identity.size_bytes,
                        fact.identity.modified_time_ns,
                        fact.rating_key,
                        fact.guid,
                        fact.rating,
                        fact.plays,
                    )
                    for fact in facts
                ),
            )

        return PlexFactsRefresh(refresh.key, cursor)

    def staged(self, refresh: PlexFactsRefresh) -> tuple[PlexFact, ...]:
        with self._open() as db:
            rows = db.execute(
                "SELECT * FROM plex_facts WHERE refresh = ? ORDER BY inventory_id", (refresh.key,)
            )
            return tuple(self._fact(row) for row in rows)

    def staged_playlist_keys(self, refresh: PlexFactsRefresh) -> frozenset[str]:
        with self._open() as db:
            rows = db.execute(
                "SELECT playlist_key FROM playlist_reads WHERE refresh = ?", (refresh.key,)
            )
            return frozenset(row["playlist_key"] for row in rows)

    def checkpoint_playlist(
        self, refresh: PlexFactsRefresh, key: str, inventory_ids: Iterable[int]
    ) -> None:
        with self._open(write=True) as db:
            added = db.execute(
                "INSERT OR IGNORE INTO playlist_reads (refresh, playlist_key) "
                "SELECT key, ? FROM refreshes WHERE key = ? AND published_at IS NULL "
                "AND cursor = ?",
                (key, refresh.key, refresh.cursor),
            )
            if added.rowcount != 1:
                raise ValueError("The Plex read changed. Start a new refresh.")
            db.executemany(
                "INSERT INTO playlist_membership (refresh, playlist_key, inventory_id) "
                "VALUES (?, ?, ?)",
                ((refresh.key, key, item) for item in inventory_ids),
            )

    def staged_playlist_counts(
        self, refresh: PlexFactsRefresh, keys: Iterable[str]
    ) -> dict[int, int]:
        with self._open() as db:
            rows = db.execute(
                "SELECT inventory_id, count(*) AS playlists FROM playlist_membership "
                "WHERE refresh = ? AND playlist_key IN (SELECT value FROM json_each(?)) "
                "GROUP BY inventory_id",
                (refresh.key, json.dumps(list(keys))),
            )
            return {row["inventory_id"]: row["playlists"] for row in rows}

    def publish(
        self, refresh: PlexFactsRefresh, playlists: Mapping[int, int], groups: Iterable[str]
    ) -> None:
        with self._open(write=True) as db:
            changed = db.execute(
                "UPDATE refreshes SET published_at = ? WHERE key = ? AND published_at IS NULL "
                "AND cursor = ?",
                (datetime.now(UTC).isoformat(timespec="seconds"), refresh.key, refresh.cursor),
            )
            if changed.rowcount != 1:
                raise ValueError("The Plex read changed. Start a new refresh.")
            db.executemany(
                "UPDATE plex_facts SET playlist_count = ? WHERE refresh = ? AND inventory_id = ?",
                ((count, refresh.key, item) for item, count in playlists.items()),
            )
            db.executemany(
                "INSERT INTO marked_groups (refresh, group_id) VALUES (?, ?)",
                ((refresh.key, group) for group in groups),
            )
            db.execute(
                "DELETE FROM refreshes WHERE published_at IS NOT NULL AND key <> ?", (refresh.key,)
            )

    @staticmethod
    def _active(db: sqlite3.Connection, configuration: str) -> sqlite3.Row | None:
        row: sqlite3.Row | None = db.execute(
            "SELECT key, comparison_id, published_at FROM refreshes "
            "WHERE configuration = ? AND published_at IS NOT NULL",
            (configuration,),
        ).fetchone()
        return row

    @staticmethod
    def _fact(row: sqlite3.Row) -> PlexFact:
        return PlexFact(
            PlexFactIdentity(
                row["inventory_id"],
                row["normalized_path"],
                row["size_bytes"],
                row["modified_time_ns"],
            ),
            row["rating_key"],
            row["guid"],
            row["rating"],
            row["plays"],
            row["playlist_count"],
        )

    def facts(
        self, configuration: str, identities: Sequence[PlexFactIdentity]
    ) -> dict[int, PlexFact]:
        """Get exact current inventory observations by stable ID for details and list views."""
        try:
            with self._open() as db:
                snapshot = self._active(db, configuration)
                if snapshot is None:
                    return {}
                found: dict[int, PlexFact] = {}
                for batch in batched(identities, 128):
                    expected = {identity.inventory_id: identity for identity in batch}
                    if not expected:
                        continue
                    rows = db.execute(
                        "SELECT * FROM plex_facts WHERE refresh = ? "
                        "AND inventory_id IN (SELECT value FROM json_each(?))",
                        (snapshot["key"], json.dumps(list(expected))),
                    )
                    for row in rows:
                        fact = self._fact(row)
                        identifier = fact.identity.inventory_id
                        if fact.identity == expected[identifier]:
                            found[identifier] = fact
                return found
        except sqlite3.Error:
            return {}

    def duplicate_groups(
        self, configuration: str, *, include_groups: bool = True
    ) -> PlexMarkedGroups:
        try:
            with self._open() as db:
                snapshot = self._active(db, configuration)
                if snapshot is None:
                    return PlexMarkedGroups()
                groups = (
                    db.execute(
                        "SELECT group_id FROM marked_groups WHERE refresh = ?", (snapshot["key"],)
                    )
                    if include_groups
                    else ()
                )
                return PlexMarkedGroups(
                    snapshot["comparison_id"],
                    snapshot["published_at"],
                    frozenset(row["group_id"] for row in groups),
                )
        except sqlite3.Error:
            return PlexMarkedGroups()
