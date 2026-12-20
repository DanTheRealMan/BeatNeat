"""The Plex plays store (one file beside the inventory). No Plex I/O happens here.

The Genre explorer, the Library's Plex filter and a track's details read Plex plays, ratings
and matches from this file, which ``application/plex_plays`` fills from a whole-library read of
the configured Plex music library:

* ``reads``: one row per read, for one Plex configuration (``configuration``: the digest of
  the saved Plex settings, ``db/settings_repository.plex_configuration_digest``), with the
  server's identity, when it started and when it was published, and the account the token
  belongs to (``token_account``; see below). Only a published read counts; publishing a read
  removes every older one (and every other configuration's rows). Review T1011f: whether every
  page of its history named its total (``history_total_named``; nothing else of an answer is
  kept).
* ``items``: each track of that read: its rating key, each part's file as a Library path key
  (the Plex path mapped to this computer, ``db/inventory_scope.normalize_path``, NFC), and the
  token's account's play count, last played time and rating. Files outside the mapping are not
  kept (``reads.outside`` counts their tracks).
* ``accounts``: the server's accounts at that read (id and name; names stay in this cache).
* ``history``: each play of the server's play history (account, rating key, when), per
  configuration and server, kept across reads: a later read only adds plays, listing a
  recent window again (``listed``: the plays a read listed again; for Read all plays again,
  every play it listed). A read's new
  plays are staged (``staged``: the read's key) and join the published history in the same
  transaction that publishes the read; each play also keeps the path its item had then, so a
  play still counts when Plex gives the same file a new item.
* ``read_all_again`` (0.8.64): per configuration, the last
  Read all plays again, chosen or automatic: when it ended, its result (``replaced``, ``kept``
  with the reason, ``failed`` or ``stopped``), the plays it dropped, and when it last replaced
  the plays (``replaced_at``, which the schedule counts from); and the night the schedule last
  started one (``tried_on``, so a night tries once). A cache written before it gains it at its
  next write; until then it reads as none.
* ``claim``: which process reads Plex now (the desktop and the automation server share this
  file): a claim expires unless its holder renews it. Each claim has an id of its own (``token``,
  kept by the store that took it); starting a read, staging and publishing check, in their own
  transaction, that the claim is still that one and has not expired, so a reader that lost its
  claim can neither remove another reader's staged rows nor publish its own.

**Removed plays (0.8.64, review T1011d).** Plex's paged history can't prove a play is gone (a
page can miss a row when plays move while it is paged, even on two reads in a row, and Plex
can answer for fewer accounts), so a read never drops a stored play for its absence. A play deleted
in Plex stays until the owner asks to read all plays again (:meth:`PlexPlaysStore.publish` with
``rebuild``): that read lists every play twice, back to back, and replaces the stored history
only when both lists were complete and named the same plays; otherwise nothing changes.
``reads.visible`` (the accounts the read's history listed) is reported, and (review T1011e)
unless the server said the token is its admin's, the replacement drops only plays of those
accounts: a history narrowed to the token's own plays keeps everyone else's. ``listed`` keeps
the facts each listed play was given (none for an entry listed without them), and the
replacement gives a stored play the facts the lists gave it (its item and the path that item
has in this read, its account and its time).

**A restricted read.** When Plex did not share its play history at the latest read
(``history_read`` false), the history kept from earlier reads is not counted: the figures,
the Library and the status count the token's account's play counts only, as the note says.
The rows stay for a later read that may list the history again.

**Lookups.** The indexes of the items by path and of the history by item and by path are
built when a read is published (and dropped when one starts), so staging never inserts into
them row by row. One track's queries name their column first (the others written ``+column``)
so SQLite searches these indexes rather than a wider one.

**The token's account.** The listing's play counts, last played times and ratings are the
token's account's. When the server says the token is its admin's (``GET /myplex/account``
answers it, which it does only for the admin's own token, and the server is signed in to
Plex), it is account 1; any other answer says nothing. Otherwise publishing finds it in a
complete history (no row the read could not read), and only when nothing contradicts it: one
account's latest play of a track falls on the listing's last played time (within a few
seconds) for at least :data:`TOKEN_MATCH_TRACKS` tracks; no other account's does on any track;
and, among its plays from before the listing was read, none is later than a track's last
played time and none is of a track the listing shows unplayed. Otherwise the account stays
unknown (``token_account_found`` false, ``token_account`` 0): the listing's counts then stay
this connection's (``application/plex_plays`` counts them against every account's history).

**Whose path a play counts for** (:func:`play_units`, the one rule the figures, the Library's
filter and a track's details share): a listed item's plays count for its first file in the
mapping (its lowest part), once; several items at one path add up there; a play of an item
Plex no longer lists counts for the path it had when it was stored.

Everything is written in short transactions; a stopped or failed read leaves only staged rows,
which the next read removes. Nothing here names a credential.

**A cache that can't be read (0.8.64, review T1011f).** The Library's facet, one track's facts and
the status summary raise :class:`PlexPlaysUnreadable` when the file can't be read just now (a
damaged file, say): that is not the same as no read, so their callers say so rather than show a
first read or an empty result. No cache file yet still reads as no read.

**A damaged cache (0.8.64, review T1011g)** is set aside, never deleted: a read that meets
SQLite's "file is not a database" or "malformed" (:func:`cache_damaged`; never a lock or a busy
file) renames the file beside itself as ``plex-plays-v1.sqlite3.damaged-<UTC stamp>``, with its
journal (:meth:`PlexPlaysStore.set_aside`), so the next read builds a new one; the newest copy
set aside (:meth:`PlexPlaysStore.set_aside_copy`) lets the status say so until a read is
published again. Each Read all plays again keeps why it kept the plays as a code (``reason``),
which the schedule reads instead of the words.
"""

from __future__ import annotations

import json
import sqlite3
import stat
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final, Literal
from uuid import uuid4

