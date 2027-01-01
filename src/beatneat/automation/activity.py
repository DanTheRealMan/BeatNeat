"""What this process is doing right now, readable without waiting for it (0.7.54).

During a long write batch a client must be able to tell "busy" from "down". Every operation an
automation transport runs (an HTTP request, an MCP tool call, a terminal ``automation call``) is
registered here when it starts and removed when it ends. The registry has its own lock, held only
for a dictionary update or copy, never while an operation runs, and it never touches the database
or a file, so ``snapshot()`` answers at once even while a Full Auto batch holds the writer.

0.7.69: a server sets ``write_gate`` (``WriterReadiness.admit_operation``). ``begin`` calls it for
an operation whose effect writes, under the same lock that registers the operation, so a write is
refused before it starts while the server is read-only, recovering or draining, and a drain that
counts no write in flight cannot miss one that was just admitted. The gate never blocks (it reads
flags only).

0.7.78: each operation is in a lane (``lanes.py``: ``research`` or ``write``, or none) with the
files its arguments name; ``lanes`` (a ``LanePolicy``) admits it under the same lock, so a
research call and a write never both start on one file. ``begin`` raises
``LaneUnavailableError`` when its lane cannot take it; ``wait_for_change`` lets a queued run
(``runs.py``) wait for its turn. An operation of a run carries its ``run_id``.
"""

from __future__ import annotations

import contextlib
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Final

from beatneat.installation_guard import check_installation_admission

from .lanes import (
    CACHE_ONLY_OPERATIONS,
    MEDIA_WRITE_EFFECTS,
    LaneEntry,
    LanePolicy,
    LaneScope,
    LaneUnavailableError,
    lane_key,
    lane_of,
    scope_of,
)

# 0.7.96 part C (F7): the research operations whose handlers take a narrowing
# (take_narrowing) and research only the files no write holds, when a transport called them
# (an operation run carries its submitter's transport). Internal chunked research admits its
# chunks itself and waits instead.
NARROWABLE_OPERATIONS: Final = frozenset(
    {"library.deep_research", "library.identify", "library.fingerprint", "library.process"}
)
NARROWABLE_TRANSPORTS: Final = frozenset({"http", "mcp", "cli"})
# Effects (from the capability catalog) that change media or the database.
WRITE_EFFECTS: Final = frozenset({"writes media", "writes database", "writes media and database"})
# 0.9.7: the schedules whose runs are background work (``automation/runs.SCHEDULED_BY`` in a run's
# arguments): the background BPM, key and mood tag read (``automation/playlist_tag_catch_up``). A
# drain pauses them at their next chunk; nobody waits for them to be idle (Take over writing, the
# server's playlist check), and their end is not the server's last finished operation.
BACKGROUND_SCHEDULES: Final = frozenset({"playlist_tag_catch_up"})
_SCHEDULED_BY: Final = "_scheduled_by"


@dataclass(frozen=True, slots=True)
class Activity:
    """One operation in flight."""

    activity_id: str
    operation: str
    transport: str
    effect: str | None
    started_at: datetime
    started_monotonic: float
    # 0.7.78: the operation's lane, the files it names, and the run it belongs to.
    lane: str | None = None
    scope: LaneScope | None = None
    run_id: str | None = None
    exclusive_paths: bool = False
    background: bool = False

    def document(self, now: float) -> dict[str, object]:
        document: dict[str, object] = {
            "id": self.activity_id,
            "operation": self.operation,
            "transport": self.transport,
            "effect": self.effect,
            "writes": self.effect in WRITE_EFFECTS,
            "started_at": self.started_at.isoformat(),
            "elapsed_seconds": round(max(0.0, now - self.started_monotonic), 3),
            "lane": self.lane,
        }
        if self.lane is not None:
            document["scope_paths"] = None if self.scope is None else self.scope.size
        if self.run_id is not None:
            document["run_id"] = self.run_id
        if self.background:
            document["background"] = True
        return document

    def lane_entry(self) -> LaneEntry:
        return LaneEntry(
            activity_id=self.activity_id,
            operation=self.operation,
            lane="research" if self.lane == "research" else "write" if self.lane else None,
            scope=self.scope,
            run_id=self.run_id,
            exclusive_paths=self.exclusive_paths,
        )


@dataclass(frozen=True, slots=True)
class LaneNarrowing:
    """0.7.96 part C (F7): a research call admitted without the files a running
    write holds: the files it named (lane keys), the held ones, the named paths it skips and
    the writes that hold them."""

    operation: str
    original: frozenset[str]
    held: frozenset[str]
    skipped: tuple[str, ...]
    conflicts: tuple[dict[str, Any], ...]

    def allowed(self, paths: Iterable[Any]) -> list[Any]:
        """``paths`` without the held ones (their order kept)."""

        return [path for path in paths if lane_key(str(path)) not in self.held]

    def document(self) -> dict[str, Any]:
        return {
            "skipped_lane_conflict": list(self.skipped),
            "skipped_lane_conflict_count": len(self.skipped),
            "lane_conflicts": list(self.conflicts),
        }


