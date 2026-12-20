"""Genres over time: plays from every library manager that keeps them (Plex, JRiver, Kodi).

A *plays source* reads how often each Library track was played in one program, read-only:

* **Plex** (``PlexPlays``, 0.8.64): the Plex plays cache (``db/plex_plays``), filled by a
  whole-library read of the configured Plex music library (``application/plex_plays``: every
  track's play count, the server's play history and its accounts), matched by the track's
  normalised path through the Plex mapping (its size and modification time may differ: Plex
  keeps an item's plays when BeatNeat rewrites its tags). Whose plays count is the
  ``account`` (Everyone, the default, or one account by name; the
  ``genres_over_time_plays_account`` setting when none is given); ``read_dated`` gives the
  plays by the year played (the history's dates; the owner's plays from before the history
  have none). Until 0.8.63 Plex plays came from the Duplicates snapshot (``db/plex_facts``),
  which holds only the tracks of one saved duplicate comparison.
* **JRiver Media Center and Kodi** (``HistoryCopyPlays``): the daily read-only copy of each
  program's ratings and plays (migration 0150's ``media_server_history_copies`` and
  ``media_server_history_entries``), matched by the file's normalised path, from the newest
  completed copy of each connection set up in Settings (``HistoryConnection``: the
  connection's journal scope and its mapped folders on this computer). Only files in those
  folders count: a copy's row for a file outside them (an older mapping), for a file the
  Library does not hold, or of a connection no longer in Settings is ignored. Kodi devices
  that share one library are copied once (through the first device), so their plays are
  never counted twice. A database without those tables simply has no plays from them.

``plays_sources`` lists the sources a Library can have; each figure reports every source's
plays and how many tracks have any (``PlaysSourceInfo``), so the views can show plays per source
and in total. How several sources combine into one count per track is the
``genres_over_time_plays`` setting (``combine``): ``sum`` (the default: every program's plays
added), ``highest`` (the largest count any one program has: no double counting when programs
share play counts) or ``per_source`` (the same total as ``sum``; the views show each source
beside it).

**Which copy.** Each source also names the copy it reads (``version``: Plex's configuration,
the account and its last published read, or JRiver's and Kodi's newest completed copies),
so a figure is remembered per copy: a new read or daily copy is read at the next figure, without
any change to the Library. A copy that could not be read is never kept as empty. A copy that
could not be named (its version unreadable, such as Plex's published read while the cache can't
be read) is no identity: nothing counted from it is remembered. Each copy's time (``read_at``)
comes from the same read as its counts.

Nothing here writes, and nothing is sent anywhere: every source is a local copy.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time
from itertools import batched
from pathlib import Path
from typing import Any, Final, Literal, Protocol

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.genre_history.models import PlaysSourceInfo

type Factory = sessionmaker[Session]
type PlaysCombine = Literal["sum", "highest", "per_source"]
PLAYS_COMBINES: Final[tuple[PlaysCombine, ...]] = ("sum", "highest", "per_source")
DEFAULT_PLAYS_COMBINE: Final[PlaysCombine] = "sum"
SOURCE_LABELS: Final[Mapping[str, str]] = {
    "plex": "Plex",
    "jriver": "JRiver Media Center",
    "kodi": "Kodi",
}
_CHUNK: Final = 900
# A source whose copy could not be named: never kept, read again next time.
_UNREADABLE: Final = ("unreadable",)


@dataclass(frozen=True, slots=True)
class SourcePlays:
    """One source's plays per track id, when the copy was made and a note when it has none.
    0.8.64 (review T1016g): ``unreadable``, its copy could not be read for this figure."""

    plays: Mapping[int, int]
    read_at: datetime | None = None
    note: str = ""
    unreadable: bool = False


class PlaysSource(Protocol):
    """A program whose plays a figure can count (see the module)."""

    @property
    def source(self) -> str: ...

    @property
    def label(self) -> str: ...

    def read(self, factory: Factory, ids: Sequence[int]) -> SourcePlays: ...


def source_version(source: PlaysSource, factory: Factory) -> object:
    """The copy ``source`` reads now (its ``version``, when it has one); a source without
    one is kept per cube as before."""

    version = getattr(source, "version", None)
    if not callable(version):
        return None
    try:
        return version(factory)
    except Exception:  # a copy that cannot be named now: read it, but keep nothing
        return _UNREADABLE


def unreadable_version(version: object) -> bool:
    return version == _UNREADABLE


def unreadable_key(copies: Iterable[object]) -> bool:
    """0.8.64 (review T1016e): whether a plays key (``GenreCube.plays_key``: each source and
    the version of its copy) holds a copy that could not be named, so nothing counted from it
    can be remembered under it."""

    return any(
        isinstance(entry, tuple) and len(entry) == 2 and unreadable_version(entry[1])
        for entry in copies
    )


def _aware(value: object) -> datetime | None:
    """A stored time as an aware datetime (SQLite returns text to a textual query)."""

    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return None


def _paths(factory: Factory, ids: Sequence[int]) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    with factory() as session:
        connection = session.connection()
        for batch in batched(ids, _CHUNK):
            rows = connection.execute(
                text(
                    "SELECT id, normalized_path FROM inventory_records "
                    "WHERE id IN (SELECT value FROM json_each(:ids))"
                ),
                {"ids": json.dumps(list(batch))},
            )
            found.extend((int(record), str(path)) for record, path in rows)
    return found


@dataclass(frozen=True, slots=True)
class DatedPlays:
    """0.8.64: one source's plays by the year they were played, per track id (the plays
    without a date are the rest of the track's plays), with the plays in all per track id
    (``plays``) from the same read, so a figure's totals and dates are of one copy."""

    years: Mapping[int, Mapping[int, int]]
    read_at: datetime | None = None
    plays: Mapping[int, int] = field(default_factory=dict)
    note: str = ""


