"""The recovery folder's figures, kept across restarts and shared by BeatNeat's programs (0.9.7).

The figures of a count of the recovery folder lived only in each program's memory
(``application/recovery_capacity``), so every start (a restart, a deploy, the window taking over
writing) began with none, and its first check waited for a whole count: on 21 Dec 2026 the first
write preview after a server start waited about 107 s for a count of a NAS recovery folder of
about 176,000 files. Now the figures are stored in the database, with when and how they were
counted, and kept up to date from BeatNeat's own writes into and out of the folder.

One ``app_settings`` row per recovery folder (key ``recovery_usage:`` and a digest of the
folder's key) holds a JSON document:

* ``counted``: the newest count of the folder: when it began and ended (wall clock, seconds since
  1970), its files and bytes, and which program counted it. A program stores its own count when
  it ends, unless a newer one is stored already.
* ``programs``: per running program, the room it holds in the folder since its count began (the
  files and bytes of its reservations, and when the first and the last was made). A write's room
  is stored before the write starts (in the check that allows it, :meth:`RecoveryLedger.write`
  with ``wait``); room given back, and a new count, are stored soon after, on a background thread.
* ``not_counted_since``: when a write was let through without its room being stored (the limits
  were off in the window, every check counted the folder itself, or saving the room failed). No
  count that began before then is stored or read again.
* ``database``: the database file's identity when the row was written. A restored or replaced
  database file has another, so its rows (older than the folder) are never read.

Only a program that writes stores anything (review fixes): while this database's writer lease is
not this program's to write with, its updates and marks wait in memory, as in 0.9.6 (no store, no
take of the lease, no refusal). A store never takes the lease: it checks the lease first, then
takes SQLite's writer slot and checks the live lease row under it
(``db/writer_lease.begin_as_writer``). When the program takes the lease, once its acquisition is
verified, what waits is stored before any of its writes is admitted
(``WriterLease.before_admitting``), or the figures are marked as not counted. Those stores, and
the background writer's, wait at most a quarter of a second for the database: what can be
neither stored nor marked stays in memory, is logged and is tried again by the background
writer; no write waits for it or is refused. Before it lets the lease go (a hand-over, a stop),
it gives back the room it holds beyond its writes (``WriterLease.before_releasing``).

A program that is closing (its lease stopped, or it stopped keeping its figures) keeps its closed
ledger: from then on a write's room is refused, or its mark is logged, never taken as stored.

A clock that went back (review fix) is told by a stored time later than now: such a row is not
read, and the next store marks it ``not_counted_since`` its latest stored time, so its counts are
never read again, even once the clock has caught up.

The figures a program reads (:meth:`RecoveryLedger.read`) are the count, plus the room every
other program holds since that count began. They decide nothing on their own:
``application/recovery_capacity`` treats figures read here as older than any refresh (they answer
only while the write stays the headroom below every limit), and the program counts the folder
again soon after it starts.
"""

from __future__ import annotations

import contextlib
import hashlib
import itertools
import json
import logging
import math
import os
import threading
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from beatneat.db.engine import SessionFactory, database_path_of
from beatneat.db.models import AppSettingModel
from beatneat.db.rehearsal import active_rehearsal
from beatneat.db.writer_lease import WriterLease, begin_as_writer, started_lease

LEDGER_KEY_PREFIX: Final = "recovery_usage:"
_VERSION: Final = 1
# How long (s) a background write waits after the first change, so a burst becomes one write.
_FLUSH_DELAY_SECONDS: Final = 0.2
# How long (s) the background writer waits before it tries a failed write again.
_RETRY_SECONDS: Final = 5.0
# How long (ms) a store made by a lease hook or by the background writer waits for SQLite's writer
# slot (review fix: they must never hold a write up; what fails waits for the next try).
_SHORT_PATIENCE_MS: Final = 250
# How often (s) the background writer looks again whether this program writes while updates wait.
_NOT_WRITING_POLL_SECONDS: Final = 0.5
# A stored time this far (s) after now: the clock went back since; the row is not read.
CLOCK_SLACK_SECONDS: Final = 5.0
# How long (s) a closing program waits to store what is waiting.
CLOSE_WAIT_SECONDS: Final = 5.0
_LOG = logging.getLogger(__name__)


