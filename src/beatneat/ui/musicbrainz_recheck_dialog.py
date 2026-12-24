"""Check matched tracks against MusicBrainz: the desktop's window for the check (0.8.61).

Tools > Tags and names opens it. It shows how many Library tracks are matched to MusicBrainz and
how many are due (``musicbrainz_recheck_age``), where the requests go and about how long the
check takes, and the check itself:

* the check is an operation run of the window (``ui/operation_run_job.OperationRunJob``, owned by
  ``ToolsWiring``): it runs in this window's automation service while it holds the database
  writer, else on the automation server, and it outlives this window. **Close** only hides the
  window; Home's Running lane and the activity strip list the check with Pause, Continue and
  Cancel. Opening the window again shows the running check; after a restart it follows the
  check an earlier session left paused or interrupted, so **Continue** goes on;
* **Check matched tracks** starts ``library.musicbrainz_recheck.start`` for the Library;
  **Pause** ends it before the next track and **Continue** goes on with the tracks left;
  **Cancel…** (it asks first) ends it and discards its place;
  the progress bar shows the percentage and the time left. A status read never holds a control
  up;
* the window follows the run only (``operations.runs.get``); it counts the Library when it opens
  and when a check ends. Review is refreshed with the newly proposed tracks when the check ends,
  pauses or stops, and at most every :data:`REVIEW_REFRESH_MS` while it runs;
* **Open Review** shows the proposals. Nothing is written to a file here, so the window shows
  the three read-only steps of the Tools page.

Every service call runs off the GUI thread.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.job_progress import duration_left_text, eta_text
from beatneat.automation.musicbrainz_recheck_runs import RECHECK_STATUS
from beatneat.messages import Message, display_number, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.home_decisions import duration_text
from beatneat.ui.home_running import eta_words
from beatneat.ui.tool_catalog import tool_steps
from beatneat.ui.tool_run import STEP_CHOOSE, STEP_RESULTS, STEP_RUN, StepIndicator

if TYPE_CHECKING:
    from beatneat.ui.operation_run_job import OperationCall, OperationRunJob

TOOL_NAME: Final = msg.TOOLS_CATALOG_MUSICBRAINZ_RECHECK_NAME.text
WHAT_IT_DOES: Final = msg.RECHECK_WHAT.text
# How often Review is refreshed with new proposals while a check runs.
REVIEW_REFRESH_MS: Final = 30_000
# 0.9.8: how soon the counts are read again after they could not be read.
_COUNT_RETRY_MS: Final = 15_000
_ACTIVE: Final = frozenset({"queued", "running"})
_PAGE: Final = 256
_AGE_TEXT: Final[Mapping[str, Message]] = {
    "every_match": msg.RECHECK_EVERY_MATCH,
    "30_days": msg.RECHECK_30_DAYS,
    "90_days": msg.RECHECK_90_DAYS,
    "180_days": msg.RECHECK_180_DAYS,
    "365_days": msg.RECHECK_365_DAYS,
}
_STATES: Final[Mapping[str, Message]] = {
    "queued": msg.RECHECK_QUEUED,
    "running": msg.RECHECK_RUNNING,
    "completed": msg.RECHECK_COMPLETED,
    "paused": msg.RECHECK_PAUSED,
    "cancelled": msg.RECHECK_STOPPED,
    "stopped": msg.RECHECK_STOPPED,
    "interrupted": msg.RECHECK_INTERRUPTED,
    "failed": msg.RECHECK_FAILED,
    "musicbrainz_unavailable": msg.RECHECK_MUSICBRAINZ_UNAVAILABLE,
    "writer_unavailable": msg.RECHECK_WRITER_UNAVAILABLE,
}


def overview_text(status: Mapping[str, Any]) -> str:
    """'1,234 tracks are matched to MusicBrainz; 456 are due (matches older than 90 days).
    Requests go to musicbrainz.org at 1 request per second: about 8 min.'"""

    library = status.get("library") or {}
    matched = int(library.get("matched_count") or 0)
    due = int(library.get("due_count") or 0)
    age = _AGE_TEXT.get(str(status.get("match_age") or ""), msg.RECHECK_MATCHES)
    where = status.get("destination") or {}
    rate = where.get("requests_per_second")
    target = msg.RECHECK_DESTINATION() if where.get("service") == "mirror" else "musicbrainz.org"
    text = msg.RECHECK_SUMMARY(n=matched, due=display_number(due), age=age(), target=target)
    if isinstance(rate, int | float) and not isinstance(rate, bool) and rate > 0:
        requests = msg.RECHECK_RATE_ONE if rate == 1 else msg.RECHECK_RATE_MANY
        text += requests(rate=display_number(rate) if viewing_draft() else f"{rate:g}")
        if due:
            # One request a track (a recording with many releases takes a few more).
            seconds = due / rate
            if viewing_draft():
                estimate = msg.HOME_UNDER_MINUTE() if seconds < 60 else duration_text(seconds)
            else:
                estimate = duration_left_text(seconds).removesuffix(" left")
            text += f": {estimate}"
    text += "."
    if not status.get("lookups_enabled", True):
        text += " " + msg.RECHECK_ENABLE()
    return text


