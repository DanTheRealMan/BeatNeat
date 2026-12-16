from __future__ import annotations

import wave
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog
from pytestqt.qtbot import QtBot

from beatneat.application.recognition_preflight import (
    RecognitionCharge,
    RecognitionMatch,
    RecognitionPreflight,
)
from beatneat.ui.recognition_preflight import RecognitionEvidencePanel, RecognitionPreviewDialog


def test_preview_auditions_and_approves_exact_bytes_before_displaying_fake_evidence(
    tmp_path: Path, qtbot: QtBot
) -> None:
    source = tmp_path / "synthetic.wav"
    with wave.open(str(source), "wb") as writer:
        writer.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        writer.writeframes(bytes(32000))
    session = RecognitionPreflight(
        source, cost_cap=RecognitionCharge("EUR", Decimal("0.032")), max_excerpt_ms=750
    )
    preview = session.prepare(
        start_ms=100, length_ms=500, quote=RecognitionCharge("EUR", Decimal("0.018"))
    )
    auditioned: list[bytes] = []
    dialog = RecognitionPreviewDialog(preview, audition=auditioned.append)
    qtbot.addWidget(dialog)
    dialog.show()

    assert "EUR 0.018" in dialog.cost_label.text()
    assert "EUR 0.032" in dialog.cost_label.text()
    assert "0.100" in dialog.scope_label.text()
    assert "0.600" in dialog.scope_label.text()
    assert not dialog.approve_button.isEnabled()
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    dialog.rights_checkbox.setChecked(True)
    assert not dialog.approve_button.isEnabled()
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted

    qtbot.mouseClick(dialog.play_button, Qt.MouseButton.LeftButton)
    assert auditioned == [preview.excerpt.wav_bytes]
    assert dialog.approve_button.isEnabled()
    dialog.rights_checkbox.setChecked(False)
    assert not dialog.approve_button.isEnabled()
    dialog.rights_checkbox.setChecked(True)
    qtbot.mouseClick(dialog.approve_button, Qt.MouseButton.LeftButton)
    approval = session.approve(preview, confirmed=dialog.result() == QDialog.DialogCode.Accepted)

    def fake(clip: bytes) -> RecognitionMatch:
        assert clip == auditioned[0]
        return RecognitionMatch("<b>Literal mock title</b>", "Mock artist")

    evidence = RecognitionEvidencePanel(session.recognize_with_fake(approval, fake))
    qtbot.addWidget(evidence)
    assert "Simulated" in evidence.source_label.text()
    assert evidence.match_label.text() == "<b>Literal mock title</b> — Mock artist"
    assert evidence.match_label.textFormat() == Qt.TextFormat.PlainText