def _strings_of(arguments: Mapping[str, Any] | None) -> list[str]:
    value = None if arguments is None else arguments.get("paths")
    if isinstance(value, str):
        return [value]
    if isinstance(value, list | tuple):
        return [str(item) for item in value if isinstance(item, str | os.PathLike)]
    return []


class ActivityRegistry:
    """The operations this process is running (thread-safe, never blocking on work)."""

    def __init__(
        self, *, effects: Mapping[str, str] | None = None, lanes: LanePolicy | None = None
    ) -> None:
        self._lock = threading.Lock()
        # 0.7.78: notified whenever an operation ends (a queued run waits for its lane).
        self._changed = threading.Condition(self._lock)
        # Local status can wake its own worker. No callbacks, IPC or reads under this lock.
        self.status_changed: threading.Event | None = None
        self._active: dict[str, Activity] = {}
        self._effects = dict(effects or {})
        self._started_at = datetime.now(UTC)
        self._started_monotonic = time.monotonic()
        self._completed = 0
        self._last_finished_monotonic = float("-inf")
        self._last_finished: dict[str, object] | None = None
        # 0.7.69: refuses a new write operation (raises) while the server cannot write.
        self.write_gate: Callable[[str], None] | None = None
        # 0.7.78: the research and write lanes (None: no lane is ever held back).
        self.lanes = lanes
        # 0.7.96 part C (F7): research activities admitted on part of their files.
        self._narrowings: dict[str, LaneNarrowing] = {}
        # 0.9.11: the operations that a thread of their own runs, and the outcome of those whose
        # request ended before it.
        self._on_threads: dict[str, str | None] = {}
        # 0.8.15: called (outside the lock) after an operation that writes ended,
        # whatever its outcome (a failed batch may have committed some files).
        self._write_listeners: list[Callable[[Activity], None]] = []
        # 0.8.64 review (T1013e): what to say beside a paused run's outcome, read from the run
        # when Activity is read ("Paused by you; Continue to let the nightly window carry on"),
        # so a Pause of the user's that came after the run paused shows too.
        self.finished_note: Callable[[str], str | None] | None = None

    def add_write_listener(self, listener: Callable[[Activity], None]) -> None:
        """Call ``listener`` after each operation that writes ends (0.8.15: the cover facts a
        write left stale are read again). A listener must not block; its errors are ignored."""

        with self._lock:
            self._write_listeners.append(listener)

    def effect_of(self, operation: str) -> str | None:
        return self._effects.get(operation)

    def operations(self) -> frozenset[str]:
        """The catalog operations this registry knows (their effects)."""

        return frozenset(self._effects)

    def lane_of(self, operation: str) -> str | None:
        """The lane ``operation`` runs in here (0.7.78; ``None`` without lanes)."""

        return None if self.lanes is None else lane_of(operation, self.effect_of(operation))

    def begin(
        self,
        operation: str,
        *,
        transport: str,
        effect: str | None = None,
        arguments: Mapping[str, Any] | None = None,
        run_id: str | None = None,
        authorize: Callable[[], None] | None = None,
        exact_scope: LaneScope | None = None,
    ) -> str:
        """Register an operation that starts now; refuse it (raise) when it may not start.

        The write gate (0.7.69) and the lane check (0.7.78; ``arguments`` name its files) run
        under the registry's lock, before the operation is registered. An optional
        one-use authorization is consumed under that same lock, after both checks.
        """

        check_installation_admission()
        resolved = effect if effect is not None else self._effects.get(operation)
        policy = self.lanes
        lane = None if policy is None else lane_of(operation, resolved)
        activity = Activity(
            activity_id=uuid.uuid4().hex[:12],
            operation=operation,
            transport=transport,
            effect=resolved,
            started_at=datetime.now(UTC),
            started_monotonic=time.monotonic(),
            lane=lane,
            scope=None if lane is None else exact_scope or scope_of(operation, arguments),
            run_id=run_id,
            exclusive_paths=authorize is not None,
            # A run's arguments only: its submission drops a caller's own ``_scheduled_by``
            # and its Continue refuses one, so a request can never mark itself background.
            background=run_id is not None
            and arguments is not None
            and arguments.get(_SCHEDULED_BY) in BACKGROUND_SCHEDULES,
        )
        with self._lock:
            check_installation_admission()
            gate = self.write_gate
            if gate is not None and activity.effect in WRITE_EFFECTS:
                gate(operation)
            if policy is not None and lane is not None:
                active = [item.lane_entry() for item in self._active.values()]
                try:
                    policy.admit(activity.lane_entry(), active)
                except LaneUnavailableError as error:
                    # 0.7.96 part C (F7, research_lane_conflict
                    # skip_conflicting): research on the files no write holds, the held ones
                    # reported to its handler (take_narrowing) as skipped_lane_conflict.
                    narrowed = (
                        self._narrowed(activity, active, arguments, error)
                        if error.code == "lane_conflict"
                        and policy.skip_conflicting
                        and operation in NARROWABLE_OPERATIONS
                        and transport in NARROWABLE_TRANSPORTS
                        else None
                    )
                    if narrowed is None:
                        raise
                    activity = narrowed
            if authorize is not None:
                authorize()
            self._active[activity.activity_id] = activity
        if self.status_changed is not None:
            self.status_changed.set()
        return activity.activity_id

    def _narrowed(
        self,
        activity: Activity,
        active: list[LaneEntry],
        arguments: Mapping[str, Any] | None,
        error: LaneUnavailableError,
    ) -> Activity | None:
        """The research activity on the files no running write holds (registered with that
        scope; its narrowing kept for its handler), or None when none or all are held."""

        policy = self.lanes
        if policy is None or activity.scope is None or activity.scope.paths is None:
            return None
        held = policy.held_paths(activity.lane_entry(), active)
        if not held or held == activity.scope.paths:
            return None
        narrowed = replace(activity, scope=LaneScope(paths=frozenset(activity.scope.paths - held)))
        try:
            policy.admit(narrowed.lane_entry(), active)
        except LaneUnavailableError:
            return None
        named = _strings_of(arguments)
        self._narrowings[narrowed.activity_id] = LaneNarrowing(
            operation=activity.operation,
            original=activity.scope.paths,
            held=held,
            skipped=tuple(sorted({path for path in named if lane_key(path) in held})),
            conflicts=tuple(error.conflicts),
        )
        return narrowed

    def take_narrowing(self, operation: str, paths: Iterable[str]) -> LaneNarrowing | None:
        """0.7.96 part C (F7): the narrowing of a running research call of
        ``operation`` that named exactly ``paths`` (taken once), or None."""

        keys = frozenset(lane_key(path) for path in paths)
        with self._lock:
            for activity_id, narrowing in list(self._narrowings.items()):
                if narrowing.operation == operation and narrowing.original == keys:
                    return self._narrowings.pop(activity_id)
        return None

    def wait_for_change(self, timeout: float) -> None:
        """Block until an operation ends or ``timeout`` seconds pass (a queued run's wait)."""

        with self._changed:
            self._changed.wait(timeout=max(0.0, timeout))

    def notify_change(self) -> None:
        """Wake every ``wait_for_change`` (a queued run was cancelled or paused)."""

        with self._changed:
            self._changed.notify_all()
        if self.status_changed is not None:
            self.status_changed.set()

    def end(self, activity_id: str, *, outcome: str = "completed") -> None:
        now = time.monotonic()
        with self._lock:
            if activity_id in self._on_threads:
                self._on_threads[activity_id] = outcome  # its thread still works and ends it
                return
            activity = self._active.pop(activity_id, None)
            self._narrowings.pop(activity_id, None)
            if activity is None:
                return
            self._completed += 1
            if not activity.background:
                # 0.9.7: background work never restarts the server's quiet time.
                self._last_finished_monotonic = max(self._last_finished_monotonic, now)
                self._last_finished = {
                    "operation": activity.operation,
                    "transport": activity.transport,
                    "outcome": outcome,
                    "finished_at": datetime.now(UTC).isoformat(),
                    "elapsed_seconds": round(max(0.0, now - activity.started_monotonic), 3),
                }
                if activity.run_id is not None:
                    self._last_finished["run_id"] = activity.run_id
            self._changed.notify_all()
            listeners = list(self._write_listeners) if activity.effect in WRITE_EFFECTS else []
        if self.status_changed is not None:
            self.status_changed.set()
        for listener in listeners:
            # A listener never fails the operation's end.
            with contextlib.suppress(Exception):
                listener(activity)

    @contextmanager
    def track(
        self,
        operation: str,
        *,
        transport: str,
        effect: str | None = None,
        arguments: Mapping[str, Any] | None = None,
    ) -> Iterator[str]:
        activity_id = self.begin(operation, transport=transport, effect=effect, arguments=arguments)
        outcome = "failed"
        try:
            yield activity_id
            outcome = "completed"
        finally:
            self.end(activity_id, outcome=outcome)

    @contextmanager
    def on_this_thread(self, activity_id: str) -> Iterator[None]:
        """0.9.11: this thread does the operation's work, so the operation ends no earlier than
        here. A server that stops cancels a request that takes long, but not its thread."""

        with self._lock:
            if activity_id not in self._active:
                raise RuntimeError("This request ended before its work began.")
            self._on_threads[activity_id] = None
        try:
            yield
        finally:
            with self._lock:
                outcome = self._on_threads.pop(activity_id, None)
            if outcome is not None:
                self.end(activity_id, outcome=outcome)

    def activities_in_flight(self, *, include_background: bool = True) -> int:
        """Count all work so a process with replaced code can exit after it settles (0.9.7:
        ``include_background`` False leaves out background work, for work that runs beside it)."""
        with self._lock:
            return sum(include_background or not item.background for item in self._active.values())

    def idle_for(self, seconds: float) -> bool:
        """Whether tracked work has been quiet for the requested interval (0.9.7: background
        work does not count)."""
        with self._lock:
            return (
                not any(not item.background for item in self._active.values())
                and time.monotonic() - self._last_finished_monotonic >= seconds
            )

    def answering(self, seconds: float) -> bool:
        """Whether an operation that began less than ``seconds`` ago is being answered (0.8.65:
        a background thread gives way to it; a run or a long operation is nobody's wait)."""

        now = time.monotonic()
        with self._lock:
            return any(
                item.run_id is None and now - item.started_monotonic < seconds
                for item in self._active.values()
            )

    def file_read_should_yield(self, operation: str) -> bool:
        """A cheap check per chunk. Never build a status report or consult storage here.
        0.9.7: background work is never a reason to yield (it yields itself), so two readers
        never wait for each other."""
        with self._lock:
            return any(
                item.operation != operation
                and not item.background
                and (
                    item.effect in WRITE_EFFECTS
                    or item.operation in CACHE_ONLY_OPERATIONS
                    or item.operation in {"library.scan", "library.fingerprint", "library.process"}
                )
                for item in self._active.values()
            )

    def writes_in_flight(self, *, include_background: bool = True) -> int:
        """How many registered operations write right now (0.7.69: the drain's count, which
        includes background work until it pauses; 0.9.7: ``include_background`` False leaves
        it out, for the checks that give way to other work)."""

        with self._lock:
            return sum(
                item.effect in WRITE_EFFECTS and (include_background or not item.background)
                for item in self._active.values()
            )

    def writing_operations(self) -> tuple[str, ...]:
        """0.9.11: the registered operations that write right now, oldest first: what a program
        that closes waits for."""

        with self._lock:
            writing = [item for item in self._active.values() if item.effect in WRITE_EFFECTS]
        writing.sort(key=lambda item: item.started_monotonic)
        return tuple(item.operation for item in writing)

    def media_writes_in_flight(self) -> int:
        """How many registered operations write media right now (0.8.14: the cover
        facts read waits while one runs)."""

        with self._lock:
            return sum(item.effect in MEDIA_WRITE_EFFECTS for item in self._active.values())

    def snapshot(self, *, exclude: str | None = None) -> dict[str, Any]:
        """Every operation in flight (oldest first) and this process's identity."""

        now = time.monotonic()
        with self._lock:
            active = sorted(
                (item for key, item in self._active.items() if key != exclude),
                key=lambda item: item.started_monotonic,
            )
            completed = self._completed
            last = None if self._last_finished is None else dict(self._last_finished)
            entries = [item.lane_entry() for item in active]
            noting = self.finished_note
        if last is not None and noting is not None and last.get("outcome") == "paused":
            run_id = last.get("run_id")
            note = None
            if isinstance(run_id, str):
                with contextlib.suppress(Exception):
                    note = noting(run_id)
            if note:
                last["note"] = note
        operations = [item.document(now) for item in active]
        writes = [item for item in operations if item["writes"]]
        return {
            "busy": bool(operations),
            "writing": bool(writes),
            "in_flight": len(operations),
            "writes_in_flight": len(writes),
            "operations": operations,
            "oldest_started_at": operations[0]["started_at"] if operations else None,
            "completed_since_start": completed,
            "last_finished": last,
            # 0.7.78: what the research and the write lane run now.
            "lanes": None if self.lanes is None else self.lanes.document(entries),
            "process": {
                "pid": os.getpid(),
                "started_at": self._started_at.isoformat(),
                "uptime_seconds": round(now - self._started_monotonic, 1),
            },
        }

    def process_document(self) -> dict[str, object]:
        return {
            "pid": os.getpid(),
            "started_at": self._started_at.isoformat(),
            "uptime_seconds": round(time.monotonic() - self._started_monotonic, 1),
        }


def lease_document(lease: Any | None) -> dict[str, object]:
    """The writer lease of this process (0.7.9), without touching the database."""

    if lease is None:
        return {"present": False, "held": False}
    return {
        "present": True,
        "held": bool(getattr(lease, "held", False)),
        "kind": getattr(lease, "kind", None),
        "other_holder": getattr(lease, "other_holder", None),
    }
