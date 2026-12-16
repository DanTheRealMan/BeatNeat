"""One explicit review and confirmation for the external AcoustID submission."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui.service_task import TaskRunner

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService


class AcoustIdContributionDialog(QDialog):
    """Show the exact values locally and send only after the named button is pressed."""

    def __init__(
        self, parent: QWidget, service_factory: Callable[[], AutomationService], path: Path
    ) -> None:
        super().__init__(parent)
        self.setObjectName("acoustidContributionDialog")
        self.setWindowTitle("Contribute to AcoustID")
        self.setAccessibleName("Confirm an AcoustID contribution")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.resize(640, 380)
        self._service_factory = service_factory
        self._path = path
        self._confirmation_id: str | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._show_result)
        self._runner.failed.connect(self._show_error)

        layout = QVBoxLayout(self)
        self._status = QLabel(f"Checking the reviewed fingerprint for {path.name}…")
        self._status.setObjectName("acoustidContributionStatus")
        self._status.setAccessibleName("AcoustID contribution status")
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        layout.addWidget(self._status)

        self._payload = QPlainTextEdit()
        self._payload.setObjectName("acoustidContributionPayload")
        self._payload.setAccessibleName("Exact values sent to AcoustID")
        self._payload.setReadOnly(True)
        layout.addWidget(self._payload, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close = buttons.button(QDialogButtonBox.StandardButton.Close)
        close.setMinimumHeight(24)
        close.setDefault(True)
        buttons.rejected.connect(self.reject)
        self._send = buttons.addButton("Send contribution", QDialogButtonBox.ButtonRole.ActionRole)
        self._send.setObjectName("confirmAcoustidContributionButton")
        self._send.setMinimumHeight(24)
        self._send.setAutoDefault(False)
        self._send.setEnabled(False)
        self._send.clicked.connect(self._confirm)
        layout.addWidget(buttons)
        self._runner.start(
            "preview",
            lambda _progress: service_factory().invoke(
                "review.acoustid_contribution.preview", {"path": str(path)}
            ),
        )

    @Slot(str, object)
    def _show_result(self, phase: str, result: dict[str, Any]) -> None:
        if phase == "preview":
            fields = result["fields"]
            self._payload.setPlainText(
                f"Destination: {result['destination']}\n"
                f"Duration: {fields['duration']} seconds\n"
                f"MusicBrainz recording ID: {fields['mbid']}\n\n"
                f"Chromaprint fingerprint:\n{fields['fingerprint']}"
            )
            self._status.setText(
                "AcoustID will receive the values below with the two stored AcoustID keys. "
                "The contribution is permanent."
            )
            self._confirmation_id = result["confirmation_id"]
            self._send.setEnabled(True)
            return
        if result["status"] == "queued":
            self._status.setText(f"AcoustID queued contribution {result['submission_id']}.")
        elif result["status"] == "rejected":
            self._status.setText(
                "AcoustID refused the contribution. Check your keys before opening a new preview."
            )
        else:
            self._status.setText(
                "AcoustID may have received the contribution. Its receipt could not be verified."
            )

    @Slot(str, str)
    def _show_error(self, _phase: str, error: str) -> None:
        self._status.setText(error)

    @Slot()
    def _confirm(self) -> None:
        confirmation_id = self._confirmation_id
        if confirmation_id is None:
            return
        self._confirmation_id = None
        self._send.setEnabled(False)
        self._status.setText("Sending the confirmed contribution…")
        service_factory, path = self._service_factory, self._path
        self._runner.start(
            "execute",
            lambda _progress: service_factory().invoke(
                "review.acoustid_contribution.execute",
                {"path": str(path), "confirmation_id": confirmation_id},
            ),
        )

    def reject(self) -> None:
        if not self._runner.busy:
            super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._runner.busy:
            event.ignore()
        else:
            super().closeEvent(event)
