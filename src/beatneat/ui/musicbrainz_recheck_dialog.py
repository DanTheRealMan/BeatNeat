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

from collections.abc import Mapping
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
from beatneat.ui.audit_controls import CANCEL_TEXT, CONTINUE_TEXT, PAUSE_TEXT
from beatneat.ui.tool_catalog import tool_steps
from beatneat.ui.tool_run import STEP_CHOOSE, STEP_RESULTS, STEP_RUN, StepIndicator

if TYPE_CHECKING:
    from beatneat.ui.operation_run_job import OperationCall, OperationRunJob

TOOL_NAME: Final = "Check matched tracks against MusicBrainz"
WHAT_IT_DOES: Final = (
    "MusicBrainz's editors keep correcting titles, artist credits, albums and release dates. "
    "This check reads each matched track's recording from MusicBrainz as it is today and sends "
    "what changed since the track was matched to Review as a normal proposal. No file changes "
    "here: you approve and apply each proposal in Review, with its preview, backup and Undo. "
    "The check keeps running when you close this window."
)
# How often Review is refreshed with new proposals while a check runs.
REVIEW_REFRESH_MS: Final = 30_000
_ACTIVE: Final = frozenset({"queued", "running"})
_PAGE: Final = 256
_AGE_TEXT: Final[Mapping[str, str]] = {
    "every_match": "every match",
    "30_days": "matches older than 30 days",
    "90_days": "matches older than 90 days",
    "180_days": "matches older than 180 days",
    "365_days": "matches older than a year",
}
_STATES: Final[Mapping[str, str]] = {
    "queued": "Waiting to start.",
    "running": "Checking matched tracks.",
    "completed": "The check finished.",
    "paused": "The check is paused. Continue checks the tracks left.",
    "cancelled": "The check was stopped. Continue checks the tracks left.",
    "stopped": "The check was stopped. Continue checks the tracks left.",
    "interrupted": "The check was interrupted. Continue goes on from what it saved.",
    "failed": "The check stopped with an error.",
    "musicbrainz_unavailable": (
        "MusicBrainz is not answering, so the check paused. Continue when it answers again."
    ),
    "writer_unavailable": (
        "The check paused because the Library's writer changed. Continue goes on with the "
        "tracks left."
    ),
}


def overview_text(status: Mapping[str, Any]) -> str:
    """'1,234 tracks are matched to MusicBrainz; 456 are due (matches older than 90 days).
    Requests go to musicbrainz.org at 1 request per second: about 8 min.'"""

    library = status.get("library") or {}
    matched = int(library.get("matched_count") or 0)
    due = int(library.get("due_count") or 0)
    age = _AGE_TEXT.get(str(status.get("match_age") or ""), "matches")
    where = status.get("destination") or {}
    rate = where.get("requests_per_second")
    target = "your MusicBrainz mirror" if where.get("service") == "mirror" else "musicbrainz.org"
    text = (
        f"{matched:,} tracks are matched to MusicBrainz; {due:,} are due ({age}). "
        f"Requests go to {target}"
    )
    if isinstance(rate, int | float) and not isinstance(rate, bool) and rate > 0:
        text += f" at {rate:g} request{'s' if rate != 1 else ''} per second"
        if due:
            # One request a track (a recording with many releases takes a few more).
            text += f": {duration_left_text(due / rate).removesuffix(' left')}"
    text += "."
    if not status.get("lookups_enabled", True):
        text += (
            " Turn on online lookups and MusicBrainz in Settings > Identification and research "
            "> Online sources first."
        )
    return text


def run_text(run: Mapping[str, Any]) -> str:
    """One plain sentence about a check (an operation run's document)."""

    state = str(run.get("status") or "")
    if not state:
        return "No check has run yet."
    reason = str(run.get("stop_reason") or "")
    text = _STATES.get(reason) or _STATES.get(state, "")
    result = run.get("result") or run.get("counts") or {}
    if isinstance(result, Mapping) and "checked_count" in result:
        checked = int(result.get("checked_count") or 0)
        proposed = int(result.get("proposed_count") or 0)
        due = int(result.get("due_count") or 0)
        text += (
            f" Checked {checked:,} of {due:,}; {proposed:,} "
            f"{'proposal waits' if proposed == 1 else 'proposals wait'} in Review."
        )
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
    ) -> None:
        super().__init__(parent)
        self.setObjectName("musicbrainzRecheckDialog")
        self.setWindowTitle(TOOL_NAME)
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

        heading = QLabel(TOOL_NAME, self)
        heading.setProperty("typeStyle", "title")
        self.steps = StepIndicator(names=tool_steps("musicbrainz_recheck"))
        self.steps.setObjectName("musicbrainzRecheckSteps")
        what = QLabel(WHAT_IT_DOES, self)
        what.setWordWrap(True)
        self.overview = QLabel("Reading the matched tracks…", self)
        self.overview.setObjectName("musicbrainzRecheckOverviewLabel")
        self.overview.setProperty("typeStyle", "bodyStrong")
        self.overview.setWordWrap(True)
        self.progress = QProgressBar(self)
        self.progress.setObjectName("musicbrainzRecheckProgressBar")
        self.progress.setAccessibleName("MusicBrainz check progress")
        self.progress.setRange(0, 100)
        self.status = QLabel("", self)
        self.status.setObjectName("musicbrainzRecheckStatusLabel")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setAccessibleName("MusicBrainz check status")
        self.status.setWordWrap(True)

        actions = QHBoxLayout()
        self.start_button = self._button(
            actions,
            "Check matched tracks",
            "musicbrainzRecheckStartButton",
            "Compare the due matched tracks with MusicBrainz; differences go to Review.",
            self._start,
        )
        self.start_button.setProperty("kind", "primary")
        self.pause_button = self._button(
            actions,
            PAUSE_TEXT,
            "musicbrainzRecheckPauseButton",
            "Hold the check before the next track; Continue goes on.",
            job.pause,
        )
        # 0.8.61 (job controls): Cancel, not Stop; it asks first.
        self.cancel_button = self._button(
            actions,
            f"{CANCEL_TEXT}…",
            "musicbrainzRecheckCancelButton",
            "End the check before the next track and discard its place; the proposals already "
            "made stay in Review. It asks first.",
            self._cancel,
        )
        self.continue_button = self._button(
            actions,
            CONTINUE_TEXT,
            "musicbrainzRecheckContinueButton",
            "Go on with the tracks the check has not checked yet.",
            self._continue,
        )
        actions.addStretch(1)
        self.review_button = self._button(
            actions,
            "Open Review",
            "musicbrainzRecheckReviewButton",
            "Show the proposals in Review.",
            self._open_review,
        )
        self.close_button = self._button(
            actions,
            "Close",
            "musicbrainzRecheckCloseButton",
            "Close this window; a running check goes on, and Home lists it.",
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
            self.overview.setText(f"The matched tracks could not be counted: {message}")

    # -- the check -----------------------------------------------------------------------------

    def _start(self) -> None:
        self.status.setText("Starting the check…")
        self._job.start({"scope": {"library": True}})
        self._show_job()

    def _continue(self) -> None:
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
            left = eta_text(progress.get("eta_seconds"))
            if left:
                text += f" {left}."
            if not self._review_timer.isActive():
                self._review_timer.start()
        else:
            self._review_timer.stop()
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
