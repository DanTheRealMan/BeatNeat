"""Run a plugin: the desktop's Run action (plugins that propose, phase 5 part 2).

Settings > Plugins > Installed plugins > **Run…** opens :class:`PluginRunDialog` for the
selected enabled plugin: choose one of its contributions (a check, a source or a report) and
what it runs over (the whole Library or the tracks selected in Library), then **Start**.

* The run is an operation run of the window (``library.plugins.run``,
  ``ui/operation_run_job.OperationRunJob``, owned by :class:`PluginRunWiring`): it runs in this
  window's automation service while it holds the database writer, else on the automation
  server, and it outlives this dialog. **Close** only hides the dialog; Home's Running lane and
  the activity strip list the run with the shared Pause, Continue and Cancel and its progress
  line ("X of Y tracks done · N% · time left").
* **Pause** holds the run before its next batch and keeps its place (a restart keeps it too);
  **Continue** goes on with the next batch; **Cancel…** asks first, ends the run and discards
  its place (what it sent stays: its proposals wait in Review). Start with a paused run asks
  Continue or Start over (``ui/job_choices.guard_start``).
* When the run ends or pauses, the dialog reads what it found (``library.plugins.results``):
  findings, evidence, proposals waiting in Review and the report the app wrote. Its proposals
  refresh Review and Home; **Open Review** shows them. Nothing here changes a file.
* **Closing the window** (``PluginRunWiring.shutdown``): a run in this window's own process
  pauses durably (before its next batch, waited for a few seconds; one that does not stop in
  time is found interrupted at the next start, and Continue goes on from its saved place). A run
  on the automation server follows :func:`~beatneat.ui.server_job_on_close.
  server_job_on_window_close` (keep it running, the default, or pause it there).

Every service call runs off the GUI thread.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.automation.plugin_runs import PLUGIN_RESULTS, PLUGIN_RUN
from beatneat.ui import messages_tools_audio as choices
from beatneat.ui.audit_controls import CANCEL_TEXT, CONTINUE_TEXT, PAUSE_TEXT
from beatneat.ui.server_job_on_close import server_job_on_window_close
from beatneat.ui.service_task import TaskRunner

if TYPE_CHECKING:
    from beatneat.automation.desktop_server import DesktopServer
    from beatneat.config import UserSettings
    from beatneat.ui.operation_run_job import OperationCall, OperationRunJob

TOOL_NAME: Final = "Run a plugin"
JOB_LABEL: Final = "Running a plugin"
WHAT_IT_DOES: Final = (
    "Runs one of the plugin's checks, sources or reports over your tracks, in its sandbox. Its "
    "findings and evidence are listed here, its proposals wait in Review for you to approve "
    "one by one, and it never changes a file. The run keeps going when you close this window; "
    "Home lists it with Pause, Continue and Cancel."
)
# Shown while another plugin's run is running or paused (one plugin run at a time).
OTHER_RUN: Final = (
    "Another plugin's run is in progress, and these controls act on it; let it finish or "
    "cancel it before you start this one."
)
KIND_WORDS: Final[Mapping[str, str]] = {"check": "check", "source": "source", "report": "report"}
SCOPE_LIBRARY: Final = "library"
SCOPE_SELECTION: Final = "selection"
_ACTIVE: Final = frozenset({"queued", "running"})
_STATES: Final[Mapping[str, str]] = {
    "queued": "Waiting to start.",
    "running": "Running the plugin.",
    "completed": "The run finished.",
    "paused": "The run is paused. Continue goes on with the next batch.",
    "interrupted": "The run was interrupted. Continue goes on from its saved place.",
    "cancelled": "The run was cancelled; what it sent stays.",
    "failed": "The run stopped with an error.",
    "refused": "The run did not start.",
    "writer_unavailable": (
        "The run paused because this window may no longer write the Library's database. "
        "Continue goes on with the next batch."
    ),
}


def contribution_label(item: Mapping[str, Any]) -> str:
    """'Titles with doubled spaces (check)'."""

    kind = KIND_WORDS.get(str(item.get("kind") or ""), str(item.get("kind") or ""))
    return f"{item.get('name') or item.get('key')} ({kind})"


def run_text(run: Mapping[str, Any]) -> str:
    """One plain sentence about a plugin run (an operation run's document)."""

    state = str(run.get("status") or "")
    if not state:
        return "No run yet."
    reason = str(run.get("stop_reason") or "")
    return _STATES.get(reason) or _STATES.get(state, "")


def results_text(results: Mapping[str, Any]) -> str:
    """'3 findings · 2 evidence items · 1 proposal waits in Review. The report: ….'"""

    counts = results.get("counts") or {}
    parts = []
    findings = counts.get("findings")
    if isinstance(findings, int):
        parts.append(f"{findings:,} finding{'' if findings == 1 else 's'}")
    evidence = counts.get("evidence")
    if isinstance(evidence, int):
        parts.append(f"{evidence:,} evidence item{'' if evidence == 1 else 's'}")
    waiting = int(counts.get("proposals_in_review") or 0)
    parts.append(f"{waiting:,} {'proposal waits' if waiting == 1 else 'proposals wait'} in Review")
    skipped = int(counts.get("skipped_tracks") or 0)
    if skipped:
        # T0994: planned tracks no longer in the Library (counted done, never sent).
        parts.append(f"{skipped:,} {'track' if skipped == 1 else 'tracks'} skipped")
    text = " · ".join(parts) + "."
    report = results.get("report")
    if isinstance(report, Mapping) and report.get("csv"):
        text += f" The report was saved as {Path(str(report['csv'])).name}."
    failed = results.get("failed_batches") or []
    if failed:
        batches = "batch" if len(failed) == 1 else "batches"
        text += f" {len(failed)} {batches} failed; their tracks were not checked."
    return text


class PluginRunDialog(QDialog):
    """The Run a plugin window (see the module)."""

    # The paths of newly proposed tracks (Review reloads them).
    proposals_changed = Signal(object)
    open_review = Signal()

    def __init__(
        self,
        job: OperationRunJob,
        results_call: OperationCall,
        *,
        selected_paths: Callable[[], Sequence[Path]] = lambda: (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("pluginRunDialog")
        self.setWindowTitle(TOOL_NAME)
        self.setModal(False)
        self.setMinimumWidth(520)
        self._job = job
        self._results = results_call
        self._selected_paths = selected_paths
        self._plugin: dict[str, Any] = {}
        self._closed = False
        self.results: dict[str, Any] = {}
        job.changed.connect(self._show_job)
        job.finished.connect(self._run_ended)
        results_call.succeeded.connect(self._on_results)
        results_call.failed.connect(self._on_results_failed)

        self.heading = QLabel(TOOL_NAME, self)
        self.heading.setObjectName("pluginRunHeading")
        self.heading.setProperty("typeStyle", "title")
        what = QLabel(WHAT_IT_DOES, self)
        what.setWordWrap(True)
        form = QFormLayout()
        self.contribution = QComboBox(self)
        self.contribution.setObjectName("pluginRunContribution")
        self.contribution.setAccessibleName("What the plugin runs")
        self.contribution.currentIndexChanged.connect(lambda _index: self._show_job())
        form.addRow("Run", self.contribution)
        self.scope = QComboBox(self)
        self.scope.setObjectName("pluginRunScope")
        self.scope.setAccessibleName("Tracks the plugin runs over")
        self.scope.currentIndexChanged.connect(lambda _index: self._show_job())
        form.addRow("Over", self.scope)
        self.progress = QProgressBar(self)
        self.progress.setObjectName("pluginRunProgressBar")
        self.progress.setAccessibleName("Plugin run progress")
        self.progress.setRange(0, 100)
        self.status = QLabel("", self)
        self.status.setObjectName("pluginRunStatusLabel")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setAccessibleName("Plugin run status")
        self.status.setWordWrap(True)
        self.found = QLabel("", self)
        self.found.setObjectName("pluginRunResultsLabel")
        self.found.setTextFormat(Qt.TextFormat.PlainText)
        self.found.setWordWrap(True)

        actions = QHBoxLayout()
        self.start_button = self._button(
            actions,
            "Start",
            "pluginRunStartButton",
            "Run the plugin over the chosen tracks; nothing it does changes a file.",
            self._start,
        )
        self.start_button.setProperty("kind", "primary")
        self.pause_button = self._button(
            actions,
            PAUSE_TEXT,
            "pluginRunPauseButton",
            "Hold the run before its next batch; Continue goes on.",
            job.pause,
        )
        self.continue_button = self._button(
            actions,
            CONTINUE_TEXT,
            "pluginRunContinueButton",
            "Go on with the next batch.",
            job.resume,
        )
        self.cancel_button = self._button(
            actions,
            f"{CANCEL_TEXT}…",
            "pluginRunCancelButton",
            "End the run before its next batch and discard its place; what it sent stays. It "
            "asks first.",
            self._cancel,
        )
        actions.addStretch(1)
        self.review_button = self._button(
            actions,
            "Open Review",
            "pluginRunReviewButton",
            "Show the plugin's proposals in Review.",
            self._open_review,
        )
        self.close_button = self._button(
            actions,
            "Close",
            "pluginRunCloseButton",
            "Close this window; a running plugin goes on, and Home lists it.",
            self.close,
        )
        self.close_button.setProperty("kind", "quiet")

        layout = QVBoxLayout(self)
        layout.addWidget(self.heading)
        layout.addWidget(what)
        layout.addLayout(form)
        layout.addWidget(self.progress)
        layout.addWidget(self.status)
        layout.addWidget(self.found)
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
        button.clicked.connect(lambda _checked=False: action())
        layout.addWidget(button)
        return button

    # -- the plugin --------------------------------------------------------------------------

    def show_plugin(self, plugin: Mapping[str, Any]) -> None:
        """Offer ``plugin``'s contributions (a ``system.plugins.list`` entry) and the scopes."""

        self._plugin = dict(plugin)
        self.heading.setText(f"{TOOL_NAME}: {plugin.get('name') or plugin.get('id')}")
        self.contribution.blockSignals(True)
        self.contribution.clear()
        for item in plugin.get("contributions") or []:
            self.contribution.addItem(contribution_label(item), str(item.get("key") or ""))
        self.contribution.blockSignals(False)
        selected = len(self._selected_paths())
        self.scope.blockSignals(True)
        self.scope.clear()
        self.scope.addItem(choices.TOOL_MEASURE_LIBRARY(), SCOPE_LIBRARY)
        if selected:
            self.scope.addItem(
                f"{choices.TOOL_MEASURE_SELECTED()} ({selected:,})",
                SCOPE_SELECTION,
            )
        self.scope.blockSignals(False)
        self._show_job()

    def arguments(self) -> dict[str, Any] | None:
        """The run's arguments for the chosen contribution and scope (None: nothing to run)."""

        key = self.contribution.currentData()
        plugin_id = self._plugin.get("id")
        if not key or not plugin_id:
            return None
        if self.scope.currentData() == SCOPE_SELECTION:
            paths = [str(path) for path in self._selected_paths()]
            if not paths:
                return None
            scope: dict[str, Any] = {"paths": paths}
        else:
            scope = {"library": True}
        return {"plugin_id": plugin_id, "contribution": key, "scope": scope}

    # -- the run -----------------------------------------------------------------------------

    def _start(self) -> None:
        arguments = self.arguments()
        if arguments is None:
            return
        self.found.setText("")
        self.status.setText("Starting the plugin…")
        self._job.start_or_continue(self, arguments)
        self._show_job()

    def _cancel(self) -> None:
        from beatneat.ui.job_choices import confirm_run_cancel

        if confirm_run_cancel(self, JOB_LABEL, self._job.run, unit="tracks"):
            self._job.cancel()

    @Slot(object)
    def _run_ended(self, _run: object) -> None:
        self.read_results()

    def read_results(self) -> None:
        run_id = self._job.run.get("run_id")
        if self._closed or not isinstance(run_id, str) or self._results.busy:
            return
        self._results.call(PLUGIN_RESULTS, {"run_id": run_id, "limit": 256})

    @Slot(str, object)
    def _on_results(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, Mapping):
            return
        self.results = dict(result)
        self.found.setText(results_text(result))
        paths = tuple(
            Path(str(item["path"]))
            for item in result.get("items") or []
            if isinstance(item, Mapping) and item.get("path")
        )
        if int((result.get("counts") or {}).get("proposals_in_review") or 0) or paths:
            self.proposals_changed.emit(paths)
        self._show_job()

    @Slot(str, str)
    def _on_results_failed(self, _phase: str, message: str) -> None:
        if not self._closed:
            self.found.setText(f"What the run found could not be read: {message}")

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
        text = job.error or run_text(run)
        line = progress.get("line")
        if state in _ACTIVE | {"paused"} and isinstance(line, str) and line:
            text = f"{text} {line}"
        note = progress.get("message")
        if isinstance(note, str) and note:
            text = f"{text} ({note})"
        runs_other = self._runs_another_plugin()
        if runs_other and (job.active or job.can_continue):
            # One plugin run at a time: these controls act on the other plugin's run.
            text = f"{OTHER_RUN} {text}"
        self.status.setText(text)
        controls = run.get("controls") or {}
        pending = job.command_pending
        self.start_button.setEnabled(
            not pending
            and not job.active
            and self.arguments() is not None
            and not (runs_other and job.can_continue)
        )
        self.pause_button.setEnabled(not pending and bool(controls.get("pause")))
        self.continue_button.setEnabled(not pending and bool(controls.get("resume")))
        self.cancel_button.setEnabled(not pending and bool(controls.get("cancel")))
        waiting = int((self.results.get("counts") or {}).get("proposals_in_review") or 0)
        self.review_button.setEnabled(waiting > 0)

    def _runs_another_plugin(self) -> bool:
        arguments = self._job.run.get("arguments") or {}
        plugin_id = arguments.get("plugin_id") if isinstance(arguments, Mapping) else None
        return bool(plugin_id) and plugin_id != self._plugin.get("id")

    def _open_review(self) -> None:
        self.open_review.emit()
        self.close()

    # -- the window ----------------------------------------------------------------------------

    def closeEvent(self, event: QCloseEvent) -> None:
        """Closing hides the window; the run goes on (see the module)."""

        event.accept()

    def shutdown(self) -> None:
        """The main window is closing: later results go nowhere (the job's owner pauses it)."""

        self._closed = True
        self.hide()


class PluginRunWiring(QObject):
    """The window's plugin run (one at a time) and its dialog (see the module)."""

    def __init__(
        self,
        parent: QObject,
        *,
        service_factory: Callable[[], Any],
        server_factory: Callable[[], DesktopServer | None],
        register_job: Callable[[Any], None],
        session_factory: Callable[[], Any],
        settings: Callable[[], UserSettings | None],
        selected_paths: Callable[[], Sequence[Path]] = lambda: (),
        dialog_parent: Callable[[], QWidget | None] = lambda: None,
        proposals_changed: Callable[[tuple[Path, ...]], None] = lambda _paths: None,
        open_review: Callable[[], None] = lambda: None,
    ) -> None:
        super().__init__(parent)
        self._service_factory = service_factory
        self._server_factory = server_factory
        self._register_job = register_job
        self._session_factory = session_factory
        self._settings = settings
        self._selected_paths = selected_paths
        self._dialog_parent = dialog_parent
        self._proposals_changed = proposals_changed
        self._open_review = open_review
        self._job: OperationRunJob | None = None
        self.dialog: PluginRunDialog | None = None
        self._closed = False
        self._probe = TaskRunner(self)
        self._probe.succeeded.connect(self._on_probe)

    def job(self) -> OperationRunJob:
        """The window's plugin run: an operation run that outlives its dialog, here while this
        window holds the writer, else on the automation server; Home and the activity strip list
        it with the shared controls."""

        job = self._job
        if job is None:
            from beatneat.ui.operation_run_job import OperationRunJob

            job = OperationRunJob(
                self,
                self._service_factory,
                PLUGIN_RUN,
                key="plugin_run",
                label=JOB_LABEL,
                unit="tracks",
                server_factory=self._server_factory,
                poll_milliseconds=1_000,
            )
            self._register_job(job.job)
            self._job = job
        return job

    def open(self, plugin: Mapping[str, Any]) -> PluginRunDialog | None:
        """Settings > Plugins > Installed plugins > Run…: one window, shown again when opened
        again; closing it leaves the run going."""

        if self._closed:
            return None
        dialog = self.dialog
        if dialog is None:
            from beatneat.ui.operation_run_job import OperationCall

            dialog = PluginRunDialog(
                self.job(),
                OperationCall(self, self._service_factory, writes=False),
                selected_paths=self._selected_paths,
                parent=self._dialog_parent(),
            )
            dialog.proposals_changed.connect(self._changed)
            dialog.open_review.connect(self._open_review)
            self.dialog = dialog
        dialog.show_plugin(plugin)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        if self.job().run.get("run_id") and not self.job().active:
            dialog.read_results()
        return dialog

    def _changed(self, paths: object) -> None:
        changed = (
            tuple(path for path in paths if isinstance(path, Path))
            if isinstance(paths, tuple)
            else ()
        )
        self._proposals_changed(changed)

    def follow_paused(self) -> None:
        """Look for the newest plugin run (one row, off the GUI thread); one left paused,
        interrupted or running is followed, so Home and the activity strip offer Continue."""

        if self._closed or self._probe.busy or (self._job is not None and self._job.run):
            return
        factory = self._session_factory

        def read(_progress: Any) -> tuple[str, str] | None:
            from sqlalchemy import text

            with factory() as session:
                row = session.execute(
                    text(
                        "SELECT run_id, status FROM operation_runs WHERE operation = :operation "
                        "ORDER BY submitted_at DESC LIMIT 1"
                    ),
                    {"operation": PLUGIN_RUN},
                ).first()
            return None if row is None else (str(row[0]), str(row[1]))

        self._probe.start("plugin_run", read)

    @Slot(str, object)
    def _on_probe(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, tuple):
            return
        run_id, status = result
        if status in {"queued", "running", "paused", "interrupted"}:
            self.job().attach(run_id)

    def shutdown(self) -> None:
        """The window is closing. A run in this window's own process pauses durably before its
        next batch (waited for a few seconds; the window's writer gate already keeps any batch
        that lands later from being stored, and the run then pauses by itself). A run on the
        automation server follows ``server_job_on_window_close``: kept running there (the
        default) or paused there."""

        self._closed = True
        self._probe.discard()
        if self.dialog is not None:
            self.dialog.shutdown()
        job = self._job
        if job is None:
            return
        run_id = job.run.get("run_id")
        if job.on_server:
            if (
                isinstance(run_id, str)
                and job.active
                and server_job_on_window_close(self._settings()) == "pause"
            ):
                with suppress(Exception):
                    server = self._server_factory()
                    if server is not None:
                        server.control(run_id, "pause")
        else:
            job.pause_for_close(5.0)
        job.shutdown()


__all__ = [
    "JOB_LABEL",
    "TOOL_NAME",
    "PluginRunDialog",
    "PluginRunWiring",
    "contribution_label",
    "results_text",
    "run_text",
]