@dataclass(frozen=True, slots=True)
class PlexPlays:
    """Plex's plays from the Plex plays cache (``db/plex_plays``; see the module).
    ``account``: "" for everyone in the Plex Home, else one account's name."""

    data_dir: Path
    configuration: str
    account: str = ""
    source: str = "plex"
    label: str = "Plex"
    since: int | None = None

    def version(self, _factory: Factory) -> object:
        """The configuration, the account and the last published read (another configuration
        or account, or a newer read, even within the same second, is another copy)."""

        identity = (
            self.configuration,
            self.account,
            _plex_published(self.data_dir, self.configuration),
        )
        return identity if self.since is None else (*identity, self.since)

    def _plays(
        self, factory: Factory, ids: Sequence[int]
    ) -> tuple[dict[int, Any], datetime | None, str]:
        from beatneat.application.plex_plays import library_key_of, plays_by_path
        from beatneat.db.plex_plays import PlexPlaysStore

        store = PlexPlaysStore(self.data_dir)
        snapshot = (
            store.snapshot(self.configuration)
            if self.since is None
            else store.snapshot(self.configuration, since=self.since)
        )
        if snapshot is None:
            return {}, None, "Plex plays have not been read yet."
        library = plays_by_path(snapshot, self.account)
        found: dict[int, Any] = {}
        for record, path in _paths(factory, ids):
            plays = library.by_path.get(library_key_of(path))
            if plays is not None and plays.total > 0:
                found[record] = plays
        return found, library.read_at, library.note

    def _total(self, plays: Any) -> int:
        return int(plays.total if self.since is None else sum(plays.years.values()))

    def read(self, factory: Factory, ids: Sequence[int]) -> SourcePlays:
        found, read_at, note = self._plays(factory, ids)
        return SourcePlays(
            {record: self._total(plays) for record, plays in found.items()}, read_at, note
        )

    def read_dated(self, factory: Factory, ids: Sequence[int]) -> DatedPlays:
        """The plays by year and in all, from one read of the cache."""

        found, read_at, note = self._plays(factory, ids)
        return DatedPlays(
            {record: plays.years for record, plays in found.items() if plays.years},
            read_at,
            {record: self._total(plays) for record, plays in found.items()},
            note,
        )


def recent_start() -> date:
    today = date.today()
    start = (
        today.replace(year=today.year - 1, day=min(28, today.day))
        if (today.month == 2 and today.day == 29)
        else today.replace(year=today.year - 1)
    )
    return start


