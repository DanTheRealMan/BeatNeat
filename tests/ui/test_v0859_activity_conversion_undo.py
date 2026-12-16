"""0.8.59 integration: the leveling and conversion rows and their per-file Undo work together.

Recent activity's branch gave Audio leveling and Format conversion one row per run
(``format_conversion:<run>``); the polish branch gave such a row's details each file's own Undo
(the tool's). Here Activity's real rows open with those Undos, a run with files undone since
says so, and Home's opened row sends you to Activity for them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton, QWidget

from beatneat.application.activity_feed import (
    CONVERSION_UNDO_OPERATION,
    FORMAT_CONVERSION_JOURNAL,
    LEVELING_UNDO_OPERATION,
    detail_document,
    read_activity,
    read_activity_detail,
    read_home_activity,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal
from beatneat.ui.home_activity import HomeActivityRow

LEVEL_RUN, CONVERT_RUN = "1" * 32, "2" * 32
FIRST, SECOND, CONVERTED = "a" * 32, "b" * 32, "c" * 32


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _write(
    journal: RepairJournal, entry: str, run: str, path: str, target: str, *, leveling: bool
) -> None:
    details: dict[str, Any] = {"target": target, "recovery_root": "R:\\Recovery"}
    if leveling:
        details["write_kind"] = "audio_leveling"
    journal.append_many(
        (
            NewJournalEvent(entry, "STARTED", run, path, "Confirmed write started.", details),
            NewJournalEvent(entry, "STAGED", run, path, "Staged.", None),
            NewJournalEvent(entry, "COMMITTED", run, path, "Committed.", None),
        )
    )


def _seed(session_factory: SessionFactory) -> RepairJournal:
    journal = RepairJournal(session_factory, FORMAT_CONVERSION_SPEC)
    for entry, name in ((FIRST, "01 Track.flac"), (SECOND, "02 Track.flac")):
        path = f"M:\\Music\\Glasshouse\\{name}"
        _write(journal, entry, LEVEL_RUN, path, path, leveling=True)
    _write(
        journal,
        CONVERTED,
        CONVERT_RUN,
        "M:\\Music\\Paper Boats\\Paper Boats.wav",
        "M:\\Music\\Paper Boats\\Paper Boats.flac",
        leveling=False,
    )
    return journal


def _row(session_factory: SessionFactory, run: str) -> Any:
    entries = {entry.key: entry for entry in read_activity(session_factory).entries}
    return entries[f"format_conversion:{run}"]


def test_activitys_run_rows_open_with_each_files_own_undo(
    session_factory: SessionFactory,
) -> None:
    _seed(session_factory)
    leveled = _row(session_factory, LEVEL_RUN)
    assert leveled.journal == FORMAT_CONVERSION_JOURNAL and leveled.title == "Leveled 2 tracks"
    assert leveled.undo_operation is None  # the row itself has no Undo; its files do
    detail = read_activity_detail(session_factory, leveled)
    assert [(item.operation_id, item.undo_operation, item.title) for item in detail.undo_items] == [
        (FIRST, LEVELING_UNDO_OPERATION, "01 Track.flac"),
        (SECOND, LEVELING_UNDO_OPERATION, "02 Track.flac"),
    ]
    converted = read_activity_detail(session_factory, _row(session_factory, CONVERT_RUN))
    assert [(item.operation_id, item.undo_operation) for item in converted.undo_items] == [
        (CONVERTED, CONVERSION_UNDO_OPERATION)
    ]
    assert detail_document(converted)["undo_items"][0]["undo_operation"] == (
        CONVERSION_UNDO_OPERATION
    )


def test_a_run_with_a_file_undone_since_says_so_and_lists_it_undone(
    session_factory: SessionFactory,
) -> None:
    journal = _seed(session_factory)
    path = "M:\\Music\\Glasshouse\\01 Track.flac"
    journal.append_many(
        (
            NewJournalEvent(FIRST, "UNDO_STARTED", LEVEL_RUN, path, "Undo started.", None),
            NewJournalEvent(FIRST, "UNDONE", LEVEL_RUN, path, "Undone.", None),
        )
    )
    leveled = _row(session_factory, LEVEL_RUN)
    assert leveled.title == "Leveled 1 track"
    assert "1 undone since" in leveled.detail
    items = read_activity_detail(session_factory, leveled).undo_items
    assert [(item.operation_id, item.undone) for item in items] == [
        (FIRST, True),
        (SECOND, False),
    ]


def test_homes_opened_run_lists_its_files_and_points_to_activity_for_undo(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    _seed(session_factory)
    entries = {entry.key: entry for entry in read_home_activity(session_factory).entries}
    leveled = entries[f"format_conversion:{LEVEL_RUN}"]
    viewed: list[str] = []
    row = HomeActivityRow(
        leveled,
        first=True,
        can_undo=False,
        undo_enabled=False,
        undo_reason="",
        on_undo=lambda _entry: None,
        on_view=lambda entry: viewed.append(entry.key),
    )
    qtbot.addWidget(row)
    row.show()
    row.set_expanded(True)
    # Home shows the run's files with what each write did (no detail read is needed).
    assert len(row.findChildren(QWidget, "homeActivityKid")) == 2
    link = next(
        button
        for button in row.findChildren(QPushButton)
        if button.objectName() == "homeActivityMoreButton"
    )
    assert link.text() == "Undo single files in Activity"
    assert link.property("kind") == "quiet"
    link.click()
    assert viewed == [leveled.key]
