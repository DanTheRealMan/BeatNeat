"""The Undo on a folded row confirms the exact individual writes."""

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0867_activity_group_undo import apply_one

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import activity_wiring
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_a_group_detail_confirms_only_the_chosen_song(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QPushButton

    service, items = _library(tmp_path, "details", 2)
    paths = [Path(item["path"]) for item in items]
    originals = [path.read_bytes() for path in paths]
    try:
        database = service.paths.database_path
        operations = tuple(apply_one(service, item) for item in items)
        written = [path.read_bytes() for path in paths]
    finally:
        service.close()
    window = MainWindow(create_session_factory(create_database(database)))
    qtbot.addWidget(window)
    window.show()
    try:
        window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
        workspace = window.activity_workspace
        key = "file:" + operations[-1]
        qtbot.waitUntil(lambda: workspace.row(key) is not None, timeout=15000)
        row = workspace.row(key)
        row.set_expanded(True)
        qtbot.waitUntil(lambda: row._detail is not None, timeout=15000)
        buttons = row.findChildren(QPushButton, "activityUndoItemButton")
        assert len(buttons) == 2
        assert row.action_button is not None
        song = next(button for button in buttons if paths[0].name in button.accessibleName())
        decisions: list[Any] = []

        def confirm(_parent: object, spec: Any, **_options: object) -> bool:
            decisions.append(spec)
            return len(decisions) == 2

        monkeypatch.setattr(activity_wiring, "confirm_write", confirm)
        song.click()
        # One line for each value that goes back, all of the chosen song.
        rows = decisions[0].rows
        assert {item.tooltip for item in rows} == {str(paths[0])}
        assert [(item.field, item.before, item.after) for item in rows] == [
            ("Title", "Synthetic Verified Title", "Synthetic Source"),
            ("Album", "Synthetic Verified Album", "Synthetic Source Album"),
            ("Date", "2026-01-01", "none"),
            (
                "MusicBrainz identifiers",
                "Set: MusicBrainz release (album) id, MusicBrainz release group id, "
                "MusicBrainz recording (track) id, MusicBrainz release type, "
                "MusicBrainz release status, MusicBrainz release country",
                "Tags from the verified backup",
            ),
        ]
        assert [path.read_bytes() for path in paths] == written
        song.click()
        qtbot.waitUntil(lambda: "Undone" in workspace.status_label.text(), timeout=30000)
        assert [path.read_bytes() for path in paths] == [originals[0], written[1]]
        assert len(decisions) == 2
    finally:
        window.close()


def test_activity_offers_undo_on_a_group_of_individual_writes(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    service, items = _library(tmp_path, "folded", 2)
    paths = [Path(item["path"]) for item in items]
    before = [path.read_bytes() for path in paths]
    try:
        database = service.paths.database_path
        operations = tuple(apply_one(service, item) for item in items)
        written = [path.read_bytes() for path in paths]
    finally:
        service.close()
    window = MainWindow(create_session_factory(create_database(database)))
    qtbot.addWidget(window)
    window.resize(1080, 680)
    window.show()
    try:
        window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
        workspace = window.activity_workspace
        key = "file:" + operations[-1]
        qtbot.waitUntil(lambda: workspace.row(key) is not None, timeout=15000)
        row = workspace.row(key)
        assert row.entry.operation_ids == operations[::-1]
        assert row.action_button is not None and row.action_button.text() == "Undo…"
        decisions: list[Any] = []

        def confirm(_parent: object, spec: Any, **_options: object) -> bool:
            decisions.append(spec)
            return len(decisions) == 2

        monkeypatch.setattr(activity_wiring, "confirm_write", confirm)
        row.action_button.click()
        qtbot.waitUntil(lambda: "cancelled" in workspace.status_label.text(), timeout=15000)
        assert [path.read_bytes() for path in paths] == written
        # The lines of each song's values, newest song first.
        rows = decisions[0].rows
        assert list(dict.fromkeys(item.tooltip for item in rows)) == [
            str(path) for path in paths[::-1]
        ]
        assert [item.after for item in rows if item.field == "Title"] == [
            "Old title 1",
            "Synthetic Source",
        ]
        assert "Bulk Apply" not in decisions[0].summary
        workspace.row(key).action_button.click()
        qtbot.waitUntil(lambda: "2 put back" in workspace.status_label.text(), timeout=30000)
        assert [path.read_bytes() for path in paths] == before
        assert window.activity_controller.batch_undo.job.state == "finished"
    finally:
        window.close()
