"""A download's progress in words, from its byte stream (0.8.59).

Every long job shows a percentage and the time left. The installer's downloads report the bytes
received as they arrive (the Mood models' bridge prints them, ``installer/bridge``);
:class:`DownloadLine` turns each count into the step's fraction and one line:
"Mood models: 307.3 MiB of 614.6 MiB (50 %), about 2 min left". The time left is the shared
estimate (``application/job_progress``): active elapsed over the share received, smoothed, and
shown once a little of the download has passed.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

from beatneat.application.job_progress import ScopeProgress, duration_left_text, percent_of
from beatneat.application.recovery_limit import format_bytes

# A line is shown again when its whole percentage changes, or after this many seconds (so the
# time left stays current on a slow connection, and a log gets about a hundred lines, not one a
# chunk).
SHOW_SECONDS: Final = 5.0


@dataclass(slots=True)
class DownloadLine:
    """One download's fraction and line, from the bytes received (``update``)."""

    label: str
    clock: Callable[[], float] = time.monotonic
    pace: ScopeProgress = field(init=False)
    shown_percent: int | None = None
    shown_at: float = float("-inf")

    def __post_init__(self) -> None:
        self.pace = ScopeProgress(clock=self.clock)

    def update(self, done: int, total: int) -> tuple[float, str]:
        """The fraction received (0 to 1) and the line for ``done`` of ``total`` bytes."""

        total = max(1, int(total))
        done = max(0, min(int(done), total))
        if not self.pace.started:
            self.pace.start(total)
        self.pace.advance(done, total)
        percent = percent_of(done, total)
        text = f"{self.label}: {format_bytes(done)} of {format_bytes(total)} ({percent} %)"
        left = self.pace.eta_seconds()
        if left is not None and done < total:
            text += f", {duration_left_text(left)}"
        return done / total, text

    def due(self, done: int, total: int) -> bool:
        """Whether ``done`` of ``total`` is worth showing: a new whole percentage, or
        :data:`SHOW_SECONDS` since the line was last shown (the estimate still advances)."""

        percent = percent_of(max(0, int(done)), max(1, int(total)))
        now = self.clock()
        if percent == self.shown_percent and now - self.shown_at < SHOW_SECONDS:
            return False
        self.shown_percent, self.shown_at = percent, now
        return True


__all__ = ["SHOW_SECONDS", "DownloadLine"]
