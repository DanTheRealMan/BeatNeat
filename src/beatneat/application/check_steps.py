"""The steps of one long check, reported on one scale and stopped within a moment.

A check that reads the library in several passes (the files, Plex, what research found) has one
position: how far through the library's songs the whole check is, so its percentage never goes
back and its remaining time can be estimated. Each step takes the share of the check it usually
takes of its time; the text beside the position names the step and its own count.

Between two reports, and at every step, the check asks whether it was cancelled. A cancelled
check ends with :class:`CheckStopped`; it has written nothing.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final

Report = Callable[[int, int | None, str], None]

# The shortest time between two reports of one step, in seconds.
REPORT_SECONDS: Final = 0.1


class CheckStopped(RuntimeError):
    """The check was cancelled while it was reading; nothing was changed."""

    def __init__(self, message: str = "The check was cancelled; nothing was changed.") -> None:
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class CheckStep:
    """One pass of a check: its name in the code, its share of the time, and what it does.
    ``unit`` follows its count ("12 of 32 folders")."""

    key: str
    share: float
    text: str
    unit: str = ""


@dataclass(slots=True)
class CheckSteps:
    """The position of one check over its ``steps`` (see the module).

    ``report`` gets (position, songs, text) with ``songs`` the scale of the whole check; with
    ``keys_only`` the text is the running step's key, for a caller with its own words for it.
    """

    steps: Sequence[CheckStep] = ()
    report: Report | None = None
    is_cancelled: Callable[[], bool] | None = None
    songs: int = 0
    keys_only: bool = False
    clock: Callable[[], float] = time.monotonic
    # 0.9.11: how far a check had come that this one goes on from: the rest of the scale is its.
    reached: int = 0
    _behind: float = field(default=0.0, repr=False)
    _now: CheckStep | None = field(default=None, repr=False)
    _place: int = field(default=0, repr=False)
    _position: int = field(default=0, repr=False)
    _reported: float = field(default=float("-inf"), repr=False)

    @property
    def position(self) -> int:
        """How far the check has come, in songs."""

        return max(self.reached, self._position)

    def stop_if_cancelled(self) -> None:
        if self.is_cancelled is not None and self.is_cancelled():
            raise CheckStopped

    def begin(self, key: str) -> None:
        """The step ``key`` starts: what came before it is done, a step left out included."""

        self.stop_if_cancelled()
        if not self.steps:
            return
        place = next(index for index, step in enumerate(self.steps) if step.key == key)
        self._behind = sum(step.share for step in self.steps[:place])
        self._now, self._place = self.steps[place], place
        self._reported = float("-inf")
        self.at(0)

    def at(self, done: int, total: int | None = None) -> None:
        """``done`` of ``total`` of the running step (unknown: only that it goes on)."""

        now = self.clock()
        if self._now is None or now - self._reported < REPORT_SECONDS:
            return
        self._reported = now
        self.stop_if_cancelled()
        if self.report is None:
            return
        part = min(1.0, done / total) if total else 0.0
        whole = sum(step.share for step in self.steps) or 1.0
        # A count that grew past its estimate never takes the position back.
        share = (self._behind + part * self._now.share) / whole
        reached = self.reached + int((self.songs - self.reached) * share)
        self._position = max(self._position, reached)
        count = f": {done:,} of {max(done, total):,}" if total and done else ""
        if count and self._now.unit:
            count += f" {self._now.unit}"
        text = f"Step {self._place + 1} of {len(self.steps)}. {self._now.text}{count}"
        self.report(self._position, self.songs or None, self._now.key if self.keys_only else text)


__all__ = ["REPORT_SECONDS", "CheckStep", "CheckSteps", "CheckStopped", "Report"]