def period_note(sources: Sequence[PlaysSource]) -> str:
    since = next((s.since for s in sources if isinstance(s, PlexPlays)), None)
    start = recent_start() if since is None else datetime.fromtimestamp(since).date()
    return f"Plays since {start.day} {start:%B %Y}."


def recent_plays_sources(sources: Sequence[PlaysSource]) -> tuple[PlaysSource, ...]:
    since = int(datetime.combine(recent_start(), time.min).timestamp())
    return tuple(
        replace(source, since=since) for source in sources if isinstance(source, PlexPlays)
    )


def _plex_published(data_dir: Path, configuration: str) -> str | None:
    """The key of the last published read (each read has its own; None: none). 0.8.64 (review
    T1016e): a cache that can't be read just now raises (``PlexPlaysUnreadable``), so
    ``source_version`` names that copy unreadable rather than taking it for no read."""

    from beatneat.db.plex_plays import PlexPlaysStore

    read = PlexPlaysStore(data_dir).published(configuration)
    return None if read is None else read.key


@dataclass(frozen=True, slots=True)
class HistoryConnection:
    """One connection whose copy counts: its journal scope (``server_scope``), its mapped
    folders on this computer, as normalised paths (``normalize_path``), and (0.8.63,
    T1002) each folder's server folder as the program names it (``server_path_key``),
    in the same order."""

    scope: str
    roots: tuple[str, ...]
    server_roots: tuple[str, ...] = ()

    def holds(self, path_key: str) -> bool:
        return any(_within(path_key, root) for root in self.roots)

    def matches(self, path_key: str, server_path: str) -> bool:
        """Whether a copied row is this connection's now: its file is in a mapped folder,
        and the program named it under that folder's current server folder (a mapping
        pointed at another server folder makes the old rows no match)."""

        from beatneat.db.media_server_follow_up import server_path_key, server_path_under

        best = -1
        for index, root in enumerate(self.roots):
            if _within(path_key, root) and (best < 0 or len(root) > len(self.roots[best])):
                best = index
        if best < 0:
            return False
        if best >= len(self.server_roots):
            return True
        return server_path_under(server_path_key(server_path), self.server_roots[best])


def _within(path_key: str, root: str) -> bool:
    if path_key == root:
        return True
    prefix = root if root.endswith((os.sep, "/")) else root + os.sep
    return path_key.startswith(prefix)


