"""0.8.62: the Library's own jobs keep a Pause on disk, so Continue works after a restart.

Pause holds at the next safe point, keeps the progress on disk and survives an
app restart; Start then offers "Continue from N of M" or "Start over"; Cancel discards it. Until
0.8.62 desktop Fingerprinting, the integrity audit and Identification / Deep Research kept the
files a Pause left in memory only, so closing the window lost them. Each test pauses a job after
k of n items, builds a second window on the same database (a restart) and checks that:

* the job shows paused at "k of n" and its Start asks "Continue from k of n";
* Continue gives the worker exactly the n - k items left, in order, as a continued run;
* Cancel of the restored job removes the checkpoint, and a finished run leaves none;
* closing the window (which ends the job at its safe point) keeps the checkpoint like a Pause.

The controllers' own end handlers are driven with fake results; no worker thread starts (the
worker is built, then held, and its input is read). Synthetic paths only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.audio_integrity import AudioIntegrityBatchResult
from beatneat.application.job_checkpoints import JobCheckpointStore
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.ui import thread_lifetime
from beatneat.ui.background_workers import (
    AudioIntegrityWorker,
    FingerprintWorker,
    IdentificationWorker,
    ScanCancellationToken,
)
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.window_jobs import WindowJob


@pytest.fixture
def database(tmp_path: Path) -> Iterator[tuple[Path, SessionFactory]]:
    path = tmp_path / "library" / "inventory.sqlite3"
    path.parent.mkdir()
    engine = create_database(path)
    try:
        yield path, create_session_factory(engine)
    finally:
        engine.dispose()


@pytest.fixture
def held(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The job workers the controllers start, held (never run); the window's other background
    tasks (its reads) start as usual."""

    workers: list[Any] = []
    kinds = (FingerprintWorker, AudioIntegrityWorker, IdentificationWorker)
    start = thread_lifetime.start_worker

    def hold(thread: Any, worker: Any, slot: str = "run", *, asked: bool = True) -> None:
        if isinstance(worker, kinds):
            workers.append(worker)
        else:
            start(thread, worker, slot, asked=asked)

    monkeypatch.setattr(thread_lifetime, "start_worker", hold)
    return workers


def _window(qtbot: Any, factory: SessionFactory) -> MainWindow:
    window = MainWindow(factory)
    qtbot.addWidget(window)
    return window


def _saved(database: Path, job: str) -> Any:
    """What a new start of BeatNeat finds on disk."""

    return JobCheckpointStore.beside(database.resolve()).load(job)


def _end_held_run(job: WindowJob[Any]) -> None:
    """The held worker's thread is let go of, as its end does."""

    job.busy = None
    job.release()


def _tracks(tmp_path: Path, count: int) -> tuple[Path, ...]:
    return tuple(
        (tmp_path / "Music" / f"{index:02d} Track.mp3").absolute() for index in range(count)
    )


# ---- fingerprinting -------------------------------------------------------------------------


def _pause_fingerprinting(window: MainWindow, paths: tuple[Path, ...], done: int) -> None:
    controller = window.fingerprint_controller
    controller._fingerprint_paths = paths
    controller._fingerprint_automatic = False
    controller.job.begin(len(paths))
    controller.job.busy = lambda: True
    controller.job.advance(done)
    assert controller.job.pause()
    controller._fingerprint_done = done
    controller._on_fingerprint_finished(done, 0, 0, True)
    _end_held_run(controller.job)


