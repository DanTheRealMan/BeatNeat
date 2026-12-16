"""Cover facts read again after a write (0.8.15): setting ``cover_facts_at_write``.

Every write that changes a Library file (Review apply, Full Auto, batch writes, the tools, a
conversion, an Undo, a restore) gives the file a new size or modification time; the inventory's
projection records it, and migration 0084's trigger then marks the file's cover facts stale
(``cover_facts.stale_at``) instead of leaving them silently out of date. Until they are read
again, the Albums view's *Small cover* and *Mixed covers* leave the track out.

:class:`CoverFactsRefresher` reads them again right after the write job, in the background:

* **When:** a process calls :meth:`CoverFactsRefresher.request` when a write job ended (the
  automation service after every operation that writes, through the activity registry; the
  desktop when its data changed after a job). The refresher waits while a media write of this
  process still runs, then reads. A request never blocks, so the write's own result is never
  delayed, and a failure is logged, never raised into the write.
* **What:** the Library's tracks whose cover facts are stale (a changed size or modification
  time since they were read), oldest first, at most ``MAX_PER_PASS`` per request; a file whose
  read failed is not tried again until its identity changes. The read is the *Read cover facts*
  job's own (``cover_facts_runs.read_targets``): the tag picture only, one decode, nothing written
  to a media file; each file's identity is checked before and after its read, and the facts are
  stored only for the record's current size and modification time. A file that cannot be read
  (its volume not answering) is left for the next request, as the job leaves it. No Activity row
  is written (the write's own row says what changed).
* **Who:** only a process that may write the database (the desktop holding the writer lease
  outside Safe Mode; a server whose writes are accepted); the others leave the facts stale for
  the holder. ``cover_facts_at_write = skip`` turns it off: the facts stay stale until *Read
  cover facts* reads them (it selects stale facts as it selects missing ones).

A scan that finds a file changed marks its facts stale too (and records the new facts itself when
``cover_facts_at_scan`` is ``record`` and the tag held the picture); the next request reads the
rest. :meth:`stop` (the service's ``close``, the desktop window's shutdown) stops the worker
between files and waits for it.

The worker thread lives only while a request is pending or being read (0.8.65): with nothing
asked for it ends, and the next request starts another. Before, it waited for the next request
until :meth:`stop`, so every service or window that was never closed (nine in one test lane)
kept a thread, and through it the refresher and its owner's callbacks.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from typing import Any, Final

from sqlalchemy import and_, select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.cover_facts import FACTS_TABLE, library_scope
from beatneat.automation.cover_facts_runs import (
    ReadControls,
    ReadTarget,
    clamp_workers,
    read_targets,
)
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.cover_facts import CoverFacts

AT_WRITE_CHOICES: Final = ("record", "skip")
DEFAULT_AT_WRITE: Final = "record"
# Stale files read per request (a write job of more files leaves the rest for the next request
# or for Read cover facts).
MAX_PER_PASS: Final = 2_000
WRITE_WAIT_SECONDS: Final = 0.5
STOP_WAIT_SECONDS: Final = 5.0
_LOG = logging.getLogger(__name__)


def at_write_enabled(settings: Any) -> bool:
    """Whether ``cover_facts_at_write`` asks for the read (``record``, the default)."""

    return str(getattr(settings, "cover_facts_at_write", DEFAULT_AT_WRITE)) == "record"


def stale_targets(
    factory: sessionmaker[Session],
    *,
    limit: int = MAX_PER_PASS,
    skip: Mapping[int, tuple[int, int]] | None = None,
) -> list[ReadTarget]:
    """The Library's tracks whose cover facts are stale, oldest first (``limit`` at most); a
    record in ``skip`` with the same identity (a read that failed) is left out."""

    record = InventoryRecordModel
    facts = FACTS_TABLE.c
    passed = skip or {}
    targets: list[ReadTarget] = []
    with factory() as session:
        where = library_scope(session)
        rows = session.execute(
            select(record.id, record.path, record.size_bytes, record.modified_time_ns)
            .select_from(
                InventoryRecordModel.__table__.join(
                    FACTS_TABLE, facts.inventory_record_id == record.id
                )
            )
            .where(and_(facts.stale_at.is_not(None), *where))
            .order_by(facts.stale_at, record.id)
        )
        for record_id, path, size, mtime in rows:
            identity = (int(size), int(mtime))
            if passed.get(int(record_id)) == identity:
                continue
            targets.append(ReadTarget(int(record_id), str(path), identity[0], identity[1]))
            if len(targets) >= limit:
                break
    return targets


def _still_stale(factory: sessionmaker[Session], record_ids: list[int]) -> set[int]:
    if not record_ids:
        return set()
    facts = FACTS_TABLE.c
    found: set[int] = set()
    with factory() as session:
        for start in range(0, len(record_ids), 500):
            chunk = record_ids[start : start + 500]
            found.update(
                int(value)
                for (value,) in session.execute(
                    select(facts.inventory_record_id).where(
                        and_(facts.inventory_record_id.in_(chunk), facts.stale_at.is_not(None))
                    )
                )
            )
    return found


class CoverFactsRefresher:
    """Reads stale cover facts after write jobs, in the background (see the module)."""

    def __init__(
        self,
        factory: Callable[[], sessionmaker[Session]],
        *,
        settings: Callable[[], Any],
        writes_running: Callable[[], bool],
        may_write: Callable[[], bool],
        on_stored: Callable[[int], None] | None = None,
        reader: Callable[[str], CoverFacts] | None = None,
        name: str = "mp3-cleaner-cover-facts-at-write",
    ) -> None:
        self._factory = factory
        self._settings = settings
        self._writes_running = writes_running
        self._may_write = may_write
        self._on_stored = on_stored
        self._reader = reader
        self._name = name
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._thread: threading.Thread | None = None
        # Whether a worker still takes requests; it clears this under the lock as it ends, so a
        # request it did not see starts the next worker.
        self._worker_active = False
        # Record id -> the identity whose read failed (not tried again until it changes).
        self._failed: dict[int, tuple[int, int]] = {}
        self.passes = 0
        self.stored = 0
        self.last_result: dict[str, Any] | None = None

    # -- requests ------------------------------------------------------------------------------

    def request(self) -> None:
        """A write job ended: read the stale facts soon (never blocks; starts the worker)."""

        with self._lock:
            if self._stopping.is_set():
                return
            self._idle.clear()
            self._wake.set()
            if not self._worker_active:
                thread = threading.Thread(target=self._run, name=self._name, daemon=True)
                self._worker_active = True
                self._thread = thread
                try:
                    thread.start()
                except BaseException:
                    self._worker_active = False
                    self._idle.set()
                    raise

    def wait_idle(self, timeout: float | None = None) -> bool:
        """Wait until no request is pending or being read (tests); returns whether it is."""

        return self._idle.wait(timeout)

    def stop(self, timeout: float = STOP_WAIT_SECONDS) -> None:
        """Stop between files and wait for the worker (the window's or service's close)."""

        with self._lock:
            self._stopping.set()
            self._wake.set()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    # -- the worker ----------------------------------------------------------------------------

    def _run(self) -> None:
        while True:
            with self._lock:
                if self._stopping.is_set() or not self._wake.is_set():
                    # Nothing asked for, or stopping: this worker ends (a request starts another).
                    self._worker_active = False
                    self._idle.set()
                    return
                self._wake.clear()
            # A write of this process still runs: read once it ended (its projection committed).
            while self._busy() and not self._stopping.is_set():
                self._stopping.wait(WRITE_WAIT_SECONDS)
            if self._stopping.is_set():
                continue
            try:
                self.run_once()
            except Exception:  # never the write's failure; the next request tries again
                _LOG.warning("Reading cover facts after a write failed.", exc_info=True)

    def _busy(self) -> bool:
        try:
            return bool(self._writes_running())
        except Exception:  # an unknown state reads nothing now
            return True

    def run_once(self) -> dict[str, Any]:
        """One pass (the worker's; tests call it directly): read the stale facts now."""

        settings = self._settings()
        if not at_write_enabled(settings):
            result: dict[str, Any] = {"status": "skipped", "reason": "setting"}
        elif not self._may_write():
            result = {"status": "skipped", "reason": "read_only"}
        else:
            factory = self._factory()
            with self._lock:
                failed = dict(self._failed)
            targets = stale_targets(factory, skip=failed)
            if not targets:
                result = {"status": "completed", "selected": 0, "stored": 0}
            else:
                result = read_targets(
                    factory,
                    targets,
                    workers=clamp_workers(getattr(settings, "cover_facts_read_workers", 2)),
                    controls=ReadControls(
                        is_cancelled=self._stopping.is_set, writes_running=self._busy
                    ),
                    reader=self._reader,
                    record_activity=False,
                )
                left = _still_stale(factory, [target.record_id for target in targets])
                with self._lock:
                    for target in targets:
                        if target.record_id in left:
                            self._failed[target.record_id] = (
                                target.size_bytes,
                                target.modified_time_ns,
                            )
                        else:
                            self._failed.pop(target.record_id, None)
                stored = int(result.get("stored") or 0)
                self.stored += stored
                if stored and self._on_stored is not None:
                    self._on_stored(stored)
        self.passes += 1
        self.last_result = result
        return result


__all__ = [
    "AT_WRITE_CHOICES",
    "DEFAULT_AT_WRITE",
    "MAX_PER_PASS",
    "CoverFactsRefresher",
    "at_write_enabled",
    "stale_targets",
]
