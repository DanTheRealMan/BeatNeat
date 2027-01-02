"""The proposal and the click must describe exactly the same decision."""

from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel
from tests.ui.test_v0752_reviewer_artwork_ui import _image
from tests.ui.test_v0858_review_workbench import _library, _window
from tests.ui.test_v0910_review_at_click import (
    _edit,
    _history,
    _hold,
    _idle,
    _open,
    _press,
    _refresh,
)

from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.musicbrainz_recheck import RECHECK_MARKER
from beatneat.ui.inventory_table_model import INVENTORY_STATE_COLUMN
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_queue_index import CONFIDENCE_COLUMN
from beatneat.ui.theme import stylesheet_for_theme


@pytest.mark.parametrize("change", ["next", "refresh", "draft", "keep", "bulk"])
def test_release_cannot_decide_for_a_changed_view(qtbot, tmp_path, change):
    window, paths = _open(qtbot, tmp_path, deferred=False)
    page = window.review_page
    queue = window.review_queue_controller
    button = page.approve_button
    if change == "bulk":
        page.review_table.selectAll()
        button = page.review_bulk_bar.approve_button
    if change == "draft":
        window.activateWindow()
        qtbot.waitUntil(window.isActiveWindow)
        title = _edit(qtbot, window)
    assert button.isEnabled()
    qtbot.mousePress(button, Qt.MouseButton.LeftButton)
    if change == "next":
        assert queue.select_review_path(paths[1])
    elif change == "refresh":
        window.review_selection_controller.on_review_selection_changed()
    elif change == "draft":
        title.setText("Different draft")
    elif change == "keep":
        page.lock_title_field_checkbox.click()
    else:
        page.review_table.selectRow(1)
        page.review_table.selectAll()
    qtbot.mouseRelease(button, Qt.MouseButton.LeftButton)
    _idle(qtbot, window)
    assert not _history(window)


def test_an_open_decision_menu_cannot_follow_the_next_song(qtbot, tmp_path):
    window, paths = _open(qtbot, tmp_path, deferred=False)
    page = window.review_page
    menu = page.approve_menu_button.menu()
    menu.popup(page.approve_menu_button.mapToGlobal(page.approve_menu_button.rect().center()))
    qtbot.waitUntil(menu.isVisible)
    position = menu.actionGeometry(page.approve_values_action).center()
    qtbot.mousePress(menu, Qt.MouseButton.LeftButton, pos=position)
    assert window.review_queue_controller.select_review_path(paths[1])
    assert not menu.isVisible()
    qtbot.mouseRelease(menu, Qt.MouseButton.LeftButton, pos=position)
    assert page.review_inline_values.target is None


def test_waiting_key_cannot_drop_a_visible_keep(qtbot, tmp_path, monkeypatch):
    window, _ = _open(qtbot, tmp_path)
    page = window.review_page
    page.lock_title_field_checkbox.click()
    assert page.lock_title_field_checkbox.isChecked()
    with _hold(monkeypatch) as entered:
        _refresh(qtbot, window)
        qtbot.waitUntil(entered.is_set)
        _press(qtbot, window, Qt.Key.Key_A)
        assert window.review_selection_controller._after_shown
        page.lock_title_field_checkbox.setChecked(False)
    _idle(qtbot, window)
    assert not _history(window)


def test_new_header_never_labels_the_previous_proposal(qtbot, tmp_path, monkeypatch):
    window, paths = _open(qtbot, tmp_path)
    page = window.review_page
    with _hold(monkeypatch) as entered:
        assert window.review_queue_controller.select_review_path(paths[1])
        qtbot.waitUntil(entered.is_set)
        assert not page.proposed_title_value.isVisible()
        assert not page.change_warning.isVisible()
    _idle(qtbot, window)
    assert page.proposed_title_value.isVisible()
    assert "Proposed 1" in page.proposed_title_value.text()


def test_disabled_embedding_cannot_promise_an_approved_cover(qtbot, tmp_path):
    window, _ = _open(qtbot, tmp_path, deferred=False, embed_artwork=False)
    image = tmp_path / "picture.png"
    image.write_bytes(_image("PNG", "navy", (240, 240)))
    assert window.artwork_lookup_controller._add_reviewer_artwork_file(image)
    page = window.review_page
    assert "will not be written" in page.cover_scope.text()
    assert "include" not in page.proposed_cover_art_status.text()


def test_warning_stays_with_its_change_even_when_kept(qtbot, tmp_path):
    factory, paths = _library(tmp_path)
    with factory.begin() as session:
        row = IdentificationReviewRepository(session).get_queue_item(paths[3])
        candidate = session.get(IdentificationCandidateModel, row.top_candidate_id)
        candidate.query_summary = RECHECK_MARKER
        candidate.why_json = None
    window = _window(qtbot, factory)
    page = window.review_page
    queue = window.review_queue_controller
    assert queue.select_review_path(paths[3])
    row = page.review_table.currentIndex().row()
    assert "Check title" in page.review_model.index(row, CONFIDENCE_COLUMN).data()
    page.review_model.set_state_text(row, "New state")
    assert page.review_model.text_for_paint(row, CONFIDENCE_COLUMN) == "Check title"
    assert page.review_model.confidence_warning(row)
    assert "MusicBrainz" in page.review_model.index(row, CONFIDENCE_COLUMN).data(
        Qt.ItemDataRole.ToolTipRole
    )
    assert page.review_proposal_title.text() == "Gravel Hymns"
    assert "Gravel Hymn" in page.becomes.text()
    assert page.change_warning.isVisible() and "MusicBrainz" in page.change_warning.text()
    assert page.review_proposal_confidence.isHidden()
    assert page.review_why_panel.compact_figures[0].text().startswith("Match confidence")
    assert "%" not in page.review_candidate_combo.currentText()
    title = page.proposed_title_value.parentWidget()
    marker = title.findChild(QLabel, "proposalChangeMarker")
    assert not marker.pixmap().isNull()
    assert not page.proposed_artist_value.parentWidget().isVisible()
    page.lock_title_field_checkbox.click()
    assert title.isVisible() and marker.isVisible() and page.change_warning.isVisible()
    assert not page.becomes.isVisible()
    assert page.proposed_title_value.isVisible()
    assert "kept" in QLabel.text(page.proposed_title_value)
    page.all_tags.click()
    assert page.proposed_artist_value.parentWidget().isVisible()
    assert queue.select_review_path(paths[1])
    assert not page.change_warning.isVisible()
    assert page.review_proposal_confidence.isVisible()
    assert "%" in page.review_candidate_combo.currentText()
    assert marker.pixmap().isNull()
    assert not page.proposed_artist_value.parentWidget().isVisible()


