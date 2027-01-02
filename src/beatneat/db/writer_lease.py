"""A database write lease for long-running writer processes (0.7.9).

The API and MCP servers take the lease when they start and renew it every 20 seconds. A
second server started while the lease is fresh (renewed within 90 seconds) runs read-only:
every INSERT, UPDATE or DELETE it attempts raises ``WriterLeaseUnavailableError`` until the
holder lets go or its lease expires. Another app may relaunch an MCP server while the API
server is writing; this makes that second process harmless.

A one-shot automation call that changes the library takes the lease for the call too. A new
local holder records its process start in the last component of its id. Sleep, a slow disk
or a long pause can delay a heartbeat without ending a file change. Do not start recovery
under that program. Older rows and remote holders still expire after 90 seconds.

0.7.69: a server that takes the lease later (by its heartbeat or a write's retry, after the
holder stopped) used to skip startup recovery, which ran only when the lease was taken at start
(example: a server started read-only, took the lease 20 s later and ``full_auto.execute``
failed with HTTP 500). ``on_acquired`` is now called on every
transition to held (``at_start`` true only inside ``start``), so the server recovers whenever it
takes the lease, and ``admit`` lets it refuse writes until that recovery has finished
(``WriterRecoveringError``); ``exempt`` marks the recovery's own thread. The refusals are
``WriterLeaseUnavailableError`` subclasses with a stable ``code`` and ``retry_after_seconds``,
so the transports answer 503 instead of an unhandled 500.

0.7.80: the desktop app takes the lease too (``ui/desktop_writer.py``). It passes
``acquire_in_background=False``: its heartbeat only renews a lease it holds, so an idle window
never takes the lease in the seconds a server restarts for a deploy; a write it attempts still
retries the lease (the guard), at most every ``_RETRY_SECONDS``. ``other_holder_record`` is the
other holder's row (kind, process, holder id), for the desktop's "Take over writing…", which
drains only a local automation API server (``ui/writer_takeover.py``).

0.8.59: the other way round, a desktop that holds the lease can hand it to a running automation
server (``ui/writer_handover.py``): the desktop releases it, the server takes it at once
(``system.take_writing``), and the desktop reads the row with ``observe`` (no write) to name the
server as the writer.

0.9.11: the role is given back only when nothing writes any more. A program that closes ends its
running writes first (``automation/end_writing``, ``ui/desktop_end``). ``stop`` then refuses every
further write of this process for good, waits for a file step that still runs, and only after that
deletes the row. If the step does not end in time, the row stays: the process ends with the role in
its name, and the next program takes it as from a program that died, with the normal repair.
"""

from __future__ import annotations

import functools
import logging
import math
import os
import re
import socket
import threading
import time
import weakref
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, closing, contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from uuid import UUID, uuid4

from sqlalchemy import Engine, event, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError, OperationalError

from beatneat.db import sqlite_library
from beatneat.db.engine import resolved_database_path
from beatneat.db.sqlite_uri import sqlite_file_uri
from beatneat.process_alive import process_is_running, process_started_at
from beatneat.writing_authority import WritingAuthority, writes_with

LEASE_TTL = timedelta(seconds=90)
HEARTBEAT_SECONDS = 20.0
_LOG = logging.getLogger(__name__)
_RETRY_SECONDS = 10.0
# 0.9.11: how long giving the role back waits for a file step that has begun: one song's copy,
# check and replacement on a slow drive.
FILE_STEP_WAIT_SECONDS = 20.0
# How long a write waits to hear whether a long change begins (0.9.13). The window's own thread
# must not stand still.
_SETTLING_SECONDS = 5.0
_ON_SCREEN_SECONDS = 0.1
_WRITE_VERBS = ("INSERT", "UPDATE", "DELETE", "REPLACE")
# What the kinds a lease row stores are called where a person reads them (``program``).
PROGRAM_NAMES = {"automation API server": "background server"}
_LEASE_HOLDER_SQL = "SELECT holder, kind, process_id, heartbeat_at FROM writer_leases WHERE id = 1"


class WriterLeaseUnavailableError(RuntimeError):
    """Another process holds the database write lease; this one is read-only.

    ``code`` and ``retry_after_seconds`` (0.7.69) are what the HTTP API returns with its 503.
    """

    code = "writer_lease_unavailable"
    retry_after_seconds = int(HEARTBEAT_SECONDS)


class WriterRecoveringError(WriterLeaseUnavailableError):
    """This process holds the lease but startup recovery has not finished yet (0.7.69)."""

    code = "writer_recovering"
    retry_after_seconds = 10


class WriterDrainingError(WriterLeaseUnavailableError):
    """This process is draining for a restart: it accepts no new writes (0.7.69)."""

    code = "writer_draining"
    retry_after_seconds = 30


def _closing_refusal() -> WriterDrainingError:
    return WriterDrainingError(
        "BeatNeat is closing and takes no more changes. Start it again to go on."
    )


def _given_back_refusal() -> WriterLeaseUnavailableError:
    return WriterLeaseUnavailableError(
        "This program gave writing back, so it changed nothing more. Try again."
    )


