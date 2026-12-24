"""Check files again: the desktop's page for ``library.integrity_recheck.run`` (0.8.63).

A saved integrity verdict from an older audit version that today's audit no longer stands
behind is shown as "Checked by an older version: check again" (``domain/audit_currency``). This
page audits those files again (``automation/integrity_recheck_runs``), so their badges become
current. Home's "N files were checked by an older version" (Check again), Library's Integrity
tooltip and Tools > Audio files > Check files again open it.

* the count line: "1,204 files were checked by an older version of the integrity audit", read
  off the GUI thread;
* **Check again** (or **Check the remaining N**) starts the check; **Pause** and **Continue**
  (one button) and **Cancel** (it asks first) control it; the progress bar and the shared line,
  "X of Y files done · N% · time left".

Like every long job, the check is an operation run (``OperationRunJob``) in
this window's service while it holds the writer, else on the automation server. **Pause** ends
the run's segment after the files being read and keeps the run for **Continue**, also after a
restart (``IntegrityRecheck.follow_paused`` finds it at start-up); Continue checks exactly the
files still outdated. **Cancel** ends it and forgets its place; every verdict saved so far stays
current. Closing the main window pauses a check of its own service.

The check reads files and changes nothing in them: only the saved findings change. So the page
shows the three read-only steps of the Tools page (``tool_catalog.tool_steps``).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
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

from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import report_blocker, set_action_blocker
from beatneat.ui.operation_run_job import OperationRunJob, ServerFactory
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_catalog import tool_steps
from beatneat.ui.tool_run import STEP_CHOOSE, STEP_RESULTS, STEP_RUN, StepIndicator

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from beatneat.automation.service import AutomationService

OPERATION: Final = "library.integrity_recheck.run"
JOB_KEY: Final = "integrity_recheck"
JOB_LABEL: Final = "Checking files again"
TITLE: Final = words.TOOLS_CATALOG_INTEGRITY_RECHECK_NAME.text
WRITE_POLL_MS: Final = 1_000
CLOSE_WAIT_SECONDS: Final = 5.0
_FOLLOWED: Final = frozenset({"queued", "running", "paused", "interrupted"})
WHAT_IS_CHECKED: Final = words.INTEGRITY_RECHECK_ABOUT.text


def count_text(count: int | None) -> str:
    """'1,204 files were checked by an older version of the integrity audit'."""

    if count is None:
        return words.INTEGRITY_RECHECK_READING()
    if not count:
        return words.INTEGRITY_RECHECK_CURRENT()
    return words.INTEGRITY_RECHECK_OUTDATED(n=count)


def result_text(result: Mapping[str, Any]) -> str:
    """One plain sentence about a finished check."""

    counts = result.get("by_outcome")
    outcomes = counts if isinstance(counts, Mapping) else {}
    checked = sum(int(outcomes.get(key) or 0) for key in ("pass", "attention", "fail"))
    if not int(result.get("selected") or 0):
        return words.INTEGRITY_RECHECK_CURRENT() + words.INTEGRITY_RECHECK_UNCHANGED()
    text = words.INTEGRITY_RECHECK_CHECKED(n=checked)
    later = int(outcomes.get("changed_since_scan") or 0)
    if later:
        text += " " + words.INTEGRITY_RECHECK_LATER(n=later)
    unreachable = int(outcomes.get("unreachable") or 0)
    if unreachable:
        text += " " + words.INTEGRITY_RECHECK_UNREACHABLE(n=unreachable)
    return text + words.INTEGRITY_RECHECK_UNCHANGED()


def _check_line(job: OperationRunJob) -> str:
    """Translate the audit's count notices only when the reported counts match."""
    if not viewing_draft():
        return job.line()
    progress = job.run.get("progress") or {}
    detail = progress.get("message")
    line = job.job.line() or words.INTEGRITY_RECHECK_STARTING()
    if not detail:
        return line
    done, total = progress.get("done"), progress.get("total")
    display = detail
    if detail == words.INTEGRITY_RECHECK_WRITING.text:
        display = words.INTEGRITY_RECHECK_WRITING()
    elif type(total) is int and total >= 0:
        if detail == f"Checking {total:,} file(s) again with today's integrity audit.":
            display = words.INTEGRITY_RECHECK_BEGIN(total=total)
        elif type(done) is int and detail == f"Checked {done:,} of {total:,} files.":
            display = words.INTEGRITY_RECHECK_DONE(done=done, total=total)
    return f"{display} · {line}"


