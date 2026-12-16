"""0.8.61: Duplicates says how many files with a video track it left out, and where to see them.

Files with a video track stay out of Duplicates by default. These tests cover the
setting *Files with a video track in Duplicates* (Leave out, Include) in Settings > Duplicates,
the note under the comparison's status with **Show in Library**, which opens Library on the State
filter *With a video track*, and the progress words while files are checked. Driven against fake
services.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox
from tests.ui.lazy_pages import build_page
from tests.ui.test_v08xl_duplicates_refresh import FakeService, _group, _settle

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.duplicate_copies_settings import VIDEO_TRACKS_ROW, DuplicateCopiesSettingsGroup
from beatneat.ui.duplicates_presenter import video_note_text, video_tracks_left_out
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

_LEFT_OUT = {
    "setting": "leave_out",
    "left_out": 2,
    "files": [
        {"path": "C:/Music/Videos/First song.m4a", "artist": "Neon Atlas", "title": "First song"},
        {"path": "C:/Music/Videos/Second song.mp4", "artist": "Neon Atlas", "title": "Second"},
    ],
}


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    window.resize(1440, 900)
    build_page(window, Workspace.DUPLICATES)
    yield window
    window.close()


class _VideoComparison(FakeService):
    """A comparison that left two files with a video track out."""

    def __init__(self, groups: list[dict[str, Any]], left_out: dict[str, Any]) -> None:
        super().__init__(groups)
        self.left_out = left_out

    def audit_duplicate_copies(self, **options: Any) -> dict[str, Any]:
        self.calls.append(("audit", options))
        if options.get("patterns") == "checkpoint":
            # 0.8.61 (compare-continue): no paused comparison to continue.
            return {"checkpoint": {"exists": False, "running": False, "can_continue": False}}
        progress = options.get("progress")
        if progress is not None and options.get("patterns") == "compare":
            progress(1, 2, "Checking files for a video track: 1 of 2.")
        return {
            "items": [dict(group) for group in self.groups],
            "offset": 0,
            "next_offset": None,
            "compared": True,
            "stale": False,
            "comparison_id": "c" * 32,
            "compared_at": "2026-11-27T16:10:00+00:00",
            "matching": len(self.groups),
            "summary": {"patterns": [], "video_tracks": self.left_out},
        }


def _compares(service: FakeService) -> list[dict[str, Any]]:
    return [
        options
        for name, options in service.calls
        if name == "audit" and options.get("patterns") == "compare"
    ]


def _use(window: MainWindow, service: FakeService) -> None:
    controller = window.duplicates_controller
    controller._hooks = dataclasses.replace(
        controller._hooks, service_factory=lambda: service, persistent_compare=True
    )
    window.navigation.setCurrentRow(Workspace.DUPLICATES)


def test_the_note_counts_the_files_left_out_and_opens_them_in_library(
    window: MainWindow, qtbot: Any
) -> None:
    service = _VideoComparison([_group()], _LEFT_OUT)
    _use(window, service)
    workspace = window.duplicates_workspace
    controller = window.duplicates_controller
    _settle(qtbot, lambda: not controller.busy())

    workspace.compare_again_button.click()
    _settle(qtbot, lambda: len(_compares(service)) == 1)
    _settle(qtbot, lambda: not controller.busy())

    assert workspace.video_note_row.isVisibleTo(workspace)
    note = workspace.video_note.text()
    assert note == video_note_text(2)
    assert note.startswith("2 files with a video track were left out of Duplicates.")
    assert "_" not in note  # plain words: no setting key or code
    button = workspace.video_note_button
    assert button.text() == "Show in Library" and button.accessibleName()
    assert button.minimumHeight() >= 24

    button.click()
    _settle(qtbot, lambda: window.navigation.currentRow() == Workspace.LIBRARY)
    pipeline = window.library_page.inventory_pipeline_filter
    assert pipeline.currentData() == "video_track"
    assert pipeline.currentText() == "With a video track"


def test_no_note_when_nothing_was_left_out(window: MainWindow, qtbot: Any) -> None:
    service = _VideoComparison([_group()], {"setting": "leave_out", "left_out": 0, "files": []})
    _use(window, service)
    workspace = window.duplicates_workspace
    controller = window.duplicates_controller
    _settle(qtbot, lambda: not controller.busy())
    workspace.compare_again_button.click()
    _settle(qtbot, lambda: len(_compares(service)) == 1)
    _settle(qtbot, lambda: not controller.busy())

    assert not workspace.video_note_row.isVisibleTo(workspace)


def test_the_video_check_progress_is_named(window: MainWindow) -> None:
    controller = window.duplicates_controller
    workspace = window.duplicates_workspace
    controller._slots["audit"].thread = object()  # a comparison is running
    try:
        controller._audit_stage = "Checking files for a video track: 120 of 9,314."
        controller._show_audit_progress(120, 9_314)
        assert workspace.status_label.text() == (
            "Checking files for a video track: 120 of 9,314 (nothing is changed)…"
        )
        controller._audit_stage = "Compared."
        controller._show_audit_progress(3, 10)
        # 0.8.61 (compare-continue): the shared progress line, counted over the whole scope.
        assert "3 of 10 groups of copies" in workspace.status_label.text()
    finally:
        controller._slots["audit"].thread = None


def test_the_left_out_count_is_read_from_a_page_or_a_saved_comparison() -> None:
    assert video_tracks_left_out({"video_tracks": {"left_out": 3}}) == 3
    assert video_tracks_left_out({"summary": {"video_tracks": {"left_out": 4}}}) == 4
    assert video_tracks_left_out({"summary": {"video_tracks": None}}) == 0
    assert video_tracks_left_out({}) == 0
    assert video_note_text(1).startswith("1 file with a video track was left out")


def test_the_setting_row_offers_leave_out_and_include(qtbot: Any) -> None:
    group = DuplicateCopiesSettingsGroup(UserSettings())
    combo = group.video_tracks
    qtbot.addWidget(combo)

    assert isinstance(combo, QComboBox)
    assert combo.objectName() == "duplicateCopiesVideoTracksComboBox"
    assert [combo.itemData(index) for index in range(combo.count())] == ["leave_out", "include"]
    assert combo.currentData() == "leave_out"
    assert combo.itemText(0).startswith("Leave out") and combo.itemText(1) == "Include"
    assert combo.accessibleName() and "_" not in combo.toolTip()
    assert VIDEO_TRACKS_ROW == "Files with a video track in Duplicates"
    assert group.values()["duplicate_copies_video_tracks"] == "leave_out"

    group.set_values(UserSettings(duplicate_copies_video_tracks="include"))
    assert group.values()["duplicate_copies_video_tracks"] == "include"
