"""Settings > Backups and recovery: Clear interrupted-stage copies… (0.8.37, part LA).

Startup recovery sets an interrupted operation's own incomplete copy (a half-written staged copy,
a partial backup, an Undo's partial safety copy) aside in the backup folder's ``interrupted-stage``
folder and never deletes it. This dialog clears those copies with a preview and a confirmation,
through the same automation operations as the HTTP API, MCP and the terminal
(``maintenance.interrupted_stage.preview`` and ``.clear``, in
``application/interrupted_stage_cleanup``):

* **Preview** (off the user interface): how many operation folders, files and bytes go, how many
  are protected (an operation the journals still list as open or needing recovery keeps its
  copy), and where they go.
* **Where**: the Windows Recycle Bin.
* **Confirmation** of kind "remove"; then only the unchanged previewed folders are cleared.
* **Controls**: Pause, Continue and Cancel between folders (0.8.61: no Stop). Continue asks
  for a fresh preview; Cancel asks first and discards the run (the folders already cleared stay
  cleared); Preview on a paused cleanup asks Continue or Start over.

Nothing here touches a library file.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from beatneat.application.job_progress import run_line
from beatneat.ui import messages_interrupted_stage as msg
from beatneat.ui import review_messages as common
from beatneat.ui.action_availability import waits_for
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.storage_sizes import removal_size
from beatneat.ui.tool_server_service import continue_run, submit_run
from beatneat.ui.window_text import format_bytes, safe_status_error
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.ui.main_window import MainWindow

TITLE: Final = common.RECOVERY_CLEAR_TITLE.text
INTRO: Final = msg.INTERRUPTED_STAGE_INTRO.text
DESTINATIONS: Final = ((common.RECOVERY_CLEAR_BIN.text, "recycle_bin"),)
OPERATION: Final = "maintenance.interrupted_stage.clear"


def _folders(count: int) -> str:
    return msg.INTERRUPTED_STAGE_FOLDERS(count=count, n=count)


def _files(count: int) -> str:
    return msg.INTERRUPTED_STAGE_FILES(count=count, n=count)


def preview_lines(preview: dict[str, Any]) -> tuple[str, ...]:
    """The preview's sentences: what goes, what is kept and where they go."""

    frees = preview.get("frees") or {}
    folders, files = int(frees.get("folders") or 0), int(frees.get("files") or 0)
    size = removal_size(int(frees.get("bytes") or 0))
    protected = int(preview.get("protected_count") or 0)
    lines: list[str] = []
    if folders:
        lines.append(
            msg.INTERRUPTED_STAGE_CLEARS(folders=_folders(folders), files=_files(files), size=size)
        )
    elif preview.get("exists"):
        lines.append(msg.INTERRUPTED_STAGE_NONE())
    else:
        lines.append(msg.INTERRUPTED_STAGE_EMPTY())
    if protected:
        lines.append(msg.INTERRUPTED_STAGE_PROTECTED(n=protected, folders=_folders(protected)))
    if folders:
        lines.append(msg.INTERRUPTED_STAGE_BIN())
    return tuple(lines)


def confirmation_spec(preview: dict[str, Any]) -> WriteConfirmationSpec:
    """The one confirmation (kind "remove") of a previewed clear."""

    frees = preview.get("frees") or {}
    folders, files = int(frees.get("folders") or 0), int(frees.get("files") or 0)
    size = removal_size(int(frees.get("bytes") or 0))
    return WriteConfirmationSpec(
        title=msg.INTERRUPTED_STAGE_QUESTION(folders=_folders(folders)),
        eyebrow=msg.INTERRUPTED_STAGE_MOVES(),
        kind="remove",
        summary=(
            msg.INTERRUPTED_STAGE_SUMMARY(folders=_folders(folders), files=_files(files), size=size)
        ),
        scope=str(preview.get("folder") or ""),
        rows=(
            ChangeRow(
                "",
                msg.INTERRUPTED_STAGE_COPIES(),
                " · ".join((_folders(folders), _files(files), size)),
                msg.INTERRUPTED_STAGE_IN_BIN(),
            ),
        ),
        unchanged=(
            msg.INTERRUPTED_STAGE_LIBRARY(),
            msg.INTERRUPTED_STAGE_BACKUPS(),
            msg.INTERRUPTED_STAGE_RECOVERY(),
        ),
        steps=(
            msg.INTERRUPTED_STAGE_VERIFY(),
            msg.INTERRUPTED_STAGE_MOVE(),
            msg.INTERRUPTED_STAGE_RECORD(),
        ),
        reversibility=msg.INTERRUPTED_STAGE_RESTORE(),
        confirm_label=msg.INTERRUPTED_STAGE_CLEAR(),
    )


