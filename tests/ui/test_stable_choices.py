"""Displayed words may change without changing the selected files or decisions."""

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot
from tests.ui.test_v0865_review_approve_as_is import _library, _window
from tests.ui.test_v0865_review_approve_as_is_owner import _confirmed

from beatneat.domain.scope import ScanRoot


def test_scan_scope_uses_the_rows_original_paths_and_recursion(
    qtbot: QtBot, tmp_path: Path
) -> None:
    factory, song, _record = _library(tmp_path)
    window = _window(qtbot, factory, tmp_path)
    shallow = tmp_path / "single"
    shallow.mkdir()
    window.scan_controller.add_scope_root(shallow, recursive=False)
    window.scan_controller.add_scope_files([song])
    model = window.scope_model
    rows = {Path(model.item(i, 0).text()): i for i in range(model.rowCount())}
    assert rows.keys() == {song.parent, shallow, song}
    for path, row in rows.items():
        model.item(row, 1).setText("Recursive" if path != song.parent else "Glimble")
    expected = {song.parent: True, shallow: False}
    assert {r.path: r.recursive for r in window.scan_controller.roots_from_model()} == expected
    for path, recursive in expected.items():
        assert model.item(rows[path], 1).data(Qt.ItemDataRole.UserRole) is recursive
    for row in rows.values():
        model.item(row, 0).setText("Zibble")
    roots, files = window._operation_scope_from_selection()
    assert {r.path: r.recursive for r in roots} == expected
    assert files == (song,)
    assert {r.path: r.recursive for r in window.scan_controller.roots_from_model()} == expected
    for path, recursive in expected.items():
        window.library_page.scope_view.selectRow(rows[path])
        assert window._operation_scope_from_selection() == ([ScanRoot(path, recursive)], ())
        assert window.plex_sync_controller.selected_sync_roots() == (path,)
    window.library_page.scope_view.selectRow(rows[song])
    assert window._operation_scope_from_selection() == ([], (song,))
    window.scan_controller.remove_selected_root()
    assert window._operation_scope_from_selection()[1] == ()


def test_keep_every_change_explains_the_same_action_under_another_caption(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, song, record = _library(tmp_path, proposed_title="Paper Boats (Live)")
    window = _window(qtbot, factory, tmp_path)
    page = window.review_page
    before = song.read_bytes()
    approve = page.approve_button
    set_text = approve.setText
    monkeypatch.setattr(approve, "setText", lambda _caption: set_text("Glimble"))
    page.lock_title_field_checkbox.setChecked(True)
    assert approve.text() == "Glimble"
    assert "Approve as is records" in page.review_action_status.text()
    approve.click()
    assert _confirmed(factory, record)
    assert song.read_bytes() == before


def test_empty_credit_labels_cannot_turn_approve_as_is_into_a_tag_change(
    qtbot: QtBot, tmp_path: Path
) -> None:
    factory, song, record = _library(tmp_path)
    window = _window(qtbot, factory, tmp_path)
    page = window.review_page
    before = song.read_bytes()
    for label in (
        page.current_composer_value,
        page.current_producer_value,
        page.current_publisher_value,
    ):
        label.setText("Glimble")
    window.review_fields_controller.refresh_review_field_presentation(
        window._review_items[0], window.review_selection.candidates[0]
    )
    window.review_selection_controller.update_review_decision_actions()
    assert not window.review_selection.candidate_has_metadata_changes
    assert page.approve_button.text() == "Approve as is"
    page.approve_button.click()
    assert _confirmed(factory, record)
    assert song.read_bytes() == before
