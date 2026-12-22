"""0.8.65, after the review of Review's approvals and covers: the saved covers' write.

The saved covers of a Bulk Apply are embedded after Review's refresh names the written files
(``ArtworkApplyController.note_confirmed_bulk_covers``). These tests hold that write with a running
job, change the files, or restart the window in between: the automatic Plex step never holds a
saved cover back; a held one is written once the job ends, after a restart too; each file is
checked by itself. Invented names only.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from mutagen import MutagenError
from mutagen.id3 import ID3
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QMessageBox, QPushButton
from tests.ui.test_main_window import _ONE_PIXEL_PNG
from tests.ui.test_v0865_review_saved_covers import (
    _choose_cover,
    _cover_decisions,
    _embedded,
    _library,
    _row_of,
    _select,
    _state,
    _window,
)

from beatneat.application.saved_cover_writes import owed_saved_covers
from beatneat.db.reviewer_decision_repository import APPROVED_WITH_KEY, EMBEDDED_BY_KEY
from beatneat.ui import artwork_apply_controller as artwork_apply_module
from beatneat.ui.main_window import MainWindow


def _approve_with_covers(qtbot: Any, tmp_path: Path, names: tuple[str, ...]) -> tuple[Any, ...]:
    """Songs whose approval changes their title and saves a cover, in an open window."""

    session_factory, songs = _library(tmp_path, names, same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    for song in songs:
        _select(window, (_row_of(window, song),))
        _choose_cover(window)
        window.findChild(QPushButton, "approveProposalButton").click()
        assert _state(window, song) == "Approved · Cover"
    return session_factory, songs, window


def _bulk_apply(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    window: MainWindow,
    songs: list[Path],
    *,
    when_noted: Callable[[], None],
) -> None:
    """Apply the songs' tags in one Bulk Apply. ``when_noted`` runs as Review's refresh names
    the written files, just before the saved covers start waiting (a job that starts after the
    write, as the automatic Plex step does)."""

    controller = window.artwork_apply_controller
    original = controller.note_confirmed_bulk_covers
    noted = False

    def noting(paths: Any, covers: Any) -> None:
        nonlocal noted
        if not noted:
            noted = True
            when_noted()
        original(paths, covers)

    monkeypatch.setattr(controller, "note_confirmed_bulk_covers", noting)
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )
    _select(window, tuple(_row_of(window, song) for song in songs))
    window.findChild(QPushButton, "applySelectedChangesButton").click()

    def titles_written() -> bool:
        if window._file_mutation_thread is not None or window._artwork_mutation_thread is not None:
            return False
        try:
            return all(str(ID3(song).get("TIT2")) == f"Quiet Harbour {song.stem}" for song in songs)
        except OSError:
            return False
        except MutagenError as error:
            # Mutagen wraps a failed open. A malformed tag should still fail the test.
            if isinstance(error.__cause__, OSError):
                return False
            raise

    qtbot.waitUntil(titles_written, timeout=60_000)
    qtbot.waitUntil(lambda: noted, timeout=10_000)


def _waits(session_factory: Any, song: Path) -> bool:
    """Whether the song's saved cover still waits for an embed (its last cover decision)."""

    last = _cover_decisions(session_factory, song)[-1]
    return last.status == "active" and APPROVED_WITH_KEY in last.document


def _settled(session_factory: Any, song: Path) -> bool:
    last = _cover_decisions(session_factory, song)[-1]
    return last.status == "active" and EMBEDDED_BY_KEY in last.document


def _rename_running(window: MainWindow) -> Callable[[], None]:
    """Hold the saved covers with a running Rename (a write that a cover write must wait for)."""

    def start() -> None:
        window._filename_mutation_thread = QThread(window)

    return start


def _stop_rename(window: MainWindow) -> None:
    window._filename_mutation_thread = None


# -- the automatic Plex step, research, library processing and the cover search -------------


def _plex_catches_up(window: MainWindow) -> None:
    window.plex_sync_controller._plex_sync_automatic = True
    window._plex_sync_thread = QThread(window)


def _research_runs(window: MainWindow) -> None:
    window._identification_thread = QThread(window)


