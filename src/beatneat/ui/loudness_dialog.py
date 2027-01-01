"""Review the loudness audit and confirm its exact tag preview from the desktop."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path
from threading import Event, Thread
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QTimer, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.loudness import (
    ALBUM_GAIN,
    ALBUM_MEMBERSHIP,
    ALBUM_PEAK,
    TRACK_GAIN,
    TRACK_PEAK,
)
from beatneat.ui import review_messages as words
from beatneat.ui.audio_progress import run_line, time_left_text
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.notices import show_notice
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.tool_server_service import continue_run, submit_run
from beatneat.ui.write_access_question import GONE, SameClick

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_ACTIVE: Final = frozenset({"queued", "running"})
_PREFIX: Final = "library.loudness_tags."
_TAG_LABELS: Final = {
    TRACK_GAIN: words.AUDIO_GAIN_TRACK_GAIN,
    TRACK_PEAK: words.AUDIO_GAIN_TRACK_PEAK,
    ALBUM_GAIN: words.AUDIO_GAIN_ALBUM_GAIN,
    ALBUM_PEAK: words.AUDIO_GAIN_ALBUM_PEAK,
    ALBUM_MEMBERSHIP: words.AUDIO_GAIN_MEMBERSHIP,
}


_FINDINGS = {
    message.text: message
    for message in (
        words.AUDIO_GAIN_CLOSED,
        words.AUDIO_GAIN_WRITER,
        words.AUDIO_GAIN_MISSING_TRACK,
        words.AUDIO_GAIN_INVALID,
        words.AUDIO_GAIN_MISSING_ALBUM,
        words.AUDIO_GAIN_DIFFERS,
        words.AUDIO_GAIN_CHANGED,
        words.AUDIO_GAIN_TOO_MANY,
        words.AUDIO_GAIN_DISABLED,
        words.AUDIO_GAIN_FFMPEG,
        words.AUDIO_GAIN_STALE,
        words.AUDIO_GAIN_COMPLETE,
        words.AUDIO_GAIN_POSITIONS,
        words.AUDIO_GAIN_READABLE,
        words.AUDIO_GAIN_MEASURABLE,
        words.AUDIO_GAIN_FOLDER,
        words.AUDIO_GAIN_RESCAN,
        words.AUDIO_GAIN_QUIET,
    )
}


def _finding(value: str) -> str:
    """Only exact built-in findings have translations. Keep service details intact."""
    label = _FINDINGS.get(value)
    return label() if label else value


class LoudnessDialog(QDialog):
    """Show the audit, exact preview, and confirmed operation-run progress."""

    def __init__(
        self,
        parent: QWidget,
        service_factory: Callable[[], AutomationService],
        on_change: Callable[[], None],
        write_blocked: Callable[[str, Callable[[], None]], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("loudnessTagsDialog")
        # 0.9.7: while another program writes, the check and the preview still run (they write
        # nothing); Write and Undo ask whether to switch this window to writing first.
        self._write_blocked = write_blocked
        self.setWindowTitle(words.AUDIO_GAIN_TITLE())
        self.setAccessibleName(words.AUDIO_GAIN_TITLE())
        self.resize(920, 570)
        self._service_factory = service_factory
        self._on_change = on_change
        self._service: AutomationService | None = None
        self._shutdown = Event()
        self._scope: tuple[str, ...] = ()
        self._audit_ready = False
        self._preview: dict[str, Any] = {}
        self._run: dict[str, Any] = {}
        self._write_to_resume: str | None = None
        self._receipts: list[tuple[str, str]] = []

        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._show_run)
        self._runner.failed.connect(self._show_error)
        self._runner.busy_changed.connect(self._update_buttons)
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._poll)

        layout = QVBoxLayout(self)
        self.status = QLabel(words.AUDIO_GAIN_INTRODUCTION())
        self.status.setAccessibleName(words.AUDIO_GAIN_STATUS())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setAccessibleName(words.AUDIO_GAIN_PROGRESS())
        self.bar.hide()
        layout.addWidget(self.bar)
        controls = QHBoxLayout()
        self.audit_button = self._add_button(controls, words.AUDIO_GAIN_AUDIT(), self._audit)
        self.preview_button = self._add_button(controls, words.AUDIO_GAIN_PREVIEW(), self._measure)
        self.write_button = self._add_button(controls, words.AUDIO_GAIN_WRITE(), self._write)
        controls.addStretch(1)
        layout.addLayout(controls)
        self.table = QTableWidget(0, 4)
        self.table.setObjectName("loudnessTagsTable")
        self.table.setAccessibleName(words.AUDIO_GAIN_TABLE())
        self.table.setHorizontalHeaderLabels(
            [
                words.AUDIO_GAIN_FILE(),
                words.AUDIO_GAIN_FINDING(),
                words.AUDIO_GAIN_CURRENT(),
                words.AUDIO_GAIN_PROPOSED(),
            ]
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        explain_cut_titles(self.table.horizontalHeader())
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.verticalHeader().hide()
        for column, width in enumerate((240, 270, 145, 145)):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table, 1)
        footer = QHBoxLayout()
        self.pause_button = self._add_button(footer, words.AUDIO_GAIN_PAUSE(), self._pause)
        self.continue_button = self._add_button(footer, words.AUDIO_GAIN_RESUME(), self._continue)
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the run for Continue.
        self.cancel_button = self._add_button(footer, words.AUDIO_GAIN_CANCEL(), self._cancel)
        self.cancel_button.setObjectName("loudnessTagsCancelButton")
        self.cancel_button.setAccessibleName(words.AUDIO_GAIN_CANCEL_NAME())
        footer.addStretch(1)
        self.undo_button = self._add_button(footer, words.AUDIO_GAIN_UNDO(), self._undo)
        self._add_button(footer, words.AUDIO_GAIN_CLOSE(), self.close)
        layout.addLayout(footer)
        self._update_buttons()

    @staticmethod
    def _add_button(layout: QHBoxLayout, name: str, action: Callable[[], object]) -> QPushButton:
        button = QPushButton(name)
        button.setAccessibleName(name)
        button.setMinimumHeight(24)
        button.clicked.connect(action)
        layout.addWidget(button)
        return button

    def set_scope(self, paths: Sequence[Path]) -> None:
        if self._runner.busy or self._run.get("status") in (*_ACTIVE, "paused"):
            return
        new = tuple(str(path) for path in paths)
        if new == self._scope:
            return
        self._scope = new
        self._write_to_resume = None
        self._audit_ready = False
        self._preview = {}
        self.table.setRowCount(0)
        if len(new) > 256:
            self.status.setText(words.AUDIO_GAIN_LIMIT())
        else:
            self.status.setText(words.AUDIO_GAIN_SELECTED(n=len(new)))
        self._update_buttons()

    def _submit(
        self,
        operation: str,
        arguments: dict[str, Any],
        *,
        resume_id: str | None = None,
        cancel_first: str | None = None,
    ) -> None:
        service_factory, service, shutdown = self._service_factory, self._service, self._shutdown

        def work(_progress: Any) -> tuple[AutomationService, dict[str, Any]]:
            active_service = service or service_factory()
            active_service.operation_runs.background = True
            if shutdown.is_set():
                raise ValueError(words.AUDIO_GAIN_CLOSED.text)
            if cancel_first is not None:
                # 0.8.61, Start over: the paused run's progress is discarded first.
                active_service.cancel_operation_run(cancel_first)
            if not active_service.derived_writes_allowed():
                if operation in {_PREFIX + "audit", _PREFIX + "preview"}:
                    result = active_service.invoke(operation, arguments)
                    return active_service, {
                        "operation": operation,
                        "status": "completed",
                        "result": result,
                    }
                raise ValueError(words.AUDIO_GAIN_WRITER.text)
            if resume_id is None:
                run = submit_run(active_service, operation, arguments)
            else:
                run = continue_run(active_service, resume_id, arguments=arguments or None)
            return active_service, _settle(active_service, run, shutdown)

        if self._runner.start("submit", work):
            self.bar.setRange(0, 0)
            self.bar.show()
            self.status.setText(words.AUDIO_GAIN_PREPARING())

    def _start_choice(self, operation: str, name: str) -> tuple[bool, str | None]:
        """0.8.61: Start on a paused run of ``operation`` asks Continue or Start over: (start a
        fresh run, the paused run to cancel first)."""

        run = self._run
        if not (
            run.get("status") == "paused"
            and run.get("operation") == operation
            and (run.get("controls") or {}).get("resume")
        ):
            return True, None
        choice = run_start_choice(self, name, run, unit="files")
        if choice == "continue":
            self._continue()
            return False, None
        if choice == "start_over":
            return True, str(run.get("run_id") or "") or None
        return False, None

    def _audit(self) -> None:
        fresh, paused = self._start_choice(_PREFIX + "audit", words.AUDIO_GAIN_CHECKING())
        if not fresh:
            return
        self._audit_ready = False
        self._preview = {}
        self._submit(_PREFIX + "audit", {"paths": list(self._scope)}, cancel_first=paused)

    def _measure(self) -> None:
        fresh, paused = self._start_choice(_PREFIX + "preview", words.AUDIO_GAIN_PREVIEWING())
        if not fresh:
            return
        self._preview = {}
        self._submit(_PREFIX + "preview", {"paths": list(self._scope)}, cancel_first=paused)

    def _write(self) -> None:
        confirmation = self._preview.get("confirmation_id")
        if not isinstance(confirmation, str) or not self._preview.get("executable"):
            return
        if self._write_blocked is not None and self._write_blocked(
            # 0.9.7 review: once this window writes, only the preview that was clicked.
            "write loudness tags",
            SameClick(
                self._write, self._clicked_preview, self.write_button.text().replace("&", "")
            ),
        ):
            return
        count = len(self._preview.get("items") or [])
        answer = show_notice(
            "question",
            self,
            words.AUDIO_GAIN_WRITE_TITLE(),
            words.AUDIO_GAIN_WRITE_CONFIRM(n=count),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            resume_id, self._write_to_resume = self._write_to_resume, None
            self._preview = {}
            self._submit(
                _PREFIX + "execute",
                {"paths": list(self._scope), "confirmation_id": confirmation},
                resume_id=resume_id,
            )

    def _clicked_preview(self) -> object:
        """The preview a Write click wrote (``GONE`` once this window closed)."""

        return self._preview.get("confirmation_id") if self.isVisible() else GONE

    def _clicked_receipt(self) -> object:
        return (self._receipts[-1] if self._receipts else None) if self.isVisible() else GONE

    def _undo(self) -> None:
        if not self._receipts:
            return
        if self._write_blocked is not None and self._write_blocked(
            "undo the loudness tags",
            SameClick(self._undo, self._clicked_receipt, self.undo_button.text().replace("&", "")),
        ):
            return
        operation, operation_id = self._receipts[-1]
        answer = show_notice(
            "question",
            self,
            words.AUDIO_GAIN_UNDO_TITLE(),
            words.AUDIO_GAIN_UNDO_CONFIRM(),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._submit(operation, {"operation_id": operation_id})

    def _change_run(self, change: Callable[[AutomationService, str], dict[str, Any]]) -> None:
        service, run_id, shutdown = self._service, self._run.get("run_id"), self._shutdown
        if service is not None and isinstance(run_id, str) and not shutdown.is_set():
            self._runner.start(
                "run",
                lambda _progress: (service, _settle(service, change(service, run_id), shutdown)),
            )

    def _poll(self) -> None:
        self._change_run(lambda service, run_id: service.get_operation_run(run_id, items_limit=256))

    def _pause(self) -> None:
        self._change_run(lambda service, run_id: service.pause_operation_run(run_id))

    def _cancel(self) -> None:
        """0.8.61: Cancel asks first, then discards the run's progress (written tags stay,
        with their Undo)."""

        writes = self._run.get("operation") == _PREFIX + "execute"
        name = words.AUDIO_GAIN_WRITING() if writes else words.AUDIO_GAIN_RUN()
        if confirm_run_cancel(self, name, self._run, unit="files", writes_files=writes):
            self._change_run(lambda service, run_id: service.cancel_operation_run(run_id))

    def _continue(self) -> None:
        operation = self._run["operation"]
        run_id = self._run["run_id"]
        if operation == _PREFIX + "execute":
            remaining = tuple(
                item["item"]
                for item in self._run.get("items") or []
                if item.get("state") in {"pending", "running", "skipped"}
            )
            if not remaining:
                self.status.setText(words.AUDIO_GAIN_PROCESSED())
                return
            self._scope = remaining
            self._write_to_resume = run_id
            self._measure()
        else:
            self._submit(operation, {}, resume_id=run_id)

    @Slot(str, object)
    def _show_run(self, _phase: str, outcome: tuple[AutomationService, dict[str, Any]]) -> None:
        self._service, self._run = outcome
        status = self._run["status"]
        operation = self._run["operation"]
        progress = self._run.get("progress") or {}
        if status in _ACTIVE:
            self._timer.start()
            self.bar.show()
            percent = progress.get("percent")
            self.bar.setRange(0, 0 if percent is None else 100)
            if percent is not None:
                self.bar.setValue(round(percent))
            eta = progress.get("eta_seconds")
            # 0.8.61: "X of Y files done · N%" and the time left ("Estimating…" at first).
            line = run_line(
                progress.get("done"),
                progress.get("total"),
                unit="files",
                eta_seconds=eta,
                running=status == "running",
            )
            if progress.get("stop_requested") == "cancel":
                self.status.setText(words.AUDIO_GAIN_CANCELLING())
            elif progress.get("stop_requested"):
                self.status.setText(words.AUDIO_GAIN_PAUSING())
            elif line:
                self.status.setText(line)
            elif isinstance(eta, int | float):
                self.status.setText(time_left_text(float(eta)))
            self._update_buttons()
            return
        self._timer.stop()
        self.bar.hide()
        result = self._run.get("result") or {}
        message = self._show_result(operation, result) if result else ""
        if status == "paused":
            message = words.AUDIO_GAIN_PAUSED(message=message).strip()
        elif status == "cancelled":
            note = (
                words.AUDIO_GAIN_WRITES_KEPT()
                if operation == _PREFIX + "execute"
                else words.AUDIO_GAIN_RESTART()
            )
            message = words.AUDIO_GAIN_CANCELLED(note=note, message=message).strip()
        elif status != "completed":
            error = self._run.get("error") or {}
            message = _finding(str(error.get("message") or words.AUDIO_GAIN_FAILED()))
        self.status.setText(message)
        self._update_buttons()

    def _show_result(self, operation: str, result: dict[str, Any]) -> str:
        if operation == _PREFIX + "audit":
            self._audit_ready = True
            findings = self._show_audit(result.get("items") or [])
            return words.AUDIO_GAIN_FINDINGS(n=findings)
        if operation == _PREFIX + "preview":
            self._preview = result
            changes: list[tuple[str, ...]] = []
            for item in result.get("items") or []:
                for name, proposed in item["after"].items():
                    old = ", ".join(item["before"].get(name) or [])
                    field = _TAG_LABELS.get(name)
                    changes.append((item["path"], field() if field else name, old, proposed))
            for hold in result.get("album_holds") or []:
                changes.append((hold["paths"][0], _finding(hold["reason"]), "", ""))
            for skipped in result.get("skipped") or []:
                changes.append((skipped["path"], _finding(skipped["reason"]), "", ""))
            if changes:
                self._show_rows(changes)
            else:
                self._show_audit(result.get("audit") or [])
            return _finding(
                str(
                    result.get("message")
                    or (
                        words.AUDIO_GAIN_READY(n=len(result.get("items") or []))
                        if result.get("executable")
                        else words.AUDIO_GAIN_NONE()
                    )
                )
            )
        if operation == _PREFIX + "execute":
            for unit in result.get("units") or []:
                if unit["bulk_operation_id"]:
                    self._receipts.append(("review.bulk_undo", unit["bulk_operation_id"]))
                else:
                    self._receipts.append(("review.undo", unit["file_operation_ids"][0]))
            self._show_rows(
                [
                    (
                        entry["path"],
                        words.AUDIO_GAIN_WRITTEN()
                        if entry["status"] == "written"
                        else entry.get("message", words.AUDIO_GAIN_UNCHANGED()),
                        "",
                        "",
                    )
                    for entry in result.get("items") or []
                ]
            )
            if result["written_files"]:
                self._on_change()
            return words.AUDIO_GAIN_WRITTEN_COUNT(n=result["written_files"])
        if operation in {"review.undo", "review.bulk_undo"}:
            self._receipts.pop()
            self._preview = {}
            self._audit_ready = False
            self._on_change()
            return words.AUDIO_GAIN_RESTORED()
        return ""

    def _show_audit(self, items: list[dict[str, Any]]) -> int:
        total = sum(len(item["findings"]) for item in items)
        self._show_rows(
            [
                (item["path"], _finding(finding), "", "")
                for item in items
                for finding in (item["findings"] or [words.AUDIO_GAIN_PRESENT()])
            ]
        )
        return total

    def _show_rows(self, rows: list[tuple[str, ...]]) -> None:
        self.table.clearContents()
        self.table.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for column, text in enumerate(values):
                cell = QTableWidgetItem(Path(text).name if column == 0 else text)
                cell.setToolTip(text)
                self.table.setItem(row, column, cell)

    @Slot(str, str)
    def _show_error(self, _phase: str, message: str) -> None:
        self.bar.hide()
        self.status.setText(_finding(message))
        self._update_buttons()

    @Slot()
    def _update_buttons(self) -> None:
        idle = not self._runner.busy
        status = self._run.get("status")
        ready = idle and status not in (*_ACTIVE, "paused")
        has_scope = 1 <= len(self._scope) <= 256
        controls = self._run.get("controls") or {}
        stopping = (self._run.get("progress") or {}).get("stop_requested")
        # 0.8.61: the paused operation's own button asks Continue or Start over.
        paused = (
            self._run.get("operation")
            if idle and status == "paused" and controls.get("resume")
            else None
        )
        self.audit_button.setEnabled((ready or paused == _PREFIX + "audit") and has_scope)
        self.preview_button.setEnabled(
            ((ready and self._audit_ready) or paused == _PREFIX + "preview") and has_scope
        )
        self.write_button.setEnabled(ready and bool(self._preview.get("executable")))
        self.pause_button.setEnabled(idle and not stopping and bool(controls.get("pause")))
        self.cancel_button.setEnabled(idle and not stopping and bool(controls.get("cancel")))
        self.continue_button.setEnabled(idle and bool(controls.get("resume")))
        self.undo_button.setEnabled(ready and bool(self._receipts))

    def shutdown(self) -> None:
        self._shutdown.set()
        self._runner.discard()
        self._timer.stop()
        if self._service is not None and self._run.get("status") in _ACTIVE:
            Thread(
                target=_settle, args=(self._service, self._run, self._shutdown), daemon=True
            ).start()


def _settle(service: AutomationService, run: dict[str, Any], shutdown: Event) -> dict[str, Any]:
    if shutdown.is_set() and run["status"] in _ACTIVE:
        with suppress(ValueError):
            service.pause_operation_run(run["run_id"])
    if shutdown.is_set() or run["status"] not in _ACTIVE:
        service.operation_runs.stop()
    return run
