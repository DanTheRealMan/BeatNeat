"""How far a takeover of a moved folder is, and how long it takes (0.9.13).

A takeover looks at every file, copies the library database, and changes it in one transaction.
All of it is one bar, and the bar is the time: half of it is half of the time. How long each step
takes was measured with a made-up library of 300,000 songs. The steps that are done correct what is
expected of the others.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping
from typing import Final

from beatneat.application.moved_folder_compare import Progress

LOOKING: Final = "Checking that no song changed"
COPYING: Final = "Copying the library database"
CHECKING_COPY: Final = "Checking the copy of the library database"
TAKING: Final = "Giving the songs their new place"
RETURNING: Final = "Giving the songs their old place back"

# Seconds for each song, and for each gigabyte of the library database.
_FOR_A_SONG: Final = {LOOKING: 5e-5, TAKING: 15e-5, RETURNING: 16e-5}
# And for each record in the way: the new folder was scanned before it was taken over.
_FOR_A_RECORD_THERE: Final = {TAKING: 14e-5, RETURNING: 14e-5}
_FOR_A_GIGABYTE: Final = {COPYING: 7.0, CHECKING_COPY: 20.0}
_LEAST_SECONDS: Final = 0.2
_EVERY_SECONDS: Final = 0.25
_TRUST: Final = 0.25  # what was measured there counts like this part of the work done here
_MORE: Final = 0.1  # the part of a step that is left when it takes longer than expected


def expected_seconds(
    steps: tuple[str, ...], *, songs: int, size_bytes: int, there: int = 0
) -> dict[str, float]:
    """About how long each of these steps takes. ``there``: records at the songs' new places."""

    return {
        step: max(
            _LEAST_SECONDS,
            songs * _FOR_A_SONG.get(step, 0)
            + min(there, songs) * _FOR_A_RECORD_THERE.get(step, 0)
            + size_bytes / 1e9 * _FOR_A_GIGABYTE.get(step, 0),
        )
        for step in steps
    }


class Steps:
    """The progress of several steps as one. ``beat`` is called while the work goes on: nothing
    moves when the work doesn't."""

    def __init__(
        self,
        report: Progress,
        songs: int,
        expected: Mapping[str, float],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._report = report
        self._songs = max(1, songs)
        self._expected = dict(expected)
        self._clock = clock
        self._trust = _TRUST * sum(self._expected.values())
        self._pace = 1.0  # how much longer than expected the steps take here
        self._done = self._took = 0.0  # of the steps before: what was expected, and what it was
        self._shown = 0
        self._step = ""
        self._began = self._told = clock()

    def begin(self, step: str) -> None:
        """The step before is done."""

        if step == self._step:
            return
        if self._step:
            self._done += self._expected[self._step]
            self._took += self._clock() - self._began
            self._pace = (self._took + self._trust) / (self._done + self._trust)
        self._step, self._began = step, self._clock()
        self._tell()

    def beat(self) -> None:
        if self._clock() - self._told >= _EVERY_SECONDS:
            self._tell()

    def seconds_left(self) -> float:
        """Of the step that runs now."""

        passed, whole = self._clock() - self._began, self._expected[self._step] * self._pace
        return max(whole - passed, _MORE * math.sqrt(whole * passed))

    def _tell(self) -> None:
        self._told = self._clock()
        passed = self._took + self._told - self._began
        later = sum(self._expected.values()) - self._done - self._expected[self._step]
        whole = passed + self.seconds_left() + later * self._pace
        # It never gets to the end by itself, and never goes back.
        self._shown = max(self._shown, int(self._songs * passed / whole))
        self._report(self._shown, self._songs, self._step)


__all__ = [
    "CHECKING_COPY",
    "COPYING",
    "LOOKING",
    "RETURNING",
    "TAKING",
    "Steps",
    "expected_seconds",
]