class RecoveryLedgerError(RuntimeError):
    """The figures could not be stored (the database did not answer)."""


class RecoveryLedgerNotWriting(RecoveryLedgerError):
    """This program does not hold writing now: nothing is stored (updates wait in memory)."""

    def __init__(self) -> None:
        super().__init__(
            "This program is not writing now (another BeatNeat program holds writing, or this "
            "one is still getting ready to write), so the recovery folder's figures "
            "were not saved."
        )


class RecoveryLedgerClosing(RecoveryLedgerError):
    """This program is closing: it stores nothing more."""

    def __init__(self) -> None:
        super().__init__(
            "BeatNeat is closing here and no longer keeps the recovery folder's figures, so "
            "this write was not started."
        )


@dataclass(frozen=True, slots=True)
class CountedFigures:
    """One count of the recovery folder (wall-clock times)."""

    started_at: float
    finished_at: float
    file_count: int
    total_bytes: int
    by: str


@dataclass(frozen=True, slots=True)
class HeldRoom:
    """The room this program holds in the folder since its count began."""

    file_count: int
    total_bytes: int
    first_at: float
    last_at: float


@dataclass(frozen=True, slots=True)
class StoredFigures:
    """What :meth:`RecoveryLedger.read` found for one folder."""

    root: str
    counted: CountedFigures
    others_files: int
    others_bytes: int


@dataclass(frozen=True, slots=True)
class LedgerUpdate:
    """This program's figures of one folder: its count (None: leave the stored one) and the
    room it holds (None or empty: it holds none)."""

    root: str
    counted: CountedFigures | None
    held: HeldRoom | None
    seq: int = 0
    # The program the room belongs to (its ledger's token when the update was made).
    token: str = ""
    # Of ``held``: the room held beyond this program's reservations (files, bytes), given back
    # when it closes.
    credit: tuple[int, int] = (0, 0)


def ledger_key(root: str) -> str:
    """The ``app_settings`` key of one recovery folder's figures (its key, as a digest)."""

    return LEDGER_KEY_PREFIX + hashlib.sha256(root.encode("utf-8")).hexdigest()[:40]


def wall_now() -> float:
    return time.time()