def _processing_reads_another_file(window: MainWindow) -> None:
    window._library_processing_thread = QThread(window)
    window._library_processing_active_paths = {Path("elsewhere", "other.mp3").absolute()}


def _cover_search_runs(window: MainWindow) -> None:
    window._cover_art_thread = QThread(window)
    window._cover_art_operation = "discovery"


def _nothing_runs_any_more(window: MainWindow) -> None:
    window.plex_sync_controller._plex_sync_automatic = False
    window._plex_sync_thread = None
    window._identification_thread = None
    window._library_processing_thread = None
    window._library_processing_active_paths = set()
    window._cover_art_thread = None
    window._cover_art_operation = None


@pytest.mark.parametrize(
    ("job", "running"),
    [
        (_plex_catches_up, "_plex_sync_thread"),
        (_research_runs, "_identification_thread"),
        (_processing_reads_another_file, "_library_processing_thread"),
        (_cover_search_runs, "_cover_art_thread"),
    ],
    ids=["plex", "research", "library-processing", "cover-search"],
)
def test_a_saved_cover_is_embedded_while_a_job_that_only_reads_runs(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    job: Callable[[MainWindow], None],
    running: str,
) -> None:
    """A saved cover is embedded while Plex catches up (and while research, library processing
    of other files or the cover search runs): they read the Library, a server or a provider,
    never these files. Before, the automatic Plex step and the cover search held the covers back,
    for 30 minutes at most."""

    session_factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one", "two"))
    try:
        _bulk_apply(qtbot, monkeypatch, window, songs, when_noted=lambda: job(window))
        qtbot.waitUntil(
            lambda: all(_embedded(song) == _ONE_PIXEL_PNG for song in songs), timeout=15_000
        )
        assert getattr(window, running) is not None  # still running
        qtbot.waitUntil(
            lambda: all(_settled(session_factory, song) for song in songs), timeout=15_000
        )
    finally:
        _nothing_runs_any_more(window)


# -- each file is checked against the files being read -----------------------------------------


