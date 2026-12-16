"""Confirmed cover restart and writer handover with a synthetic library."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_verify_0865_plex_apply_probes import _apply_with_a_cover_that_has_to_wait

from beatneat.application.saved_covers import saved_cover_for
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.shell_banners import Banner

_WAIT_MS = 60_000


def _close_with_a_cover_waiting(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str
) -> tuple[MainWindow, Path]:
    """A desktop that holds writing applies a row with its cover; the cover has to wait; the
    window closes. Returns the closed window (for its database) and the written file."""

    window = _apply_with_a_cover_that_has_to_wait(qtbot, monkeypatch, tmp_path, name)
    receipt = window._last_file_receipt
    assert receipt is not None
    window._library_processing_thread = None
    window.library_processing_controller._library_processing_current_path = None
    assert window.close()
    return window, receipt.target_path


def test_a_waiting_cover_is_written_once_the_desktop_holds_writing_again(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A read-only window after such a close: the server holds writing and the desktop
    reads. The cover stays saved and is not written; when this desktop takes over writing, it
    is written to the same file."""

    closed, song = _close_with_a_cover_waiting(qtbot, monkeypatch, tmp_path, "cover-reader")
    expected = (tmp_path / "Cover.png").read_bytes()
    monkeypatch.setattr(MainWindow, "database_writer_state", property(lambda _window: "read_only"))
    reopened = MainWindow(closed._session_factory, cache_dir=closed._cache_dir)
    qtbot.addWidget(reopened)
    try:
        qtbot.wait(1_500)  # the start-up look for waiting covers has had its turn
        with reopened._session_factory() as session:
            assert saved_cover_for(session, song) is not None
        cover = read_media_embedded_front_cover(song)
        assert cover is None or cover.data != expected

        monkeypatch.setattr(MainWindow, "database_writer_state", property(lambda _window: "ready"))
        reopened._database_writer_changed.emit()
        qtbot.waitUntil(
            lambda: (
                (written := read_media_embedded_front_cover(song)) is not None
                and written.data == expected
            ),
            timeout=_WAIT_MS,
        )
        qtbot.waitUntil(lambda: reopened._artwork_mutation_thread is None, timeout=_WAIT_MS)
    finally:
        reopened.close()


def test_a_reading_desktop_says_that_a_confirmed_cover_is_still_waiting(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Same close, reopened as a reader with Review's default view (applied rows are not
    listed). The start-up look for waiting covers returns at once without the writing role, and
    the reader should say a confirmed cover is owed even without a visible applied row."""

    closed, song = _close_with_a_cover_waiting(qtbot, monkeypatch, tmp_path, "cover-silent")
    with closed._session_factory.begin() as session:
        settings = UserSettingsRepository(session)
        settings.save(settings.load().model_copy(update={"review_start_state": "decide"}))
    monkeypatch.setattr(MainWindow, "database_writer_state", property(lambda _window: "read_only"))
    reopened = MainWindow(closed._session_factory, cache_dir=closed._cache_dir)
    qtbot.addWidget(reopened)
    try:
        reopened.navigation.setCurrentRow(Workspace.REVIEW)
        qtbot.wait(1_500)
        with reopened._session_factory() as session:
            assert saved_cover_for(session, song) is not None  # still saved, still owed
        page = reopened.review_page
        model = page.review_model
        said = [
            reopened.status_label.text(),
            page.cover_art_metadata_status.text(),
            page.review_action_status.text(),
            *(banner.text() for banner in reopened.findChildren(Banner)),
            *(job.label + " " + job.detail for job in reopened.shell.running_jobs()),
            *(
                str(model.index(row, column).data() or "")
                for row in range(model.rowCount())
                for column in range(model.columnCount())
            ),
        ]
        assert any("cover" in text.lower() and "wait" in text.lower() for text in said), said
        notice = reopened.banners.banner("confirmed-cover-waiting")
        assert notice is not None
        assert notice.spec.title == "1 confirmed cover is waiting to be written"
        assert "automation server" in notice.spec.text
    finally:
        reopened.close()
