"""The desktop Review dialog for one unrecognized track."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import cast

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.recognition_preflight import PilotOffer, RecognitionPilot
from beatneat.db.recognition_repository import RecognitionEvidence
from beatneat.ui import messages_pages as words
from beatneat.ui.action_availability import report_blocker, set_action_blocker, waits_for
from beatneat.ui.closing import accepted
from beatneat.ui.recognition_evidence import AUDD_EVIDENCE_LABEL, recognition_evidence_text
from beatneat.ui.recognition_preflight import RecognitionPreviewDialog
from beatneat.ui.service_task import TaskRunner


class RecognitionReviewDialog(QDialog):
    """Read saved evidence or prepare, audition and approve one paid excerpt."""

    def __init__(
        self,
        parent: QWidget,
        pilot: RecognitionPilot,
        source: Path,
        *,
        audition: Callable[[bytes], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("recognitionReviewDialog")
        self.setWindowTitle("Review AudD recognition")
        self.setAccessibleName("Review AudD recognition for one track")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._source = source
        self._pilot = pilot
        self._audition = audition
        self._finished_attempt = False
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._show_result)
        self._runner.failed.connect(self._show_error)

        layout = QVBoxLayout(self)
        label = QLabel(source.name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        self.status = QLabel("Reading saved recognition evidence…")
        self.status.setObjectName("recognitionReviewStatus")
        self.status.setAccessibleName("AudD recognition status")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        controls = QFormLayout()
        self.start = _seconds("Excerpt start", 0, 86_400, 0)
        self.length = _seconds("Excerpt length", 0.001, 10, 10)
        controls.addRow("Start", self.start)
        controls.addRow("Length", self.length)
        layout.addLayout(controls)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.prepare = buttons.addButton("Preview excerpt…", QDialogButtonBox.ButtonRole.ActionRole)
        self.prepare.setObjectName("recognitionPrepareExcerpt")
        self.prepare.setMinimumHeight(24)
        self.prepare.setAutoDefault(False)
        set_action_blocker(self.prepare, waits_for("reading the saved recognition evidence"))
        self.prepare.clicked.connect(self._prepare)
        buttons.rejected.connect(self.reject)
        close = buttons.button(QDialogButtonBox.StandardButton.Close)
        if close is not None:
            close.setMinimumHeight(24)
        layout.addWidget(buttons)

        self._runner.start("read", lambda _: pilot.read_evidence(source))

    def _prepare_blocker(self) -> str:
        if self._finished_attempt:
            return "This track already has a saved recognition result."
        if self._runner.busy:
            phase = {
                "read": "reading the saved recognition evidence",
                "preview": "preparing the excerpt",
                "submit": "the approved AudD recognition request",
            }.get(self._runner.phase, "the recognition job")
            return waits_for(phase)
        return ""

    @Slot()
    def _prepare(self) -> None:
        if report_blocker(self._prepare_blocker(), self.status.setText):
            return
        start_ms = round(self.start.value() * 1000)
        length_ms = round(self.length.value() * 1000)
        pilot, source = self._pilot, self._source
        set_action_blocker(self.prepare, waits_for("preparing the excerpt"))
        self.status.setText("Preparing the exact local excerpt…")
        self._runner.start(
            "preview", lambda _: pilot.prepare(source, start_ms=start_ms, length_ms=length_ms)
        )

    @Slot(str, object)
    def _show_result(self, phase: str, result: object) -> None:
        if phase == "preview" and isinstance(result, PilotOffer):
            self._audition_offer(result)
        elif isinstance(result, dict):
            self._finished_attempt = True
            set_action_blocker(self.prepare, self._prepare_blocker())
            self._show_evidence(cast(RecognitionEvidence, result))
        elif phase == "read":
            self.status.setText("Choose an excerpt from this unidentified track.")
            set_action_blocker(self.prepare, "")

    def _audition_offer(self, offer: PilotOffer) -> None:
        dialog = RecognitionPreviewDialog(offer.preview, self, audition=self._audition, offer=offer)
        approved = accepted(dialog) and dialog.approved
        dialog.deleteLater()
        if not approved:
            self.status.setText("Excerpt approval cancelled. No audio sent.")
            set_action_blocker(self.prepare, "")
            return
        set_action_blocker(self.prepare, waits_for("the approved AudD recognition request"))
        self.status.setText("Sending the approved excerpt to AudD…")
        pilot = self._pilot
        self._runner.start("submit", lambda _: pilot.submit(offer, auditioned_and_approved=True))

    @Slot(str, str)
    def _show_error(self, phase: str, message: str) -> None:
        message = message.replace(words.PAID_REFUSAL.text, words.PAID_REFUSAL())
        self.status.setText(message)
        if phase == "preview":
            set_action_blocker(self.prepare, "")
        else:
            set_action_blocker(self.prepare, message)

    def _show_evidence(self, evidence: RecognitionEvidence) -> None:
        text = recognition_evidence_text(evidence)
        charged = evidence["charged"]
        charge_note = (
            "Charge unconfirmed."
            if charged is None
            else "AudD reported using one credit."
            if charged
            else "This attempt counts as uncharged."
        )
        self.status.setText(f"{AUDD_EVIDENCE_LABEL}\n{text}\n{charge_note}")

    def reject(self) -> None:
        if not self._runner.busy:
            super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._runner.busy:
            event.ignore()
        else:
            super().closeEvent(event)


def _seconds(label: str, minimum: float, maximum: float, default: float) -> QDoubleSpinBox:
    control = QDoubleSpinBox()
    control.setAccessibleName(label)
    control.setRange(minimum, maximum)
    control.setDecimals(3)
    control.setValue(default)
    control.setSuffix(" s")
    control.setMinimumHeight(24)
    return control