def run_text(run: Mapping[str, Any]) -> str:
    """One plain sentence about a check (an operation run's document)."""

    state = str(run.get("status") or "")
    if not state:
        return msg.RECHECK_IDLE()
    reason = str(run.get("stop_reason") or "")
    caption = _STATES.get(reason) or _STATES.get(state)
    text = caption() if caption else ""
    result = run.get("result") or run.get("counts") or {}
    if isinstance(result, Mapping) and "checked_count" in result:
        checked = int(result.get("checked_count") or 0)
        proposed = int(result.get("proposed_count") or 0)
        due = int(result.get("due_count") or 0)
        text += " " + msg.RECHECK_COUNTS(done=checked, total=due, n=proposed)
    return text.strip()


class MusicBrainzRecheckDialog(QDialog):
    """The Check matched tracks against MusicBrainz window (see the module)."""

    # The paths of newly proposed tracks (Review reloads them).
    proposals_changed = Signal(object)
    open_review = Signal()

    def __init__(
        self,
        job: OperationRunJob,
        counts_call: OperationCall,
        proposals_call: OperationCall,
        parent: QWidget | None = None,
        start_blocked: Callable[[Callable[[], None]], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("musicbrainzRecheckDialog")
        # 0.9.7: it opens while another program writes; Check and Continue ask whether to
        # switch this window to writing when the automation server cannot run the check.
        self._start_blocked = start_blocked
        self.setWindowTitle(msg.TOOLS_CATALOG_MUSICBRAINZ_RECHECK_NAME())
        self.setModal(False)
        self.setMinimumWidth(520)
        self._job = job
        self._counts = counts_call
        self._proposals = proposals_call
        self._status: dict[str, Any] = {}
        self._seen: dict[str, int] = {}
        self._closed = False
        # A read asked for while one runs is queued once, never dropped (0.8.61).
        self._counts_again = False
        self._proposals_again = False
        # Opening the window follows the check again from where it lives now.
        self._reattach = False
        job.changed.connect(self._show_job)
        job.finished.connect(self._run_ended)
        counts_call.succeeded.connect(self._on_counts)
        counts_call.failed.connect(self._on_failed)
        proposals_call.succeeded.connect(self._on_proposals)
        proposals_call.failed.connect(self._on_proposals_failed)
        self._review_timer = QTimer(self, interval=REVIEW_REFRESH_MS)
        self._review_timer.timeout.connect(self._read_proposals)

        heading = QLabel(self.windowTitle(), self)
        heading.setWordWrap(viewing_draft())
        heading.setProperty("typeStyle", "title")
        # 0.9.8: the check always reads every matched track: its first step has nothing to
        # choose ("Choose what to check").
        self.steps = StepIndicator(
            names=(msg.RECHECK_STEP_READY(), *tool_steps("musicbrainz_recheck")[1:])
        )
        self.steps.setObjectName("musicbrainzRecheckSteps")
        what = QLabel(msg.RECHECK_WHAT(), self)
        what.setWordWrap(True)
        self.overview = QLabel(msg.RECHECK_READING(), self)
        self.overview.setObjectName("musicbrainzRecheckOverviewLabel")
        self.overview.setProperty("typeStyle", "bodyStrong")
        self.overview.setWordWrap(True)
        self.progress = QProgressBar(self)
        self.progress.setObjectName("musicbrainzRecheckProgressBar")
        self.progress.setAccessibleName(msg.RECHECK_PROGRESS())
        self.progress.setRange(0, 100)
        self.status = QLabel("", self)
        self.status.setObjectName("musicbrainzRecheckStatusLabel")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setAccessibleName(msg.RECHECK_STATUS())
        self.status.setWordWrap(True)

        actions = QHBoxLayout()
        self.start_button = self._button(
            actions,
            msg.RECHECK_START(),
            "musicbrainzRecheckStartButton",
            msg.RECHECK_START_HINT(),
            self._start,
        )
        self.start_button.setProperty("kind", "primary")
        self.pause_button = self._button(
            actions,
            msg.HOME_PAUSE(),
            "musicbrainzRecheckPauseButton",
            msg.RECHECK_PAUSE(),
            job.pause,
        )
        # 0.8.61 (job controls): Cancel, not Stop; it asks first.
        self.cancel_button = self._button(
            actions,
            msg.CANCEL() + "…",
            "musicbrainzRecheckCancelButton",
            msg.RECHECK_CANCEL(),
            self._cancel,
        )
        self.continue_button = self._button(
            actions,
            msg.HOME_CONTINUE(),
            "musicbrainzRecheckContinueButton",
            msg.RECHECK_RESUME(),
            self._continue,
        )
        actions.addStretch(1)
        navigation = QHBoxLayout() if viewing_draft() else actions
        if navigation is not actions:
            navigation.addStretch(1)
        self.review_button = self._button(
            navigation,
            msg.RECHECK_REVIEW(),
            "musicbrainzRecheckReviewButton",
            msg.RECHECK_REVIEW_HINT(),
            self._open_review,
        )
        self.close_button = self._button(
            navigation,
            msg.CLOSE(),
            "musicbrainzRecheckCloseButton",
            msg.RECHECK_CLOSE(),
            self.close,
        )
        self.close_button.setProperty("kind", "quiet")

        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addWidget(self.steps)
        layout.addWidget(what)
        layout.addWidget(self.overview)
        layout.addWidget(self.progress)
        layout.addWidget(self.status)
        layout.addStretch(1)
        layout.addLayout(actions)
        if navigation is not actions:
            layout.addLayout(navigation)
        self._show_job()

    def _button(
        self, layout: QHBoxLayout, text: str, name: str, tip: str, action: Any
    ) -> QPushButton:
        button = QPushButton(text, self, autoDefault=False)
        button.setObjectName(name)
        button.setMinimumHeight(24)
        button.setAccessibleName(text)
        button.setToolTip(tip)
        button.clicked.connect(action)
        layout.addWidget(button)
        return button

    # -- reads (off the GUI thread) ------------------------------------------------------------

    def refresh_counts(self) -> None:
        """Count the Library's matched and due tracks and read the latest check (once: on
        opening and when a check ends)."""

        if self._closed:
            return
        if self._counts.busy or not self._counts.call(RECHECK_STATUS, {"limit": 1}):
            self._counts_again = True

    @Slot()
    def _read_proposals(self) -> None:
        run_id = self._job.run.get("run_id")
        if self._closed or not isinstance(run_id, str):
            return
        if self._proposals.busy:
            self._proposals_again = True
            return
        started = self._proposals.call(
            RECHECK_STATUS,
            {
                "run_id": run_id,
                "proposed_only": True,
                "include_library": False,
                "offset": self._seen.get(run_id, 0),
                "limit": _PAGE,
            },
        )
        if not started:
            self._proposals_again = True

    def _counts_follow_up(self) -> None:
        if self._counts_again and not self._closed:
            self._counts_again = False
            QTimer.singleShot(0, self.refresh_counts)

    def _proposals_follow_up(self) -> None:
        if self._proposals_again and not self._closed:
            self._proposals_again = False
            QTimer.singleShot(0, self._read_proposals)

    @Slot(str, object)
    def _on_counts(self, _phase: str, result: object) -> None:
        self._counts_follow_up()
        if self._closed or not isinstance(result, Mapping):
            return
        self._status = dict(result)
        self.overview.setText(overview_text(result))
        run_id = result.get("run_id")
        reattach, self._reattach = self._reattach, False
        if (
            isinstance(run_id, str)
            and not self._job.active
            and (reattach or self._job.run.get("run_id") != run_id)
            and result.get("status") in _ACTIVE | {"paused", "cancelled", "interrupted"}
        ):
            # A check this window did not start (an earlier session's): follow it.
            self._seen.setdefault(
                run_id, int((result.get("counts") or {}).get("proposed_count") or 0)
            )
            self._job.attach(run_id)
        self._show_job()

    @Slot(str, object)
    def _on_proposals(self, _phase: str, result: object) -> None:
        self._proposals_follow_up()
        if self._closed or not isinstance(result, Mapping):
            return
        run_id = result.get("run_id")
        items = result.get("items") or []
        if not isinstance(run_id, str) or not items:
            return
        self._seen[run_id] = self._seen.get(run_id, 0) + len(items)
        paths = tuple(Path(str(item["path"])) for item in items if item.get("path"))
        if paths:
            self.proposals_changed.emit(paths)
        if len(items) == _PAGE:
            QTimer.singleShot(0, self._read_proposals)

    @Slot(str, str)
    def _on_proposals_failed(self, _phase: str, _message: str) -> None:
        self._proposals_follow_up()

    @Slot(str, str)
    def _on_failed(self, _phase: str, message: str) -> None:
        self._counts_follow_up()
        if not self._closed:
            self.overview.setText(msg.RECHECK_ERROR(error=message))
            # 0.9.8: the counts are read again (Start waited for them, and nothing tried again).
            QTimer.singleShot(_COUNT_RETRY_MS, self, self._retry_counts)

    def _retry_counts(self) -> None:
        if not self._closed and self.isVisible():
            self.refresh_counts()

    # -- the check -----------------------------------------------------------------------------

    def _start(self) -> None:
        if self._start_blocked is not None and self._start_blocked(self._start):
            return
        self.status.setText(msg.RECHECK_STARTING())
        self._job.start({"scope": {"library": True}})
        self._show_job()

    def _continue(self) -> None:
        if self._start_blocked is not None and self._start_blocked(self._continue):
            return
        self._job.resume()
        self._show_job()

    @Slot(object)
    def _run_ended(self, _run: object) -> None:
        """A check ended, paused or stopped: Review gets its new proposals, and the counts."""

        self._read_proposals()
        self.refresh_counts()

    @Slot()
    def _show_job(self) -> None:
        if self._closed:
            return
        job = self._job
        run = job.run
        state = str(run.get("status") or "")
        progress = run.get("progress") or {}
        percent = progress.get("percent")
        if state == "completed":
            self.progress.setValue(100)
        elif isinstance(percent, int | float) and not isinstance(percent, bool):
            self.progress.setValue(round(percent))
        elif not state:
            self.progress.setValue(0)
        text = job.error or run_text(run or self._status)
        if state in _ACTIVE:
            left = (eta_words if viewing_draft() else eta_text)(progress.get("eta_seconds"))
            if left:
                text += f" {left}."
            if not self._review_timer.isActive():
                self._review_timer.start()
        else:
            self._review_timer.stop()
        if job.active or job.can_continue:
            # 0.9.8: where the check runs (this window, or the background server).
            text += " " + (msg.RECHECK_ON_SERVER() if job.on_server else msg.RECHECK_HERE())
        self.status.setText(text)
        step = (
            STEP_RUN
            if job.active or job.can_continue
            else STEP_RESULTS
            if state or self._status.get("status")
            else STEP_CHOOSE
        )
        if step != self.steps.current:
            self.steps.set_current(step)
        controls = run.get("controls") or {}
        pending = job.command_pending
        lookups = bool(self._status.get("lookups_enabled", False))
        due = int((self._status.get("library") or {}).get("due_count") or 0)
        self.start_button.setEnabled(
            not pending and not job.active and not job.can_continue and lookups and due > 0
        )
        # 0.9.8: a paused check says how to start over (Start is off while it can continue).
        self.start_button.setToolTip(
            msg.RECHECK_PAUSED_START() if job.can_continue else msg.RECHECK_START_HINT()
        )
        self.pause_button.setEnabled(not pending and bool(controls.get("pause")))
        self.cancel_button.setEnabled(not pending and bool(controls.get("cancel")))
        self.continue_button.setEnabled(not pending and bool(controls.get("resume")))
        proposed = self._seen.get(str(run.get("run_id") or ""), 0) or int(
            (self._status.get("counts") or {}).get("proposed_count") or 0
        )
        self.review_button.setEnabled(proposed > 0)

    def _cancel(self) -> None:
        from beatneat.ui.job_choices import confirm_run_cancel

        job = self._job
        if confirm_run_cancel(self, "Checking matched tracks", job.run, unit="tracks"):
            job.cancel()

    def _open_review(self) -> None:
        self.open_review.emit()
        self.close()

    # -- the window ----------------------------------------------------------------------------

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self._reattach = True
        self.refresh_counts()
        self._show_job()

    def closeEvent(self, event: QCloseEvent) -> None:
        """Closing hides the window; the check goes on (see the module)."""

        event.accept()

    def shutdown(self) -> None:
        """The main window is closing: later results go nowhere (the job's owner stops it)."""

        self._closed = True
        self._review_timer.stop()
        self.hide()


__all__ = [
    "REVIEW_REFRESH_MS",
    "TOOL_NAME",
    "MusicBrainzRecheckDialog",
    "overview_text",
    "run_text",
]
