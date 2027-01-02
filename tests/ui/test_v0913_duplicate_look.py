"""A choice has one comparison, one question and only verified recovery links."""

from hashlib import sha256

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel
from tests.ui.test_v08xl_duplicates_refresh import _group
from tests.ui.test_v08xl_duplicates_refresh import window as window
from tests.ui.test_v0910_duplicates_page import _event
from tests.ui.test_v0913_keep_or_remove import copies as copies

from beatneat.ui.duplicates_controller import removal_confirmation
from beatneat.ui.duplicates_presenter import group_table_cells
from beatneat.ui.storage_sizes import storage_size
from beatneat.ui.write_confirmation import StructuredWriteDialog


def test_history_checks_bytes_and_names_every_file(window, qtbot, tmp_path):
    history = window.duplicates_workspace.removals
    for key in "abcd":
        path = tmp_path / key
        if key != "c":
            path.write_bytes(b"song" if key != "b" else b"edit")
        _event(
            window,
            key,
            f"M:/Album/{key}.mp3",
            duplicate_run_id="run",
            destination="managed_recovery",
            recovery_path=str(path),
            size_bytes=4,
            recovery_sha256=sha256(b"song").hexdigest(),
        )
    _event(window, "e", "M:/Album/d.mp3", parent_operation_id="d" * 32)
    controller = window.duplicates_controller
    controller.read_removals()
    qtbot.waitUntil(lambda: not controller.busy())
    table = history.table
    assert table.cellWidget(0, 4).text() == "Undo the other 1…"
    assert "1 restored" in table.item(0, 3).text()
    assert "2 unavailable" in table.item(0, 3).text()
    table.cellClicked.emit(0, 0)
    assert table.rowCount() == 2
    assert not table.item(0, 0).icon().isNull()
    assert {f"{x}.mp3" for x in "abcd"} <= {
        label.text() for label in table.cellWidget(1, 0).findChildren(QLabel)
    }
    (tmp_path / "a").unlink()
    controller.read_removals()
    qtbot.waitUntil(lambda: not controller.busy())
    assert table.cellWidget(0, 4) is None
    assert window.duplicates_workspace.last_undo.isHidden()
    assert "3 unavailable" in table.item(0, 3).text()


def test_cancelled_check_never_offers_a_partly_checked_list(window, qtbot, monkeypatch):
    from threading import Event

    from beatneat.application import duplicate_history

    started, release = Event(), Event()

    def check(file):
        started.set()
        return release.wait(5)

    monkeypatch.setattr(duplicate_history, "_intact", check)
    for key in "ab":
        _event(
            window,
            key,
            f"M:/Album/{key}.mp3",
            duplicate_run_id="run",
            destination="managed_recovery",
        )
    controller = window.duplicates_controller
    history = window.duplicates_workspace.removals
    controller.read_removals()
    try:
        qtbot.waitUntil(started.is_set)
        assert controller.history_job.cancel()
    finally:
        release.set()
        qtbot.waitUntil(lambda: not controller.busy())
    assert controller.history_job.bar.isHidden()
    assert "cancelled" in history.empty.text()
    assert history.table.rowCount() == 0
    assert window.duplicates_workspace.last_undo.isHidden()


def test_one_table_tracks_the_choice_and_width(window, copies, qtbot):
    page = window.duplicates_workspace
    window.resize(1440, 900)
    window.show()
    qtbot.waitExposed(window)
    compare = page.comparison
    compare.copy_table.selectRow(1)
    qtbot.waitUntil(lambda: compare.width() >= 398 and compare.grid.left is not None)
    assert compare.grid.labels == ["Quality", "Tags", "Plex", "Cover", "Sound", "Size"]
    assert compare.grid.right.path == compare.cards[1].copy.path
    assert compare.grid.left.keep
    assert "Not measured" in compare.grid.values("Sound")
    assert compare.grid.common.text().startswith("The same in both")
    compare.next_copy.click()
    assert compare.grid.right.path == compare.cards[2].copy.path
    reason = compare.reason.text()
    assert reason
    compare.copy_table.cellWidget(2, 1).click()
    assert compare.reason.text() == reason
    assert page.patterns.step.property("actionIconKey") == "panels"
    compare.previous_copy.click()
    assert compare.grid.right.path == compare.cards[1].copy.path
    for table in (compare.copy_table, page.group_list):
        assert table.horizontalHeader().defaultAlignment() & Qt.AlignmentFlag.AlignLeft
    assert page.group_pager.isHidden()
    assert not compare.copy_table.cellWidget(0, 1).autoFillBackground()
    assert not compare.copy_table.cellWidget(1, 1).autoFillBackground()
    window.resize(1080, 700)
    qtbot.waitUntil(lambda: compare.grid.left is None)
    assert compare.cards_scroll.horizontalScrollBar().maximum() == 0


