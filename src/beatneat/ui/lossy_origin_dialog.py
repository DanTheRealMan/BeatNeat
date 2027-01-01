"""Audio origin runs, their results, and an on-demand spectrogram."""

from __future__ import annotations

import base64
from collections.abc import Callable
from contextlib import suppress
from functools import partial
from pathlib import Path
from threading import Event, Thread
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtGui import QCloseEvent, QGuiApplication, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.job_progress import run_line
from beatneat.db.engine import SessionFactory
from beatneat.ui.image_decode import decode_image
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.page_controls import PageControls
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import PersistentTableBehavior
from beatneat.ui.tool_server_service import continue_run, submit_run

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_PAGE: Final = 100
_OPERATION: Final = "library.lossy_origin.audit"
_ACTIVE: Final = frozenset({"queued", "running"})


class SpectrogramDialog(QDialog):
    """The spectrum of a file, generated on request without writing an image file."""

    def __init__(
        self, parent: QWidget, service_factory: Callable[[], AutomationService], path: Path
    ) -> None:
        super().__init__(parent)
        self.setObjectName("audioSpectrogramDialog")
        self.setWindowTitle(f"Spectrogram — {path.name}")
        self.setAccessibleName("Audio spectrogram")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.resize(940, 510)
        self._closing = False
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._show_image)
        self._runner.failed.connect(self._show_error)
        self._runner.busy_changed.connect(self._finish_close)
        layout = QVBoxLayout(self)
        self.status = QLabel("Rendering spectrogram…")
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Spectrogram status")
        layout.addWidget(self.status)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.image = QLabel()
        self.image.setAccessibleName("Audio intensity by time and frequency")
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll.setWidget(self.image)
        layout.addWidget(scroll, 1)
        self._runner.start(
            "spectrogram", lambda _progress: service_factory().lossy_origin_spectrogram(path)
        )

    @Slot(str, object)
    def _show_image(self, _phase: str, result: dict[str, Any]) -> None:
        # 0.8.65: decoded without the interpreter lock in Qt's image locks (ui/image_decode).
        pixmap = QPixmap.fromImage(decode_image(base64.b64decode(result["image_base64"])))
        if not pixmap.isNull():
            self.image.setPixmap(pixmap)
            self.status.setText(f"First {result['maximum_seconds']} seconds at most")
        else:
            self.status.setText("The spectrogram could not be displayed.")

    @Slot(str, str)
    def _show_error(self, _phase: str, message: str) -> None:
        self.status.setText(message)

    @Slot(bool)
    def _finish_close(self, busy: bool) -> None:
        if self._closing and not busy:
            self.deleteLater()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._runner.busy:
            self._closing = True
            self._runner.discard()
            event.ignore()
            self.hide()
        else:
            super().closeEvent(event)


