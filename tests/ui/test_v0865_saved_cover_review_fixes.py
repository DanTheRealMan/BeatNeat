"""0.8.65 review of the approvals and covers part: what each finding now proves.

The reviewer's probes (written against 2d7d73128, where each failed), renamed to say what they
prove now. Bulk Apply schedules covers for confirmed tracks after their verified tag writes.
These tests hold that embed with a running job, change the files, or restart the window in between.
Invented names only.

One setup step changed: the held-cover test waited for the half-hour cap on the wait to run out
(``_SAVED_COVER_MAX_WAITS``). The fix removed the cap (a held cover now waits as long as the job
runs), so the test now checks that no cover is written while the job runs, then that both are
once it ends.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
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
    """Apply the songs' tags in one Bulk Apply. ``when_noted`` runs once, as Review's refresh
    first names the written files, just before the saved covers start waiting (a job that
    starts after the write, as the automatic Plex step does)."""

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
    qtbot.waitUntil(
        lambda: (
            window._file_mutation_thread is None
            and all(str(ID3(song).get("TIT2")) == f"Quiet Harbour {song.stem}" for song in songs)
        ),
        timeout=60_000,
    )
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


# -- 1. the automatic Plex step holds a saved cover back --------------------------------------


def test_a_saved_cover_is_embedded_while_plex_catches_up(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one", "two"))

    def plex_catches_up() -> None:
        window.plex_sync_controller._plex_sync_automatic = True
        window._plex_sync_thread = QThread(window)

    try:
        _bulk_apply(qtbot, monkeypatch, window, songs, when_noted=plex_catches_up)
        # The Plex step only reads the library and asks the server: the cover is written
        # beside it. At 2d7d73128 it waits for the Plex step (and for 30 minutes at most).
        qtbot.waitUntil(
            lambda: all(_embedded(song) == _ONE_PIXEL_PNG for song in songs), timeout=15_000
        )
        assert window._plex_sync_thread is not None  # still catching up
        qtbot.waitUntil(
            lambda: all(_settled(session_factory, song) for song in songs), timeout=15_000
        )
    finally:
        window.plex_sync_controller._plex_sync_automatic = False
        window._plex_sync_thread = None


# -- 2. a saved cover that could not be embedded is dropped -----------------------------------


def test_a_saved_cover_held_by_a_long_job_is_embedded_when_the_job_ends(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one", "two"))
    controller = window.artwork_apply_controller
    # At 2d7d73128 half a second of waiting stands for its half-hour cap (7,200 quarter
    # seconds); the cap is gone now, so nothing reads this any more.
    monkeypatch.setattr(artwork_apply_module, "_SAVED_COVER_MAX_WAITS", 2, raising=False)
    try:
        _bulk_apply(qtbot, monkeypatch, window, songs, when_noted=_rename_running(window))
        # Held while the Rename runs, however long: nothing is written meanwhile, and the
        # covers keep waiting (at 2d7d73128 they were dropped once the cap ran out).
        qtbot.waitUntil(lambda: controller._saved_cover_timer.isActive(), timeout=10_000)
        qtbot.wait(1_000)
        assert all(_embedded(song) != _ONE_PIXEL_PNG for song in songs)
        assert controller._saved_cover_timer.isActive()
    finally:
        _stop_rename(window)
    # The blocking job ended: the cover is tried again. At 2d7d73128 nothing retries it; the
    # files stay without their covers while their decisions say they wait.
    qtbot.waitUntil(
        lambda: all(_embedded(song) == _ONE_PIXEL_PNG for song in songs), timeout=15_000
    )
    # The decisions are settled when the write's job finishes, a moment after the files.
    qtbot.waitUntil(lambda: all(_settled(session_factory, song) for song in songs), timeout=15_000)


def test_a_saved_cover_still_owed_when_the_window_closed_waits_for_write_them_now(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one", "two"))
    # Reproduce an older Apply whose confirmation did not list the covers. Its
    # records carry no authority for a restart to write them.
    monkeypatch.setattr(
        "beatneat.ui.review_apply_controller.seal_confirmed_covers", lambda *_: None
    )
    try:
        _bulk_apply(qtbot, monkeypatch, window, songs, when_noted=_rename_running(window))
        assert all(_waits(session_factory, song) for song in songs)
        window.artwork_apply_controller.shutdown()  # what closing the window does
    finally:
        _stop_rename(window)
    window.close()
    assert all(_embedded(song) is None and _waits(session_factory, song) for song in songs)

    restarted = _window(qtbot, session_factory, tmp_path)
    controller = restarted.artwork_apply_controller
    # Activity still lists them for a person's Write them now.
    qtbot.waitUntil(
        lambda: (
            not controller._saved_cover_catch_up
            and (controller._saved_cover_reader is None or not controller._saved_cover_reader.busy)
        ),
        timeout=10_000,
    )
    qtbot.wait(300)
    assert all(_embedded(song) is None and _waits(session_factory, song) for song in songs)
    with session_factory() as session:
        owed = owed_saved_covers(session)
    assert len(owed) == len(songs) and not any(saved.sealed for saved in owed)

    controller.write_owed_saved_covers(owed)  # Write them now, after its confirmation
    qtbot.waitUntil(
        lambda: all(_embedded(song) == _ONE_PIXEL_PNG for song in songs), timeout=20_000
    )
    qtbot.waitUntil(lambda: all(_settled(session_factory, song) for song in songs), timeout=15_000)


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
        # At 2d7d73128 the rows read "Applied · Undo available": nothing says their covers
        # are still owed.
        states = [_state(window, song) for song in songs]
        assert all("Cover" in state for state in states), states
    finally:
        _stop_rename(window)


# -- 3. one missing file fails every saved cover of the Apply ---------------------------------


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
    # At 2d7d73128 the room check reads every file's size before the per-file loop, so the
    # missing one fails the whole job and "two" never gets its cover either.
    qtbot.waitUntil(lambda: _embedded(songs[1]) == _ONE_PIXEL_PNG, timeout=15_000)
    assert _waits(session_factory, songs[0])  # it stays saved


# -- 4. library processing on a later file of the Apply ---------------------------------------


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
        # At 2d7d73128 only the first file of the batch is checked against the files library
        # processing is reading: "two" is written while it is being read.
        assert _embedded(songs[1]) is None
    finally:
        window._library_processing_thread = None
        window._library_processing_active_paths = set()
    qtbot.waitUntil(lambda: _embedded(songs[1]) == _ONE_PIXEL_PNG, timeout=15_000)


# -- 5. no check that the file is still the one the Apply wrote --------------------------------


def test_a_file_changed_after_its_apply_does_not_get_the_saved_cover(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, songs, window = _approve_with_covers(qtbot, tmp_path, ("one", "two"))
    controller = window.artwork_apply_controller
    try:
        _bulk_apply(qtbot, monkeypatch, window, songs, when_noted=_rename_running(window))
        # Another program changes the file after the Apply, before its cover is embedded.
        songs[0].write_bytes(songs[0].read_bytes() + b"\xff\xfb\x90\x64" + b"other" * 64)
    finally:
        _stop_rename(window)
    qtbot.waitUntil(
        lambda: (
            not controller._saved_cover_paths
            and not controller._saved_cover_timer.isActive()
            and window._artwork_mutation_thread is None
        ),
        timeout=15_000,
    )
    # At 2d7d73128 the embed has no expected identity (the cover write from Review checks the
    # file against its preview): the cover goes into whatever file is at the path now.
    assert _embedded(songs[0]) is None
    assert _waits(session_factory, songs[0])
    assert _embedded(songs[1]) == _ONE_PIXEL_PNG  # the unchanged file gets its cover