def test_missing_measurements_are_not_zero():
    from beatneat.ui.duplicates_presenter import megabytes, plays, summary_text

    unknown = {**_group(), "bytes_freed": None}
    assert plays(None) == "Not measured"
    assert plays(0) != plays(None)
    assert megabytes(None) == "Not measured"
    assert group_table_cells(unknown)[-1] == "Not measured"
    assert "Not measured" in summary_text([_group(), unknown])
    spec = removal_confirmation({"groups": [unknown], "files_removed": 2})
    assert spec.removal_cards.size == "Not measured"
    assert "Not measured" in spec.summary


def test_sizes_and_confirmation_cards(window, qtbot):
    assert group_table_cells({**_group(), "bytes_freed": 0})[-1] == "None"
    preview = {
        "groups": [_group()],
        "files_removed": 2,
        "bytes_freed": 13_844_000,
        "playlist_batch_problems": ["One playlist needs attention."],
    }
    from dataclasses import replace

    spec = replace(
        removal_confirmation(preview, show_kept=True),
        revise=lambda: None,
        revise_label="Change the list",
    )
    assert storage_size(preview["bytes_freed"]) in spec.summary
    assert "13,844,000 bytes" in spec.summary
    assert "moves ." not in spec.summary
    assert "2 copies" in spec.summary
    dialog = StructuredWriteDialog(spec, window)
    qtbot.addWidget(dialog)
    dialog.show()
    titles = {label.text() for label in dialog.findChildren(QLabel) if label.isVisibleTo(dialog)}
    assert {
        "Files that go",
        "Files that stay",
        "What follows",
        "One playlist needs attention.",
    } <= titles
    assert dialog.panel.revise_button.isVisibleTo(dialog)
    assert not dialog.panel.revise_button.icon().isNull()
    assert dialog.panel.duplicate_details.isHidden()
    dialog.panel.duplicate_toggle.click()
    assert not dialog.panel.duplicate_details.isHidden()


def test_saved_pairs_keep_the_date_and_paths(window, qtbot, monkeypatch):
    from unittest.mock import Mock

    from beatneat.ui.duplicate_exclusions_dialog import DuplicateExclusionsDialog

    listing = {
        "total": 1,
        "exclusions": [
            {
                "paths": ["M:/Night/Sea.mp3", "M:/Rain/Sea.mp3"],
                "id": "pair",
                "remembered_at": "2026-12-12",
                "bases": ["exact_file"] * 2,
            }
        ],
    }
    service = Mock()
    service.duplicate_exclusions.return_value = listing
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    dialog = DuplicateExclusionsDialog(window, changed=lambda: None)
    dialog.show()
    qtbot.waitUntil(lambda: not dialog._runner.busy)
    item = dialog.pairs.item(0)
    from datetime import date

    from beatneat.messages import display_date

    assert display_date(date(2026, 12, 12)) in {
        label.text() for label in dialog.pairs.itemWidget(item).findChildren(QLabel)
    }
    assert "M:/Night/Sea.mp3" in item.toolTip()
    assert "M:/Rain/Sea.mp3" in item.toolTip()
    assert (
        "Sea, 2 files kept"
        in dialog.pairs.itemWidget(item).findChild(QLabel, "savedHeading").text()
    )
    assert dialog.search.placeholderText() == "Find by file name or folder"
    dialog.reject()
