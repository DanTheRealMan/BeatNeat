"""Activity replaces its own in-progress lines on completion."""

from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0865_review_saved_covers import _library, _window
from tests.ui.test_v0865_verify_approvals_probes import _an_owed_cover

from beatneat.application.saved_cover_writes import owed_saved_covers
from beatneat.ui import activity_wiring


def test_undo_finishes_on_activity_too(qtbot: Any, tmp_path: Path) -> None:
    factory, _songs = _library(tmp_path, ("Harbour",), same_tags=False)
    window = _window(qtbot, factory, tmp_path)
    activity = window.activity_controller
    workspace = window.activity_workspace
    workspace.show_notice("Undoing: A change…")
    activity._on_tool_undone("review.undo", {})
    assert "Undone" in workspace.status_label.text()


def test_batch_undo_result_on_activity(qtbot: Any, tmp_path: Path) -> None:
    factory, _songs = _library(tmp_path, ("Harbour",), same_tags=False)
    window = _window(qtbot, factory, tmp_path)
    activity = window.activity_controller
    workspace = window.activity_workspace
    workspace.show_notice("Undoing: A stopped batch…")
    activity._batch_undo_done({"undone_count": 2, "message": "2 put back."})
    assert "2 put back." in workspace.status_label.text()


@pytest.mark.parametrize("case", ["written", "waiting", "off", "newer"])
def test_local_cover_result_on_activity(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    factory, _target = _an_owed_cover(qtbot, monkeypatch, tmp_path)
    window = _window(qtbot, factory, tmp_path)
    window._user_settings = window._user_settings.model_copy(
        update={
            "field_policy_cover": "never_change" if case == "waiting" else "propose",
            "embed_artwork": case != "off",
            "backup_directory": str(tmp_path / "backups"),
        }
    )
    monkeypatch.setattr(activity_wiring, "confirm_write", lambda *_args, **_options: True)
    activity = window.activity_controller
    with factory() as session:
        activity._owed_covers = tuple(owed_saved_covers(session))
    assert len(activity._owed_covers) == 1
    activity.write_saved_covers()
    line = window.activity_workspace.status_label
    assert "1 confirmed cover" in line.text()
    if case == "newer":
        window.activity_workspace.show_notice("A later action")
    status = window.review_page.cover_art_metadata_status
    expected = {"off": "embedding is off", "waiting": "Cover waiting:"}.get(case, "embedded")
    qtbot.waitUntil(
        lambda: expected in status.text() and window._artwork_mutation_thread is None,
        timeout=20_000,
    )
    if case == "newer":
        assert line.text() == "A later action"
        assert not activity._local_cover_ids
    else:
        assert expected in line.text()