def test_only_title_evidence_marks_a_title(qtbot, tmp_path):
    factory, paths = _library(tmp_path)
    window = _window(qtbot, factory)
    queue = window.review_queue_controller
    queue.replace_loaded_rows((paths[0],), lambda row: replace(row, recording_check_pending=True))
    assert queue.select_review_path(paths[0])
    window.review_selection_controller.on_review_selection_changed()
    page = window.review_page
    assert page.change_warning.isVisible() and "recording" in page.change_warning.text()
    assert page.title_marker.pixmap().isNull()
    assert "Check title" not in page.change_warning.text()


def test_library_warning_requires_the_same_current_song(qtbot, tmp_path):
    factory, paths = _library(tmp_path)
    with factory.begin() as session:
        row = IdentificationReviewRepository(session).get_queue_item(paths[3])
        candidate = session.get(IdentificationCandidateModel, row.top_candidate_id)
        candidate.query_summary = RECHECK_MARKER
        candidate.why_json = None
    window = _window(qtbot, factory)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    model = window.inventory_model
    selected = next(i for i in range(model.rowCount()) if model.record_at(i).path == paths[3])
    state = model.index(selected, INVENTORY_STATE_COLUMN)
    assert "Check title" in state.data()
    assert "MusicBrainz" in state.data(Qt.ItemDataRole.ToolTipRole)
    window.library_workspace.track_details_toggle.setChecked(True)
    window.library_page.inventory_table.selectRow(selected)
    assert "Check title" in window.library_workspace.track_details.track_state.text()
    window.review_queue_controller.replace_loaded_rows(
        (paths[3],), lambda item: replace(item, current_title="Different")
    )
    assert "Check title" not in state.data()


def test_empty_then_first_then_correct_all_fields(qtbot, tmp_path):
    window, _ = _open(qtbot, tmp_path, deferred=False)
    page, workspace = window.review_page, window.review_workspace
    page.review_table.clearSelection()
    assert not workspace.decision_bar.isVisible()
    assert not workspace.proposal_scroll.isVisible()
    assert workspace.start_first.isVisible()
    workspace.start_first.click()
    assert page.review_table.selectionModel().selectedRows()[0].row() == 0
    assert workspace.decision_bar.isVisible() and page.this_track.isVisible()
    assert not workspace.start_first.isVisible()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    _edit(qtbot, window)
    assert page.proposed_publisher_value.parentWidget().isVisible()
    assert not page.all_tags.isVisible()
    page.review_inline_values.cancel_button.click()
    assert not page.proposed_publisher_value.parentWidget().isVisible()


def test_cover_comparison_is_bound_to_one_selection(qtbot, tmp_path):
    window, paths = _open(qtbot, tmp_path, deferred=False, embed_artwork=True)
    page = window.review_page
    image = tmp_path / "picture.png"
    image.write_bytes(_image("PNG", "navy", (360, 240)))
    assert window.artwork_lookup_controller._add_reviewer_artwork_file(image)
    qtbot.waitUntil(lambda: page.compare_covers.isVisible())
    assert page.current_cover_art_preview.width() == page.proposed_cover_art_preview.width()
    assert (
        page.proposed_cover_art_preview.pixmap().width()
        > page.proposed_cover_art_preview.pixmap().height()
    )
    assert page.cover_scope.text().startswith("This song only")
    assert page.cover_pair.y() < page.proposed_title_value.parentWidget().y()
    window.setStyleSheet(stylesheet_for_theme("midnight", "medium"))
    window.resize(1080, 800)
    qtbot.waitUntil(lambda: window.review_workspace.filters_button.isVisible())
    # Qt posts layout requests to the scroll area when the filters move.
    qtbot.waitUntil(
        lambda: (
            page.current_cover_art_preview.mapToGlobal(
                page.current_cover_art_preview.rect().topLeft()
            ).y()
            == page.proposed_cover_art_preview.mapToGlobal(
                page.proposed_cover_art_preview.rect().topLeft()
            ).y()
        )
    )
    assert window.review_workspace.proposal_scroll.horizontalScrollBar().maximum() == 0
    assert page.current_cover_art_preview.width() == page.proposed_cover_art_preview.width()
    page.compare_covers.click()
    assert page.cover_comparison.isVisible()
    page.keep_current_artwork_checkbox.click()
    assert "keep" in page.cover_scope.text().lower()
    assert window.review_queue_controller.select_review_path(paths[1])
    assert not page.cover_comparison.isVisible()
    assert not page.compare_covers.isVisible()