class RecoveryLedger:
    """One program's access to the stored figures (see the module). Any thread may call it."""

    def __init__(self, session_factory: SessionFactory, *, by: str) -> None:
        self._factory = session_factory
        self.by = by
        self.token = uuid.uuid4().hex[:16]
        self._database = _database_identity(session_factory)
        self._lock = threading.Lock()
        self._pending: dict[str, LedgerUpdate] = {}
        self._poison: dict[str, float] = {}
        self._written: dict[str, int] = {}
        self._removals: list[tuple[str, int, int, float]] = []
        self._wake = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._closed = False
        self._thread: threading.Thread | None = None
        self._seq = itertools.count(1)
        self.last_error: str | None = None
        # The newest update of each folder given to ``write`` (its room given back at close).
        self._latest: dict[str, LedgerUpdate] = {}
        engine = getattr(session_factory, "kw", {}).get("bind")
        self._engine = engine
        # Whether this program ever had a writer lease: once it has, no lease means it stopped
        # writing (it is closing), not that it never needs one.
        self._had_lease = False
        self._hooked: WriterLease | None = None
        # How many times this program gave back the room it held beyond its writes (a hand-over,
        # a stop, a closing flush): room known stored before then is not taken as stored.
        self.given_back = 0
        self._lease()

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def session_factory(self) -> SessionFactory:
        return self._factory

    def renew_token(self) -> None:
        """This program forgot its figures (``clear_recovery_usage_cache``): from now on it holds
        room as a new program, and the room it stored before stays counted for every program
        (itself included) until a count that began later replaces it."""

        self.token = uuid.uuid4().hex[:16]

    def next_seq(self) -> int:
        return next(self._seq)

    def _lease(self) -> WriterLease | None:
        lease = None if self._engine is None else started_lease(self._engine)
        if lease is not None:
            self._had_lease = True
            if self._hooked is not lease:
                self._hooked = lease
                lease.before_admitting.append(self._lease_taken)
                lease.before_releasing.append(self._lease_letting_go)
        return lease

    @property
    def closing(self) -> bool:
        """Closed, or the writer lease this program had is stopped: it stores nothing more."""

        if self._closed:
            return True
        return self._lease() is None and self._had_lease

    def writing(self) -> bool:
        """Whether this program may store now, on this thread: not closing, and its writer lease
        admits this thread's writes (a program that never had a lease, as in a test, always
        may). Cached state only."""

        if self._closed:
            return False
        lease = self._lease()
        if lease is None:
            return not self._had_lease
        return lease.admits_this_thread()

    def _lease_taken(self) -> None:
        """This program took writing (``WriterLease.before_admitting``, once the acquisition is
        verified): store what waited in memory before any of its writes is admitted, waiting at
        most :data:`_SHORT_PATIENCE_MS` for the database. What can be neither stored nor marked
        stays in memory, is logged, and is tried again by the background writer; no write waits
        for it or is refused (review fix: holding writes back locked the database)."""

        if not self._closed and not self.store_waiting_now():
            _LOG.warning(
                "the recovery folder's figures could not be saved when this program took "
                "writing (%s); they are tried again in the background",
                self.last_error or "the database did not answer",
            )

    def _lease_letting_go(self) -> None:
        """This program lets writing go (``WriterLease.before_releasing``): give back the room
        held beyond its writes, stored now, while it still holds the lease."""

        if not self._closed:
            self.give_back_held_room()
            self.store_waiting_now()

    def store_waiting_now(self) -> bool:
        """Store on this thread what waits (marks first, then removals, then the latest update
        of each folder), each waiting at most :data:`_SHORT_PATIENCE_MS` for the database; a
        folder whose update cannot be stored is marked as not counted. What other threads add
        meanwhile is stored too (a few rounds), else soon by the background writer. True unless
        something could be neither stored nor marked (it waits again)."""

        failed = False
        for _round in range(3):
            with self._lock:
                pending, self._pending = self._pending, {}
                poison, self._poison = self._poison, {}
                removals, self._removals = self._removals, []
            if not (pending or poison or removals):
                break
            failed = self._store_now(pending, poison, removals) or failed
            if failed:
                break
        with self._lock:
            left = bool(self._pending or self._poison or self._removals)
            if left:
                self._idle.clear()
                self._start_writer()
        if left:
            self._wake.set()
        return not failed

    def _store_now(
        self,
        pending: dict[str, LedgerUpdate],
        poison: dict[str, float],
        removals: list[tuple[str, int, int, float]],
    ) -> bool:
        """``store_waiting_now``'s round; True when something could be neither stored nor
        marked (put back to wait)."""

        failed = False
        for root, moment in poison.items():
            try:
                self._store(root, poison=moment, patience_ms=_SHORT_PATIENCE_MS)
            except Exception as error:
                failed = True
                self.last_error = f"{type(error).__name__}: {error}"[:300]
                with self._lock:
                    self._poison[root] = max(moment, self._poison.get(root, moment))
        for root, files, size, started in removals:
            with contextlib.suppress(Exception):  # unstored, the figures only stay higher
                self._store(root, removal=(files, size, started), patience_ms=_SHORT_PATIENCE_MS)
        for root, update in pending.items():
            with self._lock:
                if self._written.get(root, 0) >= update.seq:
                    continue
            try:
                self._store(root, update=update, patience_ms=_SHORT_PATIENCE_MS)
            except Exception as error:
                self.last_error = f"{type(error).__name__}: {error}"[:300]
                try:
                    self._store(root, poison=wall_now(), patience_ms=_SHORT_PATIENCE_MS)
                except Exception:
                    failed = True
                    _LOG.warning("recovery figures neither stored nor marked: %s", self.last_error)
                    with self._lock:
                        newer = self._pending.get(root)
                        if newer is None or newer.seq < update.seq:
                            self._pending[root] = update
                continue
            with self._lock:
                self._written[root] = max(self._written.get(root, 0), update.seq)
        return failed

    # -- reading ------------------------------------------------------------------------------

    def read(self, root: str, *, now: float | None = None) -> StoredFigures | None:
        """The stored figures of ``root`` (one read of one row), or None: none stored, the row
        is not readable, belongs to another database file, its count began before a write that
        was not counted, or a stored time is in the future (the clock went back)."""

        if self._closed:
            return None
        try:
            with self._factory() as session:
                value = session.get(AppSettingModel, ledger_key(root))
                text = None if value is None else value.value
        except Exception as error:  # a read that fails only means there are no figures
            self.last_error = f"{type(error).__name__}: {error}"[:300]
            return None
        document = _parse(text, root)
        if document is None or document.get("database") != self._database:
            return None
        moment = wall_now() if now is None else now
        if _latest_time(document) > moment + CLOCK_SLACK_SECONDS:
            # The clock went back since the row was stored: its count is never read again (the
            # mark is stored when this program writes; until then a row from the future is not
            # read).
            if _counted(document.get("counted")) is not None:
                self.not_counted(root, at=moment, wait=False)
            return None
        counted = _counted(document.get("counted"))
        if counted is None:
            return None
        unkept = document.get("not_counted_since")
        if isinstance(unkept, int | float) and counted.started_at <= unkept:
            return None
        files = size = 0
        for token, entry in _programs(document).items():
            if token == self.token or entry["last_at"] < counted.started_at:
                continue
            files += entry["files"]
            size += entry["bytes"]
        return StoredFigures(root, counted, files, size)

    # -- writing ------------------------------------------------------------------------------

    def write(self, update: LedgerUpdate, *, wait: bool) -> bool:
        """Store this program's figures of one folder: now (``wait``; raises
        :class:`RecoveryLedgerError` when the database does not answer,
        :class:`RecoveryLedgerNotWriting` when this program does not write, and
        :class:`RecoveryLedgerClosing` when it is closing), or soon on the background writer
        (the latest update of a folder wins; an older one never replaces a newer one's room; it
        waits while this program does not write). Nothing in a database rehearsal (a dry run
        writes no media). True when stored (``wait``) or waiting to be."""

        if active_rehearsal() is not None:
            return False
        with self._lock:
            latest = self._latest.get(update.root)
            if latest is None or latest.seq <= update.seq:
                self._latest[update.root] = update
        if not wait:
            with self._lock:
                if self._closed:
                    return False
                if self._written.get(update.root, 0) >= update.seq:
                    return False
                self._pending[update.root] = update
                self._idle.clear()
                self._start_writer()
            self._wake.set()
            return True
        if self.closing:
            raise RecoveryLedgerClosing
        if not self.writing():
            raise RecoveryLedgerNotWriting
        with self._lock:
            pending = self._pending.get(update.root)
            if pending is not None and pending.seq <= update.seq:
                del self._pending[update.root]
        try:
            self._store(update.root, update=update)
        except RecoveryLedgerNotWriting:
            raise
        except Exception as error:
            self.last_error = f"{type(error).__name__}: {error}"[:300]
            raise RecoveryLedgerError(
                "The recovery folder's figures could not be saved: " + self.last_error
            ) from error
        with self._lock:
            self._written[update.root] = max(self._written.get(update.root, 0), update.seq)
        return True

    def not_counted(
        self, root: str, *, at: float | None = None, wait: bool = True, required: bool = False
    ) -> None:
        """A write was let through without its room being stored, or the clock went back: no
        count that began before ``at`` (or before the row's latest stored time, when that is
        later) is stored or read again.

        While this program writes, it waits for the database (``wait``); when that fails, the
        background writer keeps trying, or (``required``: a write that has not started)
        :class:`RecoveryLedgerError` is raised and the write must not start. While it does not
        write, the mark waits in memory until it takes the lease (as in 0.9.6, nothing is
        refused). Once it is closing, ``required`` raises :class:`RecoveryLedgerClosing`, and
        otherwise the lost mark is logged."""

        moment = wall_now() if at is None else at
        if active_rehearsal() is not None:
            return
        if self.closing:
            if required:
                raise RecoveryLedgerClosing
            _LOG.warning(
                "a write's room in the recovery folder was let through uncounted while this "
                "program was closing; the next count corrects the figures"
            )
            return
        if wait and self.writing():
            try:
                self._store(root, poison=moment)
                return
            except Exception as error:
                self.last_error = f"{type(error).__name__}: {error}"[:300]
                if required:
                    if isinstance(error, RecoveryLedgerError):
                        raise
                    raise RecoveryLedgerError(
                        "The recovery folder's figures could not be marked: " + self.last_error
                    ) from error
        with self._lock:
            self._poison[root] = max(moment, self._poison.get(root, moment))
            self._idle.clear()
            self._start_writer()
        self._wake.set()

    def removed(self, root: str, file_count: int, byte_count: int, *, started_at: float) -> None:
        """BeatNeat removed ``file_count`` files (``byte_count`` bytes) from the folder in an
        action that began at ``started_at``: the stored count says so when it ended before that
        (a count that overlapped the removal may hold some of them: it is left as it is)."""

        if file_count <= 0 and byte_count <= 0:
            return
        with self._lock:
            if self._closed:
                return
            self._removals.append((root, file_count, byte_count, started_at))
            self._idle.clear()
            self._start_writer()
        self._wake.set()

    def flush(self, timeout: float) -> bool:
        """Wait (at most ``timeout`` s) until every background write that can be stored now has
        been tried; True when nothing is left (while this program does not write, what waits
        stays in memory and the wait ends at once)."""

        self._wake.set()
        idle = self._idle.wait(max(0.0, timeout))
        with self._lock:
            return idle and not (self._pending or self._poison or self._removals)

    def give_back_held_room(self) -> None:
        """The program lets writing go (closing, a hand-over): the room it holds beyond its
        reservations is given back (stored soon, while it still writes), so it is not counted
        after it is gone; room known stored before is no longer taken as stored."""

        with self._lock:
            if self._closed:
                return
            self.given_back += 1
            for root, update in self._latest.items():
                held = update.held
                if held is None or update.credit == (0, 0):
                    continue
                # Every reservation it holds was made by now: a count that begins later has it.
                back = HeldRoom(
                    max(0, held.file_count - update.credit[0]),
                    max(0, held.total_bytes - update.credit[1]),
                    held.first_at,
                    max(held.first_at, min(held.last_at, wall_now())),
                )
                given = LedgerUpdate(root, update.counted, back, next(self._seq), update.token)
                self._latest[root] = self._pending[root] = given
                self._idle.clear()
            if self._pending:
                self._start_writer()
        self._wake.set()

    def close(self, timeout: float = 0.0) -> bool:
        """Give back the room held beyond the reservations, store what is waiting (at most
        ``timeout`` s), then write nothing more."""

        self.give_back_held_room()
        done = self.flush(timeout) if timeout > 0 else self._idle.is_set()
        with self._lock:
            self._closed = True
            self.given_back += 1
        self._wake.set()
        hooked, self._hooked = self._hooked, None
        if hooked is not None:
            with contextlib.suppress(ValueError):
                hooked.before_admitting.remove(self._lease_taken)
            with contextlib.suppress(ValueError):
                hooked.before_releasing.remove(self._lease_letting_go)
        return done

    # -- the background writer ----------------------------------------------------------------

    def _start_writer(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self._run, name="mp3-cleaner-recovery-figures", daemon=True
            )
            self._thread.start()

    def _run(self) -> None:
        while True:
            self._wake.wait()
            self._wake.clear()
            time.sleep(_FLUSH_DELAY_SECONDS)
            with self._lock:
                pending, self._pending = self._pending, {}
                poison, self._poison = self._poison, {}
                removals, self._removals = self._removals, []
                closed = self._closed
            failed = False
            if not self.writing():
                # Nothing is stored by a program that does not write: everything waits.
                with self._lock:
                    for root, moment in poison.items():
                        self._poison[root] = max(moment, self._poison.get(root, moment))
                    for root, update in pending.items():
                        newer = self._pending.get(root)
                        if newer is None or newer.seq < update.seq:
                            self._pending[root] = update
                    self._removals[:0] = removals
                    self._idle.set()
                if closed:
                    return
                # Cached state only: what waits is stored soon after this program writes (the
                # writes of the one that took the lease are admitted after it stored what waited).
                time.sleep(_NOT_WRITING_POLL_SECONDS)
                self._wake.set()
                continue
            for root, moment in poison.items():
                try:
                    self._store(root, poison=moment, patience_ms=_SHORT_PATIENCE_MS)
                except Exception as error:
                    failed = True
                    self.last_error = f"{type(error).__name__}: {error}"[:300]
                    with self._lock:
                        self._poison[root] = max(moment, self._poison.get(root, moment))
            for root, files, size, started in removals:
                with contextlib.suppress(Exception):  # unstored, the figures only stay higher
                    self._store(
                        root, removal=(files, size, started), patience_ms=_SHORT_PATIENCE_MS
                    )
            for root, update in pending.items():
                with self._lock:
                    if self._written.get(root, 0) >= update.seq:
                        continue
                try:
                    self._store(root, update=update, patience_ms=_SHORT_PATIENCE_MS)
                except Exception as error:
                    failed = True
                    self.last_error = f"{type(error).__name__}: {error}"[:300]
                    _LOG.debug("recovery figures not stored", exc_info=True)
                    with self._lock:
                        newer = self._pending.get(root)
                        if newer is None or newer.seq < update.seq:
                            self._pending[root] = update
                    continue
                with self._lock:
                    self._written[root] = max(self._written.get(root, 0), update.seq)
            with self._lock:
                left = bool(self._pending or self._poison or self._removals)
                if not left or closed:
                    self._idle.set()
            if closed:
                return
            if failed:
                self._wake.wait(_RETRY_SECONDS)
                self._wake.set()

    def _store(
        self,
        root: str,
        *,
        update: LedgerUpdate | None = None,
        poison: float | None = None,
        removal: tuple[int, int, float] | None = None,
        patience_ms: int | None = None,
    ) -> None:
        """One store of the folder's row. ``patience_ms``: wait at most that long for SQLite's
        writer slot (the hooks and the background writer, which must never hold anything up),
        instead of the busy timeout every write waits (a write's own room, on its thread)."""

        key = ledger_key(root)
        if not self.writing():
            raise RecoveryLedgerNotWriting
        lease = self._lease()
        # One write at a time per row (two programs may store at once): BEGIN IMMEDIATE takes
        # the database's write lock before the row is read. Under a writer lease, the lease row
        # is checked under that lock, and the lease is never taken from inside it (its guard
        # would wait on this very transaction).
        with self._factory.begin() as session:
            connection = session.connection()
            patience: int | None = None
            if patience_ms is not None:
                patience = int(connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one())
                connection.exec_driver_sql(f"PRAGMA busy_timeout={int(patience_ms)}")
            try:
                if lease is None:
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                elif not begin_as_writer(connection):
                    raise RecoveryLedgerNotWriting
            finally:
                if patience is not None:
                    connection.exec_driver_sql(f"PRAGMA busy_timeout={patience}")
            row = session.get(AppSettingModel, key)
            document = _parse(None if row is None else row.value, root) or _empty(root)
            if document.get("database") != self._database:
                document = _empty(root)
            now = wall_now()
            if _latest_time(document) > now + CLOCK_SLACK_SECONDS and poison is None:
                # The clock went back since: no count stored before is read again.
                poison = now
            if poison is not None:
                # Never before a time stored already (a clock that went back): the counts it
                # holds are then never read again.
                moment = max(poison, _latest_time(document))
                document["not_counted_since"] = moment
                counted = _counted(document.get("counted"))
                if counted is not None and counted.started_at <= moment:
                    document["counted"] = None
            if update is not None:
                _apply_update(document, update, update.token or self.token, self.by)
            if removal is not None:
                _apply_removal(document, *removal)
            _prune(document)
            document["database"] = self._database
            document["updated_at"] = now
            if row is None:
                row = AppSettingModel(key=key)
                session.add(row)
            row.value = json.dumps(document, sort_keys=True, separators=(",", ":"))
            row.updated_at = datetime.now(UTC)


