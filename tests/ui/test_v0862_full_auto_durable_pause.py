"""0.8.62: desktop Full Auto keeps a Pause on disk, so Continue works after a restart.

Pause holds at the next safe point (after the current track), keeps the progress
on disk and survives an app restart; Start then offers "Continue from N of M" or "Start over";
Cancel discards it (the tracks already written stay written); Continue never renews a
confirmation silently. Until 0.8.62 a batch the window ran itself kept the tracks a Pause left in
memory only, and its Continue went on without asking again. These tests pause a batch after k of
n tracks, build a second window on the same database (a restart) and check that:

* the batch shows paused at "k of n tracks done" and its Start asks "Continue from k of n";
* Continue asks a new confirmation of exactly the n - k tracks left and starts exactly those;
* declining that confirmation keeps the batch paused, its tracks left still on disk;
* Cancel removes the checkpoint, a completed batch leaves none, and closing the window keeps it
  like a Pause.

A batch on the automation server keeps its paused run there: Home lists it, and its Continue needs
a new confirmation of what is left (the server's own rule, checked last).

The controller's own end handlers are driven with fake results and the start of a continued
batch is recorded instead of run; no worker thread starts. Synthetic paths only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application.home_status import _named
from beatneat.application.job_checkpoints import JobCheckpointStore
from beatneat.automation.runs import RUN_SPECS
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.operation_run_repository import RunCard
from beatneat.ui import full_auto_controller as module
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.home_running import server_view
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.write_confirmation import WriteConfirmationSpec


@pytest.fixture
def database(tmp_path: Path) -> Iterator[tuple[Path, SessionFactory]]:
    path = tmp_path / "library" / "inventory.sqlite3"
    path.parent.mkdir()
    engine = create_database(path)
    try:
        yield path, create_session_factory(engine)
    finally:
        engine.dispose()


class _Confirmations:
    """What the write confirmation asked, and its answer."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, answer: bool) -> None:
        self.asked: list[WriteConfirmationSpec] = []
        self.answer = answer

        def confirm(_parent: object, spec: WriteConfirmationSpec, **_options: object) -> bool:
            self.asked.append(spec)
            return self.answer

        monkeypatch.setattr(module, "confirm_write", confirm)


def _window(qtbot: Any, factory: SessionFactory) -> MainWindow:
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window._user_settings = window._user_settings.model_copy(
        update={"confirm_full_auto_processing": True}
    )
    return window


def test_remote_album_undo_preview_allows_time_to_verify_the_group(
    qtbot: Any, database: tuple[Path, SessionFactory], monkeypatch: pytest.MonkeyPatch
) -> None:
    _path, factory = database
    window = _window(qtbot, factory)
    controller = window.full_auto_controller
    calls = []

    class Writer:
        def call(self, operation, arguments, *, timeout=None):
            calls.append((operation, arguments, timeout))
            return {"confirmation_id": "verified-album"}

    def run_preview(action, completed):
        assert completed == controller._on_album_undo_previewed
        assert action() == {"confirmation_id": "verified-album"}

    monkeypatch.setattr(controller, "_full_auto_server", SimpleNamespace(writer=Writer()))
    monkeypatch.setattr(controller, "_start_album_undo_worker", run_preview)

    controller.undo_full_auto_album("receipted-album")

    assert calls == [
        ("library.full_auto.album_undo.preview", {"group_id": "receipted-album"}, 900.0)
    ]


def _tracks(base: Path, count: int) -> tuple[Path, ...]:
    return tuple((base / "Music" / f"{index:02d} Song.mp3").absolute() for index in range(count))


def _saved(database: Path) -> Any:
    """What a new start of BeatNeat finds on disk."""

    return JobCheckpointStore.beside(database.resolve()).load("full_auto")