class LongWriteError(WriterLeaseUnavailableError):
    """This process makes one long change to the library database now (0.9.13): no other write
    waits for it without a word."""

    code = "writer_busy"


class LongWrite:
    """One long transaction, and how the other threads of this process meet it.

    SQLite takes one write at a time, and a write that finds the database taken waits for up to a
    minute without a sign. So the others are told instead. ``begun``: this thread has the write
    lock and will go on. Until then a write that is already on its way isn't disturbed.
    """

    def __init__(self, what: str, seconds_left: Callable[[], float]) -> None:
        self._what = what
        self._seconds_left = seconds_left
        self._thread = threading.get_ident()
        self._settled = threading.Event()
        self._refuses = False

    def begun(self) -> None:
        self._refuses = True
        self._settled.set()

    def over(self) -> None:
        self._refuses = False
        self._settled.set()

    @property
    def elsewhere(self) -> bool:
        """Whether it belongs to another thread than this one."""

        return self._thread != threading.get_ident()

    def refusal(self) -> LongWriteError:
        left = max(1, math.ceil(self._seconds_left()))
        error = LongWriteError(
            f"{self._what} Nothing else can be changed until this is done. "
            + (f"It takes about {left} more seconds." if left > 1 else "It is almost done.")
        )
        error.retry_after_seconds = left
        return error

    def meet(self, *, in_transaction: bool) -> None:
        """A write of another thread comes now."""

        if not self._settled.is_set():
            if in_transaction:
                return  # It has the write lock, and the long change waits for it.
            on_screen = threading.current_thread() is threading.main_thread()
            if not self._settled.wait(_ON_SCREEN_SECONDS if on_screen else _SETTLING_SECONDS):
                if on_screen:
                    raise self.refusal()
                return
        if self._refuses:
            raise self.refusal()


@dataclass(frozen=True, slots=True)
class LeaseHolder:
    """The lease row of another holder (0.7.80): its kind, process and holder id."""

    kind: str
    process_id: int | None
    holder: str
    quiet_since: str | None = field(default=None, compare=False)

    @property
    def host(self) -> str:
        """The computer it runs on (the holder id is ``host:pid:token``)."""

        return self.holder.split(":", 1)[0]

    @property
    def program(self) -> str:
        """The program's name for a person: the API server is "background server" on every
        screen (0.9.9). The stored ``kind`` never changes, older versions compare it."""

        return PROGRAM_NAMES.get(self.kind, self.kind)

    def describe(self) -> str:
        if self.quiet_since:
            return (
                f"{self.program} (process {self.process_id}) has not answered since "
                f"{self.quiet_since}. It may still be changing files. Wait for it to respond "
                "or close it if you can. Ending that program frees writing. "
                "BeatNeat never ends it for you."
            )
        return f"{self.program} (process {self.process_id}, {self.holder})"


def _local_owner(holder: str, process_id: int | None) -> bool | None:
    """True for a living local owner, False for a dead one, None for timeout-based rows."""
    host, _, identity = holder.partition(":")
    if not process_id or host.casefold() != socket.gethostname().casefold():
        return None
    if not _process_exists(process_id):
        return False
    pid, _, token = identity.partition(":")
    _, marker, birth = token.partition(".p")
    if pid != str(process_id) or not marker or not (birth.isdecimal() or birth == "unknown"):
        return None
    # Failure to read a start time is not evidence that the process ended.
    started = process_started_at(process_id)
    return started is None or birth == "unknown" or str(started) == birth


