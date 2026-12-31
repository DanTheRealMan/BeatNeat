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

from beatneat.messages import display_time, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.activity_jobs import job_name
from beatneat.ui.home_workspace import RunningJob

# How often the line follows the window's jobs.
POLL_MS: Final = 500


class StripStatusLabel(QLabel):
    """A successful retry can clear its own layout warning, never a later job notice."""

    _layout_warning = False
    # A delayed completion can replace only its own notice, even if two have equal text.
    revision = 0

    def setText(self, text: str, /) -> None:
        self.revision += 1
        self._layout_warning = False
        super().setText(text)

    def clear(self) -> None:
        self.revision += 1
        self._layout_warning = False
        super().clear()

    def layout_save_changed(self, failed: bool) -> None:
        if failed:
            self.revision += 1
            self._layout_warning = True
            super().setText(msg.ACTIVITY_FEED_LAYOUT_ERROR())
        elif self._layout_warning:
            self.setText(msg.ACTIVITY_STRIP_LAYOUT_SAVED())


def running_line(jobs: Sequence[RunningJob]) -> str:
    """The line for the running ``jobs``: the first one's name and detail, then "N more"."""

    if not jobs:
        return ""
    first = jobs[0]
    parts = [job_name(first.label)]
    if first.total and first.done is not None:
        parts.append(msg.ACTIVITY_STRIP_OF(done=first.done, total=first.total))
    if first.detail:
        parts.append(first.detail)
    text = " · ".join(parts)
    if len(jobs) > 1:
        text += " · " + msg.ACTIVITY_STRIP_MORE(
            n=len(jobs) - 1, jobs=", ".join(job_name(job.label) for job in jobs[1:])
        )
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
        paused_line: Callable[[], str] | None = None,
        parent: QObject | None = None,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        super().__init__(parent)
        self._jobs = jobs
        self._paused_line = paused_line
        self._clock = clock
        self.label: QLabel = _ClickableLabel(open_activity)
        self.label.setObjectName("activityStripJobs")
        self.label.setWordWrap(True)
        self.label.setAccessibleName(msg.ACTIVITY_STRIP_LABEL())
        self.label.setProperty("typeStyle", "caption")
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.label.setToolTip(msg.ACTIVITY_STRIP_TIP())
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
            paused = self._paused_line() if not jobs and self._paused_line else ""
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
        if paused:
            self._last_labels = ()
            self._show(paused, running=False)
            return
        if self._last_labels and not self._finished:
            # Leaving the list alone proves neither completion nor success.
            names = ", ".join(map(job_name, self._last_labels))
            self._finished = msg.ACTIVITY_STRIP_LAST(time=self._stamp(), title=names)
        self._last_labels = ()
        if self._finished:
            self._show(self._finished, running=False)
        else:
            self.label.hide()

    def finished(self, title: str, detail: str = "") -> None:
        """A job's completion message: the line says what finished, and when."""

        text = msg.ACTIVITY_STRIP_FINISHED(time=self._stamp(), title=title.rstrip("."))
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
        # This clock provides local wall time, unlike the UTC journal timestamps.
        now = self._clock()
        return display_time(now.astimezone()) if viewing_draft() else now.strftime("%H:%M")

    def _show(self, text: str, *, running: bool, every: Sequence[RunningJob] = ()) -> None:
        self._running = (text,) if running else ()
        self.label.setProperty("running", running)
        self.label.setText(text)
        self.label.setAccessibleDescription(text)
        # The tooltip lists every running job with what it is doing.
        lines = [
            msg.ACTIVITY_STRIP_DETAIL(job=job_name(job.label), detail=job.detail)
            if job.detail
            else job_name(job.label)
            for job in every
        ]
        if not every:
            lines = [text]
        lines.append("")
        lines.append(msg.ACTIVITY_STRIP_CLICK())
        self.label.setToolTip("\n".join(lines))
        self.label.show()


__all__ = ["POLL_MS", "ActivityStripJobs", "running_line"]
