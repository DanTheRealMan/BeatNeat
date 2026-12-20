from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QPlainTextEdit

from beatneat.config import UserSettings
from beatneat.ui.intake_inbox import IntakeInboxView
from beatneat.ui.integrity_settings import IntegritySettingsGroup


def test_inbox_rows_open_the_selected_proposal(qtbot: Any, tmp_path: Path) -> None:
    source = tmp_path / "Incoming" / "A track.flac"
    view = IntakeInboxView(
        lambda limit, offset: {
            "items": [
                {
                    "path": str(source),
                    "comparison": "Better than the matching library copy",
                    "library_path": str(tmp_path / "Music" / "A track.mp3"),
                    "review_state": "required",
                },
                {
                    "path": str(tmp_path / "Incoming" / "B track.flac"),
                    "comparison": "Waiting for comparison",
                    "library_path": None,
                    "review_state": "not_ready",
                },
            ],
            "total": 2,
            "offset": offset,
        }
    )
    qtbot.addWidget(view)
    view.show()
    view.reload()
    qtbot.waitUntil(lambda: view.table.rowCount() == 2)
    assert view.table.item(0, 1).text() == "Better than the matching library copy"
    view.table.sortItems(0, Qt.SortOrder.DescendingOrder)
    view.table.selectRow(0)
    assert not view.open_proposal.isEnabled()
    view.table.selectRow(1)
    with qtbot.waitSignal(view.proposal_requested) as signal:
        qtbot.mouseClick(view.open_proposal, Qt.MouseButton.LeftButton)
    assert signal.args == [str(source)]


def test_intake_controls_round_trip_absolute_folders_and_opt_in(qtbot: Any, tmp_path: Path) -> None:
    source = tmp_path / "Incoming"
    settings = UserSettings(intake_folders=[str(source)], intake_check_time="04:30")
    group = IntegritySettingsGroup(settings)
    folders = group.controls["intake_folders"]
    full_auto = group.controls["intake_full_auto"]
    qtbot.addWidget(folders)
    qtbot.addWidget(full_auto)
    assert isinstance(folders, QPlainTextEdit)
    assert folders.toPlainText() == str(source)
    assert isinstance(full_auto, QComboBox)
    assert full_auto.currentData() == "off"
    full_auto.setCurrentIndex(full_auto.findData("on"))
    assert UserSettings.model_validate(group.values()).intake_full_auto is True