def _latest_time(document: Mapping[str, Any]) -> float:
    """The latest time a program stored in ``document`` by its clock (when it stored, a count's
    end, a mark); 0 when none. A room's ``last_at`` is left out: it may lie ahead on purpose."""

    times = [
        _number(document.get("updated_at")),
        _number(document.get("not_counted_since")),
    ]
    counted = _counted(document.get("counted"))
    if counted is not None:
        times.append(counted.finished_at)
    return max((value for value in times if value is not None), default=0.0)


def _empty(root: str) -> dict[str, Any]:
    return {"version": _VERSION, "root": root, "counted": None, "programs": {}}


def _apply_update(document: dict[str, Any], update: LedgerUpdate, token: str, by: str) -> None:
    unkept = document.get("not_counted_since")
    stored = _counted(document.get("counted"))
    counted = update.counted
    if (
        counted is not None
        and not (isinstance(unkept, int | float) and counted.started_at <= unkept)
        and (stored is None or counted.started_at >= stored.started_at)
    ):
        document["counted"] = {
            "started_at": counted.started_at,
            "finished_at": counted.finished_at,
            "files": counted.file_count,
            "bytes": counted.total_bytes,
            "by": counted.by,
        }
    programs = document.setdefault("programs", {})
    stored_seq = (
        programs.get(token, {}).get("seq") if isinstance(programs.get(token), dict) else None
    )
    if isinstance(stored_seq, int) and update.seq and update.seq < stored_seq:
        return  # a newer update of this program's room is stored already
    held = update.held
    if held is None or (held.file_count <= 0 and held.total_bytes <= 0):
        programs.pop(token, None)
        return
    programs[token] = {
        "by": by,
        "files": held.file_count,
        "bytes": held.total_bytes,
        "first_at": held.first_at,
        "last_at": held.last_at,
        "seq": update.seq,
        "pid": os.getpid(),
    }


