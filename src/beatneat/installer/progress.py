"""Progress and cooperative control for the install transaction."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Condition
from typing import Literal

State = Literal[
    "ready",
    "running",
    "pause-requested",
    "paused",
    "stop-requested",
    "undoing",
    "finishing",
    "finished",
    "rolled-back",
    "rollback-incomplete",
]
_CONTROLLABLE = frozenset({"running", "pause-requested", "paused"})


@dataclass(frozen=True, slots=True)
class InstallProgress:
    state: State
    titles: tuple[str, ...]
    durations: tuple[float | None, ...]
    index: int
    detail: str
    fraction: float
    step_fraction: float
    elapsed: float
    eta: float | None
    downloading: bool = False


class InstallControl:
    """Pause before a new step and stop while the transaction can still put changes back."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._gate = Condition()
        self._state: State = "ready"
        self._titles: tuple[str, ...] = ()
        self._weights: tuple[int, ...] = ()
        self._total = 1
        self._durations: list[float | None] = []
        self._index = -1
        self._finished = 0
        self._partial = 0.0
        self._detail = ""
        self._started = self._step_started = clock()
        self._paused = 0.0
        self._paused_at: float | None = None
        self._ended_at: float | None = None
        self._downloading = False

    def prepare(self, steps: Sequence[tuple[str, int]]) -> None:
        with self._gate:
            self._titles = tuple(title for title, _ in steps)
            self._weights = tuple(max(1, weight) for _, weight in steps)
            self._total = sum(self._weights) or 1
            self._durations = [None] * len(steps)
            self._state = "running"
            self._started = self._clock()
            self._step_started = self._started
            self._index = -1
            self._finished = 0
            self._partial = 0.0
            self._detail = "Preparing"
            self._paused = 0.0
            self._paused_at = None
            self._ended_at = None
            self._downloading = False

    def pause_or_continue(self) -> None:
        with self._gate:
            if self._state == "running":
                self._state = "pause-requested"
            elif self._state in {"pause-requested", "paused"}:
                self._state = "running"
                self._gate.notify_all()

    def stop(self) -> None:
        with self._gate:
            if self._state in _CONTROLLABLE:
                self._state = "stop-requested"
                self._gate.notify_all()

    def stop_requested(self) -> bool:
        with self._gate:
            return self._state == "stop-requested"

    @contextmanager
    def download(self) -> Iterator[None]:
        with self._gate:
            self._downloading = True
        try:
            yield
        finally:
            with self._gate:
                self._downloading = False

    def download_interrupted(self) -> bool:
        with self._gate:
            return self._state in {"pause-requested", "stop-requested"}

    def wait_after_download_checkpoint(self) -> bool:
        """Park only after the download writer has closed its durable checkpoint."""
        with self._gate:
            return self._await_controls()

    def _await_controls(self) -> bool:
        if self._state == "pause-requested":
            self._paused_at = self._clock()
            self._state = "paused"
            self._gate.wait_for(lambda: self._state != "paused")
            self._paused += self._clock() - self._paused_at
            self._paused_at = None
        return self._state != "stop-requested"

    def begin(self, index: int) -> bool:
        with self._gate:
            if not self._await_controls():
                return False
            self._index = index
            self._step_started = self._clock()
            self._partial = 0.0
            self._detail = ""
            return True

    def partial(self, fraction: float, detail: str) -> None:
        with self._gate:
            if self._index >= 0 and self._state in _CONTROLLABLE | {"stop-requested"}:
                current = min(max(fraction, 0.0), 1.0)
                self._partial = current if self._downloading else max(self._partial, current)
                self._detail = detail

    def complete_step(self) -> None:
        with self._gate:
            self._durations[self._index] = self._clock() - self._step_started
            self._finished += self._weights[self._index]
            self._partial = 0.0

    def begin_commit(self) -> bool:
        with self._gate:
            if not self._await_controls():
                return False
            self._state = "finishing"
            return True

    def rolling_back(self, title: str) -> None:
        with self._gate:
            self._state = "undoing"
            self._detail = title

    def finish(self, state: Literal["finished", "rolled-back", "rollback-incomplete"]) -> None:
        with self._gate:
            self._state = state
            self._ended_at = self._clock()

    def snapshot(self) -> InstallProgress:
        with self._gate:
            now = self._ended_at if self._ended_at is not None else self._clock()
            active = self._paused_at if self._paused_at is not None else now
            elapsed = max(0.0, active - self._started - self._paused)
            units = self._weights[self._index] * self._partial if self._index >= 0 else 0.0
            fraction = min(1.0, (self._finished + units) / self._total)
            if self._state in {"finishing", "finished"}:
                fraction = 1.0
            eta = (
                elapsed * (1 - fraction) / fraction
                if elapsed > 0 and fraction > 0 and self._state in _CONTROLLABLE
                else None
            )
            return InstallProgress(
                self._state,
                self._titles,
                tuple(self._durations),
                self._index,
                self._detail,
                fraction,
                self._partial,
                elapsed,
                eta,
                self._downloading,
            )
