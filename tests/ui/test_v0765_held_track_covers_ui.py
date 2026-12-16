"""Desktop for 0.7.65 (C8): Settings > Library > Held tracks' covers, and the Full Auto summary."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.full_auto_panel import FullAutoDecisionPanel
from beatneat.ui.main_window import MainWindow


def test_the_held_track_cover_setting_saves_and_reloads(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    control = window.settings_controls.full_auto_reviewed_cover_on_hold_setting
    assert control.objectName() == "fullAutoReviewedCoverOnHoldCheckBox"
    assert control.isChecked() and control.accessibleName() and control.toolTip()
    control.setChecked(False)
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.full_auto_reviewed_cover_on_held_tracks is False
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert not reloaded.settings_controls.full_auto_reviewed_cover_on_hold_setting.isChecked()


def test_finished_panel_counts_covers_embedded_on_held_tracks(qtbot: Any, tmp_path: Path) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = tmp_path / "Railroad Earth - Mighty River.mp3"
    panel.begin((path,))
    panel.apply_event(
        {
            "event": "artwork_embedded_on_hold",
            "path": str(path),
            "outcome": "manual_release_review",
            "message": "The track stays held; its reviewed cover was embedded.",
        }
    )
    assert panel.queue_model.item(0, 3).text().startswith("Reviewed cover embedded")
    panel.set_finished(
        {
            "count": 1,
            "manual_release_review_count": 1,
            "artwork_embedded_on_hold_count": 1,
            "items": [
                {
                    "path": str(path),
                    "outcome": "manual_release_review",
                    "artwork_embedded_on_hold": True,
                }
            ],
        }
    )
    assert "1 held track(s) got their reviewed cover (cover only)" in panel.summary_label.text()
