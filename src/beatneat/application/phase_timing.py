"""Where a write batch's time goes (0.7.94 part A, F9).

Until 0.7.94 nothing in a batch or tranche receipt said where time went: the recovery-walk
stalls (45-85% of the write loop in measured batches) were found only by correlating journal
timestamps by hand. A :class:`PhaseTiming` is bound to the batch's context (:func:`timing_scope`)
and every instrumented phase adds its time to it (:func:`phase`):

* ``preview``: Full Auto's confirmation preview;
* ``recovery_wait``: recovery-capacity checks (``assess_recovery_capacity``), with the count of
  walks the checks did themselves (``recovery_walks``) and of waits for another check's walk
  (``recovery_walk_waits``);
* ``transaction``: file transactions (backup, staged write, verification, promotion, journal);
* ``artwork_fetch``: cover downloads;
* ``decision``: the per-track decision and the rest of its apply;
* ``plex_inline`` and ``plex_tail``: Plex work during the writes and after the last write;
* ``lane_wait``: waits before a batch may write (the write permission, an earlier batch's Plex
  tail that shares its folders);
* ``artwork_discovery`` (0.7.96 part C): a fresh artwork discovery inside a decision (a reviewed
  pin no remembered discovery and no stored copy answered);
* ``provider_wait`` (0.7.97, part B): a request of the batch waiting for a
  shared provider limiter's turn and interval, or for a 429/503 retry delay (exclusive on its
  thread, so it no longer hides in ``decision``). The counter ``preview_downloads`` counts the
  candidate-cover previews an artwork discovery fetched.

A phase's time is **exclusive** on its thread: a recovery check inside a transaction counts as
``recovery_wait`` only, so the phases of one thread never add up to more than its wall time.
Threads overlap (preparation waves run beside the ordered writes), so a batch's phases summed
over its threads may exceed the batch's wall time. ``sqlite_seconds`` (statements executed in the
batch's context, of which any SQLite busy wait is part) overlays the phases; Python's ``sqlite3``
has no busy-handler hook, so the busy wait itself is not measured separately
(``sqlite_busy_wait_seconds`` stays ``None``).

Work on another thread joins the batch's timing only when it runs in a copy of the batch's
context (:func:`bound`). :func:`current_blocking_phase` names the longest-running phase now (for
``operations.runs.get``: "recovery_wait 74 s").
"""

from __future__ import annotations

import functools
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field
from typing import Any, Final

PHASES: Final = (
    "preview",
    "recovery_wait",
    "transaction",
    "artwork_fetch",
    "decision",
    "plex_inline",
    "plex_tail",
    "lane_wait",
    # 0.7.96 part C: a fresh artwork discovery inside a decision (a
    # reviewed pin the store did not answer).
    "artwork_discovery",
    # 0.7.97 part B: waits for a shared provider limiter or a retry delay.
    "provider_wait",
)
COUNTERS: Final = (
    "recovery_walks",
    "recovery_walk_waits",
    "transactions",
    "artwork_fetches",
    # 0.7.94 (part A, F4): preview identities and write rehearsals taken from the memo.
    "identity_reuses",
    "rehearsal_reuses",
    # 0.7.97 part B: candidate-cover previews an artwork discovery fetched.
    "preview_downloads",
)
# A blocking phase shown in a run's progress once it lasts this long.
BLOCKING_AFTER_SECONDS: Final = 5.0


@dataclass(slots=True)
class _Frame:
    phase: str
    label: str | None
    started: float
    resumed: float