def test_paused_fingerprinting_continues_after_a_restart_with_exactly_the_files_left(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path, held: list[Any]
) -> None:
    path, factory = database
    paths = _tracks(tmp_path, 5)
    first = _window(qtbot, factory)
    _pause_fingerprinting(first, paths, 2)
    saved = _saved(path, "fingerprint")
    assert saved is not None and saved.paths() == paths[2:] and (saved.done, saved.total) == (2, 5)

    again = _window(qtbot, factory)
    controller = again.fingerprint_controller
    job = controller.job
    assert job.state == "stopped" and job.can_continue() and job.can_cancel()
    assert "2 of 5 files done" in job.line()
    again.library_actions_controller.selected_inventory_paths = lambda: paths  # type: ignore[method-assign]

    with answer_with(start="continue") as asked:
        controller.start_fingerprinting_selected()
    assert asked[-1].continue_label == "Continue from 2 of 5 files"  # type: ignore[union-attr]
    assert [worker._paths for worker in held] == [paths[2:]]
    assert job.state == "running" and (job.progress.done, job.progress.total) == (2, 5)

    # The continued run finishes: nothing is left for another restart.
    controller._fingerprint_done = 3
    controller._on_fingerprint_finished(3, 0, 0, False)
    _end_held_run(job)
    assert _saved(path, "fingerprint") is None
    assert not job.can_continue()


def test_a_paused_automatic_batch_continues_that_batch_then_the_cycle_goes_on(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path, held: list[Any]
) -> None:
    path, factory = database
    paths = _tracks(tmp_path, 4)
    first = _window(qtbot, factory)
    first.fingerprint_controller._fingerprint_paths = paths
    first.fingerprint_controller._fingerprint_automatic = True
    first.fingerprint_controller.job.begin(4)
    first.fingerprint_controller.job.busy = lambda: True
    assert first.fingerprint_controller.job.pause()
    first.fingerprint_controller._fingerprint_done = 1
    first.fingerprint_controller._on_fingerprint_finished(1, 0, 0, True)
    _end_held_run(first.fingerprint_controller.job)
    assert _saved(path, "fingerprint").details == {"automatic": True}

    again = _window(qtbot, factory)
    assert again.fingerprint_controller.job.continue_()
    assert [worker._paths for worker in held] == [paths[1:]]
    assert again._automatic_fingerprint_cycle


def test_cancel_of_restored_fingerprinting_removes_its_checkpoint(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path
) -> None:
    path, factory = database
    _pause_fingerprinting(_window(qtbot, factory), _tracks(tmp_path, 3), 1)

    again = _window(qtbot, factory)
    with answer_with(start="start_over"):
        # Start over discards the paused files (and Start then asks for a selection).
        again.library_actions_controller.selected_inventory_paths = lambda: ()  # type: ignore[method-assign]
        again.fingerprint_controller.start_fingerprinting_selected()
    assert _saved(path, "fingerprint") is None

    _pause_fingerprinting(again, _tracks(tmp_path, 3), 1)
    third = _window(qtbot, factory)
    assert third.fingerprint_controller.job.cancel()
    assert _saved(path, "fingerprint") is None
    assert not third.fingerprint_controller.job.can_continue()


def test_closing_the_window_keeps_the_fingerprinting_left_like_a_pause(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path
) -> None:
    path, factory = database
    paths = _tracks(tmp_path, 6)
    window = _window(qtbot, factory)
    controller = window.fingerprint_controller
    controller._fingerprint_paths = paths
    controller.job.begin(len(paths))
    controller.job.advance(4)
    controller.job.cancellation = _token()
    controller.job.running = lambda: True  # type: ignore[method-assign]

    window.close()  # refused while the job ends at its safe point
    assert controller.job.cancellation.is_cancelled()
    controller._fingerprint_done = 4
    controller._on_fingerprint_finished(4, 0, 0, True)
    del controller.job.running
    window._close_after_scan = False

    saved = _saved(path, "fingerprint")
    assert saved is not None and saved.paths() == paths[4:] and (saved.done, saved.total) == (4, 6)


# ---- the integrity audit --------------------------------------------------------------------


def _records(factory: SessionFactory, paths: tuple[Path, ...]) -> tuple[InventoryRecord, ...]:
    with factory.begin() as session:
        inventory = InventoryRepository(session)
        return tuple(
            inventory.upsert_discovered_file(
                path=item, size_bytes=100 + index, modified_time_ns=1, status="ok"
            )
            for index, item in enumerate(paths)
        )