def test_library_processing_reading_a_later_file_holds_that_file_back(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one", "two"))
    try:
        _bulk_apply(qtbot, monkeypatch, window, songs, when_noted=_rename_running(window))
        window._library_processing_thread = QThread(window)
        window._library_processing_active_paths = {songs[1].absolute()}
        _stop_rename(window)
        qtbot.waitUntil(lambda: _embedded(songs[0]) == _ONE_PIXEL_PNG, timeout=15_000)
        qtbot.waitUntil(lambda: window._artwork_mutation_thread is None, timeout=15_000)
        # "two" is being read: it waits for the read to end. Before, only the batch's first
        # file was checked, and "two" was written while it was being read.
        assert _embedded(songs[1]) is None
    finally:
        window._library_processing_thread = None
        window._library_processing_active_paths = set()
    qtbot.waitUntil(lambda: _embedded(songs[1]) == _ONE_PIXEL_PNG, timeout=15_000)


# -- a held saved cover is written when the job ends, after a restart too ------------------------


def test_a_saved_cover_held_by_a_long_job_is_embedded_when_it_ends(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one", "two"))
    controller = window.artwork_apply_controller
    looks: list[int] = []
    controller._saved_cover_timer.timeout.connect(lambda: looks.append(1))
    # Before, the covers stopped waiting after _SAVED_COVER_MAX_WAITS looks (half an hour);
    # shortened to two, it would end the wait within this test. Nothing reads it any more.
    monkeypatch.setattr(artwork_apply_module, "_SAVED_COVER_MAX_WAITS", 2, raising=False)
    try:
        _bulk_apply(qtbot, monkeypatch, window, songs, when_noted=_rename_running(window))
        # A Rename (it writes files) holds the covers back; they keep waiting, however long.
        # Before, they gave up after half an hour and nothing tried them again.
        qtbot.waitUntil(lambda: len(looks) >= 8, timeout=15_000)
        assert controller._saved_cover_timer.isActive() and controller._saved_cover_paths
        assert all(_embedded(song) is None and _waits(session_factory, song) for song in songs)
    finally:
        _stop_rename(window)
    qtbot.waitUntil(
        lambda: all(_embedded(song) == _ONE_PIXEL_PNG for song in songs), timeout=15_000
    )
    qtbot.waitUntil(lambda: all(_settled(session_factory, song) for song in songs), timeout=15_000)


def test_confirmed_bulk_covers_keep_their_backup_promise_across_restart(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one", "two"))
    try:
        _bulk_apply(qtbot, monkeypatch, window, songs, when_noted=_rename_running(window))
        assert all(_waits(session_factory, song) for song in songs)
        window.artwork_apply_controller.shutdown()  # what closing the window does
    finally:
        _stop_rename(window)
    window.close()
    assert all(_embedded(song) is None and _waits(session_factory, song) for song in songs)

    with session_factory() as session:
        owed = owed_saved_covers(session)
    assert len(owed) == len(songs)
    assert all(saved.sealed and saved.backup_retained is True for saved in owed)

    restarted = _window(qtbot, session_factory, tmp_path)
    assert restarted.artwork_apply_controller.window_writes()
    qtbot.waitUntil(
        lambda: all(_embedded(song) == _ONE_PIXEL_PNG for song in songs), timeout=20_000
    )
    qtbot.waitUntil(lambda: all(_settled(session_factory, song) for song in songs), timeout=15_000)


# -- a missing or changed file fails alone, and its cover stays saved ----------------------------


def test_one_missing_file_does_not_hold_back_the_other_saved_covers(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one", "two"))
    gone = tmp_path / "moved away.mp3"
    try:
        _bulk_apply(qtbot, monkeypatch, window, songs, when_noted=_rename_running(window))
        songs[0].rename(gone)  # moved outside the app after its Apply
    finally:
        _stop_rename(window)
    # Before, the room check read every file's size before the per-file loop: the missing one
    # failed the whole job, and "two" never got its cover either.
    qtbot.waitUntil(lambda: _embedded(songs[1]) == _ONE_PIXEL_PNG, timeout=15_000)
    qtbot.waitUntil(lambda: _settled(session_factory, songs[1]), timeout=15_000)
    assert _waits(session_factory, songs[0])  # it stays saved
    assert _embedded(gone) is None


def test_a_file_changed_after_its_apply_does_not_get_the_saved_cover(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one", "two"))
    try:
        _bulk_apply(qtbot, monkeypatch, window, songs, when_noted=_rename_running(window))
        # Another program changes "one" after the Apply, before its cover is embedded.
        songs[0].write_bytes(songs[0].read_bytes() + b"\xff\xfb\x90\x64" + b"other" * 64)
    finally:
        _stop_rename(window)
    qtbot.waitUntil(lambda: _settled(session_factory, songs[1]), timeout=15_000)
    qtbot.waitUntil(lambda: window._artwork_mutation_thread is None, timeout=15_000)
    # Before, the embed expected nothing of the file (a cover write from Review checks it
    # against its preview): the cover went into whatever file was at the path.
    assert _embedded(songs[0]) is None
    assert _waits(session_factory, songs[0])
    assert _embedded(songs[1]) == _ONE_PIXEL_PNG
    assert (
        "changed since its confirmed Apply" in window.review_page.cover_art_metadata_status.text()
    )


# -- the row says the cover is still owed ------------------------------------------------------


def test_an_applied_row_whose_saved_cover_waits_says_so(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one", "two"))
    try:
        _bulk_apply(qtbot, monkeypatch, window, songs, when_noted=_rename_running(window))
        qtbot.waitUntil(
            lambda: not window.review_queue_controller._review_rows_predate_write,
            timeout=15_000,
        )
        assert all(_waits(session_factory, song) for song in songs)
        # Before, the rows read "Applied · Undo available": nothing said the covers were owed.
        assert [_state(window, song) for song in songs] == ["Applied · Cover waiting"] * 2
    finally:
        _stop_rename(window)
    qtbot.waitUntil(lambda: all(_settled(session_factory, song) for song in songs), timeout=15_000)
    qtbot.waitUntil(
        lambda: all("Cover waiting" not in _state(window, song) for song in songs),
        timeout=15_000,
    )
