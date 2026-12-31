"""A write that was about to start never starts in a window that has closed (0.9.10).

An Apply that ends starts the next one a moment later. The window can close in between.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEventLoop, QThread, QTimer
from tests.ui.test_main_window import _seed_review_candidate
from tests.ui.test_v0864_preview_reservations_ui import _choose_cover, _window
from tests.ui.test_v0865_review_saved_covers import _library

from beatneat.application.album_artwork_cohort import AlbumArtworkCohort
from beatneat.application.saved_covers import SavedCover
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.main_window import MainWindow
from beatneat.ui.review_records import BundledArtworkApply


def _dispatch_timers() -> None:
    # A slow close pumps the event loop without accepting any more clicks.
    QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)


@pytest.mark.parametrize("closes", [False, True])
@pytest.mark.parametrize("names", [("one",), ("one", "two")], ids=["single", "bulk"])
def test_apply_waiting_for_cover_search_stops_at_close(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    names: tuple[str, ...],
    closes: bool,
) -> None:
    factory, songs = _library(tmp_path, names, same_tags=False)
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        for song in songs:
            review.approve_candidate(song, review.get_queue_item(song).top_candidate_id)
    window = MainWindow(
        factory,
        user_settings=UserSettings(
            apply_changes_immediately=True,
            review_start_state="all",
            path_update_mode="keep_current",
            online_lookup_enabled=False,
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: not window._has_active_job(ignore_identification=True))
    assert window.review_queue_controller.select_review_paths(tuple(songs))
    controller = window.review_apply_controller
    started: list[str] = []
    monkeypatch.setattr(
        controller, "_start_file_mutation", lambda _apply, **more: started.append(more["action"])
    )
    window._cover_art_thread = QThread(window)
    window._cover_art_operation = "discovery"
    window._cover_art_cancellation = token = ScanCancellationToken()
    controller.apply_review_selection()
    assert token.is_cancelled()
    window.artwork_lookup_controller._finalize_cover_art_thread_finished()

    def drain() -> None:
        _dispatch_timers()
        qtbot.waitUntil(lambda: controller.preflight_job.thread is None, timeout=15_000)

    if closes:
        monkeypatch.setattr(window, "apply_close_policy", drain)
        assert window.close()
    else:
        drain()
    assert started == ([] if closes else ["apply" if len(songs) == 1 else "bulk_apply"])


@pytest.mark.parametrize("closes", [False, True])
def test_the_next_approved_file_waits_when_the_window_closes(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, closes: bool
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "queued.mp3"
    song.write_bytes(b"synthetic")
    _, candidate = _seed_review_candidate(
        factory, song, title="Queued", artist="Artist", album="Album"
    )
    with factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(song, candidate)
    window = MainWindow(
        factory,
        user_settings=UserSettings(apply_changes_immediately=True, review_start_state="all"),
    )
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: not window._has_active_job(ignore_identification=True))
    controller = window.review_apply_controller
    assert window.review_queue_controller.select_review_path(song)
    with monkeypatch.context() as during_a_write:
        during_a_write.setattr(window, "_has_active_job", lambda **_ignored: True)
        window._file_mutation_thread = QThread(window)
        controller.apply_selected_file_changes()
        window._file_mutation_thread = None
    assert len(controller._queued_review_applies) == 1
    started: list[str] = []
    monkeypatch.setattr(
        controller, "_start_file_mutation", lambda _apply, **more: started.append(more["status"])
    )

    _start_in_a_moment(qtbot, window, controller.start_next_queued_review_apply, closes)
    assert len(started) == (0 if closes else 1)
    with factory() as session:
        decision = IdentificationReviewRepository(session).get_approved_decision(song, candidate)
    assert decision is not None  # still approved at the next start


@pytest.mark.parametrize("closes", [False, True])
def test_saved_cover_waits_during_close_pause(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, closes: bool
) -> None:
    window, song, _ = _window(qtbot, tmp_path, embed_artwork=True)
    window.show()
    controller = window.artwork_apply_controller
    controller._saved_cover_catch_up = False
    qtbot.waitUntil(
        lambda: controller._saved_cover_reader is None or not controller._saved_cover_reader.busy
    )
    cover = SavedCover("decision", 1, song, "candidate", "a" * 64, {}, sealed=True)
    started: list[Path] = []

    def start(_write: object, _status: str, **options: Any) -> bool:
        started.extend(options["protected_paths"])
        return True

    monkeypatch.setattr(controller, "_start_saved_cover_write", start)
    monkeypatch.setattr(window, "apply_close_policy", _dispatch_timers)
    controller.write_owed_saved_covers([cover])
    controller._saved_cover_timer.start(0)
    if closes:
        assert window.close()
    else:
        _dispatch_timers()
    assert started == ([] if closes else [song])


@pytest.mark.parametrize(("closes", "slow"), [(False, False), (True, False), (True, True)])
def test_the_cover_of_an_apply_waits_when_the_window_closes(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, closes: bool, slow: bool
) -> None:
    window, song, backups = _window(qtbot, tmp_path, embed_artwork=True)
    _choose_cover(window)
    selection = window.review_selection
    assert selection.candidate_id is not None
    assert selection.artwork_payload is not None and selection.artwork_provenance is not None
    window._pending_bundled_artwork = BundledArtworkApply(
        source_path=song,
        cohort=AlbumArtworkCohort(
            "Reviewed album", "Reviewed artist", (song,), candidate_id=selection.candidate_id
        ),
        payload=selection.artwork_payload,
        provenance=selection.artwork_provenance,
        candidate_id=selection.candidate_id,
        backup_directory=backups,
        confirmed_sources=(song,),
    )
    window._pending_bundled_artwork_source = song
    controller = window.artwork_apply_controller
    started: list[str] = []

    def start(_write: object, status: str, **_more: object) -> bool:
        started.append(status)
        return True

    monkeypatch.setattr(controller, "_start_artwork_mutation", start)
    if slow:
        monkeypatch.setattr(window, "apply_close_policy", _dispatch_timers)
    window.show()
    _start_in_a_moment(qtbot, window, controller.start_bundled_artwork_apply, closes)
    assert len(started) == (0 if closes else 1)


def test_close_stops_dispatch_before_handback_or_pause(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, user_settings=UserSettings())
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: not window._has_active_job(ignore_identification=True))
    controller = window.review_apply_controller
    observed = []

    def during_close() -> None:
        observed.append(controller._closing_review_actions)

    monkeypatch.setattr(window.writer_lease_controller, "begin_close_handback", during_close)
    monkeypatch.setattr(window, "apply_close_policy", during_close)
    assert window.close()
    assert len(observed) >= 2 and all(observed)


def _start_in_a_moment(qtbot: Any, window: MainWindow, start: Any, closes: bool) -> None:
    ran: list[bool] = []
    QTimer.singleShot(0, start)
    if closes:
        assert window.close()
    QTimer.singleShot(0, lambda: ran.append(True))
    qtbot.waitUntil(lambda: bool(ran))