class AudioOriginDialog(QDialog):
    """A local audio origin audit with the same scope and result cache as automation."""

    def __init__(
        self,
        parent: QWidget,
        service_factory: Callable[[], AutomationService],
        on_changed: Callable[[], None],
        *,
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("audioOriginDialog")
        self.setWindowTitle("Audio origin audit")
        self.setAccessibleName("Audio origin audit")
        self.resize(980, 610)
        self._service_factory = service_factory
        self._on_changed = on_changed
        self._shutdown = Event()
        self._run_service: AutomationService | None = None
        self._run: dict[str, Any] = {}
        self._offset = 0
        self._total = 0
        self._csv = ""
        self._queued_offset: int | None = None
        self._audit = TaskRunner(self)
        self._audit.succeeded.connect(self._show_run)
        self._audit.failed.connect(self._failed)
        self._audit.busy_changed.connect(self._update_actions)
        self._reader = TaskRunner(self)
        self._reader.succeeded.connect(self._show_results)
        self._reader.failed.connect(self._failed)
        self._reader.busy_changed.connect(self._read_busy_changed)
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._poll_run)

        layout = QVBoxLayout(self)
        self.status = QLabel("Measure available Library files or inspect saved results.")
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Audio origin audit status")
        layout.addWidget(self.status)
        self.progress_bar = QProgressBar()
        self.progress_bar.setAccessibleName("Audio origin audit progress")
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)

        commands = QHBoxLayout()
        self.start_button = self._button("Measure audio", self._start, commands)
        self.pause_button = self._button("Pause", self._pause, commands)
        self.continue_button = self._button("Continue", self._continue, commands)
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the audit's progress.
        self.cancel_button = self._button("Cancel…", self._cancel, commands)
        self.cancel_button.setObjectName("audioOriginCancelButton")
        self.cancel_button.setAccessibleName("Cancel: Checking audio origin")
        commands.addStretch(1)
        layout.addLayout(commands)

        self.table = QTableWidget(0, 5)
        self.table.setObjectName("audioOriginTable")
        self.table.setAccessibleName("Audio origin results")
        self.table.setHorizontalHeaderLabels(
            ["File", "Verdict", "Cutoff", "Confidence", "Evidence"]
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().hide()
        for column, width in enumerate((190, 170, 90, 100, 320)):
            self.table.setColumnWidth(column, width)
        self.table.itemSelectionChanged.connect(self._update_actions)
        self.table.itemActivated.connect(self._spectrogram)
        self._layout_state = (
            PersistentTableBehavior(
                self.table,
                session_factory,
                table_id="audio-origin-results",
                default_widths=(190, 170, 90, 100, 320),
                default_sort_column=-1,
                remember_order=True,
                default_page_size=_PAGE,
            )
            if session_factory is not None
            else None
        )
        self._page_size = (self._layout_state.page_size if self._layout_state else None) or _PAGE
        layout.addWidget(self.table, 1)
        self.pager = PageControls()
        self.pager.page_requested.connect(lambda page: self.refresh(page * self._page_size))
        self.pager.page_size_changed.connect(self._change_page_size)
        layout.addWidget(self.pager)

        actions = QHBoxLayout()
        self.flagged = QCheckBox("Show flagged files")
        self.flagged.setAccessibleName("Show only files flagged by the audio origin audit")
        self.flagged.toggled.connect(lambda _checked: self.refresh())
        actions.addWidget(self.flagged)
        self.copy_button = self._button("Copy this page as CSV", self._copy_csv, actions)
        actions.addStretch(1)
        self.spectrogram_button = self._button("Spectrogram…", self._spectrogram, actions)
        self._button("Close", self.close, actions)
        layout.addLayout(actions)
        self._update_actions()

    def _button(self, label: str, action: Callable[[], Any], row: QHBoxLayout) -> QPushButton:
        button = QPushButton(label)
        button.setAccessibleName(label)
        button.setMinimumHeight(24)
        button.clicked.connect(action)
        row.addWidget(button)
        return button

    @Slot()
    def _start(self) -> None:
        if self._audit.busy or self._shutdown.is_set():
            return
        paused_run_id = ""
        if self._run.get("controls", {}).get("resume"):
            # 0.8.61: Start asks first when the last audit is paused.
            choice = run_start_choice(self, "Checking audio origin", self._run, unit="files")
            if choice == "continue":
                self._continue()
                return
            if choice != "start_over":
                return
            paused_run_id = str(self._run.get("run_id") or "")
        service_factory, shutdown = self._service_factory, self._shutdown

        def submit(_progress: Any) -> tuple[AutomationService, dict[str, Any]]:
            service = service_factory()
            if not service.derived_writes_allowed():
                raise ValueError("The audit needs the inventory writer to be available.")
            service.operation_runs.background = True
            if paused_run_id:
                # Start over: the paused audit's progress is discarded first.
                service.cancel_operation_run(paused_run_id)
            try:
                run = submit_run(service, _OPERATION)
            except Exception:
                service.operation_runs.stop()
                raise
            return service, _settle(service, run, shutdown)

        self._audit.start("submit", submit)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        self.status.setText("Counting available audio files…")

    @Slot()
    def _poll_run(self) -> None:
        if self._run_service is not None:
            service = self._run_service
            self._change_run(lambda run_id: service.get_operation_run(run_id, items_limit=1))

    @Slot()
    def _pause(self) -> None:
        if self._run_service is not None:
            self._change_run(self._run_service.pause_operation_run)

    @Slot()
    def _cancel(self) -> None:
        """0.8.61: Cancel asks first, then discards the audit's progress."""

        if self._run_service is not None and confirm_run_cancel(
            self, "Checking audio origin", self._run, unit="files"
        ):
            self._change_run(self._run_service.cancel_operation_run)

    @Slot()
    def _continue(self) -> None:
        if self._run_service is not None:
            self._change_run(partial(continue_run, self._run_service))

    def _change_run(self, change: Callable[[str], dict[str, Any]]) -> None:
        service, run_id, shutdown = self._run_service, self._run.get("run_id"), self._shutdown
        if service is None or not isinstance(run_id, str) or shutdown.is_set():
            return

        def work(_progress: Any) -> tuple[AutomationService, dict[str, Any]]:
            return service, _settle(service, change(run_id), shutdown)

        self._audit.start("run", work)

    @Slot(str, object)
    def _show_run(self, _phase: str, outcome: tuple[AutomationService, dict[str, Any]]) -> None:
        self._run_service, self._run = outcome
        status = self._run["status"]
        progress = self._run.get("progress", {})
        self._update_actions()
        if status in _ACTIVE:
            self._timer.start()
            self.progress_bar.show()
            percent = progress.get("percent")
            self.progress_bar.setRange(0, 0 if percent is None else 100)
            if percent is not None:
                self.progress_bar.setValue(round(percent))
            # 0.8.61: "X of Y files done · N%" and the time left ("Estimating…" at first).
            line = run_line(
                progress.get("done"),
                progress.get("total"),
                unit="files",
                eta_seconds=progress.get("eta_seconds"),
                running=status == "running",
            )
            if progress.get("stop_requested") == "cancel":
                message = "Cancelling after the current measurements…"
            elif progress.get("stop_requested"):
                message = "Pausing after the current measurements…"
            elif line:
                message = f"Checking audio · {line}"
            else:
                message = progress.get("message") or "Counting available audio files…"
            self.status.setText(message)
            return
        self._timer.stop()
        self.progress_bar.hide()
        result = self._run.get("result") or {}
        summary = ""
        if result:
            summary = f"{result['measured']:,} files measured, {result['reused']:,} reused."
            self.refresh()
            self._on_changed()
        if status == "paused":
            self.status.setText(f"Paused. {summary}".strip())
        elif status == "cancelled":
            self.status.setText(
                f"Cancelled. The next audit starts from the beginning. {summary}".strip()
            )
        elif status == "completed":
            self.status.setText(summary)
        elif self._run.get("controls", {}).get("resume"):
            self.status.setText("Audio measurement was interrupted. Continue to finish the audit.")
        else:
            error = self._run.get("error") or {}
            self.status.setText(str(error.get("message") or "The audit could not finish."))

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        if phase == "submit":
            self.progress_bar.hide()
        self.status.setText(message)
        self._update_actions()

    def refresh(self, offset: int = 0) -> None:
        if self._shutdown.is_set():
            return
        start = max(0, offset)
        if self._reader.busy:
            self._queued_offset = start
            self._reader.discard()
            return
        flagged, service_factory = self.flagged.isChecked(), self._service_factory
        size = self._page_size
        self._reader.start(
            "results",
            lambda _progress: service_factory().list_lossy_origin(
                limit=size, offset=start, flagged_only=flagged, csv_output=True
            ),
        )

    def _change_page_size(self, size: int) -> None:
        self._page_size = size
        if self._layout_state is not None:
            self._layout_state.set_page_size(size)
        self.refresh()

    @Slot(bool)
    def _read_busy_changed(self, busy: bool) -> None:
        self._update_actions()
        if not busy and self._queued_offset is not None:
            offset, self._queued_offset = self._queued_offset, None
            self.refresh(offset)

    @Slot(str, object)
    def _show_results(self, _phase: str, result: dict[str, Any]) -> None:
        self._offset, self._total, self._csv = result["offset"], result["total"], result["csv"]
        if self._offset and self._offset >= self._total:
            self.refresh(max(0, (self._total - 1) // self._page_size) * self._page_size)
            return
        self.table.setSortingEnabled(False)
        self.table.clearContents()
        self.table.setRowCount(result["count"])
        for row, item in enumerate(result["items"]):
            path, cutoff = item["path"], item["cutoff_hz"]
            values = (
                Path(path).name,
                item["label"],
                "" if cutoff is None else f"{cutoff / 1000:g} kHz",
                item["confidence"].capitalize(),
                item["evidence"],
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(path if column == 0 else value)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, path)
                self.table.setItem(row, column, cell)
        self.table.setSortingEnabled(True)
        self._update_actions()

    def _path(self) -> str | None:
        item = self.table.item(self.table.currentRow(), 0) if self.table.selectedItems() else None
        path = None if item is None else item.data(Qt.ItemDataRole.UserRole)
        return path if isinstance(path, str) else None

    @Slot()
    def _copy_csv(self) -> None:
        QGuiApplication.clipboard().setText(self._csv)

    @Slot()
    def _spectrogram(self) -> None:
        if (path := self._path()) is not None:
            SpectrogramDialog(self, self._service_factory, Path(path)).show()

    @Slot()
    def _update_actions(self) -> None:
        idle = not self._audit.busy
        controls = self._run.get("controls", {})
        active = self._run.get("status") in _ACTIVE
        stopping = self._run.get("progress", {}).get("stop_requested")
        self.start_button.setEnabled(idle and not active)
        self.pause_button.setEnabled(idle and not stopping and bool(controls.get("pause")))
        self.cancel_button.setEnabled(idle and not stopping and bool(controls.get("cancel")))
        self.continue_button.setEnabled(idle and bool(controls.get("resume")))
        browsing = not self._reader.busy
        self.flagged.setEnabled(browsing)
        self.pager.set_state(self._offset // self._page_size, self._page_size, self._total)
        self.pager.setEnabled(browsing)
        self.copy_button.setEnabled(browsing and bool(self.table.rowCount()))
        self.spectrogram_button.setEnabled(self._path() is not None)

    def shutdown(self) -> None:
        self._shutdown.set()
        self._audit.discard()
        self._reader.discard()
        self._timer.stop()
        if self._run_service is not None and self._run.get("status") in _ACTIVE:
            Thread(
                target=_settle,
                args=(self._run_service, self._run, self._shutdown),
                name="audio-origin-shutdown",
                daemon=True,
            ).start()


def _settle(service: AutomationService, run: dict[str, Any], shutdown: Event) -> dict[str, Any]:
    if shutdown.is_set() and run["status"] in _ACTIVE:
        with suppress(ValueError):
            service.pause_operation_run(run["run_id"])
    if shutdown.is_set() or run["status"] not in _ACTIVE:
        service.operation_runs.stop()
    return run