class IntegrityRecheck(QObject):
    """The window's check: an operation run it follows (see the module). Made by the main
    window; it outlives the page (the activity strip and Home follow it)."""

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
        self._writes = threading.Event()
        self._closed = False
        self.run_job = OperationRunJob(
            self,
            self._service,
            OPERATION,
            key=JOB_KEY,
            label=JOB_LABEL,
            unit="files",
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
        """This window's service (on a worker thread): the check waits for the window's writes."""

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
        """Look for the newest check (one row, off the GUI thread); one left paused or
        interrupted, or running elsewhere, is followed, so the activity strip and Home offer its
        Continue after a restart."""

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

        self._probe.start("integrity_recheck_probe", read)

    @Slot(str, object)
    def _on_probe(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, tuple) or self.run_job.run:
            return
        run_id, status = result
        if status in _FOLLOWED:
            self.run_job.attach(run_id)

    def shutdown(self) -> None:
        """The main window is closing: a check of its own service pauses before its next file
        and is waited for (a few seconds), so it is kept for Continue."""

        if self._closed:
            return
        self._closed = True
        self._write_timer.stop()
        self._probe.discard()
        self.run_job.pause_for_close(CLOSE_WAIT_SECONDS)
        self.run_job.shutdown()


class IntegrityRecheckDialog(QDialog):
    """The Check files again page (see the module)."""

    finished_checking = Signal(object)

    def __init__(
        self,
        service_factory: Callable[[], AutomationService],
        *,
        parent: QWidget | None = None,
        embedded: bool = False,
        recheck: IntegrityRecheck | None = None,
    ) -> None:
        super().__init__(parent)
        self._embedded = embedded
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
        self.setObjectName("integrityRecheckDialog")
        self.setWindowTitle(words.TOOLS_CATALOG_INTEGRITY_RECHECK_NAME())
        self.setModal(False)
        self._service_factory = service_factory
        self._owns_recheck = recheck is None
        self.recheck = (
            recheck if recheck is not None else IntegrityRecheck(service_factory, parent=self)
        )
        self._closed = False
        self._finished = False
        self.outdated: int | None = None
        self._count_runner = TaskRunner(self)
        self._count_runner.succeeded.connect(self._on_count)
        self._count_runner.failed.connect(self._on_count_failed)

        heading = QLabel(words.TOOLS_CATALOG_INTEGRITY_RECHECK_NAME())
        heading.setProperty("typeStyle", "title")
        self.steps = StepIndicator(names=tool_steps("integrity_recheck"))
        self.steps.setObjectName("integrityRecheckSteps")
        what = QLabel(words.INTEGRITY_RECHECK_ABOUT())
        what.setObjectName("integrityRecheckWhatLabel")
        what.setWordWrap(True)
        self.count_label = QLabel(count_text(None))
        self.count_label.setObjectName("integrityRecheckCountLabel")
        self.count_label.setProperty("typeStyle", "bodyStrong")
        self.count_label.setWordWrap(True)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("integrityRecheckProgressBar")
        self.progress_bar.setAccessibleName(words.INTEGRITY_RECHECK_PROGRESS())
        self.progress_bar.setVisible(False)
        self.status_label = QLabel("")
        self.status_label.setObjectName("integrityRecheckStatusLabel")
        self.status_label.setProperty("typeStyle", "caption")
        self.status_label.setWordWrap(True)
        self.status_label.setAccessibleName(words.INTEGRITY_RECHECK_STATUS())

        self.start_button = QPushButton(words.HOME_CHECK_AGAIN())
        self.start_button.setObjectName("integrityRecheckStartButton")
        self.start_button.setProperty("kind", "primary")
        self.start_button.setToolTip(words.INTEGRITY_RECHECK_START_TIP())
        self.start_button.clicked.connect(self.start)
        self.pause_button = QPushButton(words.TOOL_RUN_PAUSE())
        self.pause_button.setObjectName("integrityRecheckPauseButton")
        self.pause_button.setToolTip(words.INTEGRITY_RECHECK_PAUSE_TIP())
        self.pause_button.clicked.connect(self.toggle_pause)
        self.cancel_button = QPushButton(words.TOOL_RUN_CANCEL())
        self.cancel_button.setObjectName("integrityRecheckCancelButton")
        self.cancel_button.setAccessibleName(words.INTEGRITY_RECHECK_CANCEL())
        self.cancel_button.setToolTip(words.INTEGRITY_RECHECK_CANCEL_TIP())
        self.cancel_button.clicked.connect(self.cancel)
        self.close_button = QPushButton(words.CLOSE())
        self.close_button.setObjectName("integrityRecheckCloseButton")
        self.close_button.setProperty("kind", "quiet")
        self.close_button.setToolTip(words.INTEGRITY_RECHECK_CLOSE_TIP())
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
        layout.addWidget(self.count_label)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.status_label)
        layout.addStretch(1)
        layout.addLayout(buttons)
        self.setMinimumWidth(440)
        self.recheck.run_job.changed.connect(self._show_run)
        self.recheck.run_job.finished.connect(self._run_ended)
        self._show_run()

    # -- state ---------------------------------------------------------------------------------

    @property
    def _job(self) -> OperationRunJob:
        return self.recheck.run_job

    @property
    def running(self) -> bool:
        return self._job.active

    @property
    def paused(self) -> bool:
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
        set_action_blocker(self.start_button, self._start_blocker(), enabled=not self._closed)
        if paused:
            self.pause_button.setText(words.TOOL_RUN_CONTINUE())
            self.pause_button.setEnabled(not pending and bool(controls.get("resume")))
        else:
            self.pause_button.setText(words.TOOL_RUN_PAUSE())
            self.pause_button.setEnabled(running and not pending and bool(controls.get("pause")))
        self.cancel_button.setEnabled(not pending and bool(controls.get("cancel")))
        if running:
            self.start_button.setText(words.INTEGRITY_RECHECK_CHECKING())
        else:
            self.start_button.setText(words.HOME_CHECK_AGAIN())

    # -- the count -----------------------------------------------------------------------------

    def refresh_count(self) -> None:
        """Read the count line again, off the GUI thread."""

        if self._closed or self._count_runner.busy:
            return
        factory = self._service_factory

        def work(_progress: Callable[[int, int, str], None]) -> object:
            from beatneat.automation.integrity_recheck_runs import count_outdated

            return count_outdated(factory().session_factory)

        self._count_runner.start("count", work)

    @Slot(str, object)
    def _on_count(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, int):
            return
        self.outdated = result
        self.count_label.setText(count_text(result))
        self._update_buttons()

    @Slot(str, str)
    def _on_count_failed(self, _phase: str, message: str) -> None:
        if not self._closed:
            self.count_label.setText(words.INTEGRITY_RECHECK_ERROR(error=message))

    # -- the check -----------------------------------------------------------------------------

    def _start_blocker(self) -> str:
        """0.9.8: Start is off while a check runs, while one is paused (its Continue goes on; two
        ways to continue were offered) and when no file needs it."""

        if self.running:
            return words.INTEGRITY_RECHECK_WAIT()
        if self.paused:
            return words.INTEGRITY_RECHECK_PAUSED()
        if self.outdated == 0:
            return words.INTEGRITY_RECHECK_CURRENT()
        return ""

    def start(self) -> bool:
        """Start the check (False while one runs or is paused, when no file needs it, or after
        shutdown). 0.9.8: a paused check goes on with its Continue; Cancel starts over."""

        if self._closed or report_blocker(self._start_blocker(), self.status_label.setText):
            return False
        self._finished = False
        started = self._job.start_or_continue(self, {})
        if started:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setVisible(True)
            self.status_label.setText(words.INTEGRITY_RECHECK_CHOOSING())
        self._update_buttons()
        return started

    def toggle_pause(self) -> None:
        """Pause a running check, or Continue a paused one (the same button)."""

        if self._closed:
            return
        if self.paused:
            if self._job.resume():
                self.status_label.setText(words.INTEGRITY_RECHECK_RESUME())
        elif self.running:
            self._job.pause()
            self.status_label.setText(words.INTEGRITY_RECHECK_PAUSING())
        self._update_buttons()

    def cancel(self) -> bool:
        """Cancel (it asks first): end the check and forget its place."""

        if self._closed or not bool(self._controls().get("cancel")):
            return False
        from beatneat.ui.job_choices import confirm_run_cancel

        if not confirm_run_cancel(self, words.INTEGRITY_RECHECK_JOB(), self._job.run, unit="files"):
            return False
        self._job.cancel()
        self.status_label.setText(words.INTEGRITY_RECHECK_STOPPING())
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
            self.status_label.setText(_check_line(self._job))
        elif self.paused:
            line = self._job.job.line()
            self.status_label.setText(
                words.INTEGRITY_RECHECK_PAUSED_LINE(line=line)
                if line
                else words.INTEGRITY_RECHECK_PAUSED()
            )
        self._update_buttons()

    @Slot(object)
    def _run_ended(self, run: object) -> None:
        if self._closed:
            return
        document = run if isinstance(run, Mapping) else {}
        status = document.get("status")
        result = document.get("result")
        result = result if isinstance(result, Mapping) else {}
        if status == "paused":
            self._show_run()
        elif status in {"completed", "cancelled"}:
            self.progress_bar.setVisible(False)
            if status == "cancelled":
                progress = document.get("progress") or {}
                done = int(progress.get("done") or 0)
                self.status_label.setText(words.INTEGRITY_RECHECK_CANCELLED(n=done))
            else:
                self.status_label.setText(result_text(result))
            self._finished = True
            self.finished_checking.emit(dict(result))
        self._update_buttons()
        self.refresh_count()

    # -- the window ----------------------------------------------------------------------------

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if not self.running:
            self.refresh_count()
        self._show_run()

    def closeEvent(self, event: QCloseEvent) -> None:
        """Closing hides the window; a running check goes on."""

        event.accept()

    def shutdown(self) -> None:
        self._closed = True
        self._count_runner.discard()
        if self._owns_recheck:
            self.recheck.shutdown()
        self.hide()


__all__ = [
    "JOB_KEY",
    "OPERATION",
    "TITLE",
    "WHAT_IS_CHECKED",
    "IntegrityRecheck",
    "IntegrityRecheckDialog",
    "count_text",
    "result_text",
]