def _process_exists(process_id: int) -> bool:
    """Whether a local process is running; assume it is when that cannot be determined."""

    return process_is_running(process_id)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class WriterLease:
    """The single-writer lease of one engine (see the module docstring)."""

    def __init__(
        self,
        engine: Engine,
        *,
        kind: str,
        now: Callable[[], datetime] | None = None,
        heartbeat_seconds: float = HEARTBEAT_SECONDS,
        acquire_in_background: bool = True,
    ) -> None:
        self._engine = engine
        self.kind = kind
        pid = os.getpid()
        started = process_started_at(pid)
        birth = "unknown" if started is None else str(started)
        self.holder = f"{socket.gethostname()}:{pid}:{uuid4().hex[:8]}.p{birth}"
        self._now = now or _utc_now
        self._heartbeat_seconds = heartbeat_seconds
        # 0.7.80: whether the heartbeat takes a lease it does not hold (the servers) or only
        # renews one it holds (the desktop app); see the module docstring.
        self._acquire_in_background = acquire_in_background
        self._local = threading.local()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_attempt = 0.0
        self.held = False
        self.other_holder: str | None = None
        self.other_holder_record: LeaseHolder | None = None
        # 0.7.69: called (outside the lock, in the acquiring thread) on every transition to held,
        # with ``True`` only for the acquisition inside ``start``; and the writer's own admission
        # check, called by the write guard while the lease is held (raises to refuse).
        self.on_acquired: Callable[[bool], None] | None = None
        self.admit: Callable[[], None] | None = None
        self.before_acquire: Callable[[], str | None] | None = None
        # 0.9.7: bookkeeping a write keeps beside its own (the recovery folder's stored figures).
        # ``before_admitting`` hooks run on every new acquisition, in the acquiring thread only,
        # with its writes exempt, after ``on_acquired`` has verified it (a lease it released is
        # not admitted, and nothing is written) and before any other write is admitted.
        # ``before_releasing`` hooks run while the lease is still held, before it is released
        # (a hand-over) or stopped, once this acquisition was verified (one released by its
        # verification writes nothing). A hook must never wait long (it may run inside a write's
        # guard or on the heartbeat): its failure is logged, never raised, and never holds any
        # write back.
        self.before_admitting: list[Callable[[], None]] = []
        self.before_releasing: list[Callable[[], None]] = []
        self._verified = False
        self._acquisition_refusal: str | None = None
        self._publishing = False
        self._starting = False
        # How many times this process took the lease, for the readiness report.
        self.acquired_count = 0
        self._acquisition_identity: UUID | None = None
        # 0.9.11: what this acquisition's file steps belong to (``writing_authority``), whether
        # the role is being given back now, and whether this process has stopped writing for good.
        self._authority: WritingAuthority | None = None
        self._letting_go = False
        self._ended = False
        self._long: LongWrite | None = None  # 0.9.13

    # ---- lease rows --------------------------------------------------------------------------

    @property
    def database_path(self) -> Path | None:
        database = self._engine.url.database
        return None if database is None or database in {"", ":memory:"} else Path(database)

    @property
    def waiting_for_owner(self) -> str | None:
        record = self.other_holder_record
        return record.describe() if record and record.quiet_since else None

    def writes_admitted(self) -> bool:
        """0.8.64 review (T1013i): whether a write through this lease's guard would be admitted
        now, told without making one: held, not publishing a new acquisition, and its ``admit``
        hook (a writer's start-up recovery, a hand-over) passing. Only cached state is read."""

        if (
            not self.held
            or self._publishing
            or self._letting_go
            or self._ended
            or self.long_write_refusal() is not None
        ):
            return False
        admit = self.admit
        if admit is None:
            return True
        try:
            admit()
        except Exception:
            return False
        return True

    def admits_this_thread(self) -> bool:
        """0.9.7: whether a write on this thread would pass the guard now without taking the
        lease: held, and this thread's writes exempt (a writer's start-up recovery) or admitted
        (``writes_admitted``). Only cached state is read."""

        if self.held and getattr(self._local, "exempt", False):
            return not (self._letting_go or self._ended)
        return self.writes_admitted()

    def _run_hooks(self, hooks: tuple[Callable[[], None], ...] | list[Callable[[], None]]) -> None:
        """0.9.7: run bookkeeping hooks, this thread's writes exempt (``before_admitting``)."""

        for hook in tuple(hooks):
            try:
                with self.exempt():
                    hook()
            except Exception:
                _LOG.warning("writer lease bookkeeping hook failed", exc_info=True)

    def _admit_acquisition(
        self,
        callback: Callable[[bool], None] | None,
        hooks: tuple[Callable[[], None], ...],
        at_start: bool,
    ) -> None:
        """0.9.7: a new acquisition, on the thread that made it (``_publishing`` holds ordinary
        writes back): ``on_acquired`` verifies it and starts recovery, then the bookkeeping hooks
        run while the lease is still held (see ``before_admitting``)."""

        if callback is not None:
            callback(at_start)
        if hooks and self.held:
            self._run_hooks(hooks)

    def acquisition_identity(self) -> UUID | None:
        """The published acquisition, or the one this thread is recovering before publication.

        Check the database as well as the cached flag: a different process can take a stale
        lease before our heartbeat notices. A read failure cannot establish authority.
        """
        with self._lock:
            # Startup may need to finish a playlist swap before this acquisition
            # becomes public. Only its own exempt thread may bind that work. Keep
            # the live holder check below and every subsequent fence on the swap.
            if not self.held or (self._publishing and not getattr(self._local, "exempt", False)):
                return None
            try:
                with self._lease_operation(), self._engine.connect() as connection:
                    row = connection.execute(text(_LEASE_HOLDER_SQL)).first()
            except OperationalError:
                return None
            record = _live_lease_record(None if row is None else tuple(row), now=self._now())
            if record is None or record.holder != self.holder:
                return None
            return self._acquisition_identity

    def acquire(self) -> bool:
        """Take the lease when it is free, expired or already ours. Report the other holder.

        0.7.69: a transition from not held to held calls ``on_acquired`` after the lock is
        released (``at_start`` is true only inside ``start``).
        """

        acquired, callback = self._acquire()
        if callback is not None and self._ended:
            # 0.9.11: ``stop`` came meanwhile and gives the row back: nothing starts any more.
            with self._lock:
                self._publishing = False
            return False
        if callback is not None:
            try:
                callback(self._starting)
                if self.held:
                    self._verified = True  # 0.9.7: let go after this, it gives back first
            finally:
                with self._lock:
                    self._publishing = False
        return acquired and self.held

    def _acquire(self) -> tuple[bool, Callable[[bool], None] | None]:
        with self._lock:
            if self._publishing or self._ended:
                return False, None
            self._last_attempt = time.monotonic()
            now = self._now()
            gate = self.before_acquire if not self.held else None
            self._acquisition_refusal = gate() if gate is not None else None
            if self._acquisition_refusal is not None:
                return False, None
            try:
                with self._lease_operation(), self._engine.begin() as connection:
                    if gate is not None:
                        # 0.9.13: a program that writes now is named at once. Asking for the
                        # write lock first waited for the end of its change.
                        row = connection.execute(text(_LEASE_HOLDER_SQL)).first()
                        if (
                            row is not None
                            and row.holder != self.holder
                            and _live_lease_record(tuple(row), now=now) is not None
                        ):
                            self._refused_by(row)
                            return False, None
                        # Read the reservation inside the same SQLite write transaction
                        # that decides which process may claim the database.
                        connection.exec_driver_sql("BEGIN IMMEDIATE")
                        self._acquisition_refusal = gate()
                        if self._acquisition_refusal is not None:
                            return False, None
                    row = connection.execute(text(_LEASE_HOLDER_SQL)).first()
                    values = {
                        "holder": self.holder,
                        "kind": self.kind,
                        "pid": os.getpid(),
                        "now": now.isoformat(),
                    }
                    # 0.8.61: the read and the claim are not one transaction (the driver
                    # begins only at the write), so two processes can decide on the same row.
                    # Each claim applies only to the row it read; one that finds the row
                    # changed reads the winner and reports it instead of failing (two
                    # servers starting together raised a UNIQUE constraint error).
                    # A lease this process lost and took back is a new acquisition.
                    still_held = self.held and row is not None and row.holder == self.holder
                    claimed = 0
                    if row is None:
                        claimed = connection.execute(
                            text(
                                "INSERT INTO writer_leases "
                                "(id, holder, kind, process_id, acquired_at, heartbeat_at) "
                                "VALUES (1, :holder, :kind, :pid, :now, :now) "
                                "ON CONFLICT (id) DO NOTHING"
                            ),
                            values,
                        ).rowcount
                    elif row.holder == self.holder or _live_lease_record(row, now=now) is None:
                        claimed = connection.execute(
                            text(
                                "UPDATE writer_leases SET holder = :holder, kind = :kind, "
                                "process_id = :pid, acquired_at = :now, heartbeat_at = :now "
                                "WHERE id = 1 AND holder = :read_holder "
                                "AND heartbeat_at = :read_heartbeat"
                            ),
                            {
                                **values,
                                "read_holder": row.holder,
                                "read_heartbeat": row.heartbeat_at,
                            },
                        ).rowcount
                    else:
                        if _is_stale(row.heartbeat_at, now):
                            # The paused process may have released while we checked its id.
                            row = connection.execute(text(_LEASE_HOLDER_SQL)).first()
                        self._refused_by(row)
                        return False, None
                    if claimed != 1:
                        self._refused_by(connection.execute(text(_LEASE_HOLDER_SQL)).first())
                        return False, None
            except (IntegrityError, OperationalError):
                # IntegrityError: a claim that still met another process's row (never
                # expected with the claims above); either way this process is not the writer.
                self._not_held()
                return False, None
            callback: Callable[[bool], None] | None = None
            if not still_held:
                self.acquired_count += 1
                self._acquisition_identity = uuid4()
                if self._authority is not None:
                    self._authority.close()  # what began before belongs to the earlier role
                self._authority = WritingAuthority(_given_back_refusal)
                callback = self.on_acquired
                # 0.9.7: the bookkeeping hooks go to this thread only, with the callback (a
                # refused acquire on another thread never runs them, nor admits writes).
                hooks = tuple(self.before_admitting)
                self._verified = callback is None and not hooks
                if hooks:
                    callback = functools.partial(self._admit_acquisition, callback, hooks)
                # The row is live, but ordinary writes wait until the acquisition
                # callback has verified the handoff and admitted its recovery (0.9.7: and
                # the bookkeeping hooks have run).
                self._publishing = callback is not None
            self.held = True
            self.other_holder = None
            self.other_holder_record = None
            return True, callback

    def _refused_by(self, row: Any) -> None:
        """Not acquired: record the live row's holder (none when the row is gone meanwhile)."""

        self._not_held()
        if row is None or row.holder == self.holder:
            self.other_holder = None
            self.other_holder_record = None
            return
        record = _live_lease_record(row, now=self._now())
        self.other_holder = None if record is None else record.describe()
        self.other_holder_record = record

    def _not_held(self) -> None:
        """Another program has the role, or it cannot be told: no file step begins any more."""

        self.held = False
        if self._authority is not None:
            self._authority.close()

    def renew(self) -> bool:
        """Refresh our heartbeat; a lease taken over after going stale is lost."""

        with self._lock:
            if self._long is not None:
                return self.held  # Its transaction does this (``keep_in``).
            try:
                with self._lease_operation(), self._engine.begin() as connection:
                    renewed = connection.execute(
                        text(
                            "UPDATE writer_leases SET heartbeat_at = :now "
                            "WHERE id = 1 AND holder = :holder"
                        ),
                        {"now": self._now().isoformat(), "holder": self.holder},
                    ).rowcount
            except OperationalError:
                return self.held
            if renewed:
                self.held = True
            else:
                self._not_held()
            return self.held

    def release(self, *, hooks: bool = True, wait_seconds: float = FILE_STEP_WAIT_SECONDS) -> bool:
        """Give writing to another program; this one may take it again later.

        0.9.11: a job that changes files is waited for, then new writes are refused and a file
        step that still runs is waited for. False: one did not end in time, or the row could not
        be deleted. This program is the writer still.
        """

        deadline = time.monotonic() + max(0.0, wait_seconds)
        authority = self._authority if self.held else None
        if authority is not None and not authority.wait_for_changes(wait_seconds):
            return False
        if hooks and self.held and self._verified:
            self._run_hooks(self.before_releasing)  # 0.9.7: while still held
        self._letting_go = True
        try:
            if _nothing_runs(authority, deadline) and self._give_back():
                return True
            if authority is not None:
                authority.reopen()
            return False
        finally:
            self._letting_go = False

    def _give_back(self) -> bool:
        """Delete this lease's row. False: it could not be, so this process still has the role."""

        with self._lock:
            authority = self._authority
            try:
                with self._lease_operation(), self._engine.begin() as connection:
                    # 0.9.13: nothing of ours is there when another program writes. Asking for
                    # the write lock waited up to a minute for the end of its change.
                    row = connection.execute(text(_LEASE_HOLDER_SQL)).first()
                    if row is not None and row.holder == self.holder:
                        connection.execute(
                            text("DELETE FROM writer_leases WHERE id = 1 AND holder = :holder"),
                            {"holder": self.holder},
                        )
                    # Set under SQLite's write lock: a write of this process that was admitted
                    # before and waited for the lock finds it at its commit.
                    if authority is not None:
                        authority.given_back = True
            except OperationalError:
                if self.held:
                    if authority is not None:
                        authority.given_back = False
                    _LOG.warning("the writer lease could not be given back", exc_info=True)
                    return False
            self._verified = False
            self.held = False
            return True

    def seems_free(self) -> bool:
        """Whether nobody is known to hold the lease (0.9.9): no other holder was read last, or
        its process on this computer has ended. Reads no database; ``acquire`` decides."""

        record = self.other_holder_record
        return not self.held and (
            record is None or _local_owner(record.holder, record.process_id) is False
        )

    def observe(self) -> LeaseHolder | None:
        """Read who holds the lease now, without writing (0.8.59).

        Returns the live holder (this lease's own row included), or ``None`` when nobody holds
        a live lease. Another live holder is recorded as ``other_holder_record`` (as a refused
        ``acquire`` records it) and this lease is no longer held; a free lease clears the record.
        The desktop reads it after it handed writing to the automation server, so its window
        names that server as the writer without trying to take the lease.
        """

        with self._lock:
            try:
                with self._lease_operation(), self._engine.connect() as connection:
                    row = connection.execute(text(_LEASE_HOLDER_SQL)).first()
            except OperationalError:
                return self.other_holder_record
            record = _live_lease_record(None if row is None else tuple(row), now=self._now())
            if record is not None and record.holder == self.holder:
                return record
            self._not_held()
            self.other_holder = None if record is None else record.describe()
            self.other_holder_record = record
            return record

    # ---- lifecycle ---------------------------------------------------------------------------
    def start(self) -> bool:
        """Install the write guard, try to take the lease and keep it fresh in the background."""

        _listen_once(self._engine, "begin", _forget_authority)
        _listen_once(self._engine, "commit", _refuse_late_commit)
        event.listen(self._engine, "before_cursor_execute", self._guard)
        if event.contains(self._engine, "before_cursor_execute", _refuse_after_the_end):
            # A new start on this engine, asked for by name: a later write is no forgotten one.
            event.remove(self._engine, "before_cursor_execute", _refuse_after_the_end)
        self._ended = False
        _STARTED[self._engine] = (*_STARTED.get(self._engine, ()), self)
        self._starting = True
        try:
            acquired = self.acquire()
        finally:
            self._starting = False
        self._thread = threading.Thread(
            target=self._heartbeat_loop, name="mp3-cleaner-writer-lease", daemon=True
        )
        self._thread.start()
        return acquired

    def stop(
        self,
        *,
        release: bool = True,
        for_good: bool = True,
        wait_seconds: float = FILE_STEP_WAIT_SECONDS,
    ) -> bool:
        """This process has finished writing: refuse every later write, then give the role back.

        0.9.11: the caller ends its running writes first. What was forgotten is refused from here
        on, at its database entry and before it touches a file, also after the role is given
        back. A job that changes files and a file step that has begun are waited for. False: one
        did not end in time, the row could not be deleted, or ``release`` is False (a write still
        runs, as the caller knows).
        The role is this process's still, and the process must end: the next program then takes it
        as from one that died.

        ``for_good`` False: only this lease ends, one that a single job took for itself. The
        process goes on without any, as before it.
        """

        if self._ended:
            return not self.held
        deadline = time.monotonic() + (max(0.0, wait_seconds) if release else 0.0)
        if release and self.held:
            self.wait_for_changes(wait_seconds)
        if self.held and self._verified:
            # 0.9.7: while still held and guarded.
            self._run_hooks(self.before_releasing)
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        if for_good:
            # Before our own guard goes, so there is no moment without one. This one is no part
            # of the lease: the engine must not be kept by its own listener.
            _listen_once(self._engine, "before_cursor_execute", _refuse_after_the_end)
            self._ended = True
        if event.contains(self._engine, "before_cursor_execute", self._guard):
            event.remove(self._engine, "before_cursor_execute", self._guard)
        others = tuple(one for one in _STARTED.pop(self._engine, ()) if one is not self)
        if others:
            _STARTED[self._engine] = others
        authority = self._authority
        if authority is not None:
            authority.for_good = for_good
            if not _nothing_runs(authority, deadline) and self.held:
                return False
        if not release and self.held:
            return False
        given_back = self._give_back()
        if authority is not None and not for_good:
            authority.reopen()
        return given_back

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(self._heartbeat_seconds):
            if self.held:
                self.renew()
            elif self._acquire_in_background:
                self.acquire()
            elif self.other_holder_record is not None:
                # Refresh the read-only desktop's chip without taking over writing.
                self.observe()

    # ---- one long change ---------------------------------------------------------------------
    @contextmanager
    def long_write(self, what: str, seconds_left: Callable[[], float]) -> Iterator[LongWrite]:
        """0.9.13: this thread makes one long transaction. ``what`` tells the others why they
        can't write, and ``seconds_left`` for how long."""

        change = LongWrite(what, seconds_left)
        with self._lock:  # no heartbeat is under way
            if self._long is not None:
                raise self._long.refusal()
            self._long = change
        try:
            yield change
        finally:
            self._long = None
            change.over()

    def long_write_refusal(self) -> LongWriteError | None:
        """Why this thread can't write while another one makes a long change."""

        change = self._long
        if change is None or not change.elsewhere:
            return None
        return change.refusal()

    def keep_in(self, connection: Connection) -> None:
        """The heartbeat inside a long transaction: no program takes this lease for given up
        when it reads the row after the commit."""

        with self._lease_operation():
            connection.execute(
                text(
                    "UPDATE writer_leases SET heartbeat_at = :now WHERE id = 1 AND holder = :holder"
                ),
                {"now": self._now().isoformat(), "holder": self.holder},
            )

    @contextmanager
    def patient(self) -> Iterator[None]:
        """This thread's writes wait for a long change instead of being refused: a run's own
        state, never on the window's thread."""

        previous = getattr(self._local, "patient", False)
        self._local.patient = True
        try:
            yield
        finally:
            self._local.patient = previous

    # ---- guard -------------------------------------------------------------------------------
    @contextmanager
    def exempt(self) -> Iterator[None]:
        """This thread's writes skip ``admit`` (0.7.69: the startup recovery's own writes)."""

        previous = getattr(self._local, "exempt", False)
        self._local.exempt = True
        try:
            yield
        finally:
            self._local.exempt = previous

    def _lease_operation(self) -> Any:
        lease = self

        class _Bypass:
            def __enter__(self) -> None:
                lease._local.bypass = _LEASE_ROW.changing = True

            def __exit__(self, *_exc: object) -> None:
                lease._local.bypass = _LEASE_ROW.changing = False

        return _Bypass()

    def changes_running(self) -> tuple[str, ...]:
        """0.9.11: the jobs of this process that change files now (``writing_authority.one_job``):
        the role is not given back under them."""

        authority = self._authority
        return () if authority is None else authority.changes_running()

    def wait_for_changes(self, wait_seconds: float) -> bool:
        """0.9.11: wait for those jobs, at most ``wait_seconds``. False: one still runs."""

        authority = self._authority
        return authority is None or authority.wait_for_changes(wait_seconds)

    def _guard(
        self,
        connection: Connection,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        if getattr(self._local, "bypass", False):
            return
        asked = statement.lstrip()[:15].upper()
        writes = _is_write(statement)
        change = self._long
        if (
            change is not None
            and change.elsewhere
            and (writes or asked == "BEGIN IMMEDIATE")
            and not getattr(self._local, "patient", False)
        ):
            opened = connection.connection.dbapi_connection
            change.meet(in_transaction=bool(getattr(opened, "in_transaction", False)))
        if not writes:
            return
        if self.held or (
            time.monotonic() - self._last_attempt >= _RETRY_SECONDS and self.acquire()
        ):
            if self._letting_go:
                raise WriterDrainingError(
                    "BeatNeat is giving writing to another program. Try again in a moment."
                )
            if not getattr(self._local, "exempt", False):
                if self._publishing:
                    raise WriterRecoveringError(
                        "writer_recovering: BeatNeat has taken the writer lease and is "
                        "checking it before starting work."
                    )
                if self.admit is not None:
                    self.admit()
            # 0.9.11: this thread's next file step and this transaction's commit belong to it.
            authority = self._authority
            writes_with(authority)
            connection.info[_AUTHORITY] = authority
            if authority is not None and _FILE_JOURNAL.match(statement):
                authority.a_file_changes()
            return
        if reason := self.waiting_for_owner:
            raise WriterRecoveringError(reason)
        raise WriterLeaseUnavailableError(
            self._acquisition_refusal
            or (
                "Another BeatNeat process holds the database write lease: "
                f"{self.other_holder or 'unknown holder'}. This "
                f"{PROGRAM_NAMES.get(self.kind, self.kind)} is read-only until that process stops "
                "or releases writing."
            )
        )


# 0.8.64 (review fix): each engine's lease in this process while it is started (``start`` to
# ``stop``), so a write that holds the lease for its whole run (a playlist catch-up and its Undo)
# finds this process's own.
_STARTED: Final[weakref.WeakKeyDictionary[Engine, tuple[WriterLease, ...]]] = (
    weakref.WeakKeyDictionary()
)
# Set on a thread while it changes a lease's own row, which no guard refuses.
_LEASE_ROW = threading.local()


def started_lease(engine: Engine) -> WriterLease | None:
    """0.8.64: this process's started lease of ``engine`` (None: it has none)."""

    return _STARTED.get(engine, (None,))[-1]


def writing_has_ended(engine: Engine) -> bool:
    """0.9.11: whether this process has stopped writing to ``engine`` for good. It has no started
    lease then, like a script, but unlike a script it must not write."""

    return engine not in _STARTED and event.contains(
        engine, "before_cursor_execute", _refuse_after_the_end
    )


def without_lease(engine: Engine) -> None:
    """0.9.11: ``engine`` is a library that this thread opens now. What the thread does with it
    before a lease is started belongs to no role, so the end of an earlier one in the same process
    (a program opens its library once, a test more often) does not stop its file steps."""

    writes_with(None)
    _listen_once(engine, "before_cursor_execute", _write_of_a_script)


def _nothing_runs(authority: WritingAuthority | None, deadline: float) -> bool:
    """Refuse every new file step, then wait for the running ones and their jobs."""

    if authority is None:
        return True
    left = deadline - time.monotonic()
    if not authority.close(left):
        return False
    return authority.wait_for_changes(deadline - time.monotonic())


def _listen_once(engine: Engine, name: str, listener: Callable[..., None]) -> None:
    if not event.contains(engine, name, listener):
        event.listen(engine, name, listener)


# The journals of file changes. The notes of a tool's run and of submissions change no file.
_FILE_JOURNAL: Final = re.compile(
    r'\s*INSERT INTO "?(?!workflow_activity|acoustid_submission)\w+_events\b', re.IGNORECASE
)


def _is_write(statement: str) -> bool:
    return statement.lstrip()[:8].upper().startswith(_WRITE_VERBS)


def _write_of_a_script(
    connection: Connection, _cursor: object, statement: str, *_context: object
) -> None:
    engine = connection.engine
    # Not after the end of a role: a forgotten thread belongs to that role still, and the lease's
    # own row is deleted on the thread that ends it.
    if (
        _is_write(statement)
        and not getattr(_LEASE_ROW, "changing", False)
        and engine not in _STARTED
        and not writing_has_ended(engine)
    ):
        writes_with(None)


def _refuse_after_the_end(
    connection: Connection, _cursor: object, statement: str, *_context: object
) -> None:
    # Another lease that this process started on the engine has a guard of its own.
    if (
        _is_write(statement)
        and not getattr(_LEASE_ROW, "changing", False)
        and connection.engine not in _STARTED
    ):
        raise _closing_refusal()


# What a connection's open transaction belongs to, from its first admitted write on.
_AUTHORITY: Final = "beatneat_writing_authority"


def _forget_authority(connection: Connection) -> None:
    connection.info.pop(_AUTHORITY, None)


def _refuse_late_commit(connection: Connection) -> None:
    """A write that was admitted just before the role was given back, and got SQLite's write lock
    only after it: another program may have written in between."""

    authority = connection.info.get(_AUTHORITY)
    if isinstance(authority, WritingAuthority) and authority.given_back:
        raise _given_back_refusal()


def long_write_refusal(engine: Engine) -> LongWriteError | None:
    """0.9.13: why this thread can't write to this library now, when another thread of this
    program makes one long change to it."""

    lease = started_lease(engine)
    return None if lease is None else lease.long_write_refusal()


def patient_writes(engine: Engine) -> AbstractContextManager[None]:
    """``WriterLease.patient`` for this engine's lease, if it has one."""

    lease = started_lease(engine)
    return nullcontext() if lease is None else lease.patient()


def try_preview_write(connection: Connection) -> bool:
    """Reserve a short optional observation only for this engine's current writer.

    A preview never tries to acquire the role or waits for SQLite's writer slot.
    Check the live row *under* that slot so a handover cannot slip between the
    check and the update. The caller owns the transaction, even on a lost role.
    """
    from beatneat.db.operation_run_repository import is_busy

    lease = started_lease(connection.engine)
    if lease is None or not lease.writes_admitted():
        return False
    if getattr(connection.connection.dbapi_connection, "in_transaction", False):
        return False
    patience = int(connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one())
    connection.exec_driver_sql("PRAGMA busy_timeout=0")
    try:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    except OperationalError as error:
        if is_busy(error):
            return False
        raise
    finally:
        connection.exec_driver_sql(f"PRAGMA busy_timeout={patience}")
    row = connection.execute(text(_LEASE_HOLDER_SQL)).first()
    record = _live_lease_record(None if row is None else tuple(row), now=lease._now())
    return record is not None and record.holder == lease.holder and lease.writes_admitted()


def begin_as_writer(connection: Connection) -> bool:
    """0.9.7: open ``connection``'s write transaction only for this engine's current writer, for
    bookkeeping a write keeps beside its own (the recovery folder's stored figures).

    Never takes the lease: a program that does not write must not, and a lease taken from inside
    this transaction would wait on it. Waits for SQLite's writer slot as any write does, then
    checks the live lease row under it, so a hand-over cannot slip between the check and the
    write. False: this program is not writing now. The caller owns the transaction either way.
    """

    lease = started_lease(connection.engine)
    if lease is None or not lease.admits_this_thread():
        return False
    if getattr(connection.connection.dbapi_connection, "in_transaction", False):
        return False
    connection.exec_driver_sql("BEGIN IMMEDIATE")
    row = connection.execute(text(_LEASE_HOLDER_SQL)).first()
    record = _live_lease_record(None if row is None else tuple(row), now=lease._now())
    return record is not None and record.holder == lease.holder and lease.admits_this_thread()


def live_holder(database_path: Path, *, now: datetime | None = None) -> str | None:
    """Who holds a lease no new process may take over, read without writing (0.7.80).

    ``None`` when nobody does: no row, an expired remote or legacy lease, a local holder who is
    gone, or no readable lease at all (no database file, no ``writer_leases`` table, a database
    that cannot be read). The desktop asks before it applies a scheduled database restore, which
    replaces the file before any engine (or lease) exists.
    """

    record = live_holder_record(database_path, now=now)
    return None if record is None else record.describe()


def live_holder_record(database_path: Path, *, now: datetime | None = None) -> LeaseHolder | None:
    """``live_holder``'s holder as a record (kind, process, holder id), read without writing."""

    try:
        uri = sqlite_file_uri(resolved_database_path(database_path), mode="ro")
        with closing(sqlite_library.connect(uri, uri=True)) as connection:
            connection.execute("PRAGMA query_only=ON")
            row = connection.execute(_LEASE_HOLDER_SQL).fetchone()
    except sqlite_library.error_types(OSError, ValueError):
        return None
    return _live_lease_record(row, now=now)


def _live_lease_record(row: Sequence[Any] | None, *, now: datetime | None) -> LeaseHolder | None:
    if row is None:
        return None
    holder, kind, process_id, heartbeat = row
    local = _local_owner(str(holder), process_id)
    if local is False:
        return None
    quiet = None
    if _is_stale(heartbeat, now or _utc_now()):
        if local is None:
            return None
        try:
            stamp = datetime.fromisoformat(str(heartbeat))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=UTC)
            quiet = stamp.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
        except (ValueError, OverflowError):
            quiet = "an unknown time"
    return LeaseHolder(
        kind=str(kind),
        process_id=None if process_id is None else int(process_id),
        holder=str(holder),
        quiet_since=quiet,
    )


