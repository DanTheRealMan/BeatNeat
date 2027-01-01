from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PySide6.QtWidgets import QWidget

from beatneat.ui.lossy_origin_dialog import AudioOriginDialog


class _AuditService:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.audits = 0
        self.operation_runs = SimpleNamespace(background=False, stop=lambda: None)

    def derived_writes_allowed(self) -> bool:
        return True

    def submit_operation_run(
        self, operation: str, arguments: dict[str, object], *, transport: str
    ) -> dict[str, object]:
        assert operation == "library.lossy_origin.audit"
        assert transport == "desktop"
        self.audits += 1
        return {"status": "completed", "result": {"measured": 1, "reused": 0}}

    def list_lossy_origin(self, **_kwargs: Any) -> dict[str, object]:
        return {
            "offset": 0,
            "total": 1,
            "count": 1,
            "csv": "path,verdict\n",
            "items": [
                {
                    "path": str(self.path),
                    "label": "Upsampled",
                    "cutoff_hz": 21_200,
                    "confidence": "moderate",
                    "evidence": "A measured cutoff near CD frequency.",
                }
            ],
        }


def test_audio_origin_dialog_lists_audited_cutoff_and_confidence(
    qtbot: Any, tmp_path: Path
) -> None:
    window = QWidget()
    qtbot.addWidget(window)
    service = _AuditService(tmp_path / "Track.flac")
    changed: list[bool] = []
    dialog = AudioOriginDialog(window, lambda: service, lambda: changed.append(True))
    dialog.show()
    dialog.start_button.click()
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 1)
    assert service.audits == 1
    assert changed == [True]
    assert dialog.table.item(0, 1).text() == "Upsampled"
    assert dialog.table.item(0, 2).text() == "21.2 kHz"
    assert dialog.table.item(0, 3).text() == "Moderate"
    dialog.table.selectRow(0)
    assert dialog.spectrogram_button.isEnabled()
    dialog.shutdown()