def _apply_removal(document: dict[str, Any], files: int, size: int, started: float) -> None:
    counted = _counted(document.get("counted"))
    if counted is None or counted.finished_at > started:
        return
    stored = document["counted"]
    stored["files"] = max(0, counted.file_count - files)
    stored["bytes"] = max(0, counted.total_bytes - size)


def _prune(document: dict[str, Any]) -> None:
    """Room held from before the stored count began is in that count (or held again)."""

    counted = _counted(document.get("counted"))
    programs = _programs(document)
    if counted is not None:
        programs = {
            token: entry
            for token, entry in programs.items()
            if entry["last_at"] >= counted.started_at
        }
    document["programs"] = programs


def _parse(text: str | None, root: str) -> dict[str, Any] | None:
    if not text:
        return None
    try:
        document = json.loads(text)
    except ValueError:
        return None
    if (
        not isinstance(document, dict)
        or document.get("version") != _VERSION
        or document.get("root") != root
    ):
        return None
    database = document.get("database")
    if database is not None and (
        not isinstance(database, list)
        or len(database) != 2
        or not all(isinstance(part, int) and not isinstance(part, bool) for part in database)
    ):
        return None
    return document


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) and number >= 0 else None


def _count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _counted(value: object) -> CountedFigures | None:
    if not isinstance(value, Mapping):
        return None
    started = _number(value.get("started_at"))
    finished = _number(value.get("finished_at"))
    files = _count(value.get("files"))
    size = _count(value.get("bytes"))
    by = value.get("by")
    if started is None or finished is None or files is None or size is None or finished < started:
        return None
    return CountedFigures(started, finished, files, size, by if isinstance(by, str) else "")


