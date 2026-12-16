"""Probes of the second 0.8.67 review (T1064): the grouped Undo as the desktop runs it.

Invented songs only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0867_activity_group_undo import apply_one

from beatneat.application import activity_feed
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import activity_wiring
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_the_desktops_continue_finishes_a_paused_undo_of_a_large_row(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Activity reads the newest 1,000 file changes (here: 6). The person pauses the Undo of a
    row of five after two songs and presses Continue. The desktop previews what is left again,
    and that preview no longer finds the row: each song put back took a place in the window."""

    service, items = _library(tmp_path, "large", 5)
    paths = [Path(item["path"]) for item in items]
    before = [path.read_bytes() for path in paths]
    try:
        database = service.paths.database_path
        operations = tuple(apply_one(service, item) for item in items)
    finally:
        service.close()
    monkeypatch.setattr(activity_feed, "MAX_HEAD_LIMIT", 6)
    monkeypatch.setitem(activity_feed.read_activity.__kwdefaults__, "head_limit", 6)
    monkeypatch.setitem(activity_feed.find_entry.__kwdefaults__, "head_limit", 6)
    window = MainWindow(create_session_factory(create_database(database)))
    qtbot.addWidget(window)
    window.resize(1080, 680)
    window.show()
    try:
        controller = window.activity_controller
        original = AutomationService.undo_review_apply
        done: list[str] = []

        def pause_after_two(self: Any, operation_id: str, **options: Any) -> Any:
            result = original(self, operation_id, **options)
            done.append(operation_id)
            if len(done) == 2:
                assert controller.batch_undo.job.pause()
            return result

        monkeypatch.setattr(AutomationService, "undo_review_apply", pause_after_two)
        monkeypatch.setattr(activity_wiring, "confirm_write", lambda *_args, **_options: True)
        window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
        workspace = window.activity_workspace
        key = "file:" + operations[-1]
        qtbot.waitUntil(lambda: workspace.row(key) is not None, timeout=15000)
        workspace.row(key).action_button.click()

        def idle() -> bool:
            return not controller._batch_runner.busy and not controller.batch_undo.running

        qtbot.waitUntil(lambda: len(done) == 2 and idle(), timeout=30000)
        print("paused:", workspace.status_label.text())
        assert controller.batch_undo.job.can_continue()
        assert controller.batch_undo.job.continue_()
        qtbot.waitUntil(idle, timeout=30000)
        qtbot.wait(300)
        print("continued:", workspace.status_label.text())
        assert [path.read_bytes() for path in paths] == before
    finally:
        window.close()
