"""Review's progress line (0.8.20): what an Approve or an Apply is doing now.

Clicking Approve or Approve & Apply in the Review pane could leave the window unresponsive while
it processed, with no on-screen indication of what the system was doing. Both now run on the
window's job base (``ui/window_jobs.py``), and while one runs this line, across the top of the
Apply changes panel under the queue and the proposal, names its step
("Recording the approval…", "Checking space in the recovery folder…", "Backing up 1 file to the
recovery folder…", "Writing tags…"). A batch shows how many files are done ("2 of 5 files
done · 40%"). Cancel (0.8.61: no Stop; it asks first) shows only while the job can end safely:
the checks before a write read and change nothing; a write itself is never interrupted (its
verified backup, promotion and journal finish, and Undo reverses it). While an Apply searches
for the playlists that name the file, the line also has Pause (0.8.61, part playlist-index): the
search keeps the folders it checked, and the paused Apply keeps the line with Continue and
Cancel. 0.8.64: while an Apply waits on a check of the whole library that has a previous check to
fall back on, the line also offers Skip ("use the playlists known from 14:05"): the whole check
ends, keeps what it checked, and the Apply checks only the moving songs' own folders.

0.8.65: an Apply's progress shows only here, at the bottom of Review with the
amber Apply bar, and in the activity strip: "Applying 20 changes · 12 of 20 files done · 60% ·
about 1 min left · done around 15:40 · Backing up and writing <file>…". It no longer also shows
under Why this proposal, where it looked like part of that card (``ReviewStatusLabel`` in
``ui/review_page.py`` leaves a running job's status to this line).

``StepRelay`` carries a step from a worker thread to the line: its signals are emitted on the
worker and delivered queued on the GUI thread, which owns the relay.
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QWidget

from beatneat.application.job_progress import ScopeProgress, job_line, progress_text, run_line
from beatneat.ui import messages_review as run_words
from beatneat.ui import review_messages as words

# The step words a Review job uses (the line and the activity strip show them).
STEP_APPROVING: Final = "Recording the approval…"
STEP_PREPARING: Final = "Reading the file and building the exact change…"
STEP_RECOVERY_CHECK: Final = "Checking space in the recovery folder…"
STEP_COVER_ALBUM: Final = "Finding the album's tracks for the cover…"
STEP_CONFIRMING: Final = "Waiting for your confirmation…"
STEP_STARTING_WRITE: Final = "Starting the write…"
STEP_UPDATING_LIBRARY: Final = "Updating the Library…"
STEP_PLAYLISTS: Final = "Carrying Plex playlist entries…"
# 0.8.61: the checks' own steps, each shown with its time and progress (ui/apply_check_guard.py).
STEP_READING_TAGS: Final = "Reading the file's current tags…"
STEP_PLAYLIST_SEARCH: Final = "Looking for playlists that name this file…"
STEP_REHEARSAL: Final = "Rehearsing the write in memory…"


def folders_detail(folders: int) -> str:
    """A walk's progress in the line's words (0.8.61)."""

    return f"{folders:,} folder{'' if folders == 1 else 's'}"


def recovery_detail(folders: int, files: int | None) -> str:
    """0.8.62: the recovery folder's measurement in the line's words: "Checking the recovery
    folder… 12,345 files so far · 2,000 folders" (only the folders before the walk has
    reported its files)."""

    if files is None:
        return f"Checking the recovery folder… {folders_detail(folders)} so far"
    return (
        f"Checking the recovery folder… {files:,} file{'' if files == 1 else 's'} so far · "
        f"{folders_detail(folders)}"
    )


def search_detail(done: int, total: int | None, eta_seconds: float | None = None) -> str:
    """0.8.61 (part playlist-index): the playlist search's progress in the shared words of a
    long job (``application/job_progress.run_line``): "1,234 of 25,263 folders done · 5% · less
    than a minute left", "Counting… 1,234 folders so far" while the first search counts the
    library's folders, and "Estimating…" until its rate is measured."""

    return run_line(done, total, unit="folders", eta_seconds=eta_seconds, clock=False)


def backing_up_step(files: int) -> str:
    """The backup step's words for ``files`` files."""

    return f"Backing up {files:,} file{'' if files == 1 else 's'} to the recovery folder…"


# The verified write's steps (application/metadata_mutation.py) in plain words.
WRITE_STEPS: Final[dict[str, str]] = {
    "record_intent": "Recording the change in the journal…",
    "create_verified_backup": backing_up_step(1),
    "create_target_folder": "Creating the album folder…",
    "write_staged_copy": "Writing tags…",
    "verify_staged_copy": "Verifying the written copy…",
    "record_prepared": "Writing tags…",
    "promote_staged_copy": "Putting the written file in place…",
    "verify_promoted_copy": "Verifying the file…",
    "remove_source": "Removing the old file name…",
    "record_completion": "Recording the result…",
}


