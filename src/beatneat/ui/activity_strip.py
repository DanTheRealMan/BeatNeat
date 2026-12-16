"""The activity strip's job line (0.8.20): what the desktop is doing now.

The Activity window at the bottom of the screen must show what the desktop is doing. The strip
showed the window's status line, which only some jobs write: Review's
Approve and Apply, the cover writes and the decisions report in Review's own status, so the strip
said "Ready" while they ran. ``ActivityStripJobs`` keeps one line in the strip, beside the status
line, that names every running desktop job (the window's ``job_thread`` keys, as Home lists
them: Review's approvals and applies, cover writes, renames, Recycle Bin moves, Plex syncs, scans
and the rest) with what the first one is doing, and "N more"; when the last one ends it says what
finished, and when ("Finished 14:02 · Wrote 1 track"), from the job's completion message, until
the next job starts.

It follows the window on a short timer (``POLL_MS``), stopped by ``shutdown`` when the window
closes. The line opens Activity on a click, as the strip's Activity button does.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Final

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from beatneat.ui.home_workspace import RunningJob

# How often the line follows the window's jobs.
POLL_MS: Final = 500


def running_line(jobs: Sequence[RunningJob]) -> str:
    """The line for the running ``jobs``: the first one's name and detail, then "N more"."""

    if not jobs:
        return ""
    first = jobs[0]
    parts = [first.label]
    if first.total and first.done is not None:
        parts.append(f"{first.done:,} of {first.total:,}")
    if first.detail:
        parts.append(first.detail)
    text = " · ".join(parts)
    if len(jobs) > 1:
        text += f" · {len(jobs) - 1:,} more: " + ", ".join(job.label for job in jobs[1:])
    return text


class _ClickableLabel(QLabel):
    def __init__(self, on_click: Callable[[], None], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._on_click = on_click

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_click()
        super().mouseReleaseEvent(event)


class ActivityStripJobs(QObject):
    """The strip's line of running desktop jobs, and the last finished one."""

    def __init__(
        self,
        jobs: Callable[[], Sequence[RunningJob]],
        *,
        open_activity: Callable[[], None],
        parent: QObject | None = None,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        super().__init__(parent)
        self._jobs = jobs
        self._clock = clock
        self.label: QLabel = _ClickableLabel(open_activity)
        self.label.setObjectName("activityStripJobs")
        self.label.setAccessibleName("Running jobs")
        self.label.setProperty("typeStyle", "caption")
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.label.setToolTip("What the desktop is doing now. Click to open Activity.")
        self.label.hide()
        self._running: tuple[str, ...] = ()
        self._finished = ""
        self._last_labels: tuple[str, ...] = ()
        # The jobs running when the last completion message came (their threads may still end
        # after it): they do not clear it.
        self._finished_labels: frozenset[str] = frozenset()
        self._timer = QTimer(self)
        self._timer.setObjectName("activityStripJobsTimer")
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()

    @property
    def timer(self) -> QTimer:
        return self._timer

    def text(self) -> str:
        return self.label.text()

    def refresh(self) -> None:
        """Follow the window: the running jobs, or what finished last."""

        try:
            jobs = tuple(self._jobs())
        except (AttributeError, RuntimeError):
            # Read during construction or teardown: nothing to show yet.
            return
        if jobs:
            labels = tuple(job.label for job in jobs)
            if self._finished and set(labels) <= self._finished_labels:
                # The job that announced its result is still ending: its message stands.
                self._show(self._finished, running=False)
                return
            self._last_labels = labels
            self._finished = ""
            self._finished_labels = frozenset()
            self._show(running_line(jobs), running=True, every=jobs)
            return
        if self._last_labels and not self._finished:
            # It ended without a completion message (a failure has its banner): name it.
            names = ", ".join(self._last_labels)
            self._finished = f"Finished {self._stamp()} · {names}"
        self._last_labels = ()
        if self._finished:
            self._show(self._finished, running=False)
        else:
            self.label.hide()

    def finished(self, title: str, detail: str = "") -> None:
        """A job's completion message: the line says what finished, and when."""

        text = f"Finished {self._stamp()} · {title.rstrip('.')}"
        if detail:
            text += f" · {detail}"
        self._finished = text
        self._finished_labels = frozenset(self._last_labels)
        self._last_labels = ()
        self._show(text, running=False)

    def shutdown(self) -> None:
        """The window closes: the line stops following it."""

        self._timer.stop()

    def _stamp(self) -> str:
        return self._clock().strftime("%H:%M")

    def _show(self, text: str, *, running: bool, every: Sequence[RunningJob] = ()) -> None:
        self._running = (text,) if running else ()
        self.label.setProperty("running", running)
        self.label.setText(text)
        # The tooltip lists every running job with what it is doing.
        lines = [f"{job.label}: {job.detail}" if job.detail else job.label for job in every]
        if not lines and text:
            lines = [text]
        lines.append("")
        lines.append("Click to open Activity: one row per thing you did.")
        self.label.setToolTip("\n".join(lines))
        self.label.show()


__all__ = ["POLL_MS", "ActivityStripJobs", "running_line"]
