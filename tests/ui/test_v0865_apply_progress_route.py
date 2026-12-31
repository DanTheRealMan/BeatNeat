"""A running Review Apply reports progress exactly once."""

from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Any, cast

import pytest
from tests.ui.test_v08xw_review_why_panel import _library

from beatneat.config import UserSettings
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.server_review_apply import ServerReviewApply

if TYPE_CHECKING:
    from beatneat.db.writer_lease import LeaseHolder


@pytest.mark.parametrize("preflight", [True, False], ids=["preflight", "write"])
def test_apply_activity_never_repeats_running_status_under_the_decisions(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, preflight: bool
) -> None:
    window = MainWindow(_library(tmp_path), user_settings=UserSettings(plex_enabled=False))
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    # An Apply starts from a row that shows; the first row to arrive clears the line.
    qtbot.waitUntil(lambda: window.review_selection.review_path is not None, timeout=20_000)
    page = window.review_page
    controller = window.review_apply_controller
    release = Event()
    path = tmp_path / "Synthetic change.mp3"

    def stop() -> object:
        release.wait(30)
        raise ValueError("Synthetic progress probe complete")

    def held_write(callback: Any) -> object:
        callback(1, 2, str(path))
        return stop()

    monkeypatch.setattr(window, "_has_active_job", lambda **_kwargs: False)
    monkeypatch.setattr(window, "_show_operation_warning", lambda *_args: None)
    monkeypatch.setattr(window, "_show_operation_failure", lambda *_args, **_kwargs: None)
    try:
        page.review_action_status.setText("Earlier Apply completed")
        if preflight:
            controller._start_file_preflight(
                stop,
                action="bulk_apply",
                status="Preparing exact Bulk Apply preview for 2 files\u2026",
                protected_paths=(path,),
            )
        else:
            controller._start_file_mutation(
                stop,
                action="bulk_apply",
                status="Applying reviewed changes to 2 files\u2026",
                total_units=2,
                progress_action=held_write,
                protected_paths=(path,),
            )
        assert page.review_progress.busy
        initial = page.review_action_status.text()
        if not preflight:
            qtbot.waitUntil(lambda: "Synthetic change.mp3" in page.review_progress.text())
            assert "1 of 2" in page.review_progress.text()
        progress = page.review_progress.text()
        footer = page.review_action_status.text()
    finally:
        release.set()
        qtbot.waitUntil(lambda: not controller.busy(), timeout=20_000)
        result = page.review_action_status.text()
        window.close()
    assert initial == footer == "Earlier Apply completed"
    if preflight:
        assert "Checking approved songs" in progress
        assert controller.preflight_job.label == "Checking approved songs"
        assert "Applying" not in progress
    else:
        assert "Applying" in progress
    assert result


def test_server_running_progress_leaves_the_last_review_result_visible(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(_library(tmp_path), user_settings=UserSettings(plex_enabled=False))
    qtbot.addWidget(window)
    server = ServerReviewApply(window)
    page = window.review_page
    page.review_action_status.setText("Earlier Apply completed")
    monkeypatch.setattr(server._task, "start", lambda *_args: None)
    try:
        server._running("Song.mp3", title="Checking approved songs")
        assert server.job.label == page.review_progress.title == "Checking approved songs"
        server._running("Writing tags", title="Applying Review changes")
        assert server.job.label == page.review_progress.title == "Applying Review changes"
        server._settled("Earlier Apply completed")
        server.undo("review.undo", "operation", (tmp_path / "Song.mp3",), cast("LeaseHolder", None))
        assert page.review_action_status.text() == "Earlier Apply completed"
        server._progress("undo", 1, 2, "Restoring Song.mp3")
        assert "1 of 2" in page.review_progress.text()
        assert "Song.mp3" in page.review_progress.text()
        assert page.review_action_status.text() == "Earlier Apply completed"
    finally:
        server._settled("Undo finished.")
        window.close()
    assert not page.review_progress.busy
    assert page.review_action_status.text().endswith("Undo finished.")
