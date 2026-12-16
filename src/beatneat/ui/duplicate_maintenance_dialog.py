"""Past-removal diagnostics from Duplicates and the separate Plex repair confirmation."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from beatneat.application.home_overview import plural
from beatneat.ui.action_availability import waits_for
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.tool_adapters_duplicates import broken_albums_outcome, playlist_repair_preview
from beatneat.ui.tool_common import mapping
from beatneat.ui.write_confirmation import WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


class DuplicateMaintenanceDialog(QDialog):
    def __init__(
        self,
        window: MainWindow,
        *,
        repair_playlists: bool,
        write_refusal: Callable[[], str | None],
    ) -> None:
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("duplicateMaintenanceDialog")
        title = "Repair playlists" if repair_playlists else "Broken albums"
        self.setWindowTitle(title)
        self.setAccessibleName(title)
        self.resize(760, 460)
        self._window = window
        self._write_refusal = write_refusal
        self._runner = TaskRunner(self)
        self._undo_id: str | None = None
        self._preview: tuple[WriteConfirmationSpec, str] | None = None

        layout = QVBoxLayout(self)
        self.status = QLabel("Reading past removals…")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setAccessibleName(f"{title} details")
        layout.addWidget(self.details, 1)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.apply_button = QPushButton("Apply playlist repair…")
        self.apply_button.setProperty("kind", "write")
        self.apply_button.clicked.connect(self._confirm_repair)
        actions.addWidget(self.apply_button)
        self.undo_button = QPushButton("Undo repair…")
        self.undo_button.setProperty("kind", "write")
        self.undo_button.clicked.connect(self._undo)
        actions.addWidget(self.undo_button)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.close_button)
        layout.addLayout(actions)

        self._runner.succeeded.connect(self._succeeded)
        self._runner.failed.connect(lambda _phase, message: self.status.setText(message))
        self._runner.progress.connect(self._progress)
        self._runner.busy_changed.connect(self._update_buttons)
        self._runner.start(
            "preview" if repair_playlists else "albums",
            lambda _progress: self._inspect(repair_playlists),
        )

    def _inspect(self, repair_playlists: bool) -> object:
        service = self._window._create_ui_automation_service()
        if repair_playlists:
            return service.preview_duplicate_removal_playlist_repair()
        return service.audit_duplicate_album_breaks(limit=1_000)

    def _succeeded(self, phase: str, value: object) -> None:
        result = mapping(value)
        if phase == "albums":
            presented = broken_albums_outcome(result)
            self.status.setText(presented.message.replace("listed in Results", "listed below"))
            self.details.setPlainText("\n".join(presented.lines))
        elif phase == "preview":
            self._show_preview(result)
        elif phase == "execute":
            counts = mapping(result.get("counts"))
            replaced = int(counts.get("replaced") or 0)
            removed_stale = int(counts.get("removed_stale") or 0)
            failed = int(counts.get("failed") or 0) + int(counts.get("changed") or 0)
            self.status.setText(
                f"{plural(replaced, 'entry', 'entries')} pointed at the retained copy. "
                f"{removed_stale:,} already present. {failed:,} left unchanged."
            )
            undo = mapping(result.get("undo"))
            self._undo_id = str(undo.get("operation_id") or "") if undo.get("available") else None
        elif phase == "undo":
            counts = mapping(result.get("counts"))
            undone = int(counts.get("undone") or 0)
            failed = int(counts.get("undo_failed") or 0)
            self.status.setText(
                f"{plural(undone, 'entry', 'entries')} restored. {failed:,} failed."
            )
            if not failed:
                self._undo_id = None
        self._update_buttons()

    def _show_preview(self, result: Mapping[str, Any]) -> None:
        preview = playlist_repair_preview(result)
        self.status.setText(preview.message)
        self.details.setPlainText("\n".join(preview.lines))
        if preview.spec is not None:
            self._preview = preview.spec, str(mapping(preview.context)["confirmation_id"])

    def _confirm_repair(self) -> None:
        if self._runner.busy:
            self.status.setText(waits_for("the playlist repair"))
            return
        if self._preview is None:
            self.status.setText("Preview the playlist repair first.")
            return
        if self._refused():
            return
        spec, confirmation = self._preview
        if not confirm_write(self, spec):
            self.status.setText("Cancelled. Playlists are unchanged.")
            return
        if self._refused():
            return

        def work(progress: Progress) -> object:
            service = self._window._create_ui_automation_service()
            return service.execute_duplicate_removal_playlist_repair(
                confirmation_id=confirmation,
                progress=progress,
            )

        if self._runner.start("execute", work):
            self._preview = None

    def _refused(self) -> bool:
        if reason := self._write_refusal():
            self.status.setText(reason)
            return True
        return False

    def _undo(self) -> None:
        operation_id = self._undo_id
        if operation_id is None or self._refused():
            return
        spec = WriteConfirmationSpec(
            title="Undo playlist repair",
            eyebrow="Changes Plex",
            summary="Restore the affected entries from this repair's verified receipt.",
            rows=(),
            steps=("Check the affected playlists and restore the entries this repair changed.",),
        )
        if not confirm_write(self, spec) or self._refused():
            return

        def work(_progress: Progress) -> object:
            service = self._window._create_ui_automation_service()
            return service.undo_duplicate_removal_playlist_repair(operation_id)

        self._runner.start("undo", work)

    def _progress(self, _phase: str, done: int, total: int, message: str) -> None:
        self.status.setText(f"{message} · {done:,} of {total:,}" if total else message)

    def _update_buttons(self, _busy: bool = False) -> None:
        self.apply_button.setVisible(self._preview is not None)
        self.apply_button.setEnabled(not self._runner.busy)
        self.undo_button.setVisible(bool(self._undo_id))
        self.undo_button.setEnabled(not self._runner.busy)
        self.close_button.setEnabled(not self._runner.busy)

    def reject(self) -> None:
        if not self._runner.busy:
            super().reject()