def _programs(document: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    programs = document.get("programs")
    if not isinstance(programs, Mapping):
        return {}
    kept: dict[str, dict[str, Any]] = {}
    for token, entry in programs.items():
        if not isinstance(token, str) or not isinstance(entry, Mapping):
            continue
        files = _count(entry.get("files"))
        size = _count(entry.get("bytes"))
        first = _number(entry.get("first_at"))
        last = _number(entry.get("last_at"))
        if files is None or size is None or first is None or last is None:
            continue
        kept[token] = {**entry, "files": files, "bytes": size, "first_at": first, "last_at": last}
    return kept


def _database_identity(session_factory: SessionFactory) -> list[int] | None:
    """The database file's volume and file number (None: no file, or none known). A restored,
    compacted or moved database is another file, so figures stored before are never read."""

    try:
        path = database_path_of(session_factory)
        if path is None:
            return None
        status = os.stat(path)
    except (AttributeError, OSError, TypeError, ValueError):
        return None
    if not status.st_ino:
        return None
    return [int(status.st_dev), int(status.st_ino)]


# -- the program's ledger ---------------------------------------------------------------------

_LEDGER: list[RecoveryLedger | None] = [None]
_LEDGER_LOCK = threading.Lock()


def use_recovery_ledger(session_factory: SessionFactory, *, by: str) -> RecoveryLedger:
    """Keep this program's recovery figures in ``session_factory``'s database from now on
    (the automation server, the MCP server, a command-line call and the window, at their
    start). The same database keeps the ledger already in use."""

    with _LEDGER_LOCK:
        current = _LEDGER[0]
        if (
            current is not None
            and not current.closed
            and current.session_factory is session_factory
        ):
            return current
        if current is not None:
            current.close()
        ledger = RecoveryLedger(session_factory, by=by)
        _LEDGER[0] = ledger
        return ledger


def recovery_ledger() -> RecoveryLedger | None:
    """The ledger this program keeps (closed once it stopped keeping it), or None (it never
    kept one: the figures live in memory only)."""

    return _LEDGER[0]


def stop_using_recovery_ledger(timeout: float = 0.0) -> bool:
    """Store what is waiting (at most ``timeout`` s) and store nothing more (the program is
    closing). The closed ledger stays this program's: a write's room is then refused or marked
    as not counted, never taken as stored. True when nothing was left unstored."""

    with _LEDGER_LOCK:
        current = _LEDGER[0]
    return True if current is None else current.close(timeout)


def forget_recovery_ledger() -> None:
    """Keep no ledger at all, closed or not (tests: the next program starts afresh)."""

    with _LEDGER_LOCK:
        current, _LEDGER[0] = _LEDGER[0], None
    if current is not None:
        current.close()


def flush_recovery_ledger(timeout: float, *, closing: bool = False) -> bool:
    """Wait (at most ``timeout`` s) for the background writes; True when nothing is left.
    ``closing`` (the program stops writing next): give back the room held beyond the
    reservations first."""

    current = _LEDGER[0]
    if current is None:
        return True
    if closing:
        current.give_back_held_room()
    return current.flush(timeout)


__all__ = [
    "CLOCK_SLACK_SECONDS",
    "CLOSE_WAIT_SECONDS",
    "LEDGER_KEY_PREFIX",
    "CountedFigures",
    "HeldRoom",
    "LedgerUpdate",
    "RecoveryLedger",
    "RecoveryLedgerClosing",
    "RecoveryLedgerError",
    "RecoveryLedgerNotWriting",
    "StoredFigures",
    "flush_recovery_ledger",
    "forget_recovery_ledger",
    "ledger_key",
    "recovery_ledger",
    "stop_using_recovery_ledger",
    "use_recovery_ledger",
    "wall_now",
]