STORE_NAME: Final = "plex-plays-v1.sqlite3"
OWNER_ACCOUNT: Final = 1
# A play of the history is the token's account's last play of an item when it is within this
# many seconds of the listing's last played time.
TOKEN_MATCH_SECONDS: Final = 5
# The tracks whose last play an account must explain to be named (fewer: unknown).
TOKEN_MATCH_TRACKS: Final = 3
# No account: the token's account is unknown.
UNKNOWN_ACCOUNT: Final = 0
_TIMEOUT_SECONDS: Final = 10.0
# Later than any play (no listing time: every stored play decides whose the listing is).
_NO_TIME: Final = 2**62
_SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS reads (
    key TEXT PRIMARY KEY,
    configuration TEXT NOT NULL,
    server_id TEXT NOT NULL,
    library_key TEXT NOT NULL,
    started_at TEXT NOT NULL,
    published_at TEXT,
    tracks INTEGER NOT NULL DEFAULT 0,
    outside INTEGER NOT NULL DEFAULT 0,
    history_read INTEGER NOT NULL DEFAULT 0,
    history_note TEXT NOT NULL DEFAULT '',
    token_account INTEGER NOT NULL DEFAULT 1,
    token_account_found INTEGER NOT NULL DEFAULT 0,
    dropped INTEGER NOT NULL DEFAULT 0,
    visible TEXT NOT NULL DEFAULT '[]',
    history_total_named INTEGER
);
CREATE TABLE IF NOT EXISTS items (
    read TEXT NOT NULL,
    rating_key TEXT NOT NULL,
    part INTEGER NOT NULL,
    path_key TEXT NOT NULL,
    view_count INTEGER NOT NULL,
    last_viewed_at INTEGER,
    user_rating REAL,
    PRIMARY KEY (read, rating_key, part)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS accounts (
    read TEXT NOT NULL,
    account_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (read, account_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS history (
    configuration TEXT NOT NULL,
    server_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    account_id INTEGER NOT NULL,
    rating_key TEXT NOT NULL,
    viewed_at INTEGER NOT NULL,
    path_key TEXT,
    staged TEXT,
    PRIMARY KEY (configuration, server_id, history_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS listed (
    read TEXT NOT NULL,
    history_id TEXT NOT NULL,
    account_id INTEGER,
    rating_key TEXT,
    viewed_at INTEGER,
    PRIMARY KEY (read, history_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS history_by_time ON history (configuration, server_id, viewed_at);
CREATE INDEX IF NOT EXISTS history_by_account
    ON history (configuration, server_id, account_id, viewed_at);
CREATE TABLE IF NOT EXISTS claim (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    owner TEXT NOT NULL,
    claimed_at TEXT NOT NULL,
    expires_at REAL NOT NULL,
    token TEXT NOT NULL DEFAULT ''
);
"""
# 0.8.64: the last Read all plays again (see the module).
# Not one of ``_TABLES``: a cache without it still reads, and each write here creates it.
_READ_ALL_AGAIN_TABLE: Final = """
CREATE TABLE IF NOT EXISTS read_all_again (
    configuration TEXT PRIMARY KEY,
    replaced_at TEXT,
    finished_at TEXT,
    result TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    dropped INTEGER NOT NULL DEFAULT 0,
    automatic INTEGER NOT NULL DEFAULT 0,
    tried_on TEXT,
    reason TEXT NOT NULL DEFAULT '',
    paused INTEGER NOT NULL DEFAULT 0
)
"""
# Review T1011g: the record of a configuration (``{reason}``: the column, or '' in a cache
# written before it).
_READ_ALL_AGAIN_SQL: Final = (
    "SELECT configuration, replaced_at, finished_at, result, message, dropped, automatic, "
    "tried_on, {reason}, {paused} FROM read_all_again WHERE configuration = ?"
)
# Built when a read is published (or a stopped one discarded), dropped when a read starts.
_LOOKUPS: Final = (
    "CREATE INDEX IF NOT EXISTS items_by_path_key ON items (path_key)",
    "CREATE INDEX IF NOT EXISTS history_by_rating_key ON history (rating_key)",
    "CREATE INDEX IF NOT EXISTS history_by_path_key ON history (path_key)",
)
# The earlier names are dropped too (a cache from a development build).
_LOOKUP_NAMES: Final = (
    "items_by_path_key",
    "history_by_rating_key",
    "history_by_path_key",
    "items_by_path",
    "history_by_item",
)
_LOST_CLAIM: Final = "Another BeatNeat process took over the Plex plays read."
# One track: every part of the items Plex lists at its path, those items' plays by account,
# and the plays stored for the path whose item Plex no longer lists; ``play_units`` then keeps
# what counts for the path.
_TRACK_ITEM: Final = (
    "SELECT rating_key, part, path_key, view_count, last_viewed_at, user_rating FROM items "
    "WHERE +read = :read AND rating_key IN "
    "(SELECT rating_key FROM items WHERE path_key = :path AND +read = :read)"
)
_TRACK_PLAYS: Final = (
    "SELECT account_id, rating_key, path_key, COUNT(*) FROM history "
    "WHERE rating_key IN (SELECT rating_key FROM items WHERE path_key = :path AND +read = :read) "
    "AND +configuration = :configuration AND +server_id = :server AND staged IS NULL "
    "GROUP BY account_id, rating_key, path_key"
)
_PATH_PLAYS: Final = (
    "SELECT account_id, rating_key, path_key, COUNT(*) FROM history "
    "WHERE path_key = :path AND +configuration = :configuration AND +server_id = :server "
    "AND staged IS NULL AND NOT EXISTS (SELECT 1 FROM items "
    "WHERE items.read = :read AND items.rating_key = history.rating_key) "
    "GROUP BY account_id, rating_key, path_key"
)
# Columns added after the first 0.8.64 builds (a file they wrote gains them when it is opened).
_ADDED_COLUMNS: Final = (
    ("reads", "token_account", "INTEGER NOT NULL DEFAULT 1"),
    ("reads", "token_account_found", "INTEGER NOT NULL DEFAULT 0"),
    ("reads", "dropped", "INTEGER NOT NULL DEFAULT 0"),
    ("items", "user_rating", "REAL"),
    ("claim", "token", "TEXT NOT NULL DEFAULT ''"),
    ("reads", "visible", "TEXT NOT NULL DEFAULT '[]'"),
    ("listed", "account_id", "INTEGER"),
    ("listed", "rating_key", "TEXT"),
    ("listed", "viewed_at", "INTEGER"),
    ("reads", "history_total_named", "INTEGER"),
    ("read_all_again", "reason", "TEXT NOT NULL DEFAULT ''"),
    ("read_all_again", "paused", "INTEGER NOT NULL DEFAULT 0"),
)
_TABLES: Final = ("reads", "items", "accounts", "history", "listed", "claim")

type LibraryPlexFacet = Literal["matched", "rated", "played"]


@dataclass(frozen=True, slots=True)
class PlexPlaysRead:
    """One read: its key, configuration, server, library and times, what it found, the
    account the token belongs to (``token_account``; ``token_account_found``: the server or
    the plays said so, else it is unknown: see :attr:`token`), the stored plays it dropped
    (only Read all plays again drops any) and the accounts its history listed (``visible``;
    None: a cache of an earlier build that did not record them, every account counted as
    listed). 0.8.64 (review T1011f): whether every page of its history named its total
    (``history_total_named``, Plex's ``totalSize``, which Read all plays again needs; None: the
    history was not read, or a cache of an earlier build). Only that flag is kept of the answer."""

    key: str
    configuration: str
    server_id: str
    library_key: str
    started_at: str
    published_at: str | None = None
    tracks: int = 0
    outside: int = 0
    history_read: bool = False
    history_note: str = ""
    token_account: int = UNKNOWN_ACCOUNT
    token_account_found: bool = False
    dropped: int = 0
    visible: tuple[int, ...] | None = ()
    history_total_named: bool | None = None

    @property
    def token(self) -> int | None:
        """The token's account when the server or the plays named it, else None (unknown: a
        cache from an earlier build says account 1 without having found it)."""

        return self.token_account if self.token_account_found else None

    @property
    def read_at(self) -> datetime | None:
        """When the read was published (an aware time), None while it is staged."""

        return _moment(self.published_at)


@dataclass(frozen=True, slots=True)
class PlexPlaysItem:
    """One part of one track at a read (``part``: its place among the item's files), with the
    token's account's plays and rating."""

    rating_key: str
    part: int
    path_key: str
    view_count: int
    last_viewed_at: int | None = None
    user_rating: float | None = None


@dataclass(frozen=True, slots=True)
class PlexHistoryEntry:
    """One play to stage: its history id, account, item and time (Unix seconds)."""

    history_id: str
    account_id: int
    rating_key: str
    viewed_at: int


@dataclass(frozen=True, slots=True)
class PlexHistoryCount:
    """Plays of one item by one account in one year (local time), with the path the item
    had when the plays were stored (None when it was outside the mapping)."""

    account_id: int
    rating_key: str
    path_key: str | None
    year: int | None
    plays: int


@dataclass(frozen=True, slots=True)
class PlexPlaysSnapshot:
    """The published read of one configuration, read in one transaction."""

    read: PlexPlaysRead
    items: tuple[PlexPlaysItem, ...]
    accounts: Mapping[int, str]
    history: tuple[PlexHistoryCount, ...]
    history_plays: Mapping[int, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PlexPlayUnit:
    """What one path's Plex plays come from (see :func:`play_units`): one listed item whose
    first file is at the path (``rating_key``, with the token's account's play count
    ``view_count``), or the plays stored for the path under items Plex no longer lists
    (``rating_key`` None, ``view_count`` 0). ``plays``: the history's plays by (account, year
    played; None: not known)."""

    rating_key: str | None
    view_count: int
    plays: Mapping[tuple[int, int | None], int] = field(default_factory=dict)

    def by_account(self) -> dict[int, int]:
        totals: dict[int, int] = {}
        for (account, _year), plays in self.plays.items():
            totals[account] = totals.get(account, 0) + plays
        return totals


@dataclass(frozen=True, slots=True)
class PlexTrackFacts:
    """One Library track in the published read: whether Plex lists its file (``matched``),
    an item's rating key there and the token's account's rating, and what its plays come from
    (``units``, by :func:`play_units`, as the figures and the Library count them); ``view_count``
    and ``history`` (plays per account) add the units up."""

    read: PlexPlaysRead
    matched: bool
    rating_key: str | None
    user_rating: float | None
    view_count: int
    history: Mapping[int, int]
    units: tuple[PlexPlayUnit, ...] = ()


@dataclass(frozen=True, slots=True)
class PlexPlaysClaim:
    """Who reads Plex now (``owner``) and since when."""

    owner: str
    claimed_at: str
    expires_at: float

    @property
    def process_id(self) -> int | None:
        pid, separator, _identity = self.owner.partition("-")
        return int(pid) if separator and pid.isascii() and pid.isdecimal() else None


@dataclass(frozen=True, slots=True)
class PlexReadAllAgain:
    """0.8.64: the last Read all plays again of a configuration (see the module): when it
    ended (``finished_at``) and its ``result`` (``replaced``, ``kept``, ``failed``, ``stopped``;
    empty while none ended), its ``message`` (why it kept the plays or failed), the plays it
    dropped, whether the schedule ran it (``automatic``), when one last replaced the plays
    (``replaced_at``) and the night the schedule last started one (``tried_on``, an ISO date).
    Review T1011g: why it kept the plays as a code (``reason``, ``application/plex_plays``'s
    ``KEPT_REASONS``; empty for another result, and in a record written before the code)."""

    configuration: str
    replaced_at: str | None = None
    finished_at: str | None = None
    result: str = ""
    message: str = ""
    dropped: int = 0
    automatic: bool = False
    tried_on: str | None = None
    reason: str = ""
    paused: bool = False

    @property
    def replaced(self) -> datetime | None:
        """When one last replaced the plays (an aware time), None when none did."""

        return _moment(self.replaced_at)

    @property
    def finished(self) -> datetime | None:
        """When the last one ended (an aware time), None while none did."""

        return _moment(self.finished_at)


# The Library's last facet document: (cache file, configuration, facet) -> (read key, document).
# A read is published under a new key, so a key names its rows (the history included). Only
# the last one is kept (a Library filter counts, then pages, with the same document).
_FACETS: dict[tuple[str, str, str], tuple[str, str]] = {}
_FACETS_LOCK = threading.Lock()
# The last status summary: (cache file, configuration) -> (read key, summary without the read).
_SUMMARIES: dict[tuple[str, str], tuple[str, dict[str, object]]] = {}


class PlexFullReadPaused(Exception):
    """A paused full read may not replace the published plays."""


class PlexPlaysUnreadable(Exception):
    """0.8.64 (review T1016e): the cache could not be read just now, so which read is published
    is unknown (not the same as no published read)."""


# 0.8.64 (review T1011g): SQLite's primary result codes for a damaged file (SQLITE_CORRUPT,
# SQLITE_NOTADB), and the mark of a damaged cache set aside beside the cache.
_DAMAGED_CODES: Final = frozenset({11, 26})
DAMAGED_MARK: Final = ".damaged-"
_DAMAGED_STAMP: Final = "%Y%m%dT%H%M%SZ"
_COMPANIONS: Final = ("-journal", "-wal", "-shm")
_RENAME_TRIES: Final = 10
_RENAME_PAUSE_SECONDS: Final = 0.05


def _rename(source: Path, target: Path) -> None:
    """Rename ``source`` to ``target`` (never over a file), waiting briefly while another
    reader of this process or the other one has the file open (Windows refuses the rename
    then); after that the error stands."""

    for attempt in range(_RENAME_TRIES):
        try:
            source.rename(target)
            return
        except PermissionError:
            if attempt == _RENAME_TRIES - 1:
                raise
            time.sleep(_RENAME_PAUSE_SECONDS)


def cache_damaged(error: BaseException) -> bool:
    """0.8.64 (review T1011g): whether ``error`` says the cache file itself is damaged: SQLite's
    "file is not a database" or "malformed" (by its result code, or by its words when it has
    none), never a lock, a busy file or another failure."""

    if not isinstance(error, sqlite3.DatabaseError):
        return False
    code = getattr(error, "sqlite_errorcode", None)
    if isinstance(code, int):
        return code & 0xFF in _DAMAGED_CODES
    words = str(error).casefold()
    return "file is not a database" in words or "malformed" in words


class PlexPlaysStore:
    """The Plex plays cache (see the module)."""

    def __init__(
        self, data_dir: Path, *, ready_to_create: Callable[[Path], bool] | None = None
    ) -> None:
        self.path = data_dir / STORE_NAME
        self._ready_to_create = ready_to_create
        self._ready = False
        # The id of the claim this store took (None: it took none; its writes are not checked).
        self._claim: str | None = None

    # -- connections -------------------------------------------------------------------------
    def _check_files(self) -> bool:
        """SQLite can change the database and its journals. Never share them through links."""
        present = False
        for suffix in ("", *_COMPANIONS):
            path = self.path.with_name(self.path.name + suffix)
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise sqlite3.OperationalError("Cannot check the Plex plays file.") from exc
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise sqlite3.OperationalError("The Plex plays file must be a plain file.")
            if not suffix:
                present = True
        return present

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        if not self._check_files():
            if self._ready_to_create is not None and not self._ready_to_create(self.path.parent):
                raise sqlite3.OperationalError("The previous Plex plays are not available yet.")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._check_files()
        connection = sqlite3.connect(self.path, timeout=_TIMEOUT_SECONDS)
        connection.row_factory = sqlite3.Row
        with closing(connection):
            initialize = not self._ready or not _has_tables(connection)
            if initialize:
                connection.executescript(f"{_SCHEMA}{_READ_ALL_AGAIN_TABLE};")
            connection.execute("BEGIN IMMEDIATE")
            try:
                if initialize:
                    _add_columns(connection)
                yield connection
            except BaseException:
                connection.rollback()
                raise
            connection.commit()
            self._ready = True

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection | None]:
        if not self._check_files():
            yield None
            return
        connection = sqlite3.connect(
            self.path.absolute().as_uri() + "?mode=ro", uri=True, timeout=_TIMEOUT_SECONDS
        )
        connection.row_factory = sqlite3.Row
        with closing(connection):
            try:
                connection.execute("BEGIN")
                yield connection
            finally:
                connection.rollback()

    # -- a damaged cache (review T1011g) ----------------------------------------------------
    def set_aside(self, *, now: float | None = None) -> Path | None:
        """Set a damaged cache aside, never deleting it: rename it beside itself as
        ``<cache>.damaged-<UTC stamp>`` (``-2``, ``-3``... within one second), its journal
        first, so the next read builds a new cache. The file as renamed, or None when it
        couldn't be moved (another program holds it: it stays as it is).

        Review T1011h: only while it is still damaged, read again read-only just before
        (another program may have set it aside and built a healthy one meanwhile); and when the
        cache can't be moved, a journal already moved goes back beside it (best effort)."""

        if not self._still_damaged():
            return None
        moment = datetime.fromtimestamp(time.time() if now is None else now, UTC)
        stem = f"{self.path.name}{DAMAGED_MARK}{moment.strftime(_DAMAGED_STAMP)}"
        target = self.path.with_name(stem)
        number = 1
        while any(target.with_name(target.name + suffix).exists() for suffix in ("", *_COMPANIONS)):
            number += 1
            target = self.path.with_name(f"{stem}-{number}")
        moved: list[tuple[Path, Path]] = []
        try:
            # The journal goes first: a new cache must never meet the old file's journal.
            for suffix in _COMPANIONS:
                companion = self.path.with_name(self.path.name + suffix)
                if companion.exists():
                    aside = target.with_name(target.name + suffix)
                    _rename(companion, aside)
                    moved.append((companion, aside))
            _rename(self.path, target)
        except OSError:
            # Review T1011h: the cache stays, so its journal goes back beside it.
            for companion, aside in reversed(moved):
                with suppress(OSError):
                    _rename(aside, companion)
            return None
        self._ready = False
        self._claim = None
        return target

    def _still_damaged(self) -> bool:
        """Review T1011h: whether the file at the cache's path is damaged now, read again
        read-only (its schema, then SQLite's quick check). A healthy file, a missing one, a
        lock, or a hot journal only a writer can roll back confirm nothing."""

        try:
            if not self._check_files():
                return False
            connection = sqlite3.connect(
                self.path.absolute().as_uri() + "?mode=ro", uri=True, timeout=_TIMEOUT_SECONDS
            )
        except sqlite3.Error as error:
            return cache_damaged(error)
        with closing(connection):
            try:
                connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
                found = connection.execute("PRAGMA quick_check(1)").fetchall()
            except sqlite3.Error as error:
                return cache_damaged(error)
        return [tuple(row) for row in found] != [("ok",)]

    def set_aside_copy(self) -> tuple[str, datetime] | None:
        """The newest damaged cache set aside beside this one: its file name and when it was
        set aside (None: none was)."""

        newest: tuple[datetime, str] | None = None
        prefix = f"{self.path.name}{DAMAGED_MARK}"
        try:
            names = [path.name for path in self.path.parent.glob(f"{prefix}*")]
        except OSError:
            return None
        for name in names:
            stamp = name.removeprefix(prefix)
            if stamp.endswith(_COMPANIONS):
                continue
            try:
                moment = datetime.strptime(stamp[:16], _DAMAGED_STAMP).replace(tzinfo=UTC)
            except ValueError:
                continue
            if newest is None or (moment, name) > newest:
                newest = (moment, name)
        return None if newest is None else (newest[1], newest[0])

    # -- the claim ---------------------------------------------------------------------------
    def claim(self, owner: str, seconds: float, *, now: float | None = None) -> bool:
        """Claim the read for ``owner`` for ``seconds`` (True), unless another holder's claim
        has not expired (False)."""

        moment = time.time() if now is None else now
        token = uuid4().hex
        with self._write() as db:
            row = db.execute("SELECT owner, expires_at FROM claim WHERE id = 1").fetchone()
            if row is not None and row["owner"] != owner and float(row["expires_at"]) > moment:
                return False
            db.execute(
                "INSERT OR REPLACE INTO claim (id, owner, claimed_at, expires_at, token) "
                "VALUES (1, ?, ?, ?, ?)",
                (owner, _stamp(moment), moment + seconds, token),
            )
        self._claim = token
        return True

    def renew(self, owner: str, seconds: float, *, now: float | None = None) -> bool:
        """Extend this store's claim (False: it lost it, or it expired)."""

        moment = time.time() if now is None else now
        with self._write() as db:
            changed = db.execute(
                "UPDATE claim SET expires_at = ? WHERE id = 1 AND owner = ? AND token = ? "
                "AND expires_at > ?",
                (moment + seconds, owner, self._claim or "", moment),
            )
            return changed.rowcount == 1

    def release(self, owner: str) -> None:
        """Give this store's claim back (another holder's claim is left alone)."""

        token, self._claim = self._claim, None
        with self._write() as db:
            db.execute(
                "DELETE FROM claim WHERE id = 1 AND owner = ? AND token = ?", (owner, token or "")
            )

    def _require_claim(self, db: sqlite3.Connection) -> None:
        """In a write transaction: this store still holds the claim it took (none taken: no
        check)."""

        if self._claim is None:
            return
        row = db.execute("SELECT token, expires_at FROM claim WHERE id = 1").fetchone()
        if row is None or row["token"] != self._claim or float(row["expires_at"]) <= time.time():
            raise ValueError(_LOST_CLAIM)

    def holder(self, *, now: float | None = None) -> PlexPlaysClaim | None:
        """The claim that holds now (None when there is none or it expired)."""

        moment = time.time() if now is None else now
        try:
            with self._read() as db:
                if db is None or not _has_tables(db):
                    return None
                row = db.execute(
                    "SELECT owner, claimed_at, expires_at FROM claim WHERE id = 1"
                ).fetchone()
        except sqlite3.Error:
            return None
        if row is None or float(row["expires_at"]) <= moment:
            return None
        return PlexPlaysClaim(str(row["owner"]), str(row["claimed_at"]), float(row["expires_at"]))

    # -- a read --------------------------------------------------------------------------------
    def open_read(self, configuration: str, server_id: str, library_key: str) -> PlexPlaysRead:
        """Start a read: every staged row of an earlier read is removed first."""

        read = PlexPlaysRead(
            uuid4().hex, configuration, server_id, library_key, _stamp(time.time())
        )
        with self._write() as db:
            self._require_claim(db)
            _discard_staged(db)
            for name in _LOOKUP_NAMES:
                db.execute(f"DROP INDEX IF EXISTS {name}")
            db.execute(
                "INSERT INTO reads (key, configuration, server_id, library_key, started_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (read.key, configuration, server_id, library_key, read.started_at),
            )
        return read

    def stage_items(self, read: PlexPlaysRead, items: Iterable[PlexPlaysItem]) -> None:
        with self._write() as db:
            self._require_claim(db)
            _require_staged(db, read)
            db.executemany(
                "INSERT OR REPLACE INTO items "
                "(read, rating_key, part, path_key, view_count, last_viewed_at, user_rating) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    (
                        read.key,
                        item.rating_key,
                        item.part,
                        item.path_key,
                        item.view_count,
                        item.last_viewed_at,
                        item.user_rating,
                    )
                    for item in items
                ),
            )

    def stage_history(
        self,
        read: PlexPlaysRead,
        entries: Iterable[PlexHistoryEntry],
        *,
        listed: bool = False,
        listed_only: Iterable[str] = (),
    ) -> int:
        """Stage new plays; a play already stored (or staged) is left as it is until a
        replacement publishes. Returns how many were added. ``listed``: also note each play as
        listed in the window checked again, with the facts listed (see :meth:`publish`), and
        each id of ``listed_only`` (entries listed without their facts)."""

        rows = [
            (
                read.configuration,
                read.server_id,
                entry.history_id,
                entry.account_id,
                entry.rating_key,
                entry.viewed_at,
                read.key,
            )
            for entry in entries
        ]
        with self._write() as db:
            self._require_claim(db)
            _require_staged(db, read)
            before = db.total_changes
            db.executemany(
                "INSERT OR IGNORE INTO history (configuration, server_id, history_id, "
                "account_id, rating_key, viewed_at, staged) VALUES (?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            added = db.total_changes - before
            if listed:
                db.executemany(
                    "INSERT OR REPLACE INTO listed (read, history_id, account_id, rating_key, "
                    "viewed_at) VALUES (?, ?, ?, ?, ?)",
                    ((read.key, row[2], row[3], row[4], row[5]) for row in rows),
                )
                db.executemany(
                    "INSERT OR IGNORE INTO listed (read, history_id) VALUES (?, ?)",
                    ((read.key, history_id) for history_id in listed_only),
                )
            return added

    def unstage_history(self, read: PlexPlaysRead) -> None:
        """Remove the plays a read staged (its history scan did not finish)."""

        with self._write() as db:
            self._require_claim(db)
            db.execute("DELETE FROM history WHERE staged = ?", (read.key,))
            db.execute("DELETE FROM listed WHERE read = ?", (read.key,))

    def publish(
        self,
        read: PlexPlaysRead,
        *,
        tracks: int,
        outside: int,
        accounts: Mapping[int, str],
        history_read: bool,
        history_note: str = "",
        complete: bool = True,
        token_admin: bool | None = None,
        listed_at: int | None = None,
        rebuild: bool = False,
        now: float | None = None,
        history_total_named: bool | None = None,
    ) -> PlexPlaysRead:
        """Publish a staged read in one transaction (see the module).

        A read never drops a stored play; with ``rebuild`` (the owner's Read all plays again,
        whose two full lists of the history agreed) the stored history becomes the plays this
        read listed (``listed``, each with the facts listed) and the others are dropped: unless
        ``token_admin``, only those of the accounts the lists named (review T1011e).
        ``complete``: no history row the read could not read in full (else the plays name no
        account). A read that did not read the
        history keeps no staged plays. ``token_admin``: True when the server said the token is
        its admin's (anything else says nothing); ``listed_at``: when the listing was read
        (Unix time; later plays do not decide whose the listing is). ``history_total_named``
        (0.8.64, review T1011f): whether every page of the history named its total (None: the
        history was not read)."""

        moment = time.time() if now is None else now
        published = _stamp(moment)
        with self._write() as db:
            self._require_claim(db)
            _require_staged(db, read)
            if (
                rebuild
                and db.execute(
                    "SELECT 1 FROM read_all_again WHERE configuration = ? AND paused = 1",
                    (read.configuration,),
                ).fetchone()
                is not None
            ):
                raise PlexFullReadPaused
            if not history_read:
                db.execute("DELETE FROM history WHERE staged = ?", (read.key,))
            db.executemany(
                "INSERT OR REPLACE INTO accounts (read, account_id, name) VALUES (?, ?, ?)",
                ((read.key, account, name) for account, name in accounts.items()),
            )
            # The accounts this read's history listed (its new plays and the plays it listed
            # with their facts).
            visible = sorted(
                int(row[0])
                for row in db.execute(
                    "SELECT account_id FROM history WHERE configuration = :configuration "
                    "AND server_id = :server AND staged = :read UNION "
                    "SELECT account_id FROM listed WHERE read = :read AND account_id IS NOT NULL",
                    {
                        "configuration": read.configuration,
                        "server": read.server_id,
                        "read": read.key,
                    },
                )
            )
            if rebuild and history_read:
                # Read all plays again: a stored play the lists gave other facts takes them
                # (an item added again has another item, and the path that item has now).
                db.execute(
                    "UPDATE history SET account_id = l.account_id, viewed_at = l.viewed_at, "
                    "path_key = CASE WHEN history.rating_key = l.rating_key "
                    "THEN history.path_key ELSE (SELECT items.path_key FROM items "
                    "WHERE items.read = :read AND items.rating_key = l.rating_key "
                    "ORDER BY items.part LIMIT 1) END, rating_key = l.rating_key "
                    "FROM listed AS l WHERE l.read = :read AND l.history_id = history.history_id "
                    "AND l.account_id IS NOT NULL AND history.configuration = :configuration "
                    "AND history.server_id = :server AND history.staged IS NULL "
                    "AND (history.account_id <> l.account_id OR history.rating_key <> l.rating_key "
                    "OR history.viewed_at <> l.viewed_at)",
                    {
                        "configuration": read.configuration,
                        "server": read.server_id,
                        "read": read.key,
                    },
                )
            # Each new play keeps the path its item has in this read, and joins the history.
            db.execute(
                "UPDATE history SET staged = NULL, path_key = (SELECT items.path_key FROM items "
                "WHERE items.read = :read AND items.rating_key = history.rating_key "
                "ORDER BY items.part LIMIT 1) WHERE staged = :read",
                {"read": read.key},
            )
            dropped = 0
            if rebuild and history_read and (token_admin or visible):
                # Read all plays again: the stored plays its full lists did not name go; unless
                # the server said the token is its admin's, only those of the accounts listed
                # (account numbers the history gave, as integers).
                named = "" if token_admin else ", ".join(str(int(account)) for account in visible)
                scope = "" if token_admin else f" AND account_id IN ({named})"
                statement = (
                    "DELETE FROM history WHERE configuration = :configuration "
                    "AND server_id = :server AND staged IS NULL "
                    "AND history_id NOT IN (SELECT history_id FROM listed WHERE read = :read)"
                    + scope  # nosec B608 - integers only
                )
                dropped = int(
                    db.execute(
                        statement,
                        {
                            "configuration": read.configuration,
                            "server": read.server_id,
                            "read": read.key,
                        },
                    ).rowcount
                )
            db.execute("DELETE FROM listed")
            if token_admin:
                token, found = OWNER_ACCOUNT, True
            elif history_read and complete:
                token, found = _token_account(db, read, listed_at=listed_at)
            else:
                # No history, or one with a row the read could not read: the plays can't say.
                token, found = UNKNOWN_ACCOUNT, False
            db.execute(
                "UPDATE reads SET published_at = ?, tracks = ?, outside = ?, history_read = ?, "
                "history_note = ?, token_account = ?, token_account_found = ?, dropped = ?, "
                "visible = ?, history_total_named = ? WHERE key = ?",
                (
                    published,
                    tracks,
                    outside,
                    int(history_read),
                    history_note[:500],
                    token,
                    int(found),
                    dropped,
                    json.dumps(visible),
                    None
                    if not history_read or history_total_named is None
                    else int(history_total_named),
                    read.key,
                ),
            )
            db.execute(
                "DELETE FROM items WHERE read IN (SELECT key FROM reads WHERE key <> ?)",
                (read.key,),
            )
            db.execute(
                "DELETE FROM accounts WHERE read IN (SELECT key FROM reads WHERE key <> ?)",
                (read.key,),
            )
            db.execute("DELETE FROM reads WHERE key <> ?", (read.key,))
            db.execute(
                "DELETE FROM history WHERE configuration <> ? OR server_id <> ?",
                (read.configuration, read.server_id),
            )
            for statement in _LOOKUPS:
                db.execute(statement)
        return PlexPlaysRead(
            read.key,
            read.configuration,
            read.server_id,
            read.library_key,
            read.started_at,
            published,
            tracks,
            outside,
            history_read,
            history_note[:500],
            token,
            found,
            dropped,
            tuple(visible),
            None if not history_read else history_total_named,
        )

    def discard(self, read: PlexPlaysRead) -> None:
        """Remove a stopped or failed read's staged rows."""

        with self._write() as db:
            db.execute("DELETE FROM history WHERE staged = ?", (read.key,))
            db.execute("DELETE FROM items WHERE read = ?", (read.key,))
            db.execute("DELETE FROM accounts WHERE read = ?", (read.key,))
            db.execute("DELETE FROM listed WHERE read = ?", (read.key,))
            db.execute("DELETE FROM reads WHERE key = ? AND published_at IS NULL", (read.key,))
            for statement in _LOOKUPS:
                db.execute(statement)

    # -- Read all plays again (0.8.64) -------------------------------------------------------
    def read_all_again(self, configuration: str) -> PlexReadAllAgain | None:
        """The last Read all plays again of ``configuration`` (None: none yet, or a cache from
        before 0.8.64 recorded them). A cache that can't be read raises ``sqlite3.Error``: it
        is not taken as never re-read (the schedule would read all again at once)."""

        with self._read() as db:
            if db is None or not _has_table(db, "read_all_again"):
                return None
            # Review T1011g: a cache written before the reason code reads it as empty.
            present = {str(row[1]) for row in db.execute("PRAGMA table_info(read_all_again)")}
            reason = "reason" if "reason" in present else "'' AS reason"
            paused = "paused" if "paused" in present else "0 AS paused"
            row = db.execute(
                _READ_ALL_AGAIN_SQL.format(reason=reason, paused=paused),  # nosec B608 - fixed column names only
                (configuration,),
            ).fetchone()
        if row is None:
            return None
        return PlexReadAllAgain(
            str(row[0]),
            _text(row[1]),
            _text(row[2]),
            str(row[3] or ""),
            str(row[4] or ""),
            int(row[5] or 0),
            bool(row[6]),
            _text(row[7]),
            str(row[8] or ""),
            bool(row[9]),
        )

    def pause_read_all_again(
        self, configuration: str, owner: str, published_key: str | None
    ) -> bool:
        """Record Pause only while this full read owns the claim and its baseline still holds."""

        with self._write() as db:
            claim = db.execute(
                "SELECT 1 FROM claim WHERE id = 1 AND owner = ? AND token = ? AND expires_at > ?",
                (owner, self._claim or "", time.time()),
            ).fetchone()
            if claim is None:
                return False
            published = _published(db, configuration)
            if (published.key if published is not None else None) != published_key:
                return False
            db.execute(
                "INSERT INTO read_all_again (configuration, paused) VALUES (?, 1) "
                "ON CONFLICT (configuration) DO UPDATE SET paused = 1",
                (configuration,),
            )
            return True

    def continue_read_all_again(self, configuration: str) -> bool:
        """Clear a pause while this process holds the claim for the new full read."""

        if self._claim is None:
            return False
        with self._write() as db:
            self._require_claim(db)
            changed = db.execute(
                "UPDATE read_all_again SET paused = 0 WHERE configuration = ? AND paused = 1",
                (configuration,),
            )
            return changed.rowcount == 1

    def drop_pause(self, configuration: str) -> None:
        """Forget a Pause that landed after its read had finished (nothing is left to continue)."""

        with self._write() as db:
            db.execute(
                "UPDATE read_all_again SET paused = 0 WHERE configuration = ?", (configuration,)
            )

    def cancel_paused_read_all_again(self, configuration: str, owner: str, message: str) -> bool:
        with self._write() as db:
            if self._claimed_elsewhere(db, owner):
                return False
            changed = db.execute(
                "UPDATE read_all_again SET paused = 0, result = 'cancelled', finished_at = ?, "
                "message = ?, dropped = 0, automatic = 0, reason = '' "
                "WHERE configuration = ? AND paused = 1",
                (_stamp(time.time()), message, configuration),
            )
            return changed.rowcount == 1

    def _claimed_elsewhere(self, db: sqlite3.Connection, owner: str) -> bool:
        return (
            db.execute(
                "SELECT 1 FROM claim WHERE id = 1 AND expires_at > ? AND owner <> ?",
                (time.time(), owner),
            ).fetchone()
            is not None
        )

    def record_read_all_again(
        self,
        configuration: str,
        *,
        result: str,
        message: str = "",
        dropped: int = 0,
        automatic: bool = False,
        now: float | None = None,
        reason: str = "",
    ) -> None:
        """Record how a Read all plays again ended (``replaced`` also sets when the plays were
        last replaced; any other result keeps that time). The night it was tried stays.
        ``reason`` (review T1011g): why it kept the plays, as a code."""

        finished = _stamp(time.time() if now is None else now)
        with self._write() as db:
            db.execute(_READ_ALL_AGAIN_TABLE)
            db.execute(
                "INSERT INTO read_all_again (configuration, replaced_at, finished_at, result, "
                "message, dropped, automatic, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (configuration) DO UPDATE SET "
                "replaced_at = COALESCE(excluded.replaced_at, read_all_again.replaced_at), "
                "finished_at = excluded.finished_at, result = excluded.result, "
                "message = excluded.message, dropped = excluded.dropped, "
                "automatic = excluded.automatic, reason = excluded.reason",
                (
                    configuration,
                    finished if result == "replaced" else None,
                    finished,
                    result,
                    message[:500],
                    dropped,
                    int(automatic),
                    reason[:40],
                ),
            )

    def mark_read_all_again_tried(self, configuration: str, night: date) -> None:
        """The schedule started a Read all plays again on ``night`` (it tries once a night)."""

        with self._write() as db:
            db.execute(_READ_ALL_AGAIN_TABLE)
            db.execute(
                "INSERT INTO read_all_again (configuration, tried_on) VALUES (?, ?) "
                "ON CONFLICT (configuration) DO UPDATE SET tried_on = excluded.tried_on",
                (configuration, night.isoformat()),
            )

    # -- the published read ----------------------------------------------------------------
    def published(self, configuration: str) -> PlexPlaysRead | None:
        """The published read of ``configuration`` (None: none). Raises
        :class:`PlexPlaysUnreadable` when the cache can't be read just now."""

        try:
            with self._read() as db:
                if db is None or not _has_tables(db):
                    return None
                return _published(db, configuration)
        except sqlite3.Error as exc:
            raise PlexPlaysUnreadable(str(exc)) from exc

    def history_through(self, configuration: str, server_id: str) -> int | None:
        """The time of the newest stored play of this configuration and server."""

        try:
            with self._read() as db:
                if db is None or not _has_tables(db):
                    return None
                row = db.execute(
                    "SELECT MAX(viewed_at) FROM history WHERE configuration = ? "
                    "AND server_id = ? AND staged IS NULL",
                    (configuration, server_id),
                ).fetchone()
        except sqlite3.Error:
            return None
        return None if row is None or row[0] is None else int(row[0])

    def snapshot(self, configuration: str, *, since: int | None = None) -> PlexPlaysSnapshot | None:
        """The published read of ``configuration`` with its items, accounts and its plays per
        account, item and year, all from one transaction (None: no published read). A read
        without the history (see the module) has no plays from it."""

        with self._read() as db:
            if db is None or not _has_tables(db):
                return None
            read = _published(db, configuration)
            if read is None:
                return None
            items = tuple(
                PlexPlaysItem(
                    str(row[0]),
                    int(row[1]),
                    str(row[2]),
                    int(row[3]),
                    _optional(row[4]),
                    None if row[5] is None else float(row[5]),
                )
                for row in db.execute(
                    "SELECT rating_key, part, path_key, view_count, last_viewed_at, user_rating "
                    "FROM items WHERE read = ? ORDER BY rating_key, part",
                    (read.key,),
                )
            )
            accounts = {
                int(row[0]): str(row[1])
                for row in db.execute(
                    "SELECT account_id, name FROM accounts WHERE read = ?", (read.key,)
                )
            }
            time_filter = "" if since is None else " AND viewed_at >= ?"
            parameters: tuple[str | int, ...] = (configuration, read.server_id)
            if since is not None:
                parameters += (since,)
            history = tuple(
                PlexHistoryCount(
                    int(row[0]),
                    str(row[1]),
                    None if row[2] is None else str(row[2]),
                    _year(row[3]),
                    int(row[4]),
                )
                for row in (
                    db.execute(
                        "SELECT account_id, rating_key, path_key, "
                        "strftime('%Y', viewed_at, 'unixepoch', 'localtime') AS year, COUNT(*) "
                        "FROM history WHERE configuration = ? AND server_id = ? "
                        f"AND staged IS NULL{time_filter} "  # nosec B608 - fixed predicate
                        "GROUP BY account_id, rating_key, path_key, year",
                        parameters,
                    )
                    if read.history_read
                    else ()
                )
            )
            totals: dict[int, int] = {}
            for entry in history:
                totals[entry.account_id] = totals.get(entry.account_id, 0) + entry.plays
            return PlexPlaysSnapshot(read, items, accounts, history, totals)

    # -- the Library -------------------------------------------------------------------------
    def library_paths(self, configuration: str, facet: LibraryPlexFacet) -> str:
        """The Library path keys of a facet of the published read (see
        :meth:`library_document`)."""

        return self.library_document(configuration, facet)[1]

    def library_document(
        self, configuration: str, facet: LibraryPlexFacet
    ) -> tuple[str | None, str]:
        """The published read's key (None: no read) and the Library path keys of a facet of
        it, as a JSON array for an indexed join to the Library (``"[]"``: no read; 0.8.64: a
        loaded list keeps both, so its pages never mix two reads). ``matched``: files Plex lists;
        ``rated``: files of items the token's account rated; ``played``: files of items played
        by anyone in the Plex Home (the token's account's play count, or any play of the
        history), and the stored path of a play whose item Plex no longer lists (a read without
        the history: the play counts only). A key with accents also comes decomposed (NFD), as a
        Library on such a file system stores it. 0.8.64 (review T1011f): a cache that can't be
        read raises :class:`PlexPlaysUnreadable` (not "no read": the Library says so instead of
        matching nothing)."""

        try:
            with self._read() as db:
                if db is None or not _has_tables(db):
                    return None, "[]"
                read = _published(db, configuration)
                if read is None:
                    return None, "[]"
                memo = (str(self.path), configuration, facet)
                with _FACETS_LOCK:
                    saved = _FACETS.get(memo)
                if saved is not None and saved[0] == read.key:
                    return read.key, saved[1]
                document = _facet_document(db, read, facet)
        except sqlite3.Error as exc:
            raise PlexPlaysUnreadable(str(exc)) from exc
        with _FACETS_LOCK:
            _FACETS.clear()
            _FACETS[memo] = (read.key, document)
        return read.key, document

    def track(self, configuration: str, path_key: str) -> PlexTrackFacts | None:
        """One Library track (its path key) in the published read (None: no read; a read
        without the history has no plays from it). 0.8.64 (review T1011f): a cache that can't
        be read raises :class:`PlexPlaysUnreadable`."""

        try:
            with self._read() as db:
                if db is None or not _has_tables(db):
                    return None
                read = _published(db, configuration)
                if read is None:
                    return None
                scope: dict[str, str | None] = {
                    "configuration": configuration,
                    "server": read.server_id,
                    "read": read.key,
                    "path": path_key,
                }
                items = [
                    PlexPlaysItem(
                        str(row[0]),
                        int(row[1]),
                        str(row[2]),
                        int(row[3]),
                        _optional(row[4]),
                        None if row[5] is None else float(row[5]),
                    )
                    for row in db.execute(_TRACK_ITEM, scope)
                ]
                plays = [
                    PlexHistoryCount(int(row[0]), str(row[1]), _text(row[2]), None, int(row[3]))
                    for query in ((_TRACK_PLAYS, _PATH_PLAYS) if read.history_read else ())
                    for row in db.execute(query, scope)
                ]
        except sqlite3.Error as exc:
            raise PlexPlaysUnreadable(str(exc)) from exc
        units = play_units(items, plays).get(path_key, ())
        history: dict[int, int] = {}
        for unit in units:
            for account, count in unit.by_account().items():
                history[account] = history.get(account, 0) + count
        here = sorted((item for item in items if item.path_key == path_key), key=lambda i: i.part)
        if not here:
            return PlexTrackFacts(read, False, None, None, 0, history, units)
        return PlexTrackFacts(
            read,
            True,
            here[0].rating_key,
            here[0].user_rating,
            sum(unit.view_count for unit in units),
            history,
            units,
        )

    def summary(self, configuration: str) -> dict[str, object] | None:
        """The published read in figures, without its rows (for a status; kept per read,
        so a status asked for again costs one small query). A read without the history counts
        no plays from it. 0.8.64 (review T1011f): a cache that can't be read raises
        :class:`PlexPlaysUnreadable` (the status says so, not that nothing was read)."""

        memo = (str(self.path), configuration)
        try:
            with self._read() as db:
                if db is None or not _has_tables(db):
                    return None
                read = _published(db, configuration)
                if read is None:
                    return None
                with _FACETS_LOCK:
                    saved = _SUMMARIES.get(memo)
                if saved is not None and saved[0] == read.key:
                    return {"read": read, **saved[1]}
                # Per item (the largest of its parts): played, its plays, rated.
                played, view_total, rated = db.execute(
                    "SELECT COUNT(CASE WHEN view_count > 0 THEN 1 END), "
                    "COALESCE(SUM(view_count), 0), COUNT(CASE WHEN rated THEN 1 END) FROM ("
                    "SELECT MAX(view_count) AS view_count, MAX(user_rating IS NOT NULL) AS rated "
                    "FROM items WHERE read = ? GROUP BY rating_key)",
                    (read.key,),
                ).fetchone()
                kept = read.history_read
                accounts = [
                    (
                        int(row[0]),
                        str(row[1]),
                        int(row[2]) if kept else 0,
                        _optional(row[3]) if kept else None,
                        _optional(row[4]) if kept else None,
                    )
                    for row in db.execute(
                        "SELECT accounts.account_id, accounts.name, COUNT(history.history_id), "
                        "MIN(history.viewed_at), MAX(history.viewed_at) FROM accounts "
                        "LEFT JOIN history ON history.account_id = accounts.account_id "
                        "AND history.configuration = :configuration "
                        "AND history.server_id = :server AND history.staged IS NULL "
                        "WHERE accounts.read = :read GROUP BY accounts.account_id "
                        "ORDER BY accounts.account_id",
                        {
                            "configuration": configuration,
                            "server": read.server_id,
                            "read": read.key,
                        },
                    )
                ]
                stored = (
                    db.execute(
                        "SELECT COUNT(*) FROM history WHERE configuration = ? AND server_id = ? "
                        "AND staged IS NULL",
                        (configuration, read.server_id),
                    ).fetchone()[0]
                    if kept
                    else 0
                )
        except sqlite3.Error as exc:
            raise PlexPlaysUnreadable(str(exc)) from exc
        figures: dict[str, object] = {
            "tracks_played": int(played or 0),
            "tracks_rated": int(rated or 0),
            "view_count_total": int(view_total or 0),
            "history_plays": int(stored or 0),
            "accounts": accounts,
        }
        with _FACETS_LOCK:
            _SUMMARIES.clear()
            _SUMMARIES[memo] = (read.key, figures)
        return {"read": read, **figures}


def _stamp(moment: float) -> str:
    return datetime.fromtimestamp(moment, UTC).isoformat(timespec="seconds")


def _optional(value: object) -> int | None:
    return None if value is None else int(str(value))


def _year(value: object) -> int | None:
    text = str(value) if value is not None else ""
    return int(text) if text.isdigit() else None


def _has_tables(db: sqlite3.Connection) -> bool:
    names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    return names.issuperset(_TABLES)


def verified_plays_copy(path: Path) -> bool:
    """Check an isolated, closed copy without creating journals or upgrading its schema."""
    uri = path.absolute().as_uri() + "?mode=ro&immutable=1"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            if (
                not _has_tables(db)
                or db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type IN ('trigger', 'view')"
                ).fetchone()
            ):
                return False
            # The history fields are common to every release of this store. A newer
            # optional column or a missing read_all_again table is handled on first write.
            db.execute(
                "SELECT configuration, server_id, history_id, account_id, rating_key, "
                "viewed_at, path_key, staged FROM history LIMIT 0"
            )
            return db.execute("PRAGMA integrity_check(1)").fetchall() == [("ok",)]
    except sqlite3.Error as exc:
        # A broken schema (e.g. a missing history column) or damaged file cannot
        # seed the store. A lock or I/O failure leaves the import pending instead.
        if cache_damaged(exc) or getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_ERROR:
            return False
        raise OSError("BeatNeat couldn't check the copy of your Plex plays.") from exc


def _has_table(db: sqlite3.Connection, name: str) -> bool:
    found = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return found is not None


def _moment(stamp: str | None) -> datetime | None:
    """A stored time as an aware time (None when empty or not a time)."""

    if not stamp:
        return None
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _add_columns(db: sqlite3.Connection) -> None:
    for table, column, declaration in _ADDED_COLUMNS:
        present = {str(row[1]) for row in db.execute(f"PRAGMA table_info({table})")}
        if column not in present:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")


# What a read of an earlier 0.8.64 build's cache, without a column added later, gives for it
# (review T1011d: the cache opens read-only, so it is upgraded only by the next write).
_READ_COLUMNS: Final = (
    ("token_account", "1"),
    ("token_account_found", "0"),
    ("dropped", "0"),
    ("visible", "NULL"),
    ("history_total_named", "NULL"),
)
_PUBLISHED_SQL: Final = (
    "SELECT key, configuration, server_id, library_key, started_at, published_at, tracks, "
    "outside, history_read, history_note, {columns} "
    "FROM reads WHERE configuration = ? AND published_at IS NOT NULL "
    "ORDER BY published_at DESC LIMIT 1"
)


def _published(db: sqlite3.Connection, configuration: str) -> PlexPlaysRead | None:
    present = {str(row[1]) for row in db.execute("PRAGMA table_info(reads)")}
    columns = ", ".join(
        name if name in present else f"{default} AS {name}" for name, default in _READ_COLUMNS
    )
    row = db.execute(
        _PUBLISHED_SQL.format(columns=columns),  # nosec B608 - fixed column names only
        (configuration,),
    ).fetchone()
    if row is None:
        return None
    return PlexPlaysRead(
        str(row[0]),
        str(row[1]),
        str(row[2]),
        str(row[3]),
        str(row[4]),
        str(row[5]),
        int(row[6]),
        int(row[7]),
        bool(row[8]),
        str(row[9] or ""),
        int(row[10]),
        bool(row[11]),
        int(row[12]),
        None if row[13] is None else _accounts(row[13]),
        None if row[14] is None else bool(row[14]),
    )


def _accounts(value: object) -> tuple[int, ...]:
    try:
        found = json.loads(str(value or "[]"))
    except ValueError:
        return ()
    if not isinstance(found, list):
        return ()
    return tuple(item for item in found if isinstance(item, int) and not isinstance(item, bool))


def _text(value: object) -> str | None:
    return None if value is None else str(value)


def item_path(parts: Iterable[tuple[int, str]]) -> str:
    """The path one listed item's plays count for: its first file in the mapping (the lowest
    part; the rule :func:`play_units` applies everywhere)."""

    return min(parts)[1]


def play_units(
    items: Iterable[PlexPlaysItem], history: Iterable[PlexHistoryCount]
) -> dict[str, tuple[PlexPlayUnit, ...]]:
    """What each path's Plex plays come from (see the module): a unit per listed item, at its
    first file (:func:`item_path`), with its play count (the largest of its parts') and its
    plays; and a unit per path for the plays of items Plex no longer lists, at the path they
    had when stored (a play without one counts nowhere). The figures, the Library's Played
    filter and a track's details all count from these units."""

    parts: dict[str, list[tuple[int, str]]] = {}
    views: dict[str, int] = {}
    for item in items:
        parts.setdefault(item.rating_key, []).append((item.part, item.path_key))
        views[item.rating_key] = max(views.get(item.rating_key, 0), item.view_count)
    listed: dict[str, dict[tuple[int, int | None], int]] = {}
    retired: dict[str, dict[tuple[int, int | None], int]] = {}
    for entry in history:
        if entry.rating_key in parts:
            target = listed.setdefault(entry.rating_key, {})
        elif entry.path_key is not None:
            target = retired.setdefault(entry.path_key, {})
        else:
            continue
        key = (entry.account_id, entry.year)
        target[key] = target.get(key, 0) + entry.plays
    found: dict[str, list[PlexPlayUnit]] = {}
    for rating_key, item_parts in parts.items():
        unit = PlexPlayUnit(rating_key, views[rating_key], listed.get(rating_key, {}))
        found.setdefault(item_path(item_parts), []).append(unit)
    for path, counts in retired.items():
        found.setdefault(path, []).append(PlexPlayUnit(None, 0, counts))
    return {path: tuple(units) for path, units in found.items()}


def _token_account(
    db: sqlite3.Connection, read: PlexPlaysRead, *, listed_at: int | None
) -> tuple[int, bool]:
    """The account the token belongs to when the plays name it without a contradiction (see
    the module), else (:data:`UNKNOWN_ACCOUNT`, False).

    Per account, over the tracks of this read and its plays from before the listing was read
    (``listed_at``): the tracks whose last played time its latest play falls on (``matched``),
    those it played later than that time (``later``) and those the listing shows unplayed that
    it played (``unplayed``)."""

    rows = db.execute(
        "WITH listing AS (SELECT rating_key, MAX(last_viewed_at) AS last FROM items "
        "WHERE read = :read GROUP BY rating_key), "
        "latest AS (SELECT account_id, rating_key, MAX(viewed_at) AS viewed_at FROM history "
        "WHERE configuration = :configuration AND server_id = :server AND staged IS NULL "
        "AND viewed_at < :before GROUP BY account_id, rating_key) "
        "SELECT latest.account_id, "
        "SUM(listing.last IS NOT NULL AND latest.viewed_at "
        "BETWEEN listing.last - :window AND listing.last + :window), "
        "SUM(listing.last IS NOT NULL AND latest.viewed_at > listing.last + :window), "
        "SUM(listing.last IS NULL) "
        "FROM latest JOIN listing ON listing.rating_key = latest.rating_key "
        "GROUP BY latest.account_id",
        {
            "configuration": read.configuration,
            "server": read.server_id,
            "window": TOKEN_MATCH_SECONDS,
            "read": read.key,
            "before": _NO_TIME if listed_at is None else listed_at,
        },
    ).fetchall()
    matched = [int(row[0]) for row in rows if row[1]]
    if len(matched) != 1:
        return UNKNOWN_ACCOUNT, False  # no account, or a rival matches too
    account = matched[0]
    row = next(row for row in rows if int(row[0]) == account)
    if int(row[1]) < TOKEN_MATCH_TRACKS or int(row[2] or 0) or int(row[3] or 0):
        return UNKNOWN_ACCOUNT, False
    return account, True


def _facet_document(db: sqlite3.Connection, read: PlexPlaysRead, facet: str) -> str:
    if facet == "played":
        # The paths whose units (``play_units``) have a play: as the figures count them.
        paths = sorted(
            path
            for path, units in _all_units(db, read).items()
            if any(unit.view_count > 0 or unit.plays for unit in units)
        )
    elif facet in {"matched", "rated"}:
        query = (
            "SELECT DISTINCT path_key FROM items WHERE read = ? AND user_rating IS NOT NULL"
            if facet == "rated"
            else "SELECT DISTINCT path_key FROM items WHERE read = ?"
        )
        paths = [str(key) for (key,) in db.execute(query, (read.key,))]
    else:
        raise ValueError("Unknown Library Plex filter.")
    keys: list[str] = []
    for text in paths:
        keys.append(text)
        if not text.isascii():
            decomposed = unicodedata.normalize("NFD", text)
            if decomposed != text:
                keys.append(decomposed)
    return json.dumps(keys, ensure_ascii=False, separators=(",", ":"))


def _all_units(db: sqlite3.Connection, read: PlexPlaysRead) -> dict[str, tuple[PlexPlayUnit, ...]]:
    """Every path's units of the published read (its plays per account, without years)."""

    items = [
        PlexPlaysItem(str(row[0]), int(row[1]), str(row[2]), int(row[3]))
        for row in db.execute(
            "SELECT rating_key, part, path_key, view_count FROM items WHERE read = ?", (read.key,)
        )
    ]
    plays = (
        [
            PlexHistoryCount(int(row[0]), str(row[1]), _text(row[2]), None, int(row[3]))
            for row in db.execute(
                "SELECT account_id, rating_key, path_key, COUNT(*) FROM history "
                "WHERE configuration = ? AND server_id = ? AND staged IS NULL "
                "GROUP BY account_id, rating_key, path_key",
                (read.configuration, read.server_id),
            )
        ]
        if read.history_read
        else []
    )
    return play_units(items, plays)


def _discard_staged(db: sqlite3.Connection) -> None:
    db.execute("DELETE FROM history WHERE staged IS NOT NULL")
    db.execute("DELETE FROM listed")
    db.execute("DELETE FROM items WHERE read IN (SELECT key FROM reads WHERE published_at IS NULL)")
    db.execute(
        "DELETE FROM accounts WHERE read IN (SELECT key FROM reads WHERE published_at IS NULL)"
    )
    db.execute("DELETE FROM reads WHERE published_at IS NULL")


def _require_staged(db: sqlite3.Connection, read: PlexPlaysRead) -> None:
    row = db.execute(
        "SELECT 1 FROM reads WHERE key = ? AND published_at IS NULL", (read.key,)
    ).fetchone()
    if row is None:
        raise ValueError("The Plex plays read changed. Start a new read.")


__all__ = [
    "DAMAGED_MARK",
    "OWNER_ACCOUNT",
    "STORE_NAME",
    "UNKNOWN_ACCOUNT",
    "LibraryPlexFacet",
    "PlexHistoryCount",
    "PlexHistoryEntry",
    "PlexPlayUnit",
    "PlexPlaysClaim",
    "PlexPlaysItem",
    "PlexPlaysRead",
    "PlexPlaysSnapshot",
    "PlexPlaysStore",
    "PlexPlaysUnreadable",
    "PlexReadAllAgain",
    "PlexTrackFacts",
    "cache_damaged",
    "item_path",
    "play_units",
    "verified_plays_copy",
]
