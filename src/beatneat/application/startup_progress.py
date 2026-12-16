"""Observable startup steps shared by the desktop and headless entry points.

0.8.64: the desktop's checklist names every start-up task, in the order they run: the
installation check, loading the program, a pending update, the folders, a scheduled restore or
compaction, the database and its upgrade, settings, write access, the recovery, building the
window and the window's first reads. A start can be cancelled: ``observe_startup`` takes the
Cancel event, and a step that begins after Cancel was chosen raises :class:`StartupCancelled`
instead of starting. A step that cannot stop safely part-way (a restore, a compaction, a database
upgrade) always runs to its end, steps nested inside it included; the start stops right after it.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal


class StartupCancelled(Exception):
    """The start was cancelled (the start-up window's Cancel, Esc or close)."""


class StartupStep(StrEnum):
    # The checklist shows the steps in this order.
    INSTALLATION = "Check the installation"
    PROGRAM = "Load the program"
    UPDATE = "Wait for a pending update"
    FOLDERS = "Prepare application folders"
    RESTORE = "Restore the database"
    COMPACTION = "Make the database smaller"
    DATABASE = "Open the database"
    MIGRATIONS = "Apply database updates"
    INTEGRITY = "Check foreign keys"
    SETTINGS = "Load settings"
    LEASE = "Check write access"
    RECOVERY = "Recover interrupted work"
    WINDOW = "Build the window"
    FIRST_DATA = "Read the first data"


# Steps that cannot stop safely part-way: Cancel offers "Stop after this step" instead.
UNINTERRUPTIBLE_STEPS = frozenset(
    {StartupStep.RESTORE, StartupStep.COMPACTION, StartupStep.MIGRATIONS}
)
CANCELLED_DETAIL = "Stopped by Cancel."
# A skipped step was not needed, unless it was stopped by Cancel or left for a later start.
NOT_NEEDED_DETAIL = "Not needed this time."
RESTORE_POSTPONED_DETAIL = "Postponed while another process has write access."
COMPACTION_POSTPONED_DETAIL = "The compaction is still scheduled."
_POSTPONED_DETAILS = frozenset({RESTORE_POSTPONED_DETAIL, COMPACTION_POSTPONED_DETAIL})

StartupState = Literal["working", "done", "skipped", "failed"]


def skipped_status(detail: str) -> str:
    """What the start-up window shows for a skipped step (0.8.64): Stopped, Postponed or Not
    needed (a step not needed counts out of the steps the start runs)."""

    if detail == CANCELLED_DETAIL:
        return "Stopped"
    if detail in _POSTPONED_DETAILS:
        return "Postponed"
    return "Not needed"


@dataclass(frozen=True, slots=True)
class StartupEvent:
    step: StartupStep
    state: StartupState
    elapsed: float
    completed: int | None = None
    total: int | None = None
    detail: str = ""
    fatal: bool = False

    @property
    def percent(self) -> int | None:
        if self.completed is None or self.total is None:
            return None
        return self.completed * 100 // self.total

    @property
    def remaining_seconds(self) -> float | None:
        if self.state != "working" or not self.completed or not self.total:
            return None
        return self.elapsed * (self.total - self.completed) / self.completed


StartupReporter = Callable[[StartupEvent], None]
_REPORTER: ContextVar[StartupReporter | None] = ContextVar("startup_reporter", default=None)
_CANCEL: ContextVar[threading.Event | None] = ContextVar("startup_cancel", default=None)
# How many uninterruptible steps run in this context: a step nested in one never stops it.
_UNINTERRUPTIBLE: ContextVar[int] = ContextVar("startup_uninterruptible", default=0)


@contextmanager
def observe_startup(
    reporter: StartupReporter | None, *, cancel: threading.Event | None = None
) -> Iterator[None]:
    """Report on this thread for this startup only; ``cancel`` set means Cancel was chosen."""
    token = _REPORTER.set(reporter)
    cancel_token = _CANCEL.set(cancel)
    try:
        yield
    finally:
        _CANCEL.reset(cancel_token)
        _REPORTER.reset(token)


def startup_cancel_requested() -> bool:
    """Cancel was chosen for the start observed on this thread."""
    cancel = _CANCEL.get()
    return cancel is not None and cancel.is_set()


def startup_checkpoint() -> None:
    """Stop here when Cancel was chosen, unless an uninterruptible step is running."""
    if _UNINTERRUPTIBLE.get() == 0 and startup_cancel_requested():
        raise StartupCancelled


class StartupSpan:
    def __init__(self, step: StartupStep, *, offset: float = 0.0) -> None:
        self._step = step
        self._reporter = _REPORTER.get()
        self._start = (time.monotonic() - offset) if self._reporter is not None else 0.0
        self._completed: int | None = None
        self._total: int | None = None
        self._outcome: StartupState = "done"
        self._detail = ""
        self._ended = False

    @property
    def step(self) -> StartupStep:
        return self._step

    @property
    def observed(self) -> bool:
        return self._reporter is not None

    def _emit(self, state: StartupState, *, fatal: bool = False) -> None:
        reporter = self._reporter
        if reporter is not None:
            # A closed window or unavailable log cannot interrupt maintenance.
            with suppress(Exception):
                reporter(
                    StartupEvent(
                        self._step,
                        state,
                        time.monotonic() - self._start,
                        self._completed,
                        self._total,
                        self._detail,
                        fatal,
                    )
                )

    def count(self, completed: int, total: int) -> None:
        """Publish a milestone with a real total. Units are not a promise of equal cost."""
        if 0 <= completed <= total and total > 0:
            self._completed, self._total = completed, total
            self._emit("working")

    def progress(self, completed: int, total: int, detail: str) -> None:
        """A milestone with a total and the words for the part now under way (0.8.64)."""
        self._detail = detail
        self.count(completed, total)

    def skip(self, detail: str = "") -> None:
        self._outcome = "skipped"
        self._detail = detail

    def fail(self, detail: str = "") -> None:
        self._outcome = "failed"
        self._detail = detail

    def describe(self, detail: str) -> None:
        """Describe the actual phase using text supplied by the caller."""
        self._detail = detail
        self._emit("working")

    def end(self, detail: str | None = None) -> None:
        """End the step now, once, with its outcome (a step that ends before its block does)."""
        if self._ended:
            return
        self._ended = True
        if detail is not None:
            self._detail = detail
        self._emit(self._outcome)

    def end_failed(self, error: BaseException | None = None) -> None:
        """End the step now, once: failed, or stopped when the start was cancelled."""
        if self._ended:
            return
        self._ended = True
        if isinstance(error, StartupCancelled):
            self._detail = CANCELLED_DETAIL
            self._emit("skipped")
        else:
            self._emit("failed", fatal=True)


@contextmanager
def startup_step(step: StartupStep, *, offset: float = 0.0) -> Iterator[StartupSpan]:
    """One step of the start; ``offset`` seconds of it were spent before this block (0.8.64).

    Raises :class:`StartupCancelled` instead of starting once Cancel was chosen (never inside an
    uninterruptible step, which runs to its end).
    """
    startup_checkpoint()
    span = StartupSpan(step, offset=offset)
    guarded = step in UNINTERRUPTIBLE_STEPS
    token = _UNINTERRUPTIBLE.set(_UNINTERRUPTIBLE.get() + 1) if guarded else None
    span._emit("working")
    try:
        yield span
    except BaseException as error:
        span.end_failed(error)
        raise
    else:
        span.end()
    finally:
        if token is not None:
            _UNINTERRUPTIBLE.reset(token)
