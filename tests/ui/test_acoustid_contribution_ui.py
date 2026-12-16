from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton, QWidget


def test_contribution_dialog_waits_for_explicit_confirmation(qtbot, tmp_path: Path):
    from beatneat.ui.acoustid_contribution_dialog import AcoustIdContributionDialog

    path = tmp_path / "Synthetic song.mp3"
    calls = []

    class Service:
        def invoke(self, name, arguments):
            calls.append((name, arguments))
            if name.endswith(".preview"):
                return {
                    "confirmation_id": "a" * 32,
                    "destination": "https://api.acoustid.org/v2/submit",
                    "fields": {
                        "fingerprint": "AQAA-synthetic",
                        "duration": 180,
                        "mbid": "12345678-1234-4234-9234-123456789abc",
                    },
                }
            return {"status": "queued", "submission_id": 42}

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = AcoustIdContributionDialog(parent, Service, path)
    dialog.show()
    send = dialog.findChild(QPushButton, "confirmAcoustidContributionButton")
    assert send is not None
    assert not send.isEnabled()
    qtbot.waitUntil(send.isEnabled, timeout=5000)
    assert [operation for operation, _ in calls] == ["review.acoustid_contribution.preview"]
    details = dialog.findChild(QPlainTextEdit, "acoustidContributionPayload")
    assert details is not None
    assert "AQAA-synthetic" in details.toPlainText()
    assert "180" in details.toPlainText()
    assert "12345678-1234-4234-9234-123456789abc" in details.toPlainText()
    qtbot.mouseClick(send, Qt.MouseButton.LeftButton)
    status = dialog.findChild(QLabel, "acoustidContributionStatus")
    assert status is not None
    qtbot.waitUntil(lambda: "42" in status.text(), timeout=5000)
    assert calls == [
        ("review.acoustid_contribution.preview", {"path": str(path)}),
        ("review.acoustid_contribution.execute", {"path": str(path), "confirmation_id": "a" * 32}),
    ]
    assert not send.isEnabled()