def _pause_after(window: MainWindow, batch: tuple[Path, ...], done: int) -> None:
    """The batch as a Pause leaves it: ``done`` tracks written, the worker ended at its safe
    point after the current track."""

    controller = window.full_auto_controller
    controller._full_auto_batch = batch
    controller._full_auto_done = set(batch[:done])
    controller.job.begin(len(batch))
    controller.job.advance(done, len(batch))
    controller.job.busy = lambda: True
    assert controller.job.pause() and controller.job.state == "stopping"
    controller._on_full_auto_finished({"cancelled": True, "applied_count": done, "count": done})
    controller.job.busy = None
    controller.job.release()
    assert controller.job.state == "stopped"


def _record_starts(window: MainWindow) -> list[tuple[tuple[Path, ...], bool]]:
    """Record the batches Continue starts (and make the job look started)."""

    controller = window.full_auto_controller
    started: list[tuple[tuple[Path, ...], bool]] = []

    def start(paths: tuple[Path, ...], *, carried: bool = False) -> None:
        started.append((paths, carried))
        controller.job.begin(len(paths), carried=carried)
        controller.job.busy = lambda: True

    controller._start_full_auto = start  # type: ignore[method-assign]
    return started


def test_a_paused_batch_survives_a_restart_and_continue_confirms_exactly_the_tracks_left(
    qtbot: Any,
    database: tuple[Path, SessionFactory],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path, factory = database
    batch = _tracks(tmp_path, 5)
    _pause_after(_window(qtbot, factory), batch, 2)
    saved = _saved(path)
    assert saved is not None and saved.paths() == batch[2:]
    assert (saved.done, saved.total) == (2, 5)

    # A restart: a second window on the same database.
    window = _window(qtbot, factory)
    controller = window.full_auto_controller
    job = controller.job
    assert job.state == "stopped" and job.can_continue() and job.can_cancel()
    assert "2 of 5 tracks done" in job.line()
    panel = window.library_page.full_auto_decision_panel
    assert "2 of 5 tracks done" in panel.summary_label.text()
    assert panel.queue_model.rowCount() == 3

    confirmations = _Confirmations(monkeypatch, answer=True)
    started = _record_starts(window)
    with answer_with(start="continue") as asked:
        controller.start_full_auto_processing()

    assert asked[-1].continue_label == "Continue from 2 of 5 tracks"
    # Continue asks again, for exactly the tracks left, and starts exactly those.
    spec = confirmations.asked[-1]
    assert spec.title.startswith("Continue Full Auto")
    assert [row.track for row in spec.rows] == [track.name for track in batch[2:]]
    assert "did 2 of 5 tracks" in spec.summary
    assert started == [(batch[2:], True)]
    # The continued batch goes on over the whole scope.
    assert (job.progress.done, job.progress.total) == (2, 5)


def test_declining_the_new_confirmation_keeps_the_batch_paused(
    qtbot: Any,
    database: tuple[Path, SessionFactory],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path, factory = database
    batch = _tracks(tmp_path, 4)
    _pause_after(_window(qtbot, factory), batch, 1)

    window = _window(qtbot, factory)
    controller = window.full_auto_controller
    confirmations = _Confirmations(monkeypatch, answer=False)
    started = _record_starts(window)
    controller.continue_full_auto_processing()

    assert len(confirmations.asked) == 1 and not started
    assert controller.job.state == "stopped" and controller.job.can_continue()
    assert window.status_label.text().startswith("Full Auto stays paused · 3 tracks left")
    saved = _saved(path)
    assert saved is not None and saved.paths() == batch[1:]

    # In the same session too: a Pause then Continue asks again (never renewed silently).
    confirmations.answer = True
    controller.continue_full_auto_processing()
    assert started == [(batch[1:], True)]


def test_without_confirmations_in_settings_continue_starts_the_tracks_left_at_once(
    qtbot: Any,
    database: tuple[Path, SessionFactory],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _path, factory = database
    batch = _tracks(tmp_path, 3)
    _pause_after(_window(qtbot, factory), batch, 1)

    window = _window(qtbot, factory)
    window._user_settings = window._user_settings.model_copy(
        update={"confirm_full_auto_processing": False}
    )
    confirmations = _Confirmations(monkeypatch, answer=False)
    started = _record_starts(window)
    assert window.full_auto_controller.job.continue_()
    assert not confirmations.asked and started == [(batch[1:], True)]


def test_cancel_of_a_restored_batch_removes_its_checkpoint(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path
) -> None:
    path, factory = database
    _pause_after(_window(qtbot, factory), _tracks(tmp_path, 3), 1)

    window = _window(qtbot, factory)
    controller = window.full_auto_controller
    assert controller.job.state == "stopped"
    with answer_with(cancel=True) as asked:
        controller.cancel_full_auto_processing()
    assert asked and "Check Activity for available Undo actions." in asked[-1].detail
    assert controller.job.state == "idle" and not controller.job.can_continue()
    assert controller._full_auto_left == ()
    assert _saved(path) is None


def test_start_over_discards_the_paused_batch(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path
) -> None:
    path, factory = database
    _pause_after(_window(qtbot, factory), _tracks(tmp_path, 3), 2)

    window = _window(qtbot, factory)
    controller = window.full_auto_controller
    assert controller.job.state == "stopped" and controller.job.can_continue()
    window.library_actions_controller.selected_inventory_paths = lambda: ()  # type: ignore[method-assign]
    with answer_with(start="start_over") as asked:
        controller.start_full_auto_processing()
    assert asked and asked[-1].continue_label == "Continue from 2 of 3 tracks"
    assert _saved(path) is None and not controller.job.can_continue()


def test_a_completed_batch_leaves_no_checkpoint(
    qtbot: Any,
    database: tuple[Path, SessionFactory],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path, factory = database
    batch = _tracks(tmp_path, 3)
    _pause_after(_window(qtbot, factory), batch, 1)

    window = _window(qtbot, factory)
    controller = window.full_auto_controller
    _Confirmations(monkeypatch, answer=True)
    _record_starts(window)
    assert controller.job.continue_()
    # The rest is written: the checkpoint stays until the batch ends, then goes.
    assert _saved(path) is not None
    controller._full_auto_done = set(batch[1:])
    controller._on_full_auto_finished(
        {"cancelled": False, "applied_count": 2, "count": 2, "failed_count": 0}
    )
    assert _saved(path) is None


def test_closing_the_window_keeps_the_tracks_left_like_a_pause(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path
) -> None:
    path, factory = database
    batch = _tracks(tmp_path, 6)
    window = _window(qtbot, factory)
    controller = window.full_auto_controller
    controller._full_auto_batch = batch
    controller._full_auto_done = set(batch[:4])
    controller.job.begin(len(batch))
    controller.job.advance(4)
    token = ScanCancellationToken()
    controller.job.cancellation = token
    controller.job.running = lambda: True  # type: ignore[method-assign]

    window.close()  # refused while the batch ends after the current track
    assert token.should_stop_after_current() and token.is_cancelled()
    controller._on_full_auto_finished({"cancelled": True, "applied_count": 4, "count": 4})
    del controller.job.running
    window._close_after_scan = False

    saved = _saved(path)
    assert saved is not None and saved.paths() == batch[4:]
    assert (saved.done, saved.total) == (4, 6)


def test_a_server_batch_stays_paused_on_the_server_and_needs_a_new_confirmation() -> None:
    """The window is read-only: Full Auto runs on the automation server, whose paused run keeps
    the tracks left (durable there). After a restart Home lists it; its Continue needs a new
    confirmation of what is left, so Home sends you to Activity instead of renewing it."""

    assert RUN_SPECS["library.full_auto.execute"].resume == "remaining_new_confirmation"
    card = _named(
        RunCard(
            run_id="a" * 32,
            operation="library.full_auto.execute",
            status="paused",
            done=2,
            total=5,
            estimated_seconds=None,
            updated_at="2026-11-28T10:00:00+00:00",
            transport="http",
        )
    )
    assert card.can_continue and card.continue_needs_preview and card.can_cancel
    view = server_view(card)
    assert not view.can_continue
    assert view.continue_tip.startswith("Continue needs a new confirmation of what is left")