@dataclass(slots=True)
class PhaseTiming:
    """The phase times of one batch (thread-safe; see the module)."""

    seconds: dict[str, float] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    sqlite_seconds: float = 0.0
    sqlite_statements: int = 0
    _stacks: dict[int, list[_Frame]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    clock: Callable[[], float] = time.perf_counter

    def add(self, name: str, seconds: float) -> None:
        """Add measured seconds to a phase (time measured elsewhere, e.g. a wait)."""

        if seconds <= 0:
            return
        with self._lock:
            self.seconds[name] = self.seconds.get(name, 0.0) + seconds

    def count(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self.counts[name] = self.counts.get(name, 0) + amount

    def add_sqlite(self, seconds: float) -> None:
        with self._lock:
            self.sqlite_seconds += max(0.0, seconds)
            self.sqlite_statements += 1

    def enter(self, name: str, label: str | None = None) -> None:
        """Start phase ``name`` on this thread (pausing the phase running on it)."""

        thread = threading.get_ident()
        now = self.clock()
        with self._lock:
            stack = self._stacks.setdefault(thread, [])
            if stack:
                outer = stack[-1]
                self.seconds[outer.phase] = self.seconds.get(outer.phase, 0.0) + (
                    now - outer.resumed
                )
            stack.append(_Frame(name, label, now, now))

    def leave(self, name: str | None = None) -> bool:
        """End this thread's innermost phase (only when it is ``name``, if given); the outer
        phase resumes. False when there was nothing to end."""

        thread = threading.get_ident()
        end = self.clock()
        with self._lock:
            stack = self._stacks.get(thread) or []
            if not stack or (name is not None and stack[-1].phase != name):
                return False
            frame = stack.pop()
            self.seconds[frame.phase] = self.seconds.get(frame.phase, 0.0) + (end - frame.resumed)
            if stack:
                stack[-1].resumed = end
            else:
                self._stacks.pop(thread, None)
        return True

    @contextmanager
    def measure(self, name: str, label: str | None = None) -> Iterator[None]:
        """Time ``name`` exclusively on this thread (a nested phase pauses the outer one)."""

        self.enter(name, label)
        try:
            yield
        finally:
            self.leave()

    def innermost(self) -> str | None:
        """The phase running on this thread now, or None."""

        with self._lock:
            stack = self._stacks.get(threading.get_ident()) or []
            return stack[-1].phase if stack else None

    def blocking(self, *, minimum_seconds: float = BLOCKING_AFTER_SECONDS) -> dict[str, Any] | None:
        """The innermost phase that has run longest on any thread, once it lasts
        ``minimum_seconds`` (``{"phase", "label", "seconds"}``), else None."""

        now = self.clock()
        best: _Frame | None = None
        with self._lock:
            for stack in self._stacks.values():
                if stack and (best is None or stack[-1].started < best.started):
                    best = stack[-1]
        if best is None or now - best.started < minimum_seconds:
            return None
        return {"phase": best.phase, "label": best.label, "seconds": round(now - best.started, 1)}

    def snapshot(self) -> dict[str, Any]:
        """The phase seconds (``<phase>_seconds``) and counters, rounded."""

        with self._lock:
            seconds = dict(self.seconds)
            counts = dict(self.counts)
            sqlite_seconds = self.sqlite_seconds
            statements = self.sqlite_statements
        document: dict[str, Any] = {
            f"{name}_seconds": round(seconds.get(name, 0.0), 3) for name in PHASES
        }
        document.update({name: int(counts.get(name, 0)) for name in COUNTERS})
        document["sqlite_seconds"] = round(sqlite_seconds, 3)
        document["sqlite_statements"] = statements
        document["sqlite_busy_wait_seconds"] = None
        return document


_CURRENT: ContextVar[PhaseTiming | None] = ContextVar("mp3_cleaner_phase_timing", default=None)
_ACTIVE: dict[str, PhaseTiming] = {}
_ACTIVE_LOCK = threading.Lock()
# The key a run binds while it executes (``operations.runs``), so a batch's timing can be found
# from the run.
_RUN_KEY: ContextVar[str | None] = ContextVar("mp3_cleaner_phase_timing_run", default=None)


def current_timing() -> PhaseTiming | None:
    return _CURRENT.get()


@contextmanager
def timing_scope(timing: PhaseTiming | None = None) -> Iterator[PhaseTiming]:
    """Bind ``timing`` (a new one by default) to this context for the duration; registered
    under the running operation run's key so :func:`blocking_phase_of_run` finds it."""

    bound_timing = timing if timing is not None else PhaseTiming()
    token = _CURRENT.set(bound_timing)
    run_key = _RUN_KEY.get()
    previous: PhaseTiming | None = None
    if run_key is not None:
        with _ACTIVE_LOCK:
            previous = _ACTIVE.get(run_key)
            _ACTIVE[run_key] = bound_timing
    try:
        yield bound_timing
    finally:
        _CURRENT.reset(token)
        if run_key is not None:
            with _ACTIVE_LOCK:
                if _ACTIVE.get(run_key) is bound_timing:
                    if previous is None:
                        del _ACTIVE[run_key]
                    else:
                        _ACTIVE[run_key] = previous


@contextmanager
def run_scope(run_key: str) -> Iterator[None]:
    """Bind an operation run's key (``operations.runs``) for the timings created under it."""

    token = _RUN_KEY.set(run_key)
    try:
        yield
    finally:
        _RUN_KEY.reset(token)


def blocking_phase_of_run(run_key: str) -> dict[str, Any] | None:
    """The blocking phase of the batch a run executes now (see :meth:`PhaseTiming.blocking`)."""

    with _ACTIVE_LOCK:
        timing = _ACTIVE.get(run_key)
    return None if timing is None else timing.blocking()


@contextmanager
def phase(name: str, label: str | None = None) -> Iterator[None]:
    """Time ``name`` into the context's timing (nothing without one)."""

    timing = _CURRENT.get()
    if timing is None:
        yield
        return
    with timing.measure(name, label):
        yield


def enter(name: str, label: str | None = None) -> None:
    """Start phase ``name`` in the context's timing (end it with :func:`leave`)."""

    timing = _CURRENT.get()
    if timing is not None:
        timing.enter(name, label)


def leave(name: str | None = None) -> None:
    timing = _CURRENT.get()
    if timing is not None:
        timing.leave(name)


def innermost() -> str | None:
    """The phase running on this thread in the context's timing, or None."""

    timing = _CURRENT.get()
    return None if timing is None else timing.innermost()


def count(name: str, amount: int = 1) -> None:
    timing = _CURRENT.get()
    if timing is not None:
        timing.count(name, amount)


def add(name: str, seconds: float) -> None:
    timing = _CURRENT.get()
    if timing is not None:
        timing.add(name, seconds)


def add_sqlite(seconds: float) -> None:
    timing = _CURRENT.get()
    if timing is not None:
        timing.add_sqlite(seconds)


def timed[**P, R](
    name: str, *, label: str | None = None, counter: str | None = None
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """A decorator: each call is timed as phase ``name`` (and counted in ``counter``)."""

    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(function)
        def call(*args: P.args, **kwargs: P.kwargs) -> R:
            timing = _CURRENT.get()
            if timing is None:
                return function(*args, **kwargs)
            if counter is not None:
                timing.count(counter)
            with timing.measure(name, label):
                return function(*args, **kwargs)

        return call

    return decorate


def bound[**P, R](function: Callable[P, R]) -> Callable[P, R]:
    """``function`` run in a copy of the caller's context (for a worker thread), so its phases
    join the caller's timing."""

    context = copy_context()

    def call(*args: P.args, **kwargs: P.kwargs) -> R:
        return context.copy().run(function, *args, **kwargs)

    return call


def summed(documents: Iterator[dict[str, Any]] | list[dict[str, Any]]) -> dict[str, Any]:
    """Several timing documents summed (numbers only; ``None`` stays ``None``)."""

    total: dict[str, Any] = {}
    for document in documents:
        for key, value in document.items():
            if isinstance(value, bool) or not isinstance(value, int | float):
                total.setdefault(key, None)
                continue
            current = total.get(key)
            number = current if isinstance(current, int | float) else 0
            total[key] = number + value
    return {
        key: round(value, 3) if isinstance(value, float) else value for key, value in total.items()
    }


def per_track(document: dict[str, Any], tracks: int) -> dict[str, float]:
    """The mean seconds per track of each ``*_seconds`` value."""

    if tracks <= 0:
        return {}
    return {
        key: round(float(value) / tracks, 3)
        for key, value in document.items()
        if key.endswith("_seconds") and isinstance(value, int | float)
    }


__all__ = [
    "COUNTERS",
    "PHASES",
    "PhaseTiming",
    "add",
    "add_sqlite",
    "blocking_phase_of_run",
    "bound",
    "count",
    "current_timing",
    "enter",
    "innermost",
    "leave",
    "per_track",
    "phase",
    "run_scope",
    "summed",
    "timed",
    "timing_scope",
]