class StepRelay(QObject):
    """Carries a job's steps and counts from its worker thread to the GUI thread."""

    step = Signal(str)
    progress = Signal(int, int)
    # 0.8.61: the current step's progress ("1,234 folders").
    detail = Signal(str)
    # 0.8.63 (T1005): whether the line offers Cancel now (a write's re-check waiting for a
    # count can be cancelled; the verified write after it can't).
    cancellable = Signal(bool)
    # 0.8.64: a whole check the Apply waits on can be skipped ("use the playlists known from
    # 14:05"; empty: no longer).
    skip_offer = Signal(str)

    def emit_step(self, text: str) -> None:
        self.step.emit(text)

    def emit_cancellable(self, cancellable: bool) -> None:
        self.cancellable.emit(cancellable)

    def emit_detail(self, text: str) -> None:
        self.detail.emit(text)

    def emit_skip_offer(self, text: str) -> None:
        self.skip_offer.emit(text)

    def emit_write_step(self, step: str) -> None:
        """A verified write's internal step name, in plain words (unknown names say nothing)."""

        text = WRITE_STEPS.get(step)
        if text is not None:
            self.step.emit(text)


class ReviewProgressLine(QFrame):
    """The running Review job's title, its current step, a busy bar and, when safe, Cancel.

    0.8.61: the shared job controls. Cancel asks first. While an Apply searches for the
    playlists that name the file the line also offers Pause (``show_search_controls``), and a
    paused search keeps the line with Continue and Cancel (``paused``)."""

    # Cancel was confirmed. A server Apply can also stop between writes.
    stop_requested = Signal()
    # 0.8.61 (part playlist-index): Pause of the playlist search, Continue of the paused Apply,
    # and Cancel (confirmed) of the paused Apply.
    pause_requested = Signal()
    cancel_requested = Signal()
    continue_requested = Signal()
    # 0.8.64: Skip of the whole check an Apply waits on.
    skip_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewProgressLine")
        self.setAccessibleName("Review job progress")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 8, 20, 8)
        layout.setSpacing(12)
        self.bar = QProgressBar()
        self.bar.setObjectName("reviewProgressBar")
        self.bar.setAccessibleName("Review job progress bar")
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(96)
        self.bar.setFixedHeight(6)
        self.bar.setRange(0, 0)
        layout.addWidget(self.bar, 0, Qt.AlignmentFlag.AlignVCenter)
        self.step_label = QLabel("")
        self.step_label.setObjectName("reviewProgressStep")
        self.step_label.setAccessibleName("What the Review job is doing")
        self.step_label.setWordWrap(True)
        self.step_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.step_label, 1)
        self.pause_button = self._control(
            "Pause",
            "reviewProgressPauseButton",
            "Pause the playlist search",
            "Pause the search for playlists: the folders it checked are kept, nothing is written, "
            "and Continue goes on from there.",
        )
        self.pause_button.clicked.connect(self.pause_requested)
        self.continue_button = self._control(
            "Continue",
            "reviewProgressContinueButton",
            "Continue the paused Apply",
            "Run the Apply's checks again; the playlist search goes on from the folders it "
            "checked.",
        )
        self.continue_button.clicked.connect(self.continue_requested)
        self.cancel_button = self._control("Cancel…", "reviewProgressCancelButton", "", "")
        self._server_apply = False
        self._server_approvals = False
        self._review_run = False
        self._cancelling_apply = False
        self.cancel_button.clicked.connect(self.cancel)
        # 0.8.64: Skip the whole check (shown only while one with a previous check runs).
        self.skip_button = self._control(
            "Skip",
            "reviewProgressSkipButton",
            "Skip the check of every library folder",
            "End the check of every folder and use the playlists known from the last check; "
            "the Apply checks only the moving songs' own folders. Activity notes it.",
        )
        self.skip_button.clicked.connect(self._skip)
        self._skip_offer = ""
        for button in (
            self.skip_button,
            self.pause_button,
            self.continue_button,
            self.cancel_button,
        ):
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        self._cancellable = False
        self._searching = False
        self._paused = False
        self._title = ""
        self._step = ""
        self._counts = ""
        # 0.8.65: a batch's pace, for its time left.
        self._scope = ScopeProgress()
        self._pulse = QTimer(self)
        self._pulse.setInterval(500)
        self._pulse.timeout.connect(self._refresh_time)
        self.hide()

    @staticmethod
    def _control(text: str, name: str, accessible: str, tooltip: str) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.setAccessibleName(accessible)
        button.setToolTip(tooltip)
        button.setProperty("kind", "quiet")
        button.setMinimumSize(24, 24)
        button.hide()
        return button

    @property
    def busy(self) -> bool:
        return not self.isHidden() and not self._paused

    @property
    def is_paused(self) -> bool:
        return self._paused and not self.isHidden()

    @property
    def title(self) -> str:
        return self._title

    def text(self) -> str:
        """The line as one sentence (the activity strip and Home show it)."""

        return self.step_label.text()

    def step_text(self, *, counts: bool = True) -> str:
        """The count and the step, without the title (the activity strip names the job).
        ``counts`` is off where the job's own line already says how far and how long."""

        parts = (self._counts if counts else "", self._step)
        return " · ".join(part for part in parts if part)

    def start(self, title: str, step: str, *, cancellable: bool = False) -> None:
        """A job starts: ``title`` names it ("Applying 1 change"), ``step`` what it does first."""

        self._title = title
        self._step = step
        self._counts = ""
        self._scope = ScopeProgress()
        self._scope.start(None)
        self._pulse.start()
        self._cancellable = cancellable
        self._server_apply = False
        self._server_approvals = False
        self._review_run = False
        self._cancelling_apply = False
        self._searching = False
        self._paused = False
        self._skip_offer = ""
        self.bar.setRange(0, 0)
        for button in (self.pause_button, self.cancel_button, self.skip_button):
            button.setEnabled(True)
        self._show_controls()
        self._render()
        self.show()

    def show_search_controls(self, searching: bool) -> None:
        """0.8.61: Pause beside Cancel while the playlist search runs."""

        if self._searching == searching or not self.busy:
            return
        self._searching = searching
        self._show_controls()

    def offer_skip(self, text: str) -> None:
        """0.8.64: the Apply waits on a whole check that can fall back on the last one
        (``text``: "use the playlists known from 14:05"; empty: no longer)."""

        self._skip_offer = text
        self.skip_button.setEnabled(True)
        self.skip_button.setToolTip(
            f"End the check of every folder and {text}; the Apply checks only the moving songs' "
            "own folders. Activity notes it."
            if text
            else self.skip_button.toolTip()
        )
        self._show_controls()

    def _skip(self) -> None:
        if not self._skip_offer or not self.skip_button.isEnabled():
            return
        self.skip_button.setEnabled(False)
        self._step = f"Skipping the check of every folder · {self._skip_offer}…"
        self._render()
        self.skip_requested.emit()

    def run_controls(self, *, paused: bool = False) -> None:
        self._review_run = True
        self._paused = paused
        self._cancellable = True
        self.pause_button.setAccessibleName(run_words.RUN_WAIT())
        self.pause_button.setToolTip(run_words.RUN_WAIT())
        self.continue_button.setToolTip(run_words.RUN_WAIT())
        self._show_controls()
        if paused:
            self._step = run_words.RUN_PAUSED()
            self._render()

    def _show_controls(self) -> None:
        running = self._cancellable and not self._paused and not self._cancelling_apply
        if self._review_run:
            name = run_words.RUN_CANCEL()
            tip = run_words.RUN_STOP()
        elif self._server_approvals:
            name = "Cancel Approve all"
            tip = "End Approve all after the current group. Saved approvals stay."
        elif self._server_apply:
            name = "Cancel the confirmed Apply"
            tip = "Ask the background server to end Apply at the next safe point."
        else:
            name = "Cancel: the checks before writing"
            tip = (
                "Cancel before anything is written (it asks first): the checks before a write "
                "change nothing, and the approval stays."
            )
        self.cancel_button.setAccessibleName(name)
        self.cancel_button.setToolTip(tip if running or self._paused else "")
        self.skip_button.setVisible(running and self._searching and bool(self._skip_offer))
        self.pause_button.setVisible(running and (self._searching or self._review_run))
        self.continue_button.setVisible(self._paused)
        self.cancel_button.setVisible(running or self._paused)

    def pausing(self) -> None:
        """Pause was pressed: the search ends at its next answer and keeps what it checked."""

        self.pause_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        self._step = "Pausing the playlist search · the folders checked so far are kept…"
        self._render()

    def paused(self, text: str) -> None:
        """The Apply paused during its playlist search: the line stays with Continue and
        Cancel until one is pressed or another Review job starts."""

        self._paused = True
        self._pulse.stop()
        self._step = text
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self.cancel_button.setEnabled(True)
        self._show_controls()
        self._render()
        self.show()

    def set_step(self, step: str) -> None:
        if not step or not self.busy or self._cancelling_apply:
            return
        self._step = step
        self._scope.report()
        self._render()

    def _refresh_time(self) -> None:
        if not self.busy:
            return
        snapshot = self._scope.snapshot()
        if snapshot.elapsed < 1:
            return
        if self._scope.total is not None:
            self._counts = job_line(self._scope, unit="files")
        else:
            self._counts = (
                words.WORK_QUIET(n=snapshot.quiet)
                if snapshot.silent
                else words.WORK_ELAPSED(n=snapshot.elapsed)
            )
        self._render()

    def set_progress(self, done: int, total: int) -> None:
        """A batch's count ("2 of 5 files done · 40%"); the bar shows the share. 0.8.65: a
        batch of several files also shows its time left from its own pace ("· about 1 min
        left · done around 15:40", "· Estimating…" until the pace is known)."""

        if not self.busy or total <= 0:
            return
        done = max(0, min(done, total))
        self.bar.setRange(0, total)
        self.bar.setValue(done)
        self._scope.advance(done, total)
        if total > 1:
            self._counts = job_line(self._scope, unit="files")
        else:
            self._counts = progress_text(done, total, "files")
        self._render()

    def set_cancellable(
        self, cancellable: bool, *, server_apply: bool = False, server_approvals: bool = False
    ) -> None:
        self._cancellable = cancellable
        self._server_apply = server_apply
        self._server_approvals = server_approvals
        if self.busy:
            self._show_controls()

    def cancel(self) -> None:
        """Ask about the current job. A server Apply may already have finished files."""

        from beatneat.ui.job_choices import CancelQuestion, ask_cancel, confirm_cancel

        if self.isHidden() or self.cancel_button.isHidden() or not self.cancel_button.isEnabled():
            return
        paused = self._paused
        scope = self._scope
        if self._review_run:
            if not ask_cancel(
                self.window(),
                CancelQuestion(
                    title=run_words.RUN_CANCEL(),
                    text=run_words.RUN_STOP(),
                    detail=run_words.RUN_UNDO(),
                ),
            ):
                return
            if self._scope is scope:
                self.stop_requested.emit()
            return
        if self._server_approvals:
            question = CancelQuestion(
                title="Cancel Approve all?",
                text="The background server will finish the current group, if one has started.",
                detail="Groups have up to 500 proposals. Saved approvals stay. No audio changes.",
            )
            if not ask_cancel(self.window(), question):
                return
        elif self._server_apply:
            question = CancelQuestion(
                title="Cancel Apply?",
                text="The background server will end Apply at the next safe point.",
                detail=(
                    "If changes share a playlist file, the whole batch is put back. Otherwise, "
                    "completed files stay written. Check Activity for available Undo actions."
                ),
            )
            if not ask_cancel(self.window(), question):
                return
        elif not confirm_cancel(
            self.window(), self._title or "The checks before writing", paused=paused
        ):
            return
        # The question can outlive the run or its last chance to stop.
        if self._scope is not scope or self.cancel_button.isHidden():
            return
        if paused:
            self.cancel_requested.emit()
        else:
            if self._server_apply or self._server_approvals:
                self._cancelling_apply = True
                self._show_controls()
                self._step = (
                    "Cancelling Approve all after the current group…"
                    if self._server_approvals
                    else "Cancelling Apply at the next safe point…"
                )
                self._render()
            self.stop_requested.emit()

    def stopping(self) -> None:
        """Cancel was confirmed: the job ends after its current check."""

        for button in (self.pause_button, self.cancel_button):
            button.setEnabled(False)
        self._step = "Cancelling after the current check · nothing is written…"
        self._render()

    def finish(self, *, keep_paused: bool = True) -> None:
        """The job ended; a paused Apply keeps its line unless ``keep_paused`` is false."""

        if self._paused and keep_paused and not self.isHidden():
            return
        self._pulse.stop()
        self._title = ""
        self._step = ""
        self._counts = ""
        self._searching = False
        self._paused = False
        self._skip_offer = ""
        for button in (
            self.pause_button,
            self.cancel_button,
            self.continue_button,
            self.skip_button,
        ):
            button.hide()
        self.step_label.setText("")
        self.hide()

    def _render(self) -> None:
        parts = [part for part in (self._title, self._counts, self._step) if part]
        self.step_label.setText(" · ".join(parts))


__all__ = [
    "STEP_APPROVING",
    "STEP_CONFIRMING",
    "STEP_COVER_ALBUM",
    "STEP_PLAYLISTS",
    "STEP_PLAYLIST_SEARCH",
    "STEP_PREPARING",
    "STEP_READING_TAGS",
    "STEP_RECOVERY_CHECK",
    "STEP_REHEARSAL",
    "STEP_STARTING_WRITE",
    "STEP_UPDATING_LIBRARY",
    "WRITE_STEPS",
    "ReviewProgressLine",
    "StepRelay",
    "backing_up_step",
    "folders_detail",
    "recovery_detail",
    "search_detail",
]
