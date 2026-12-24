"""Read cover facts: the desktop's window for the cover facts read (0.8.14).

The Albums view flags Small cover and Mixed covers from each track's cover facts (what its
embedded picture is: size, type, SHA-256, difference hash). This window reads them for the
Library files that have none (``automation/cover_facts_runs``: the tag picture only, never the
audio; no file changes) and says how far the Library is covered:

* the coverage line: "Covers read for 120,345 of 147,907 tracks · last read today 22:10" (local
  time), read off the GUI thread;
* **Read cover facts** (or **Read the remaining N**) starts the read; **Pause** and
  **Continue** (one button) and **Cancel** (it asks first) control it;
* the progress bar and the shared line, "X of Y tracks done · N% · time left"; while a media
  write of this window runs, the read waits between files.

0.8.62 (Pause keeps the progress on disk, lets go of the workers and the
writer, and survives a restart): the read is an operation run, ``library.cover_facts.read``
(``CoverFactsRead``), in this window's own service while it holds the writer, else on the
automation server, like the API's, MCP's and the command line's read. So:

* **Pause** ends the run's segment after the files being read; the facts read are stored, the
  read's workers stop, and the paused run stays in the database. **Continue** (here, in the
  activity strip, on Home, also after a restart) reads exactly the files still missing, and the
  line goes on over the whole read.
* **Cancel** ends the read and discards its place: the facts already read stay stored (they are
  results), and the next start reads the rest as a new read.
* **Start** while a read is paused asks "Continue from N of M" or "Start over".
* Closing the main window pauses a read of its own service (``CoverFactsRead.shutdown``); a
  read on the automation server follows the server-job close setting.
* At start-up a read an earlier session left paused or interrupted is found (one small read off
  the GUI thread, ``CoverFactsRead.follow_paused``), so the activity strip offers its Continue.

``facts_changed`` is emitted whenever a read ended after storing facts (paused, cancelled or
finished), so the Albums view can refresh its "covers read for N of M" line; ``finished_reading
(result)`` when a read finishes or is cancelled.

0.8.58: the read writes nothing, so the window shows the three read-only steps of the Tools page
(``tool_catalog.tool_steps``): Choose what to check (the tracks without facts, on the coverage
line), Run (the read, also while paused) and Results (the finished read's sentence).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from contextlib import suppress
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent, QKeyEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import set_action_blocker
from beatneat.ui.operation_run_job import OperationRunJob, ServerFactory
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_catalog import tool_steps
from beatneat.ui.tool_run import STEP_CHOOSE, STEP_RESULTS, STEP_RUN, StepIndicator

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from beatneat.automation.service import AutomationService

WRITE_POLL_MS: Final = 1_000
# The read as an operation run (``automation/cover_facts_runs.OPERATION``) and its job.
OPERATION: Final = "library.cover_facts.read"
JOB_KEY: Final = "cover_facts_read"
JOB_LABEL: Final = words.COVERS_FACTS_JOB.text
# How long closing the window waits for a read of its own service to pause.
CLOSE_WAIT_SECONDS: Final = 5.0
_ACTIVE: Final = frozenset({"queued", "running"})
_FOLLOWED: Final = frozenset({"queued", "running", "paused", "interrupted"})
WHAT_IS_READ: Final = words.COVERS_FACTS_ABOUT.text


def coverage_text(coverage: Mapping[str, Any] | None) -> str:
    """'Covers read for 120,345 of 147,907 tracks · last read today 22:10' (local time)."""

    if not coverage:
        return words.COVERS_FACTS_COUNTING()
    with_facts = int(coverage.get("tracks_with_facts") or 0)
    total = int(coverage.get("tracks_in_scope") or 0)
    text = words.COVERS_FACTS_COVERAGE(covered=with_facts, n=total)
    changed = int(coverage.get("tracks_changed_since_read") or 0)
    if changed:
        # 0.8.15: stale facts, counted apart; a read reads them again.
        text += words.COVERS_FACTS_CHANGED(n=changed)
    last = coverage.get("last_read_at")
    if isinstance(last, str) and last:
        from beatneat.ui.home_workspace import format_when

        with suppress(ValueError):
            text += words.COVERS_FACTS_LAST(when=format_when(datetime.fromisoformat(last)))
    return text


def _read_line(job: OperationRunJob) -> str:
    """Translate only notices that exactly match the progress reported by this read."""

    if not viewing_draft():
        return job.line()
    progress = job.run.get("progress") or {}
    detail = progress.get("message")
    line = job.job.line() or words.COVERS_FACTS_STARTING()
    if not detail:
        return line
    done, total = progress.get("done"), progress.get("total")
    display = detail
    if detail == words.COVERS_FACTS_WRITING.text:
        display = words.COVERS_FACTS_WRITING()
    elif type(total) is int and total >= 0:
        if detail == f"Reading the cover facts of {total:,} {'track' if total == 1 else 'tracks'}.":
            display = words.COVERS_FACTS_BEGIN(n=total)
        elif type(done) is int and detail == f"Read {done:,} of {total:,} tracks.":
            display = words.COVERS_FACTS_READ(done=done, total=total)
    return f"{display} · {line}"


class CoverFactsRead(QObject):
    """The window's cover facts read: an operation run it follows (see the module).

    It outlives the Read cover facts window (the activity strip and Home follow it), and is made
    by the main window. ``run_job`` is the ``OperationRunJob``; its ``job`` is the activity
    strip's."""

    def __init__(
        self,
        service_factory: Callable[[], AutomationService],
        *,
        writes_running: Callable[[], bool] | None = None,
        server_factory: ServerFactory = lambda: None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._factory = service_factory
        self._writes_running = writes_running
        # Set on the GUI thread while a media write of the window runs; read by the run.
        self._writes = threading.Event()
        self._closed = False
        self.run_job = OperationRunJob(
            self,
            self._service,
            OPERATION,
            key=JOB_KEY,
            label=JOB_LABEL,
            unit="tracks",
            server_factory=server_factory,
            poll_milliseconds=500,
        )
        self._write_timer = QTimer(self)
        self._write_timer.setInterval(WRITE_POLL_MS)
        self._write_timer.timeout.connect(self._poll_writes)
        self.run_job.changed.connect(self._follow_writes)
        self._probe = TaskRunner(self)
        self._probe.succeeded.connect(self._on_probe)

    def _service(self) -> AutomationService:
        """This window's service (on a worker thread): its read waits for the window's writes."""

        service = self._factory()
        service.desktop_writes_running = self._writes.is_set
        return service

    @Slot()
    def _poll_writes(self) -> None:
        running = bool(self._writes_running()) if self._writes_running is not None else False
        if running:
            self._writes.set()
        else:
            self._writes.clear()

    @Slot()
    def _follow_writes(self) -> None:
        if self._closed:
            return
        if self.run_job.active:
            self._poll_writes()
            if not self._write_timer.isActive():
                self._write_timer.start()
        else:
            self._write_timer.stop()

    def follow_paused(self, session_factory: sessionmaker[Session]) -> None:
        """Look for the newest cover facts read (one row, off the GUI thread); one left
        paused or interrupted, or running elsewhere, is followed, so the activity strip and
        Home offer its Continue (after a restart)."""

        if self._closed or self._probe.busy or self.run_job.run:
            return

        def read(_progress: Any) -> tuple[str, str] | None:
            from sqlalchemy import text

            with session_factory() as session:
                row = session.execute(
                    text(
                        "SELECT run_id, status FROM operation_runs WHERE operation = :operation "
                        "ORDER BY submitted_at DESC LIMIT 1"
                    ),
                    {"operation": OPERATION},
                ).first()
            return None if row is None else (str(row[0]), str(row[1]))

        self._probe.start("cover_facts_probe", read)

    @Slot(str, object)
    def _on_probe(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, tuple) or self.run_job.run:
            return
        run_id, status = result
        if status in _FOLLOWED:
            self.run_job.attach(run_id)

    def shutdown(self) -> None:
        """The main window is closing: a read of its own service pauses before its next file
        and is waited for (a few seconds), so it is kept for Continue; later results go
        nowhere."""

        if self._closed:
            return
        self._closed = True
        self._write_timer.stop()
        self._probe.discard()
        self.run_job.pause_for_close(CLOSE_WAIT_SECONDS)
        self.run_job.shutdown()


class CoverFactsDialog(QDialog):
    """The Read cover facts window (see the module)."""

    facts_changed = Signal()
    finished_reading = Signal(object)

    def __init__(
        self,
        service_factory: Callable[[], AutomationService],
        *,
        writes_running: Callable[[], bool] | None = None,
        parent: QWidget | None = None,
        embedded: bool = False,
        read: CoverFactsRead | None = None,
        start_blocked: Callable[[Callable[[], None]], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self._embedded = embedded
        # 0.9.7: while another program writes, the window opens and shows the coverage; Start
        # and Continue ask whether to switch to writing when neither this window nor the
        # automation server can read (``WriterLeaseController.refuse_without_server``).
        self._start_blocked = start_blocked
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
        self.setObjectName("coverFactsDialog")
        self.setWindowTitle(words.TOOLS_CATALOG_COVER_FACTS_NAME())
        self.setModal(False)
        self._service_factory = service_factory
        self._owns_read = read is None
        self.read = (
            read
            if read is not None
            else CoverFactsRead(service_factory, writes_running=writes_running, parent=self)
        )
        self._closed = False
        self._coverage: Mapping[str, Any] | None = None
        self._finished = False
        self._coverage_runner = TaskRunner(self)
        self._coverage_runner.succeeded.connect(self._on_coverage)
        self._coverage_runner.failed.connect(self._on_coverage_failed)

        heading = QLabel(words.TOOLS_CATALOG_COVER_FACTS_NAME())
        heading.setProperty("typeStyle", "title")
        self.steps = StepIndicator(names=tool_steps("cover_facts"))
        self.steps.setObjectName("coverFactsSteps")
        what = QLabel(words.COVERS_FACTS_ABOUT())
        what.setObjectName("coverFactsWhatLabel")
        what.setWordWrap(True)
        self.coverage_label = QLabel(coverage_text(None))
        self.coverage_label.setObjectName("coverFactsCoverageLabel")
        self.coverage_label.setProperty("typeStyle", "bodyStrong")
        self.coverage_label.setWordWrap(True)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("coverFactsProgressBar")
        self.progress_bar.setAccessibleName(words.COVERS_FACTS_PROGRESS())
        self.progress_bar.setVisible(False)
        self.status_label = QLabel("")
        self.status_label.setObjectName("coverFactsStatusLabel")
        self.status_label.setProperty("typeStyle", "caption")
        self.status_label.setWordWrap(True)
        self.status_label.setAccessibleName(words.COVERS_FACTS_STATUS())

        self.start_button = QPushButton(words.TOOLS_CATALOG_COVER_FACTS_NAME())
        self.start_button.setObjectName("coverFactsStartButton")
        self.start_button.setProperty("kind", "primary")
        self.start_button.setToolTip(words.COVERS_FACTS_START_TIP())
        self.start_button.clicked.connect(self.start)
        self.pause_button = QPushButton(words.TOOL_RUN_PAUSE())
        self.pause_button.setObjectName("coverFactsPauseButton")
        self.pause_button.setToolTip(words.COVERS_FACTS_PAUSE_TIP())
        self.pause_button.clicked.connect(self.toggle_pause)
        self.cancel_button = QPushButton(words.TOOL_RUN_CANCEL())
        self.cancel_button.setObjectName("coverFactsCancelButton")
        self.cancel_button.setAccessibleName(words.COVERS_FACTS_CANCEL())
        self.cancel_button.setToolTip(words.COVERS_FACTS_CANCEL_TIP())
        self.cancel_button.clicked.connect(self.cancel)
        self.close_button = QPushButton(words.CLOSE())
        self.close_button.setObjectName("coverFactsCloseButton")
        self.close_button.setProperty("kind", "quiet")
        self.close_button.setToolTip(words.COVERS_FACTS_CLOSE_TIP())
        self.close_button.clicked.connect(self.close)

        buttons = QHBoxLayout()
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.pause_button)
        buttons.addWidget(self.cancel_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        if embedded:
            self.close_button.hide()
            layout.setContentsMargins(0, 0, 0, 0)
        else:
            layout.addWidget(heading)
            layout.addWidget(self.steps)
        layout.addWidget(what)
        layout.addWidget(self.coverage_label)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.status_label)
        layout.addStretch(1)
        layout.addLayout(buttons)
        self.setMinimumWidth(440)
        self.read.run_job.changed.connect(self._show_run)
        self.read.run_job.finished.connect(self._run_ended)
        self._show_run()

    # -- state ---------------------------------------------------------------------------------

    @property
    def _job(self) -> OperationRunJob:
        return self.read.run_job

    @property
    def running(self) -> bool:
        """A read is on its way or runs (not paused)."""

        return self._job.active

    @property
    def paused(self) -> bool:
        """A read is paused (or was interrupted) and can continue."""

        return not self._job.active and self._job.can_continue

    def _controls(self) -> Mapping[str, Any]:
        controls = self._job.run.get("controls")
        return controls if isinstance(controls, Mapping) else {}

    def _update_buttons(self) -> None:
        running = self.running
        paused = self.paused
        step = STEP_RUN if running or paused else STEP_RESULTS if self._finished else STEP_CHOOSE
        if step != self.steps.current:
            self.steps.set_current(step)
        controls = self._controls()
        pending = self._job.command_pending
        missing = None
        if self._coverage:
            missing = int(self._coverage.get("tracks_without_facts") or 0)
        # 0.9.8: Start is off while a read runs, while one is paused (its Continue goes on; two
        # ways to continue were offered) and when every track has cover facts.
        set_action_blocker(
            self.start_button,
            words.COVERS_FACTS_WAIT()
            if running
            else words.COVERS_FACTS_PAUSED()
            if paused
            else words.COVERS_FACTS_ALREADY()
            if missing == 0
            else "",
            enabled=not self._closed,
        )
        if paused:
            self.pause_button.setText(words.TOOL_RUN_CONTINUE())
            self.pause_button.setEnabled(not pending and bool(controls.get("resume")))
        else:
            self.pause_button.setText(words.TOOL_RUN_PAUSE())
            self.pause_button.setEnabled(running and not pending and bool(controls.get("pause")))
        self.cancel_button.setEnabled(not pending and bool(controls.get("cancel")))
        if running:
            self.start_button.setText(words.COVERS_FACTS_READING())
        elif (
            missing
            and not paused
            and self._coverage
            and int(self._coverage.get("tracks_with_facts") or 0)
        ):
            self.start_button.setText(words.COVERS_FACTS_REST(n=missing))
        else:
            self.start_button.setText(words.TOOLS_CATALOG_COVER_FACTS_NAME())

    # -- coverage ------------------------------------------------------------------------------

    def refresh_coverage(self) -> None:
        """Read the coverage line again, off the GUI thread."""

        if self._closed or self._coverage_runner.busy:
            return
        factory = self._service_factory

        def work(_progress: Callable[[int, int, str], None]) -> object:
            from beatneat.automation.cover_facts_runs import coverage_document

            return coverage_document(factory().session_factory)

        self._coverage_runner.start("coverage", work)

    @Slot(str, object)
    def _on_coverage(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, Mapping):
            return
        self._coverage = result
        self.coverage_label.setText(coverage_text(result))
        self._update_buttons()

    @Slot(str, str)
    def _on_coverage_failed(self, _phase: str, message: str) -> None:
        if not self._closed:
            self.coverage_label.setText(words.COVERS_FACTS_ERROR(error=message))

    # -- the read ------------------------------------------------------------------------------

    def start(self) -> bool:
        """Start the read (False while one runs or after shutdown). While one is paused it asks
        first: Continue from where it paused, or Start over (``ui/job_choices``)."""

        if self._closed:
            return False
        if self.running:
            self.status_label.setText(words.COVERS_FACTS_WAIT())
            return False
        if self._start_blocked is not None and self._start_blocked(lambda: self._start_again()):
            return False
        self._finished = False
        started = self._job.start_or_continue(self, {})
        if started:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setVisible(True)
            self.status_label.setText(words.COVERS_FACTS_CHOOSING())
        self._update_buttons()
        return started

    def _start_again(self) -> None:
        self.start()

    def toggle_pause(self) -> None:
        """Pause a running read, or Continue a paused one (the same button)."""

        if self._closed:
            return
        if self.paused:
            if self._start_blocked is not None and self._start_blocked(self.toggle_pause):
                return
            if self._job.resume():
                self.status_label.setText(words.COVERS_FACTS_RESUME())
        elif self.running:
            self._job.pause()
            self.status_label.setText(words.COVERS_FACTS_PAUSING())
        self._update_buttons()

    def cancel(self) -> bool:
        """Cancel (it asks first): end the read and forget its place. The facts already read
        stay stored, so a new start reads the rest."""

        if self._closed or not bool(self._controls().get("cancel")):
            return False
        from beatneat.ui.job_choices import confirm_run_cancel

        if not confirm_run_cancel(self, words.COVERS_FACTS_JOB(), self._job.run, unit="tracks"):
            return False
        self._job.cancel()
        self.status_label.setText(words.COVERS_FACTS_STOPPING())
        self._update_buttons()
        return True

    @Slot()
    def _show_run(self) -> None:
        if self._closed:
            return
        run = self._job.run
        progress = run.get("progress") or {}
        total, done = progress.get("total"), progress.get("done") or 0
        if self.running or self.paused:
            self.progress_bar.setVisible(True)
            if isinstance(total, int) and total > 0:
                self.progress_bar.setRange(0, total)
                self.progress_bar.setValue(min(int(done), total))
            elif self.running:
                self.progress_bar.setRange(0, 0)
        if self._job.error:
            self.status_label.setText(self._job.error)
        elif self.running:
            self.status_label.setText(_read_line(self._job))
        elif self.paused:
            line = self._job.job.line()
            self.status_label.setText(
                words.COVERS_FACTS_PAUSED_LINE(progress=line)
                if line
                else words.COVERS_FACTS_PAUSED()
            )
        self._update_buttons()

    @Slot(object)
    def _run_ended(self, run: object) -> None:
        """A read ended, paused or was cancelled: the facts it stored reach the Albums view."""

        if self._closed:
            return
        document = run if isinstance(run, Mapping) else {}
        status = document.get("status")
        result = document.get("result")
        result = result if isinstance(result, Mapping) else {}
        progress = document.get("progress") or {}
        done = int(progress.get("done") or 0)
        if done or int(result.get("stored") or 0):
            self.facts_changed.emit()
        if status == "paused":
            self._show_run()
        elif status in {"completed", "cancelled"}:
            self.progress_bar.setVisible(False)
            ended = dict(result)
            if status == "cancelled":
                ended["status"] = "stopped"
                total = progress.get("total")
                of = (
                    words.COVERS_FACTS_OF(total=total)
                    if isinstance(total, int) and total > 0
                    else ""
                )
                self.status_label.setText(words.COVERS_FACTS_CANCELLED(n=done, scope=of))
            else:
                self.status_label.setText(result_text(ended))
            self._finished = True
            self.finished_reading.emit(ended)
        self._update_buttons()
        coverage = result.get("coverage")
        if isinstance(coverage, Mapping):
            self._on_coverage("coverage", coverage)
        else:
            self.refresh_coverage()

    # -- the window ----------------------------------------------------------------------------

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if not self.running:
            self.refresh_coverage()
        self._show_run()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and not self._embedded:
            self.close()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Closing hides the window; a running read goes on (see the module)."""

        event.accept()

    def shutdown(self) -> None:
        """The main window is closing: a read of this window's service pauses (kept for
        Continue after the next start, ``CoverFactsRead.shutdown``); later results go
        nowhere."""

        self._closed = True
        self._coverage_runner.discard()
        if self._owns_read:
            self.read.shutdown()
        self.hide()


def result_text(result: Mapping[str, Any]) -> str:
    """One plain sentence about a finished read."""

    outcomes = result.get("by_outcome")
    counts = outcomes if isinstance(outcomes, Mapping) else {}
    read = sum(
        int(counts.get(key) or 0)
        for key in ("picture", "no_picture", "picture_unreadable", "tag_unreadable")
    )
    left = int(counts.get("unavailable") or 0) + int(counts.get("changed_during_read") or 0)
    if result.get("status") == "stopped":
        text = words.COVERS_FACTS_STOPPED(n=read)
    elif not int(result.get("selected") or 0):
        text = words.COVERS_FACTS_ALREADY()
    else:
        text = words.COVERS_FACTS_FINISHED(n=read)
    if left:
        text += words.COVERS_FACTS_LEFT(n=left)
    since_scan = int(counts.get("changed_since_scan") or 0)
    if since_scan:
        text += words.COVERS_FACTS_SCAN(n=since_scan)
    if int(result.get("write_waits") or 0):
        text += words.COVERS_FACTS_WAITED()
    return text + words.COVERS_FACTS_UNCHANGED()


__all__ = [
    "JOB_KEY",
    "OPERATION",
    "WHAT_IS_READ",
    "CoverFactsDialog",
    "CoverFactsRead",
    "coverage_text",
    "result_text",
]