class MigrationRefusedError(RuntimeError):
    """A schema upgrade refused because another live process writes the database (0.8.37).

    Migrations (``db/engine.upgrade_database_to_head``) used to run before any writer lease was
    checked, so a newer desktop or terminal opening the database of an older automation server
    that was still running migrated it under that server, whose code then met a schema it did not
    know. Now an upgrade that is due is refused while another live process (on this computer or
    another) holds the writer lease; nothing is changed. ``holder`` names it, ``stored`` and
    ``head`` are the revisions, ``code`` is what the transports report.
    """

    code = "database_in_use_by_older_version"

    def __init__(self, holder: LeaseHolder, *, stored: str, head: str) -> None:
        self.holder = holder
        self.stored = stored
        self.head = head
        super().__init__(
            f"The database needs a schema upgrade (from {stored} to {head}), but "
            f"{holder.describe()} holds its writer lease: a BeatNeat process of an older "
            "version still writes it, and upgrading the schema under it could break its work. "
            "Nothing was changed. Stop that process (close its desktop window, or stop the "
            "background server or MCP server), then start this one again."
        )


def live_other_holder(
    database: Path | Connection, *, now: datetime | None = None
) -> LeaseHolder | None:
    """Read another process's live lease, reusing the connection when migrating."""

    if isinstance(database, Connection):
        # Fresh installs and older schemas may have no lease table. Other SQL errors
        # propagate so a migration cannot proceed with an unreadable lease.
        table = database.exec_driver_sql(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'writer_leases'"
        ).scalar()
        if table is None:
            return None
        record = _live_lease_record(database.exec_driver_sql(_LEASE_HOLDER_SQL).first(), now=now)
    else:
        record = live_holder_record(database, now=now)
    if record is None:
        return None
    if record.process_id == os.getpid() and record.host == socket.gethostname():
        return None
    return record


def _is_stale(heartbeat: object, now: datetime) -> bool:
    try:
        stamp = datetime.fromisoformat(str(heartbeat))
    except ValueError:
        return True
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return now - stamp > LEASE_TTL