def _pause_audit(window: MainWindow, records: tuple[InventoryRecord, ...], done: int) -> None:
    controller = window.audio_tools_controller
    controller._integrity_records = records
    controller.integrity_job.begin(len(records))
    controller.integrity_job.busy = lambda: True
    controller.integrity_job.advance(done)
    assert controller.integrity_job.pause()
    controller._integrity_done = done
    controller._on_audio_integrity_finished(AudioIntegrityBatchResult((), 0, True))
    _end_held_run(controller.integrity_job)


def test_a_paused_integrity_audit_continues_after_a_restart_with_exactly_the_files_left(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path, held: list[Any]
) -> None:
    path, factory = database
    records = _records(factory, _tracks(tmp_path, 5))
    _pause_audit(_window(qtbot, factory), records, 3)
    saved = _saved(path, "audio_integrity")
    assert saved is not None and (saved.done, saved.total) == (3, 5)

    again = _window(qtbot, factory)
    controller = again.audio_tools_controller
    job = controller.integrity_job
    assert job.state == "stopped" and job.can_continue()
    assert "3 of 5 files done" in job.line()
    again.library_actions_controller.inventory_selection_count = lambda: 5  # type: ignore[method-assign]
    again.library_actions_controller.selected_inventory_records = lambda: records  # type: ignore[method-assign]

    with answer_with(start="continue") as asked:
        controller.audit_selected_audio()
    assert asked[-1].continue_label == "Continue from 3 of 5 files"  # type: ignore[union-attr]
    assert [[Path(item.path) for item in worker._records] for worker in held] == [
        [Path(record.path) for record in records[3:]]
    ]
    assert (job.progress.done, job.progress.total) == (3, 5)

    controller._integrity_done = 2
    controller._on_audio_integrity_finished(AudioIntegrityBatchResult((), 0, False))
    _end_held_run(job)
    assert _saved(path, "audio_integrity") is None


def test_cancel_of_a_restored_integrity_audit_removes_its_checkpoint(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path
) -> None:
    path, factory = database
    _pause_audit(_window(qtbot, factory), _records(factory, _tracks(tmp_path, 4)), 1)

    again = _window(qtbot, factory)
    assert again.audio_tools_controller.integrity_job.cancel()
    assert _saved(path, "audio_integrity") is None


def test_closing_the_window_keeps_the_integrity_audit_left_like_a_pause(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path
) -> None:
    path, factory = database
    records = _records(factory, _tracks(tmp_path, 4))
    window = _window(qtbot, factory)
    controller = window.audio_tools_controller
    controller._integrity_records = records
    controller.integrity_job.begin(4)
    controller.integrity_job.advance(1)
    controller.integrity_job.cancellation = _token()
    controller.integrity_job.running = lambda: True  # type: ignore[method-assign]

    window.close()
    assert controller.integrity_job.cancellation.is_cancelled()
    controller._integrity_done = 1
    controller._on_audio_integrity_finished(AudioIntegrityBatchResult((), 0, True))
    del controller.integrity_job.running
    window._close_after_scan = False

    saved = _saved(path, "audio_integrity")
    assert saved is not None and saved.paths() == tuple(Path(r.path) for r in records[1:])


# ---- identification and Deep Research --------------------------------------------------------


def _pause_research(window: MainWindow, paths: tuple[Path, ...], done: int, *, mode: str) -> None:
    controller = window.identification_controller
    controller._identification_mode = mode  # type: ignore[assignment]
    controller._identification_paths = controller._run_paths = paths
    controller._identification_completed_paths = set(paths[:done])
    controller.job.begin(len(paths))
    controller.job.busy = lambda: True
    controller.job.advance(done)
    assert controller.job.pause()
    controller._on_identification_finished(0, done, 0, 0, 0, "stopped")
    _end_held_run(controller.job)


