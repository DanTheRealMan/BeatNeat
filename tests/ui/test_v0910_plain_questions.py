"""0.9.10: the Undo of a Review Apply asks in plain words, and a step's "!" says what it means."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QTableWidget

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import review_messages as words
from beatneat.ui.apply_undo_question import apply_undo_question
from beatneat.ui.duplicates_workspace import DuplicatesCallbacks, DuplicatesWorkspace
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, StepRail
from beatneat.ui.write_confirmation import StructuredWriteDialog

HOME = Path("C:/Music/Mara Quill/Paper Moons")


def test_undo_of_a_batch_names_each_file_and_has_no_empty_column(qtbot: Any) -> None:
    moved = Path("C:/Music/Mara Quill/Paper Moons (2019)/02 Tide.mp3")
    spec = apply_undo_question(
        [(HOME / "01 Shoreline.mp3", HOME / "01 Shoreline.mp3"), (moved, HOME / "02 Tide.mp3")],
        lyrics=[HOME / "01 Shoreline.lrc"],
        playlists=[HOME.parent / "Evening.m3u"],
        covers=True,
    )
    assert spec.title == "Undo these Review changes" and spec.confirm_label == "Put back 2 files"
    first, second, lyrics, playlist = spec.rows
    assert first.track == str(Path("Paper Moons", "01 Shoreline.mp3"))
    assert (first.field, first.before, first.after) == (
        "Song",
        "as Review wrote it",
        "its original",
    )
    assert first.tooltip == str(HOME / "01 Shoreline.mp3")  # the whole path on hover
    assert second.after == f"its original, at {Path('Paper Moons', '02 Tide.mp3')}"
    assert lyrics.after == "goes to the recovery folder" and playlist.field == "Playlist"
    everything = " ".join([spec.title, spec.summary, *spec.steps, *spec.unchanged])
    for word in ("Bulk", "Committed", "Immutable", "transaction", "batch"):
        assert word not in everything
    dialog = StructuredWriteDialog(spec)
    qtbot.addWidget(dialog)
    table = dialog.panel.findChild(QTableWidget)
    assert table is not None
    texts = [
        [table.item(row, column).text() for column in range(table.columnCount())]
        for row in range(4)
        if table.item(row, 1) is not None
    ]
    assert texts and all(all(line) for line in texts)


def test_undo_of_one_song_says_so() -> None:
    song = HOME / "01 Shoreline.mp3"
    spec = apply_undo_question([(song, song)])
    assert spec.title == "Undo this Review change" and len(spec.rows) == 1
    assert spec.summary.startswith("Puts 1 file back as it was before Apply")
    assert words.REVIEW_UNDO_COVERS() not in spec.steps


def test_a_steps_exclamation_mark_says_what_it_means(qtbot: Any) -> None:
    steps = StepRail()
    qtbot.addWidget(steps)
    steps.set_current(PAGE_REVIEW + 1, partial={PAGE_CHECK, PAGE_REVIEW})
    marks = [
        (mark.text(), mark.parentWidget().toolTip())
        for mark in steps.marks
        if mark.parentWidget() is not None
    ]
    assert marks[PAGE_CHECK] == marks[PAGE_REVIEW] == ("!", words.TOOL_PAGE_STEP_PARTIAL_TIP())
    assert marks[0] == ("", "")
    steps.set_current(PAGE_CHECK, stopped=True)
    assert steps.marks[PAGE_CHECK].parentWidget().toolTip() == words.TOOL_PAGE_STEP_STOPPED_TIP()


def test_duplicates_counts_nothing_before_the_first_comparison(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    page = DuplicatesWorkspace(factory, DuplicatesCallbacks())
    qtbot.addWidget(page)
    page.set_tab_count(0, 4)  # the groups the Library already knows of
    assert page.summary_label.isHidden() and not page.summary_label.text()
    assert not page.status_label.isHidden()  # "Not compared yet in this session."
    for tab in (1, 0):
        page.tabs.setCurrentIndex(tab)
        assert page.summary_label.isHidden()
    page.set_groups((), more=False)  # compared, and nothing found
    assert not page.summary_label.isHidden() and "0 groups" in page.summary_label.text()


def test_manual_tag_undo_names_the_edit():
    song = HOME / "Song.mp3"
    spec = apply_undo_question([(song, song)], tag_edit=True)
    assert spec.title == "Undo this tag edit"
    assert "Review" not in " ".join([spec.summary, *spec.steps, spec.reversibility])
    assert spec.rows[0].before == "Edited tags"
