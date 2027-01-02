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

import time
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Final

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QLabel, QPushButton, QSizePolicy, QWidget

from beatneat.messages import display_time, viewing_draft
from beatneat.ui import messages_full_auto as auto
from beatneat.ui import messages_settings as settings_words
from beatneat.ui import review_messages as msg
from beatneat.ui.activity_jobs import job_name
from beatneat.ui.home_workspace import RunningJob
from beatneat.ui.page_parts import show_part

# How often the line follows the window's jobs.
POLL_MS: Final = 500
# 0.9.13: how long a notice said beside a running job stays before the job's line comes back.
NOTICE_SECONDS: Final = 5.0


class StripStatusLabel(QLabel):
    """A successful retry can clear its own layout warning, never a later job notice."""

    changed = Signal()
    # 0.9.13: what a running job does now (``show_progress``).
    progressed = Signal()
    _layout_warning = False
    # A delayed completion can replace only its own notice, even if two have equal text.
    revision = 0
    selection_notice: int | None = None

    def setText(self, text: str, /) -> None:
        self.revision += 1
        self._layout_warning = False
        super().setText(text)
        self.changed.emit()

    def show_progress(self, text: str) -> None:
        """What a running job does now (0.9.13). The job's own line in the strip says it with its
        share and its controls, so this never takes that line's place: as ``setText`` it did, and
        the strip's timer put the line back, several times a second for as long as the job ran."""

        self.revision += 1
        self._layout_warning = False
        super().setText(text)
        self.progressed.emit()

    def clear(self) -> None:
        self.revision += 1
        self._layout_warning = False
        super().clear()
        self.changed.emit()

    def layout_save_changed(self, failed: bool) -> None:
        if failed:
            self.revision += 1
            self._layout_warning = True
            super().setText(msg.ACTIVITY_FEED_LAYOUT_ERROR())
            self.changed.emit()
        elif self._layout_warning:
            self.setText(msg.ACTIVITY_STRIP_LAYOUT_SAVED())


def say_progress(label: QLabel, text: str) -> None:
    """A running job's words: the job's own line stays in the strip (``show_progress``)."""

    if isinstance(label, StripStatusLabel):
        label.show_progress(text)
    else:
        label.setText(text)


