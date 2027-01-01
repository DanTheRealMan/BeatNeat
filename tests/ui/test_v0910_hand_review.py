"""Return to the marked proposal from Kept, including after Undo."""

from pathlib import Path

from tests.ui.test_v0858_review_workbench import _library, _window

from beatneat.db.review_repository import IdentificationReviewRepository


def _kept(qtbot, tmp_path):
    factory, paths = _library(tmp_path)
    window = _window(qtbot, factory)
    assert window.review_queue_controller.select_review_path(paths[2])
    assert window.review_keyboard.trigger("keep")
    window.review_workspace.state_segment.buttons["kept"].click()
    view = window.review_page.review_kept_view
    view.table.selectRow(0)
    return window, view, paths[2]


def test_take_back_just_the_marked_keep(qtbot, tmp_path):
    window, view, path = _kept(qtbot, tmp_path)
    view.undo_button.click()
    assert window.review_workspace.state_segment.current() == "decide"
    assert window.review_workspace.state_segment.buttons["kept"].text() == "Kept 0"
    assert Path(window.review_selection.review_path) == path
    assert window.review_selection.candidate_id
    with window._session_factory() as session:
        review = IdentificationReviewRepository(session)
        assert review.get_queue_item(path).review_state == "required"
        assert review.get_latest_decision(path).decision == "kept_unresolved"


def test_undo_keep_updates_the_count_before_the_background_queue_reread(qtbot, tmp_path):
    window, view, path = _kept(qtbot, tmp_path)
    window._defer_startup_work = True
    kept = window.review_workspace.state_segment.buttons["kept"]
    assert kept.text() == "Kept 1"
    view.undo_button.click()
    qtbot.waitUntil(lambda: window.review_selection.review_path == path)
    assert kept.text() == "Kept 0"


def test_newer_keep_cannot_be_reopened_from_an_old_list(qtbot, tmp_path):
    window, view, path = _kept(qtbot, tmp_path)
    with window._session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        assert review.withdraw_keep(path, view.tracks[0].decision_id)
        review.keep_unresolved(path, review.get_queue_item(path).top_candidate_id, reason="Later")
    view.undo_button.click()
    with window._session_factory() as session:
        review = IdentificationReviewRepository(session)
        assert not review.get_queue_item(path)
        assert review.get_latest_decision(path).reason == "Later"


def test_back_to_decide_shows_the_marked_song(qtbot, tmp_path):
    window, _, _ = _kept(qtbot, tmp_path)
    window.review_workspace.state_segment.buttons["decide"].click()
    row = window.review_page.review_table.currentIndex().row()
    assert row >= 0 and window.review_selection.candidate_id
    item = window.review_queue_controller.review_item_at_row(row)
    assert Path(window.review_selection.review_path) == Path(item.path)


def test_undone_keeps_changes_and_confidence(qtbot, tmp_path):
    from dataclasses import replace

    from beatneat.ui.review_queue_index import review_row_cells

    factory, _ = _library(tmp_path)
    window = _window(qtbot, factory)
    item = window.review_queue_controller.review_item_at_row(0)
    undone = replace(item, candidate_status="applied", apply_undone=True)
    cells = review_row_cells(
        undone,
        has_metadata_changes=True,
        has_path_change=False,
        artwork_updated=False,
        duration_display="seconds",
    )[0]
    assert "Original" in cells[4] and "%" in cells[4] and "Undone" in cells[6]
    assert cells[8] and "Undone" not in cells[8] and cells[8] != "Applied"