@pytest.mark.parametrize("mode", ["identification", "deep_research"])
def test_paused_research_continues_after_a_restart_with_exactly_the_tracks_left(
    qtbot: Any,
    database: tuple[Path, SessionFactory],
    tmp_path: Path,
    held: list[Any],
    mode: str,
) -> None:
    path, factory = database
    paths = _tracks(tmp_path, 5)
    _pause_research(_window(qtbot, factory), paths, 2, mode=mode)
    saved = _saved(path, "identification")
    # 0.9.9: with the tracks it did, so that the results after a restart count them too.
    assert saved is not None
    assert saved.details == {"mode": mode, "listed": [str(track) for track in paths[:2]]}

    again = _window(qtbot, factory)
    again._provider_settings_ready = lambda: True  # type: ignore[method-assign]
    again._deep_research_settings_ready = lambda: True  # type: ignore[method-assign]
    controller = again.identification_controller
    job = controller.job
    assert job.state == "stopped" and job.can_continue()
    assert "2 of 5 tracks done" in job.line()
    assert again._resumable_identification_paths == paths[2:]
    assert again._research_paths == paths
    assert again.library_page.resume_identification_button.isEnabled()
    assert controller._identification_mode == mode

    with answer_with(start="continue") as asked:
        controller.start_research_workspace()
    assert asked[-1].continue_label == "Continue from 2 of 5 tracks"  # type: ignore[union-attr]
    assert [worker._paths for worker in held] == [paths[2:]]
    assert (job.progress.done, job.progress.total) == (2, 5)
    assert job.label == ("Deep research" if mode == "deep_research" else "Researching")

    controller._identification_completed_paths = set(paths[2:])
    controller._on_identification_finished(1, 2, 0, 0, 0, "completed")
    _end_held_run(job)
    assert _saved(path, "identification") is None


def test_cancel_of_restored_research_removes_its_checkpoint(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path
) -> None:
    path, factory = database
    _pause_research(_window(qtbot, factory), _tracks(tmp_path, 3), 1, mode="identification")

    again = _window(qtbot, factory)
    assert again.identification_controller.job.can_continue()
    with answer_with(cancel=True):
        again.identification_controller.cancel_identification()
    assert _saved(path, "identification") is None
    assert again._resumable_identification_paths == ()
    assert not again.identification_controller.job.can_continue()


def test_closing_the_window_keeps_the_research_left_like_a_pause(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path
) -> None:
    path, factory = database
    paths = _tracks(tmp_path, 4)
    window = _window(qtbot, factory)
    controller = window.identification_controller
    controller._identification_paths = paths
    controller._identification_completed_paths = {paths[0]}
    controller.job.begin(4)
    controller.job.advance(1)
    controller.job.cancellation = _token()
    controller.job.running = lambda: True  # type: ignore[method-assign]

    window.close()
    assert controller.job.cancellation.is_cancelled()
    controller._on_identification_finished(0, 1, 0, 0, 0, "cancelled")
    del controller.job.running
    window._close_after_scan = False

    saved = _saved(path, "identification")
    assert saved is not None and saved.paths() == paths[1:] and (saved.done, saved.total) == (1, 4)


def _token() -> ScanCancellationToken:
    return ScanCancellationToken()


def test_identify_selected_on_restored_research_asks_continue_first(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path, held: list[Any]
) -> None:
    _path, factory = database
    paths = _tracks(tmp_path, 4)
    _pause_research(_window(qtbot, factory), paths, 1, mode="identification")

    again = _window(qtbot, factory)
    again._provider_settings_ready = lambda: True  # type: ignore[method-assign]
    with answer_with(start="continue") as asked:
        again.identification_controller.start_identification_selected()
    assert asked[-1].continue_label == "Continue from 1 of 4 tracks"  # type: ignore[union-attr]
    assert [worker._paths for worker in held] == [paths[1:]]
