"""The guard of the checks before an Apply (0.8.61): progress, a time bound and a Cancel that works.

On 2026-11-27 an Approve & Apply of one 1.4 MB file said "Reading the file and building the
exact change…" for 12 minutes. The file was fine (its checks take a second); two walks over the
network were not: the search for playlists that name the file (every folder of the library, 3-6
minutes) and the recovery folder's count (9 minutes, because the Apply spelled the folder
differently from the refresh that had counted it). Neither showed progress, and Stop waited for
them.

Every step of the checks now runs under this guard:

* **Progress.** Review's progress line names the step, how long it has run, and (a walk through
  folders) how many folders it has looked at (``ApplyCheckGuard.step`` and ``.detail``).
* **A time bound.** A step that makes no progress for Cancel stalled Apply checks after
  (``apply_checks_stall_minutes``, 5 minutes) is cancelled: nothing is written, the approval stays,
  and the message names the step (``on_stall``).
* **Cancel.** Cancel asks the checks to end; the walks end at once. A step that does not answer
  within ``LEAVE_BEHIND_SECONDS`` (a read stuck in the system, a parser loop) is left behind
  (``on_leave_behind``): the window is free at once and the step's late result is ignored,
  because every result names its check (``ApplyCheckWorker``'s generation).

The checks only read, so a check left behind can change nothing: the write starts only from the
result of the check the window is waiting for.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Final, Protocol

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from beatneat.installation_guard import check_installation_admission

# How often the progress line's elapsed time is redrawn and the stall bound is checked (ms).
TICK_MS: Final = 1_000
# How long Stop waits for a step to answer before the check is left behind (s).
LEAVE_BEHIND_SECONDS: Final = 3.0
# A step's elapsed time shows on the line once it has run this long (s).
SHOW_ELAPSED_SECONDS: Final = 2.0

_RUNNING = threading.local()


class CancellationToken(Protocol):
    def is_cancelled(self) -> bool: ...


def running_check_token() -> CancellationToken | None:
    """The cancellation token of the check running on this thread (an ``ApplyCheckWorker``),
    or None: a check left behind still sees its own Stop, never the next check's token."""

    return getattr(_RUNNING, "token", None)


class ApplyCheckWorker(QObject):
    """Run the checks before an Apply off the GUI thread; every result names its check."""

    finished = Signal(int, object)
    failed = Signal(int, str)

    def __init__(
        self, generation: int, token: CancellationToken, action: Callable[[], object]
    ) -> None:
        super().__init__()
        self.generation = generation
        self._token = token
        self._action = action

    @Slot()
    def run(self) -> None:
        _RUNNING.token = self._token
        try:
            check_installation_admission()
            self.finished.emit(self.generation, self._action())
        except Exception as exc:
            self.failed.emit(self.generation, str(exc) or type(exc).__name__)
        finally:
            _RUNNING.token = None


def elapsed_words(seconds: float) -> str:
    """``seconds`` as the progress line says it ("12 s", "3 min 05 s", "1 h 02 min")."""

    whole = max(0, int(seconds))
    if whole < 60:
        return f"{whole} s"
    minutes, rest = divmod(whole, 60)
    if minutes < 60:
        return f"{minutes} min {rest:02d} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min"


def limit_words(seconds: float) -> str:
    """The time bound in words ("5 minutes"; under a minute, as ``elapsed_words``)."""

    whole = int(seconds)
    if whole >= 60 and whole % 60 == 0:
        minutes = whole // 60
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    return elapsed_words(seconds)


def step_name(step: str) -> str:
    """A step's words without their closing ellipsis, for a sentence about the step."""

    return step.rstrip(" .…")


class ApplyCheckGuard(QObject):
    """Times the running check's steps on the GUI thread (see the module)."""

    def __init__(
        self,
        *,
        render: Callable[[str], None],
        limit_seconds: Callable[[], float],
        running: Callable[[], bool],
        on_stall: Callable[[str, float], None],
        on_leave_behind: Callable[[], None],
        parent: QObject | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(parent)
        self._render = render
        self._limit_seconds = limit_seconds
        self._running = running
        self._on_stall = on_stall
        self._on_leave_behind = on_leave_behind
        self._clock = clock
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.tick)
        self._active = False
        self._step = ""
        self._detail = ""
        self._step_started = 0.0
        self._progress_at = 0.0
        self._stop_requested_at: float | None = None

    @property
    def active(self) -> bool:
        return self._active

    @property
    def current_step(self) -> str:
        return self._step

    def begin(self, step: str) -> None:
        """A check starts with ``step`` (the line already says it)."""

        now = self._clock()
        self._active = True
        self._step = step
        self._detail = ""
        self._step_started = now
        self._progress_at = now
        self._stop_requested_at = None
        self._timer.start()

    def end(self) -> None:
        self._active = False
        self._stop_requested_at = None
        self._timer.stop()

    def step(self, text: str) -> None:
        """The check moved to the step ``text``: progress."""

        if not self._active:
            return
        now = self._clock()
        if text != self._step:
            self._step = text
            self._detail = ""
            self._step_started = now
        self._progress_at = now
        self._draw(now)

    def detail(self, text: str) -> None:
        """The current step's progress (``"1,234 folders"``)."""

        if not self._active or not text:
            return
        now = self._clock()
        if text != self._detail:
            self._detail = text
            self._progress_at = now
        self._draw(now)

    def stop_requested(self) -> None:
        """Stop was pressed (or the time bound stopped the check): wait a moment, then leave the
        step behind if it does not answer."""

        if self._active and self._stop_requested_at is None:
            self._stop_requested_at = self._clock()

    @Slot()
    def tick(self) -> None:
        if not self._active:
            self._timer.stop()
            return
        if not self._running():
            return
        now = self._clock()
        if self._stop_requested_at is not None:
            if now - self._stop_requested_at >= LEAVE_BEHIND_SECONDS:
                self._on_leave_behind()
            return
        limit = self._limit_seconds()
        if now - self._progress_at >= limit:
            self._on_stall(self._step, limit)
            return
        self._draw(now)

    def _draw(self, now: float) -> None:
        if self._stop_requested_at is not None:
            return
        parts = [self._step]
        if self._detail:
            parts.append(self._detail)
        if now - self._step_started >= SHOW_ELAPSED_SECONDS:
            parts.append(elapsed_words(now - self._step_started))
        self._render(" · ".join(part for part in parts if part))


__all__ = [
    "LEAVE_BEHIND_SECONDS",
    "SHOW_ELAPSED_SECONDS",
    "TICK_MS",
    "ApplyCheckGuard",
    "ApplyCheckWorker",
    "elapsed_words",
    "limit_words",
    "running_check_token",
    "step_name",
]