@dataclass(frozen=True, slots=True)
class HistoryCopyPlays:
    """JRiver's or Kodi's plays from the newest completed daily copy of each connection.

    ``connections`` names the connections that count and their mapped folders (see the
    module); None counts every connection's newest copy, as it holds them (no settings)."""

    server: str
    connections: tuple[HistoryConnection, ...] | None = None
    source: str = ""
    label: str = ""

    def __post_init__(self) -> None:
        if self.server not in {"jriver", "kodi"}:
            raise ValueError("A history copy is JRiver's or Kodi's.")
        object.__setattr__(self, "source", self.source or self.server)
        object.__setattr__(self, "label", self.label or SOURCE_LABELS[self.server])

    def version(self, factory: Factory) -> object:
        """The newest completed copy of each counted connection (a new daily copy is another),
        and the connections and folders that count (a changed connection is another)."""

        with factory() as session:
            connection = session.connection()
            if not _history_tables(connection):
                return (self.connections, ())
            return (
                self.connections,
                tuple(
                    sorted(
                        (str(copy), str(stamp)) for copy, stamp, _scope in self._copies(connection)
                    )
                ),
            )

    def _scopes(self) -> dict[str, HistoryConnection] | None:
        if self.connections is None:
            return None
        return {connection.scope: connection for connection in self.connections}

    def _copies(self, connection: Any) -> list[Any]:
        """The newest completed copy of each counted connection: (id, finished, scope)."""

        scopes = self._scopes()
        return [
            row
            for row in connection.execute(
                text(
                    "SELECT copy_id, finished_at, server_scope "
                    "FROM media_server_history_copies AS copies "
                    "WHERE server = :server AND status = 'completed' AND started_at = ("
                    "SELECT MAX(started_at) FROM media_server_history_copies AS newest "
                    "WHERE newest.server_scope = copies.server_scope "
                    "AND newest.status = 'completed')"
                ),
                {"server": self.server},
            ).all()
            if scopes is None or str(row[2]) in scopes
        ]

    def read(self, factory: Factory, ids: Sequence[int]) -> SourcePlays:
        by_scope = self._scopes()
        if by_scope is not None and not by_scope:
            return SourcePlays({}, None, f"{self.label} is not set up in Settings.")
        with factory() as session:
            connection = session.connection()
            # One read transaction: the copies and their entries from one snapshot.
            with suppress(Exception):
                connection.exec_driver_sql("BEGIN")
            if not _history_tables(connection):
                return SourcePlays({}, None, f"{self.label} is not connected in this version.")
            copies = self._copies(connection)
            if not copies:
                return SourcePlays(
                    {}, None, f"No daily copy of {self.label}'s plays has been made yet."
                )
            found: dict[int, int] = {}
            wanted = set(ids)
            for copy_id, _finished, scope in copies:
                held = by_scope.get(str(scope)) if by_scope is not None else None
                rows = connection.execute(
                    text(
                        "SELECT tracks.id, entries.path_key, entries.server_path, "
                        "entries.plays "
                        "FROM media_server_history_entries AS entries "
                        "JOIN inventory_records AS tracks "
                        "ON tracks.normalized_path = entries.path_key "
                        "WHERE entries.copy_id = :copy AND entries.plays > 0"
                    ),
                    {"copy": copy_id},
                )
                for record, path_key, server_path, plays in rows:
                    if record not in wanted:
                        continue
                    if held is not None and not held.matches(str(path_key), str(server_path)):
                        continue  # outside the connection's current mapping
                    found[int(record)] = found.get(int(record), 0) + int(plays)
        finished = [stamp for stamp in (_aware(value) for _copy, value, _scope in copies) if stamp]
        return SourcePlays(found, max(finished) if finished else None)


def _history_tables(connection: Any) -> bool:
    present = connection.execute(
        text(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name IN "
            "('media_server_history_copies', 'media_server_history_entries')"
        )
    ).scalar_one()
    return bool(present == 2)


def plays_sources(
    settings: object, data_dir: Path | None, account: str | None = None
) -> tuple[PlaysSource, ...]:
    """The plays sources a Library can have: Plex when it is set up (its plays cache is in
    ``data_dir``; whose plays: ``account``, else the ``genres_over_time_plays_account``
    setting), then JRiver and Kodi when Settings has a connection for them that is on, with an
    address and mapped folders (their copies are in the database). Without readable settings no
    JRiver or Kodi copy counts."""

    found: list[PlaysSource] = []
    if data_dir is not None:
        try:
            from beatneat.automation.duplicate_plex_refresh import configuration_key

            configuration = configuration_key(settings)  # type: ignore[arg-type]
        except Exception:  # Plex is not set up (or the settings are not readable)
            configuration = None
        if configuration is not None:
            chosen = (
                account
                if account is not None
                else str(getattr(settings, "genres_over_time_plays_account", "") or "")
            )
            found.append(PlexPlays(data_dir, configuration, chosen.strip()))
    found.extend(_history_sources(settings))
    return tuple(found)


def _history_sources(settings: object) -> tuple[HistoryCopyPlays, ...]:
    from beatneat.config import UserSettings

    if not isinstance(settings, UserSettings):
        # 0.8.63 (T1002): without readable settings no connection is known, so no copy
        # counts (reads.plays_settings_problem says why on the figure).
        return ()
    found: list[HistoryCopyPlays] = []
    for server, connections in (
        ("jriver", _jriver_connections(settings)),
        ("kodi", _kodi_connections(settings)),
    ):
        if connections:
            found.append(HistoryCopyPlays(server, connections))
    return tuple(found)


