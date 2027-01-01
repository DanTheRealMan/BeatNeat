"""A cover search may finish after Review's next click. No real provider is involved."""

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from PySide6.QtCore import QCoreApplication, QThread
from tests.ui.test_main_window import _seed_review_candidate
from tests.ui.test_v085_review_refresh import _questions
from tests.ui.test_v0865_review_saved_covers import _library, _window

from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.ui.background_workers import ArtworkRequestToken, ScanCancellationToken


@contextmanager
def _search(window) -> Iterator[None]:
    # Keep the worker in its event loop even if Apply requests cancellation.
    thread = QThread(window)
    window._cover_art_thread = thread
    window._cover_art_operation = "discovery"
    window._cover_art_cancellation = ScanCancellationToken()
    thread.start()
    try:
        yield
    finally:
        thread.quit()
        assert thread.wait(3000)
        window.artwork_lookup_controller._finalize_cover_art_thread_finished()


@pytest.mark.parametrize("route", ["one", "many", "home", "selected", "approve"])
def test_review_question_during_cover_search(qtbot, tmp_path, monkeypatch, route):
    factory, songs = _library(tmp_path, ("first", "next", "last"), same_tags=False)
    if route == "approve":
        # Approve all skips the helper's unrecognized provider.
        other = songs[0].with_name("another.mp3")
        other.write_bytes(songs[0].read_bytes())
        _seed_review_candidate(factory, other, provider="acoustid+musicbrainz", album="Album")
        songs.append(other)
    approved = songs[: {"one": 1, "many": 2, "home": 2, "selected": 3, "approve": 0}[route]]
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        for song in approved:
            review.approve_candidate(song, review.get_queue_item(song).top_candidate_id)
    window = _window(qtbot, factory, tmp_path)
    queue = window.review_queue_controller
    assert queue.select_review_paths(tuple(songs if route == "selected" else songs[-1:]))
    asked = _questions(monkeypatch, answer=False)
    before = [song.read_bytes() for song in songs]
    with _search(window):
        if route == "home":
            home = window.shell.home_cards
            assert not home.apply_state()[0]
            home.apply_approved()
        elif route == "approve":
            window.library_page.refresh_summary()
            button = window.library_page.approve_all_proposals_button
        elif route == "selected":
            window.review_selection_controller.update_file_write_actions()
            button = window.review_page.bulk_apply_button
            # Another job must still win, even when discovery can be cancelled.
            window.scan_controller.job.thread = QThread(window)
            try:
                window.review_apply_controller.bulk_apply_selected_file_changes()
                assert "Scanning" in window.review_page.review_action_status.text()
            finally:
                window.scan_controller.job.thread = None
        else:
            queue.render_review_apply_bar()
            button = window.review_workspace.apply_bar.apply_button
        if route != "home":
            assert button.isEnabled(), button.toolTip()
            button.click()
        qtbot.waitUntil(lambda: bool(asked), timeout=8000)
    QCoreApplication.processEvents()
    assert len(asked) == 1
    assert [song.read_bytes() for song in songs] == before


@pytest.mark.parametrize(
    "route", ["rename", "undo_rename", "undo_album", "artwork", "apply", "bar", "approve"]
)
def test_only_the_conflicting_task_stops_the_click(qtbot, tmp_path, monkeypatch, route):
    factory, songs = _library(tmp_path, ("first",), same_tags=False)
    window = _window(qtbot, factory, tmp_path)
    page = window.review_page
    status = window.status_label
    rename = window.filename_rename_controller
    auto = window.full_auto_controller
    previews = []
    monkeypatch.setattr(auto, "_start_album_undo_worker", lambda *_: previews.append("album"))
    action, label = {
        "rename": (lambda: rename._rename(tuple(songs), "Library"), status),
        "undo_rename": (rename.undo_last_filename_change, status),
        "undo_album": (lambda: auto.undo_full_auto_album("album"), status),
        "artwork": (
            window.artwork_apply_controller.begin_artwork_embed,
            page.cover_art_metadata_status,
        ),
        "apply": (
            window.review_apply_controller.apply_selected_file_changes,
            page.review_action_status,
        ),
        "bar": (window.review_queue_controller.apply_approved_from_bar, page.review_action_status),
        "approve": (window.review_approvals_controller.approve_all_proposals, status),
    }[route]
    with _search(window):
        window.scan_controller.job.thread = QThread(window)
        try:
            action()
            assert "Scanning" in label.text() and "click again" in label.text().lower()
            assert not previews
        finally:
            window.scan_controller.job.thread = None
        if route == "rename":
            action()
            assert "naming format" in status.text()
        elif route == "undo_rename":
            action()
            assert "No committed filename" in status.text()
        elif route == "undo_album":
            action()
            assert previews == ["album"]


@pytest.mark.parametrize("change", ["rows", "safe", "read_only", "page", "close"])
def test_search_finishing_cannot_revive_a_stale_apply(qtbot, tmp_path, monkeypatch, change):
    factory, songs = _library(tmp_path, ("first",), same_tags=False)
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        review.approve_candidate(songs[0], review.get_queue_item(songs[0]).top_candidate_id)
    window = _window(qtbot, factory, tmp_path)
    assert window.review_queue_controller.select_review_path(songs[0])
    controller = window.review_apply_controller
    resumed = []
    with _search(window):
        controller.apply_selected_file_changes()
        assert window._cover_art_cancellation.is_cancelled()
        monkeypatch.setattr(
            controller, "apply_selected_file_changes", lambda **_: resumed.append(1)
        )
        if change == "rows":
            window._review_items = list(window._review_items)
        elif change == "safe":
            window.set_safe_mode(True)
        elif change == "read_only":
            monkeypatch.setattr(
                type(window), "database_writer_state", property(lambda _: "read_only")
            )
        elif change == "page":
            window.navigation.setCurrentRow(0)
        else:
            controller.stop_queued_applies_for_close()
    QCoreApplication.processEvents()
    assert not resumed


def test_cancelled_search_cannot_change_the_cover_during_apply(qtbot, tmp_path):
    factory, songs = _library(tmp_path, ("first",), same_tags=False)
    window = _window(qtbot, factory, tmp_path)
    assert window.review_queue_controller.select_review_path(songs[0])
    selection = window.review_selection
    lookup = window.artwork_lookup_controller
    token = ArtworkRequestToken(
        selection.artwork_generation,
        "discovery",
        selection.review_path,
        selection.candidate_id,
        selection.cover_art_release_id,
    )
    before = window._artwork_discovery
    with _search(window):
        lookup._cover_art_request_token = token
        window._cover_art_cancel_reason = "apply"
        lookup._on_cover_art_metadata_finished(
            token, ArtworkDiscovery(None, (), context_id=selection.candidate_id)
        )
        assert window._artwork_discovery is before
