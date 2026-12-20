"""A written proposal is history, including after Undo restores the previous tags."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


@pytest.mark.parametrize("undo", [True, False], ids=["undone", "written"])
def test_review_explains_why_the_old_approval_cannot_be_decided_again(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-review-history")
    song = seeded.source_path
    original = song.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(song, seeded.candidate_id)
        preview = service.preview_review_apply(song, seeded.candidate_id)
        receipt = service.execute_review_apply(
            song, seeded.candidate_id, confirmation_id=preview["confirmation_id"]
        )
        assert song.read_bytes() != original
        if undo:
            service.undo_review_apply(receipt["operation_id"])
            assert song.read_bytes() == original
    finally:
        service.close()

    # Reopen the desktop after the write. No pending selection read or refresh holds the buttons.
    factory = create_session_factory(create_database(seeded.app_paths.database_path))
    window = MainWindow(factory, user_settings=UserSettings(review_start_state="all"))
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    page = window.review_page
    page.review_table.selectRow(0)
    item = window.review_queue_controller.review_item_at_row(0)
    assert (item.review_state, item.candidate_status) == ("not_ready", "applied")
    selection = window.review_selection_controller
    assert not selection.selection_pending
    assert not window.review_queue_controller._review_rows_predate_write
    assert not page.approve_button.isEnabled() and not page.reject_button.isEnabled()
    guidance = page.review_operator_guidance.text()
    if undo:
        assert guidance.startswith("Undone") and "Research again" in guidance
        for control in (page.approve_button, page.reject_button, page.approve_and_apply_button):
            assert "Research again" in control.toolTip()
    else:
        assert guidance == "Applied"
    requested: list[tuple[Path, ...]] = []
    monkeypatch.setattr(selection, "start_review_deep_research", requested.append)
    assert page.research_selected_review_action.isEnabled()
    page.research_selected_review_action.trigger()
    assert requested == [(song,)]