def _connection(scope: str, mappings: Sequence[object]) -> HistoryConnection:
    """A connection's scope with its mapped folders and their server folders, in order."""

    from beatneat.db.inventory_scope import normalize_path
    from beatneat.db.media_server_follow_up import server_path_key

    pairs = [
        (
            normalize_path(Path(str(getattr(mapping, "local_root", "")))),
            server_path_key(str(getattr(mapping, "server_root", ""))),
        )
        for mapping in mappings
        if getattr(mapping, "local_root", "")
    ]
    return HistoryConnection(
        scope, tuple(local for local, _ in pairs), tuple(server for _, server in pairs)
    )


def _jriver_connections(settings: object) -> tuple[HistoryConnection, ...]:
    from beatneat.application.jriver_follow_up import JRiverSettings

    try:
        view = JRiverSettings.of(settings)  # type: ignore[arg-type]
        if not view.connection.enabled or not view.configured:
            return ()
        return (_connection(view.scope, view.connection.mappings),)
    except ValueError:  # an address that no longer parses: nothing counts
        return ()


def _kodi_connections(settings: object) -> tuple[HistoryConnection, ...]:
    from beatneat.application.kodi_follow_up import kodi_devices

    found: list[HistoryConnection] = []
    for view in kodi_devices(settings):  # type: ignore[arg-type]
        try:
            if view.connection.enabled and view.configured:
                found.append(_connection(view.scope, view.connection.mappings))
        except ValueError:
            continue
    return tuple(found)


def combine_plays(per_source: Sequence[Sequence[int]], combine: str) -> list[int]:
    """One play count per track from each source's counts (see the module)."""

    if not per_source:
        return []
    if combine == "highest":
        return [max(values) for values in zip(*per_source, strict=True)]
    return [sum(values) for values in zip(*per_source, strict=True)]


def source_info(source: PlaysSource, values: Sequence[int], read: SourcePlays) -> PlaysSourceInfo:
    return PlaysSourceInfo(
        source=source.source,
        label=source.label,
        tracks=sum(1 for value in values if value > 0),
        plays=sum(values),
        read_at=read.read_at,
        note=read.note,
        unreadable=read.unreadable,
    )


class PlaysUnreadable(ValueError):
    """0.8.64 (review T1016g): a figure's plays (or their dates) could not be read just now,
    so what it would open can't be counted: never an empty list of tracks. A ``ValueError``,
    so the automation interfaces refuse with its sentence, as for their other refusals."""


def _unread_sentence(label: str) -> str:
    return f"{label}'s plays could not be read."


def unreadable_plays(label: str) -> SourcePlays:
    """A source whose copy could not be read for this figure: no plays, and a note saying so
    (0.8.64, review T1016f: ``unread_note`` tells it from a copy never read)."""

    return SourcePlays({}, None, _unread_sentence(label), unreadable=True)


def unread_info(info: PlaysSourceInfo) -> PlaysSourceInfo:
    """0.8.64 (review T1016g): ``info`` of a source whose plays could be read but not their
    dates: for a figure by the year played that is plays that could not be read."""

    return replace(info, note=_unread_sentence(info.label), unreadable=True)


def unread_names(sources: Sequence[PlaysSourceInfo]) -> str:
    """The sources whose plays could not be read, in words ("Plex's"; "" when none)."""

    return " and ".join(f"{info.label}'s" for info in sources if info.unreadable)


def unread_note(sources: Sequence[PlaysSourceInfo]) -> str:
    """0.8.64 (reviews T1016f, T1016g): the headline of a figure for which a source's plays
    (or their dates) could not be read (as that source's own line says), else "": such a
    figure says so, never that no plays have been read, nor that a year has none."""

    names = unread_names(sources)
    if not names:
        return ""
    return f"{names} plays could not be read just now; they are read again next time."


__all__ = [
    "DEFAULT_PLAYS_COMBINE",
    "PLAYS_COMBINES",
    "SOURCE_LABELS",
    "DatedPlays",
    "HistoryConnection",
    "HistoryCopyPlays",
    "PlaysCombine",
    "PlaysSource",
    "PlaysUnreadable",
    "PlexPlays",
    "SourcePlays",
    "combine_plays",
    "plays_sources",
    "source_info",
    "source_version",
    "unread_info",
    "unread_names",
    "unread_note",
    "unreadable_key",
    "unreadable_plays",
    "unreadable_version",
]