class InterruptedStageDialog(QDialog):
    """The dialog (see the module); every call runs off the GUI thread."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._window = window
        self.preview: dict[str, Any] | None = None
        self.cleared: dict[str, Any] | None = None
        self._run: dict[str, Any] | None = None
        self._run_service: AutomationService | None = None
        self._started: float | None = None
        self._announced_runs: set[str] = set()
        self.setObjectName("interruptedStageDialog")
        self.setWindowTitle(common.RECOVERY_CLEAR_TITLE())
        self.setModal(True)
        self.resize(620, 420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        heading = QLabel(self.windowTitle())
        heading.setObjectName("interruptedStageHeading")
        layout.addWidget(heading)
        intro = QLabel(msg.INTERRUPTED_STAGE_INTRO())
        intro.setObjectName("interruptedStageIntro")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        self.destination = QComboBox()
        self.destination.setObjectName("interruptedStageDestinationComboBox")
        self.destination.setAccessibleName(common.RECOVERY_CLEAR_DESTINATION())
        for label, value in DESTINATIONS:
            self.destination.addItem(
                common.RECOVERY_CLEAR_BIN() if value == "recycle_bin" else label, value
            )
        self.destination.currentIndexChanged.connect(self._forget_preview)
        form.addRow(common.RECOVERY_CLEAR_WHERE(), self.destination)
        layout.addLayout(form)
        self.status = QLabel(msg.INTERRUPTED_STAGE_FIRST())
        self.status.setObjectName("interruptedStageStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.preview_label = QLabel("")
        self.preview_label.setObjectName("interruptedStagePreview")
        self.preview_label.setWordWrap(True)
        self.preview_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.preview_label.hide()
        layout.addWidget(self.preview_label)
        self.progress = QProgressBar()
        self.progress.setAccessibleName(msg.INTERRUPTED_STAGE_PROGRESS())
        self.progress.hide()
        layout.addWidget(self.progress)
        layout.addStretch(1)
        row = QHBoxLayout()
        self.preview_button = QPushButton(common.TOOL_RUN_PREVIEW())
        self.preview_button.setObjectName("interruptedStagePreviewButton")
        self.preview_button.clicked.connect(self._start)
        row.addWidget(self.preview_button)
        self.pause_button = QPushButton(common.HOME_PAUSE())
        self.pause_button.clicked.connect(self._pause)
        self.pause_button.hide()
        row.addWidget(self.pause_button)
        self.continue_button = QPushButton(common.HOME_CONTINUE_OPEN())
        self.continue_button.clicked.connect(self.start_preview)
        self.continue_button.hide()
        row.addWidget(self.continue_button)
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the run for Continue.
        self.cancel_button = QPushButton(common.HOME_CANCEL())
        self.cancel_button.setObjectName("interruptedStageCancelButton")
        self.cancel_button.setAccessibleName(common.RECOVERY_CLEAR_CANCEL())
        self.cancel_button.clicked.connect(self._cancel)
        self.cancel_button.hide()
        row.addWidget(self.cancel_button)
        row.addStretch(1)
        self.close_button = QPushButton(common.CLOSE())
        self.close_button.setObjectName("interruptedStageCloseButton")
        self.close_button.clicked.connect(self.reject)
        row.addWidget(self.close_button)
        self.confirm_button = QPushButton(common.RECOVERY_CLEAR_BUTTON())
        self.confirm_button.setObjectName("interruptedStageConfirmButton")
        self.confirm_button.setProperty("kind", "remove")
        self.confirm_button.setEnabled(False)
        self.confirm_button.clicked.connect(self.confirm)
        row.addWidget(self.confirm_button)
        layout.addLayout(row)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_done)
        self._runner.failed.connect(self._on_failed)
        self._runner.busy_changed.connect(self._on_busy)
        self._poll = QTimer(self)
        self._poll.setInterval(400)
        self._poll.timeout.connect(self._poll_run)

    @property
    def busy(self) -> bool:
        return self._runner.busy

    @property
    def has_pending_run(self) -> bool:
        return (self._run or {}).get("status") in {"queued", "running", "paused", "interrupted"}

    @Slot()
    def _forget_preview(self) -> None:
        if self._runner.busy and self._runner.phase == "preview":
            self._runner.discard()
        self.preview = None
        self.preview_label.hide()
        self.confirm_button.setEnabled(False)
        self.status.setText(msg.INTERRUPTED_STAGE_FIRST())

    @Slot(bool)
    def _on_busy(self, busy: bool) -> None:
        # 0.8.61: Preview on a paused cleanup asks Continue or Start over.
        paused = bool((self._run or {}).get("controls", {}).get("resume"))
        self.preview_button.setEnabled(not busy and (not self.has_pending_run or paused))
        self.destination.setEnabled(not busy and not self.has_pending_run)
        if busy:
            self.confirm_button.setEnabled(False)

    @Slot()
    def _start(self) -> None:
        """Preview: a fresh preview, or (0.8.61) Continue or Start over of a paused cleanup."""

        if self._runner.busy:
            self.status.setText(waits_for(msg.INTERRUPTED_STAGE_CHECK()))
            return
        run = self._run or {}
        if not (self.has_pending_run and run.get("controls", {}).get("resume")):
            self.start_preview()
            return
        choice = run_start_choice(self, msg.INTERRUPTED_STAGE_CLEARING(), run, unit="folders")
        if choice == "continue":
            self.start_preview()
            return
        if choice != "start_over" or self._run_service is None:
            return
        service, run_id = self._run_service, str(run["run_id"])
        destination = str(self.destination.currentData())
        make_service = self._window._automation_service_for_window

        def start_over(_progress: Any) -> dict[str, Any]:
            # Start over: the paused cleanup is cancelled, then every folder is previewed.
            service.cancel_operation_run(run_id)
            return make_service().preview_interrupted_stage_clear(destination, operation_ids=None)

        self._run = None
        self.preview = None
        self.progress.hide()
        self.status.setText(msg.INTERRUPTED_STAGE_CHECKING())
        self._runner.start("preview", start_over)

    @Slot()
    def start_preview(self) -> None:
        if self._runner.busy:
            self.status.setText(waits_for(msg.INTERRUPTED_STAGE_CHECK()))
            return
        destination = str(self.destination.currentData())
        make_service = self._window._automation_service_for_window
        remaining = None
        if self.has_pending_run and self._run is not None:
            if not self._run.get("controls", {}).get("resume"):
                return
            cleared = set((self._run.get("result") or {}).get("cleared") or ())
            remaining = [
                item for item in self._run["arguments"]["operation_ids"] if item not in cleared
            ]
        self.preview = None
        self.status.setText(msg.INTERRUPTED_STAGE_CHECKING())
        self._runner.start(
            "preview",
            lambda _progress: make_service().preview_interrupted_stage_clear(
                destination, operation_ids=remaining
            ),
        )

    def show_preview(self, preview: dict[str, Any]) -> None:
        self.preview = preview
        self.preview_label.setText("\n".join(preview_lines(preview)))
        self.preview_label.show()
        clearable = int((preview.get("frees") or {}).get("folders") or 0)
        self.confirm_button.setEnabled(bool(clearable) and not self._window._safe_mode)
        self.status.setText(
            msg.INTERRUPTED_STAGE_REVIEW() if clearable else msg.INTERRUPTED_STAGE_NOTHING()
        )

    @Slot()
    def confirm(self) -> None:
        preview = self.preview
        if self._runner.busy:
            self.status.setText(msg.INTERRUPTED_STAGE_WAIT())
            return
        if preview is None:
            return
        if self._window._safe_mode:
            self.status.setText(msg.INTERRUPTED_STAGE_SAFE())
            return
        if not confirm_write(self, confirmation_spec(preview)):
            self.status.setText(msg.INTERRUPTED_STAGE_UNCHANGED())
            return
        if self._window.maintenance_controller._blocked(self.status.setText):
            return
        refused = getattr(self._window, "writer_lease_controller", None)
        if refused is not None and refused.change_refused(
            self.status.setText, action=msg.INTERRUPTED_STAGE_ACTION(), ask=True
        ):
            return
        destination = str(preview.get("requested_destination") or "recycle_bin")
        confirmation = str(preview["confirmation_id"])
        service_factory = self._window._automation_service_for_window
        run_id = (self._run or {}).get("run_id") if self.has_pending_run else None
        ids = [item["operation_id"] for item in preview["folders"] if not item["protected"]]

        def submit(_progress: Any) -> dict[str, Any]:
            if self._run_service is None:
                self._run_service = service_factory()
                self._run_service.operation_runs.background = True
            if run_id is not None:
                return continue_run(
                    self._run_service, run_id, arguments={"confirmation_id": confirmation}
                )
            return submit_run(
                self._run_service,
                OPERATION,
                {
                    "destination": destination,
                    "confirmation_id": confirmation,
                    "operation_ids": ids,
                },
            )

        self.preview = None
        self.preview_label.hide()
        self.status.setText(msg.INTERRUPTED_STAGE_REMOVING())
        self._started = time.monotonic()
        self._runner.start("run", submit)

    @Slot()
    def _poll_run(self) -> None:
        if self._run_service is not None and self._run is not None:
            service, run_id = self._run_service, self._run["run_id"]

            def read(_: Any) -> dict[str, Any]:
                run = service.get_operation_run(run_id, items_limit=1)
                if run["status"] not in {"queued", "running"}:
                    service.operation_runs.stop()
                return run

            self._runner.start("run", read)

    @Slot()
    def _pause(self) -> None:
        if self._run_service is not None and self._run is not None:
            service, run_id = self._run_service, self._run["run_id"]
            self._runner.start("run", lambda _: service.pause_operation_run(run_id))

    @Slot()
    def _cancel(self) -> None:
        """0.8.61: Cancel asks first, then discards the run (cleared folders stay cleared)."""

        if self._runner.busy:
            self.status.setText(waits_for(msg.INTERRUPTED_STAGE_REQUEST()))
            return
        if self._run_service is None or self._run is None:
            self.status.setText(msg.INTERRUPTED_STAGE_NO_CANCEL())
            return
        if not confirm_run_cancel(
            self, msg.INTERRUPTED_STAGE_CLEARING(), self._run, unit="folders"
        ):
            return
        service, run_id = self._run_service, self._run["run_id"]
        self._runner.start("run", lambda _: service.cancel_operation_run(run_id))

    def _show_run(self, run: dict[str, Any]) -> None:
        self._run = run
        status = run["status"]
        controls = run.get("controls", {})
        progress = run.get("progress", {})
        self.progress.setValue(int(progress.get("percent") or 0))
        self.progress.show()
        self.pause_button.setVisible(bool(controls.get("pause")))
        self.cancel_button.setVisible(bool(controls.get("cancel")))
        self.continue_button.setVisible(bool(controls.get("resume")))
        self._on_busy(False)
        if status in {"queued", "running"}:
            # 0.8.61: "X of Y folders done · N%" and the time left ("Estimating…" at first).
            line = run_line(
                progress.get("done"),
                progress.get("total"),
                unit="folders",
                eta_seconds=progress.get("eta_seconds"),
            )
            self.status.setText(
                msg.INTERRUPTED_STAGE_LINE(line=line)
                if line
                else msg.INTERRUPTED_STAGE_COPIES_PROGRESS()
            )
            self._poll.start()
            return
        self._poll.stop()
        if controls.get("resume"):
            self.status.setText(msg.INTERRUPTED_STAGE_PAUSE())
        elif status == "cancelled":
            self.status.setText(msg.INTERRUPTED_STAGE_CANCEL())
        elif status == "completed":
            self._show_cleared(run.get("result") or {})
            run_id = str(run["run_id"])
            if self._started is not None and run_id not in self._announced_runs:
                self._announced_runs.add(run_id)
                self._window.shell.announce(
                    msg.INTERRUPTED_STAGE_CLEARED(),
                    self.status.text(),
                    elapsed_seconds=time.monotonic() - self._started,
                )
        else:
            error = (run.get("error") or {}).get("message") or msg.INTERRUPTED_STAGE_FAILED()
            detail = safe_status_error(str(error))
            self.status.setText(detail)
            run_id = str(run["run_id"])
            if self._started is not None and run_id not in self._announced_runs:
                self._announced_runs.add(run_id)
                self._window._show_operation_failure(msg.INTERRUPTED_STAGE_ERROR(), detail)

    @Slot(str, object)
    def _on_done(self, phase: str, result: object) -> None:
        if not isinstance(result, dict):
            return
        if phase == "preview":
            self.show_preview(result)
            return
        self._show_run(result)

    def _show_cleared(self, result: dict[str, Any]) -> None:
        self.cleared = result
        cleared = int(result.get("cleared_count") or 0)
        files = _files(int(result.get("file_count") or 0))
        size = format_bytes(int(result.get("total_bytes") or 0))
        self.status.setText(
            msg.INTERRUPTED_STAGE_DONE(folders=_folders(cleared), files=files, size=size)
        )
        self.preview = None
        self.preview_label.hide()
        self.confirm_button.setEnabled(False)
        controls = getattr(self._window, "backup_controls", None)
        if controls is not None:
            controls.refresh_backup_usage()

    @Slot(str, str)
    def _on_failed(self, phase: str, message: str) -> None:
        detail = safe_status_error(message)
        self.status.setText(
            msg.INTERRUPTED_STAGE_UPDATE(detail=detail)
            if phase == "run"
            else msg.INTERRUPTED_STAGE_PREVIEW(detail=detail)
        )
        self.preview = None
        self.confirm_button.setEnabled(False)

    def done(self, result: int) -> None:
        if self._runner.busy and self._runner.phase == "preview":
            self._runner.discard()
        super().done(result)


__all__ = ["InterruptedStageDialog", "confirmation_spec", "preview_lines"]