def running_line(jobs: Sequence[RunningJob]) -> str:
    """The line for the running ``jobs``: the first one's name and detail, then "N more"."""

    if not jobs:
        return ""
    first = jobs[0]
    name = job_name(first.label)
    parts = [name]
    if first.total and first.done is not None:
        parts.append(msg.ACTIVITY_STRIP_OF(done=first.done, total=first.total))
    # A job of the server names itself in its own line too: the strip says the name once.
    if detail := f"{first.detail} · ".removeprefix(f"{name} · ").removesuffix(" · "):
        parts.append(detail)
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

    # 0.9.13: how many jobs run and the first one's share (0 to 1; None while it is not known),
    # for the ring beside Activity in the main menu.
    running_changed = Signal(int, object)

    def __init__(
        self,
        jobs: Callable[[], Sequence[RunningJob]],
        *,
        open_activity: Callable[[], None],
        paused_line: Callable[[], str] | None = None,
        status: StripStatusLabel | None = None,
        thread_for: Callable[[str], object] | None = None,
        parent: QObject | None = None,
        clock: Callable[[], datetime] = datetime.now,
        seconds: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(parent)
        self._jobs = jobs
        self._seconds = seconds
        self._notice_until = 0.0
        self._paused_line = paused_line
        self._clock = clock
        self._open_activity = open_activity
        self._thread_for = thread_for
        self._status = status
        self.activity_button: QPushButton | None = None
        if status is not None:
            status.changed.connect(self._status_changed)
            status.progressed.connect(self._status_progressed)
        self._view: Callable[[], None] | None = None
        self._undo: Callable[[], None] | None = None
        self.label: QLabel = _ClickableLabel(self.open_result)
        self.view_button = QPushButton(auto.RUN_ACTIVITY(), self.label)
        self.undo_button = QPushButton(msg.HOME_UNDO(), self.label)
        self.view_button.setObjectName("activityStripResult")
        self.undo_button.setObjectName("activityStripUndo")
        for button in (self.view_button, self.undo_button):
            button.hide()
            button.setMinimumHeight(24)
        self.view_button.clicked.connect(self.open_result)
        self.undo_button.clicked.connect(self._undo_result)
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
        self._told: tuple[int, float | None] = (0, None)
        self._finished = ""
        self._failed = False
        self._last_labels: tuple[str, ...] = ()
        # The jobs running when the last completion message came (their threads may still end
        # after it): they do not clear it.
        self._ending: tuple[object, ...] = ()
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
            jobs = tuple(job for job in jobs if not self._ending_run(job))
            if self._finished and not jobs:
                # The job that announced its result is still ending: its message stands.
                self._show(self._finished, running=False)
                self._tell(())
                return
            self._tell(jobs)
            self._last_labels = tuple(job.label for job in jobs)
            if self._seconds() < self._notice_until:
                return  # A notice was just said beside this job: leave time to read it.
            self._clear_result()
            self._show(running_line(jobs), running=True, every=jobs)
            return
        self._notice_until = 0.0
        self._ending = ()
        self._tell(())
        if paused:
            self._clear_result()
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

    def _identity(self, job: RunningJob) -> object:
        if self._thread_for is not None and job.key:
            return self._thread_for(job.key) or job
        return job

    def _ending_run(self, job: RunningJob) -> bool:
        identity = self._identity(job)
        return any(identity is previous for previous in self._ending)

    def _clear_result(self) -> None:
        self._failed = False
        self._finished = ""
        self._ending = ()
        self._view = self._undo = None
        if self.activity_button is not None:
            show_part(self.activity_button, True)
        self.view_button.hide()
        self.undo_button.hide()

    def _status_progressed(self) -> None:
        if not self._running:
            self._status_changed()

    def _status_changed(self) -> None:
        now = self._seconds()
        if self._running or now < self._notice_until:
            # Said beside a running job: every further text keeps it, so the two never alternate.
            self._notice_until = now + NOTICE_SECONDS
        if self._running:
            # A terminal failure may arrive before the worker releases its thread.
            self._running = ()
            self._last_labels = ()
        self._clear_result()
        self.label.hide()
        if self._status is not None:
            show_part(self._status, True)

    def open_result(self) -> None:
        (self._view or self._open_activity)()

    def _undo_result(self) -> None:
        if self._undo is not None:
            self._undo()

    def finished(
        self,
        title: str,
        detail: str = "",
        *,
        job: object = None,
        view: Callable[[], None] | None = None,
        undo: Callable[[], None] | None = None,
        attention: bool = False,
    ) -> None:
        """Keep the actual worker while it winds down, never its reusable display name."""
        text = (
            f"{auto.RUN_ATTENTION()} · {self._stamp()} · {title.rstrip('.')}"
            if attention
            else msg.ACTIVITY_STRIP_FINISHED(time=self._stamp(), title=title.rstrip("."))
        )
        self._result(text, detail, job=job, view=view, undo=undo)

    def failed(self, title: str, detail: str = "") -> None:
        self._result(
            settings_words.FAILED_LINE(time=self._stamp(), title=title), detail, failed=True
        )

    def _result(
        self,
        text: str,
        detail: str,
        *,
        failed: bool = False,
        job: object = None,
        view: Callable[[], None] | None = None,
        undo: Callable[[], None] | None = None,
    ) -> None:
        if detail:
            text += f" · {detail}"
        self._failed = failed
        self._finished = text
        # A backup can fail before the first poll. Keep only its ending worker,
        # so an unrelated job or a new backup with the same name can take its place.
        self._ending = (
            (job,)
            if job is not None
            else tuple(
                self._identity(row)
                for row in self._jobs()
                if not failed or row.key == "maintenance"
            )
        )
        self._last_labels = ()
        self._view, self._undo = view, undo
        if self.activity_button is not None:
            show_part(self.activity_button, view is None)
        show_part(self.view_button, view is not None)
        show_part(self.undo_button, undo is not None)
        self._show(text, running=False)

    def _tell(self, jobs: Sequence[RunningJob]) -> None:
        running = [job for job in jobs if job.running]
        first = running[0] if running else None
        share = None if first is None else first.share
        if first is not None and share is None and first.total and first.done is not None:
            share = first.done / first.total
        if share is not None:
            # Whole percent: the ring is drawn again only when it looks different.
            share = round(min(1.0, max(0.0, share)), 2)
        told = (len(running), share)
        if told != self._told:
            self._told = told
            self.running_changed.emit(*told)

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
        failed = self._failed and not running and bool(self._finished)
        if failed != bool(self.label.property("failed")):
            self.label.setProperty("failed", failed)
            style = self.label.style()
            if style is not None:
                style.unpolish(self.label)
                style.polish(self.label)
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
        if self._status is not None:
            self._status.hide()
        show_part(self.label, True)


__all__ = ["NOTICE_SECONDS", "POLL_MS", "ActivityStripJobs", "running_line", "say_progress"]
