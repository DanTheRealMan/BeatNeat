"""Where Review leaves the keyboard, the selection and the decision after a refresh."""

from pathlib import Path

from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot
from tests.ui.test_main_window import _seed_review_candidate

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_review_continues_after_each_decision(qtbot: QtBot, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    songs = [tmp_path / f"Song {i}.mp3" for i in range(9)]
    for song in songs:
        _seed_review_candidate(factory, song, title=song.stem, provider="acoustid+musicbrainz")
    window = MainWindow(factory, defer_startup_work=True)
    qtbot.addWidget(window)
    window.resize(1460, 900)
    window.show()
    window.activateWindow()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    page = window.review_page
    table, queue = page.review_table, window.review_queue_controller
    buttons = window.review_workspace.state_segment.buttons

    def settled(count: int) -> None:
        qtbot.waitUntil(
            lambda: (
                page.review_model.rowCount() == count
                and not window.review_approvals_controller.busy()
                and not queue._review_queue_runner.busy
                and not window.review_selection_controller.selection_pending
            ),
            timeout=15_000,
        )

    def check_next(path: Path, message: str) -> None:
        assert table.hasFocus()
        assert [index.row() for index in table.selectionModel().selectedRows()] == [
            table.currentIndex().row()
        ]
        assert window.review_selection.review_path == path
        assert page.review_action_status.text() == message

    settled(9)
    paths = [Path(queue.review_item_at_row(i).path) for i in range(9)]
    table.selectRow(2)
    settled(9)
    qtbot.mouseClick(page.approve_button, Qt.MouseButton.LeftButton)
    settled(8)
    check_next(paths[3], "Approved. It waits under Approved for Apply.")

    qtbot.mouseClick(
        table.viewport(),
        Qt.MouseButton.LeftButton,
        pos=table.visualRect(page.review_model.index(1, 2)).center(),
    )
    qtbot.mouseClick(
        table.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ShiftModifier,
        pos=table.visualRect(page.review_model.index(3, 2)).center(),
    )
    settled(8)
    assert len(table.selectionModel().selectedRows()) == 3
    qtbot.mouseClick(page.review_bulk_bar.approve_button, Qt.MouseButton.LeftButton)
    settled(5)
    check_next(paths[5], "Approved 3 proposals. They wait under Approved for Apply.")

    qtbot.keyClick(table, Qt.Key.Key_S)
    settled(4)
    check_next(paths[6], "Skipped. It waits under Skipped.")
    qtbot.keyClick(table, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    settled(4)
    qtbot.mouseClick(page.review_bulk_bar.approve_button, Qt.MouseButton.LeftButton)
    settled(0)
    assert not table.selectionModel().hasSelection()
    assert table.hasFocus()
    assert page.review_action_status.text() == (
        "Approved 4 proposals. They wait under Approved for Apply."
    )
    buttons["approved"].click()
    settled(8)
    table.setFocus()
    table.selectRow(1)
    settled(8)
    undone = window.review_selection.review_path
    qtbot.keyClick(table, Qt.Key.Key_U)
    settled(7)
    assert page.review_action_status.text() == (
        "Decision undone. It waits under To decide. No file was changed."
    )
    buttons["decide"].click()
    settled(1)
    assert Path(queue.review_item_at_row(0).path) == undone
    buttons["skipped"].click()
    settled(1)
    assert Path(queue.review_item_at_row(0).path) == paths[5]
    assert all(not song.exists() for song in songs)
