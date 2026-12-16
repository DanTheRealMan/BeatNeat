"""Local, completed-playback approval of an exact recognition excerpt."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import TYPE_CHECKING

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt, QUrl
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.recognition_preflight import (
    PilotOffer,
    RecognitionPreview,
    SimulatedRecognitionEvidence,
)

if TYPE_CHECKING:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer


class RecognitionPreviewDialog(QDialog):
    """Audition and explicitly approve the exact offer in the local desktop."""

    def __init__(
        self,
        preview: RecognitionPreview,
        parent: QWidget | None = None,
        *,
        audition: Callable[[bytes], None] | None = None,
        offer: PilotOffer | None = None,
    ) -> None:
        super().__init__(parent)
        prepaid = offer is not None
        self.setWindowTitle(
            "Review AudD recognition excerpt" if prepaid else "Review simulated recognition excerpt"
        )
        self.setAccessibleName(self.windowTitle())
        self._clip = preview.excerpt.wav_bytes
        self._audition = audition
        self._auditioned = False
        self._buffer: QBuffer | None = None
        self._audio_output: QAudioOutput | None = None
        self._player: QMediaPlayer | None = None

        layout = QVBoxLayout(self)
        filename = QLabel(preview.source.path.name, self)
        filename.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(filename)

        start = preview.excerpt.start_frame / preview.excerpt.sample_rate
        end = start + preview.excerpt.frame_count / preview.excerpt.sample_rate
        self.scope_label = QLabel(f"Excerpt {start:.3f} to {end:.3f} seconds", self)
        layout.addWidget(self.scope_label)
        quote, cap = preview.quote, preview.cost_cap
        cost = f"Maximum quoted charge {quote.currency} {quote.amount}"
        if prepaid:
            cost += "\nThis lookup can use one prepaid credit."
        else:
            cost += f"\nCap per track {cap.currency} {cap.amount}"
        if offer is not None:
            price = offer.pricing
            remaining = Decimal(offer.remaining_microunits) / 1_000_000
            limit = Decimal(price.limit_microunits) / 1_000_000
            cost += (
                f"\nPrice from {price.quote_description}"
                f"\nSpending limit US${limit}. Remaining US${remaining}."
            )
        self.cost_label = QLabel(cost, self)
        self.cost_label.setTextFormat(Qt.TextFormat.PlainText)
        self.cost_label.setWordWrap(True)
        layout.addWidget(self.cost_label)
        self.privacy_label = QLabel(
            "AudD may reuse de-identified, aggregated content to improve its service. "
            "The retention period for the excerpt is unconfirmed.",
            self,
        )
        self.privacy_label.setTextFormat(Qt.TextFormat.PlainText)
        self.privacy_label.setWordWrap(True)
        layout.addWidget(self.privacy_label)
        self.privacy_label.setVisible(prepaid)

        self.play_button = QPushButton("Play excerpt", self)
        self.play_button.setAutoDefault(False)
        self.play_button.setMinimumHeight(24)
        self.play_button.clicked.connect(self._play)
        layout.addWidget(self.play_button)
        self.playback_status = QLabel("Play the entire excerpt to enable approval.", self)
        self.playback_status.setTextFormat(Qt.TextFormat.PlainText)
        self.playback_status.setWordWrap(True)
        layout.addWidget(self.playback_status)

        self.rights_checkbox = QCheckBox(
            "I heard this excerpt and have permission to send it to AudD."
            if prepaid
            else "I have permission to share this exact excerpt.",
            self,
        )
        self.rights_checkbox.setMinimumHeight(24)
        layout.addWidget(self.rights_checkbox)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.approve_button = buttons.addButton(
            "Send excerpt to AudD" if prepaid else "Approve excerpt",
            QDialogButtonBox.ButtonRole.AcceptRole,
        )
        self.approve_button.setAutoDefault(False)
        self.approve_button.setMinimumHeight(24)
        self.approve_button.setEnabled(False)
        self.rights_checkbox.toggled.connect(self._update_approval)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if cancel_button is not None:
            cancel_button.setMinimumHeight(24)
        layout.addWidget(buttons)
        self.finished.connect(self._stop_playback)

    @property
    def approved(self) -> bool:
        return self._auditioned and self.rights_checkbox.isChecked()

    def accept(self) -> None:
        if self.approved:
            super().accept()

    def _play(self) -> None:
        self._auditioned = False
        self._update_approval()
        if self._audition is not None:
            self._audition(self._clip)
            self._audition_completed()
            return
        if self._player is None:
            try:
                from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer
            except ImportError:
                self._playback_error("Audio playback is unavailable.")
                return
            output_device = QMediaDevices.defaultAudioOutput()
            if output_device.isNull():
                self._playback_error("There is no audio output for the excerpt.")
                return
            buffer = QBuffer(self)
            buffer.setData(QByteArray(self._clip))
            if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
                self._playback_error("The excerpt could not be opened.")
                return
            self._buffer = buffer
            self._audio_output = QAudioOutput(output_device, self)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self._audio_output)
            self._player.mediaStatusChanged.connect(self._media_status_changed)
            self._player.errorOccurred.connect(
                lambda _error, message: self._playback_error(message)
            )
            self._player.setSourceDevice(buffer, QUrl("recognition-excerpt.wav"))
        else:
            self._player.setPosition(0)
        self._player.play()

    def _media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if self._player is not None and status == self._player.MediaStatus.EndOfMedia:
            self._audition_completed()

    def _audition_completed(self) -> None:
        self._auditioned = True
        self.playback_status.setText("Excerpt playback complete.")
        self._update_approval()

    def _update_approval(self) -> None:
        self.approve_button.setEnabled(self._auditioned and self.rights_checkbox.isChecked())

    def _playback_error(self, message: str) -> None:
        self._auditioned = False
        self._update_approval()
        self.playback_status.setText(message or "The excerpt could not be played.")

    def _stop_playback(self) -> None:
        if self._player is not None:
            self._player.stop()


class RecognitionEvidencePanel(QWidget):
    """Show a local recognition result as attributed evidence."""

    def __init__(
        self, evidence: SimulatedRecognitionEvidence, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.source_label = QLabel("Simulated recognition evidence", self)
        layout.addWidget(self.source_label)
        match = evidence.match
        result = f"{match.title} — {match.artist}" if match else "No simulated match"
        self.match_label = QLabel(result, self)
        self.match_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.match_label)
