"""0.8.62 (round 3): server jobs a window paused stay with that window after a restart.

Every long job has Start, Pause, Continue and Cancel, and a Pause survives a
restart whatever started the job.

* **Full Auto on the automation server.** A run the window paused there is kept on disk with its
  run id; after a restart the Full Auto panel and the activity strip show it paused at "N of M
  tracks done" (not only Home). Continue asks to confirm the tracks left again and continues
  exactly that run once; Start over ends it first; Cancel asks and ends it on the server; a run
  that is no longer paused (or a server that no longer holds the writer) is forgotten with a
  plain reason, and another client's Continue is never followed.
* **The track menu keeps every paused job it knows.** Starting another track job no longer
  forgets a paused one: two paused jobs both survive a restart and a third job, and each
  continues and cancels its own run.

Fake servers answer in memory (no network); no real Full Auto or research runs.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent

from beatneat.application.job_checkpoints import JobCheckpointStore
from beatneat.automation.desktop_server import (
    FOLLOWED_RUNS,
    LONG_PREVIEW_TIMEOUT_SECONDS,
    DesktopServer,
    DesktopServerRefused,
    RunContinuedElsewhere,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui import full_auto_controller as module
from beatneat.ui.background_workers import FullAutoWorker, ScanCancellationToken
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.server_full_auto import EXECUTE, ServerFullAuto
from beatneat.ui.track_context_menu import ACTION_PREFIX, menu_action
from beatneat.ui.track_server_runs import SHELF_PREFIX, TrackServerRuns
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_HOLDER = LeaseHolder(kind="automation API server", process_id=1, holder="here:1:x")


@pytest.fixture
def database(tmp_path: Path) -> Iterator[tuple[Path, SessionFactory]]:
    FOLLOWED_RUNS.clear()
    path = tmp_path / "library" / "inventory.sqlite3"
    path.parent.mkdir()
    engine = create_database(path)
    try:
        yield path, create_session_factory(engine)
    finally:
        engine.dispose()
        FOLLOWED_RUNS.clear()


def _store(path: Path) -> JobCheckpointStore:
    return JobCheckpointStore.beside(path.resolve())


# ---- Full Auto on the automation server ------------------------------------------------------


class _FullAutoServer(DesktopServer):
    """The automation server's paused Full Auto run, in memory."""

    def __init__(self, run_id: str, left: tuple[Path, ...]) -> None:
        super().__init__(Path("inventory.sqlite3"), _HOLDER, ("127.0.0.1", 9), "x")
        self.run_id = run_id
        self.left = left
        self.status = "paused"
        self.continued: list[tuple[str | None, str]] = []
        self.cancelled: list[tuple[str, int]] = []
        self.continue_answer: str | None = None

    def get(
        self,
        run_id: str,
        *,
        items_offset: int = 0,
        items_limit: int = 100,
        wait_seconds: float = 0.0,
    ) -> dict[str, Any]:
        del items_offset, items_limit, wait_seconds
        items = [{"item": str(path), "state": "pending"} for path in self.left]
        return {
            "run_id": run_id,
            "operation": EXECUTE,
            "status": self.status,
            "segment": 1,
            "items": items,
            "item_count": len(items),
        }

    def call(
        self, operation: str, arguments: Mapping[str, Any], *, timeout: float | None = None
    ) -> dict[str, Any]:
        if operation == "library.full_auto.preview":
            assert timeout == LONG_PREVIEW_TIMEOUT_SECONDS
            paths = list(arguments["paths"])
            return {"preview": {"paths": paths}, "count": len(paths), "confirmation_id": "fresh"}
        if operation == "operations.runs.cancel":
            self.cancelled.append((str(arguments["run_id"]), int(arguments["paused_segment"])))
            self.status = "cancelled"
            return {
                "run_id": arguments["run_id"],
                "operation": EXECUTE,
                "status": "cancelled",
                "segment": arguments["paused_segment"],
            }
        raise AssertionError(operation)

    def run_operation(  # type: ignore[override]
        self,
        operation: str,
        arguments: Mapping[str, Any],
        *,
        progress: Callable[[int, int, str], None],
        control: Callable[[], str | None] = lambda: None,
        resume_id: str | None = None,
        on_run: Callable[[str], None] | None = None,
        follow_continued: bool = True,
    ) -> dict[str, Any]:
        del control, on_run
        assert operation == EXECUTE
        if self.continue_answer == "already_continued" and not follow_continued:
            raise RunContinuedElsewhere("continued elsewhere")
        self.continued.append((resume_id, str(arguments["confirmation_id"])))
        self.status = "completed"
        progress(5, 5, str(self.left[-1]))
        return {"count": len(self.left), "applied_count": len(self.left), "failed_count": 0}


class _Confirmations:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.asked: list[WriteConfirmationSpec] = []

        def confirm(_parent: object, spec: WriteConfirmationSpec, **_options: object) -> bool:
            self.asked.append(spec)
            return True

        monkeypatch.setattr(module, "confirm_write", confirm)


def _full_auto_window(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, server: DesktopServer | None
) -> MainWindow:
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window._user_settings = window._user_settings.model_copy(
        update={
            "confirm_full_auto_processing": True,
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(tmp_path / "backups"),
        }
    )
    window.writer_lease_controller.connect_tool_server = (  # type: ignore[method-assign]
        lambda **_kwargs: server
    )
    # A failure is recorded, never shown in a dialog that waits for an answer.
    warnings: list[str] = []
    window.__dict__["test_warnings"] = warnings
    window._show_operation_warning = (  # type: ignore[method-assign]
        lambda title, detail: warnings.append(f"{title}: {detail}")
    )
    return window


def _tracks(base: Path, count: int) -> tuple[Path, ...]:
    return tuple((base / "Music" / f"{index:02d} Song.mp3").absolute() for index in range(count))


def _paused_on_the_server(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, tracks: tuple[Path, ...]
) -> None:
    """A window's Full Auto of five tracks on the server, paused after two (the server's run
    ``run-7`` keeps the three left)."""

    window = _full_auto_window(qtbot, factory, tmp_path, None)
    controller = window.full_auto_controller
    server = ServerFullAuto(lambda: _FullAutoServer("run-7", tracks[2:]))
    server.paused_run = "run-7"
    server._paused_segment = 1
    server.remaining_paths = tracks[2:]
    controller._full_auto_server = server
    controller.job.begin(5)
    controller.job.advance(2, 5)
    controller._on_full_auto_finished(
        {"count": 2, "applied_count": 2, "failed_count": 0, "desktop_remaining_paths": tracks[2:]}
    )
    assert controller.job.state == "stopped"


@pytest.mark.parametrize("outcome", ["paused", "continue_failed", "replaced", "normal"])
def test_full_auto_keeps_the_pause_when_the_worker_is_deleted_during_delivery(
    qtbot: Any,
    database: tuple[Path, SessionFactory],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
) -> None:
    path, factory = database
    tracks = _tracks(tmp_path, 2)
    left = tracks[1:]
    window = _full_auto_window(qtbot, factory, tmp_path, None)
    controller = window.full_auto_controller
    server = ServerFullAuto.paused(
        lambda: _FullAutoServer("run-7", left), "run-7", segment=1, remaining=left
    )
    controller._full_auto_server = server
    controller.job.begin(2)
    controller.job.advance(1, 2)
    panel = window.library_page.full_auto_decision_panel
    panel.begin(tracks)
    if outcome == "continue_failed":
        controller._keep_server_run(server)
        controller._full_auto_resuming = True
    else:
        panel.set_pausing()
    # Exercise the controller's real connections. Keep the GUI out of its event loop
    # until the worker has processed every deferred delete, even on the normal path.
    delivered = threading.Event()
    lookups: list[str] = []
    gui = threading.get_ident()
    calls: list[int] = []
    set_paused = panel.set_paused

    def paused(**kwargs: Any) -> None:
        calls.append(threading.get_ident())
        set_paused(**kwargs)

    def finish(worker: FullAutoWorker) -> None:
        worker.progress.emit(1, 2, "One track done")
        if outcome == "continue_failed":
            worker.failed.emit("The preview failed")
        else:
            worker.finished.emit({"count": 1, "applied_count": 1, "desktop_remaining_paths": left})
        if outcome != "normal":
            worker.deleteLater()
        QCoreApplication.sendPostedEvents(worker, QEvent.Type.DeferredDelete)
        delivered.set()

    # Never dereference a potentially dangling native sender, even on the broken build.
    monkeypatch.setattr(controller, "sender", lambda: lookups.append("sender"))
    monkeypatch.setattr(panel, "set_paused", paused)
    monkeypatch.setattr(FullAutoWorker, "run", finish)
    controller._full_auto_batch = tracks
    controller._start_full_auto(tracks, carried=True)
    worker = controller.job.worker
    assert worker is not None and delivered.wait(10)
    alive_before_dispatch = shiboken6.isValid(worker)
    assert not calls
    if outcome == "replaced":
        # The previous result and progress are queued. The new job must receive neither.
        replacement = FullAutoWorker(server, tracks, ScanCancellationToken())
        controller.job.worker = replacement
        try:
            QCoreApplication.sendPostedEvents(None, QEvent.Type.MetaCall)
            assert controller.job.worker is replacement
            assert controller.job.progress.done == 0
            assert not controller._full_auto_left and not calls
            assert _store(path).load(module.SERVER_JOB_KEY) is None
        finally:
            controller.job.worker = worker
            controller.job.release()
        assert not alive_before_dispatch
        return

    qtbot.waitUntil(lambda: not controller.job.active(), timeout=10_000)
    assert alive_before_dispatch == (outcome == "normal")
    assert not shiboken6.isValid(worker)
    assert calls == [gui]
    assert not lookups
    assert panel.continue_button.isEnabled()
    assert controller._full_auto_left == left
    saved = _store(path).load(module.SERVER_JOB_KEY)
    assert saved is not None and saved.paths() == left
    assert saved.details == {"run_id": "run-7", "segment": 1}


def test_the_full_auto_panel_takes_back_a_run_paused_on_the_server_after_a_restart(
    qtbot: Any,
    database: tuple[Path, SessionFactory],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path, factory = database
    tracks = _tracks(tmp_path, 5)
    _paused_on_the_server(qtbot, factory, tmp_path, tracks)
    saved = _store(path).load(module.SERVER_JOB_KEY)
    assert saved is not None and saved.details == {"run_id": "run-7", "segment": 1}
    assert (saved.done, saved.total, saved.paths()) == (2, 5, tracks[2:])

    # A restart: the panel and the activity strip show the paused run, with its counts.
    fake = _FullAutoServer("run-7", tracks[2:])
    window = _full_auto_window(qtbot, factory, tmp_path, fake)
    controller = window.full_auto_controller
    panel = window.library_page.full_auto_decision_panel
    assert controller.job.state == "stopped" and controller.job.can_continue()
    assert controller.job.can_cancel()
    assert "2 of 5 tracks done" in controller.job.line()
    assert panel.summary_label.text().startswith(
        "Paused on the background server · 2 of 5 tracks done"
    )
    assert panel.continue_button.isEnabled() and panel.cancel_button.isEnabled()
    server = controller._full_auto_server
    assert server is not None and server.paused_run == "run-7"

    # Continue asks to confirm the three tracks left, then continues exactly that run, once.
    confirmations = _Confirmations(monkeypatch)
    controller.continue_full_auto_processing()
    qtbot.waitUntil(lambda: controller.job.thread is None and not controller.job.active())
    assert [spec.title for spec in confirmations.asked] == [
        "Continue Full Auto: process and apply 3 tracks"
    ]
    assert "The paused batch did 2 of 5 tracks" in confirmations.asked[0].summary
    assert fake.continued == [("run-7", "fresh")]
    assert _store(path).load(module.SERVER_JOB_KEY) is None


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("completed", "it finished on the background server meanwhile"),
        ("cancelled", "it was cancelled on the background server"),
        ("continued", "it was already continued elsewhere"),
        ("not_writer", "the background server no longer holds the database writer"),
    ],
)
def test_a_restored_server_run_no_longer_paused_is_forgotten_with_a_plain_reason(
    qtbot: Any,
    database: tuple[Path, SessionFactory],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    reason: str,
) -> None:
    path, factory = database
    tracks = _tracks(tmp_path, 5)
    _paused_on_the_server(qtbot, factory, tmp_path, tracks)
    fake = _FullAutoServer("run-7", tracks[2:])
    if change in {"completed", "cancelled"}:
        fake.status = change
    elif change == "continued":
        # Home continued it a moment before: the server's single-winner Continue says so.
        fake.continue_answer = "already_continued"
    window = _full_auto_window(qtbot, factory, tmp_path, None if change == "not_writer" else fake)
    controller = window.full_auto_controller
    _Confirmations(monkeypatch)
    monkeypatch.setattr(window, "_show_operation_warning", lambda *_args: None)

    controller.continue_full_auto_processing()
    qtbot.waitUntil(lambda: controller.job.thread is None)

    assert window.status_label.text().startswith(f"Full Auto can't continue from here: {reason}")
    assert controller.job.state == "idle" and not controller.job.can_continue()
    assert controller._full_auto_server is None
    assert _store(path).load(module.SERVER_JOB_KEY) is None
    assert not fake.continued  # nothing was continued, and no other client's run followed


def test_cancel_of_a_restored_server_run_asks_then_ends_it_on_the_server(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path
) -> None:
    path, factory = database
    tracks = _tracks(tmp_path, 5)
    _paused_on_the_server(qtbot, factory, tmp_path, tracks)
    fake = _FullAutoServer("run-7", tracks[2:])
    window = _full_auto_window(qtbot, factory, tmp_path, fake)
    controller = window.full_auto_controller

    with answer_with(cancel=True) as asked:
        controller.cancel_full_auto_processing()
    qtbot.waitUntil(lambda: controller.end_job.thread is None and bool(fake.cancelled))
    qtbot.waitUntil(lambda: controller.end_job.thread is None)

    assert len(asked) == 1 and "Undo" in asked[0].detail
    assert fake.cancelled == [("run-7", 1)] and not fake.continued
    assert _store(path).load(module.SERVER_JOB_KEY) is None
    assert not controller.job.can_continue()


def test_start_over_of_a_restored_server_run_ends_it_first_then_starts_fresh(
    qtbot: Any,
    database: tuple[Path, SessionFactory],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path, factory = database
    tracks = _tracks(tmp_path, 5)
    _paused_on_the_server(qtbot, factory, tmp_path, tracks)
    fake = _FullAutoServer("run-7", tracks[2:])
    window = _full_auto_window(qtbot, factory, tmp_path, fake)
    controller = window.full_auto_controller
    selection = tracks[:1]
    monkeypatch.setattr(
        window.library_actions_controller, "selected_inventory_paths", lambda: selection
    )
    monkeypatch.setattr(
        module.QMessageBox, "question", lambda *_args: module.QMessageBox.StandardButton.Yes
    )
    real_start = controller._start_full_auto
    fresh: list[tuple[Path, ...]] = []

    def start(paths: tuple[Path, ...], *, carried: bool = False) -> None:
        if not fresh and controller._full_auto_server is not None and not carried:
            fresh.append(())  # the first Start: it asks to end the paused run first
            real_start(paths, carried=carried)
            return
        fresh.append(paths)

    monkeypatch.setattr(controller, "_start_full_auto", start)

    controller.start_full_auto_processing()
    qtbot.waitUntil(lambda: controller.end_job.thread is None and len(fresh) == 2)

    assert fake.cancelled == [("run-7", 1)]
    assert fresh[1] == selection
    assert _store(path).load(module.SERVER_JOB_KEY) is None


# ---- the track menu keeps every paused job ------------------------------------------------------


class _TrackServer(DesktopServer):
    """Track-menu runs in memory: each reports 1 of 4 tracks done; a run asked to pause pauses;
    a continued or new run completes at its next read once ``finish_on_read`` is set."""

    def __init__(self) -> None:
        super().__init__(Path("inventory.sqlite3"), _HOLDER, ("127.0.0.1", 9), "x")
        self.runs: dict[str, str] = {}
        # 0.8.62 (round 4): each run's segment (a Continue starts the next one).
        self.segments: dict[str, int] = {}
        self.operations: dict[str, str] = {}
        self.requests: list[str] = []
        self.finish_on_read = False
        self._lock = threading.Lock()
        self._changed = threading.Event()

    def _document(self, run_id: str) -> dict[str, Any]:
        status = self.runs.get(run_id, "running")
        return {
            "run_id": run_id,
            "operation": self.operations.get(run_id, "library.identify"),
            "status": status,
            "segment": self.segments.get(run_id, 1),
            "progress": {"done": 1, "total": 4},
            "controls": {"pause": status == "running", "resume": status == "paused"},
            "result": {} if status == "completed" else None,
        }

    def _request(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        del timeout
        route = path.split("?")[0]
        with self._lock:
            self.requests.append(f"{method} {route}")
        if route.endswith(("/submit", "/resume")):
            # A previous pause woke its own long poll. Leaving that event set makes
            # every read of the next run return immediately and flood the GUI with progress.
            self._changed.clear()
        if route.endswith("/submit"):
            run_id = f"run-{len(self.runs) + 1}"
            self.runs[run_id] = "running"
            self.operations[run_id] = str((body or {}).get("operation") or route.split("/")[-2])
            return self._document(run_id)
        run_id = route.rsplit("/runs/", 1)[1].split("/")[0]
        if route.endswith("/pause"):
            self.runs[run_id] = "paused"
            self._changed.set()
        elif route.endswith("/cancel"):
            guard = path.split("paused_segment=")[1] if "paused_segment=" in path else None
            if guard is not None and (
                self.runs.get(run_id) != "paused" or self.segments.get(run_id, 1) != int(guard)
            ):
                # The server's guard: only the paused segment the client observed ends.
                raise DesktopServerRefused(
                    f"Operation run {run_id} is no longer on paused segment {guard}.", status=400
                )
            self.runs[run_id] = "cancelled"
        elif route.endswith("/resume"):
            self.runs[run_id] = "running"
            self.segments[run_id] = self.segments.get(run_id, 1) + 1
        elif method == "GET" and self.runs.get(run_id) == "running":
            if self.finish_on_read:
                self.runs[run_id] = "completed"
            else:
                self._changed.wait(0.05)
        return self._document(run_id)

    def sent(self, verb: str) -> list[str]:
        with self._lock:
            return [request for request in self.requests if request.endswith(verb)]


def _track_window(qtbot: Any, factory: SessionFactory, server: _TrackServer) -> MainWindow:
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.writer_lease_controller.connect_tool_server = (  # type: ignore[method-assign]
        lambda **_kwargs: server
    )
    return window


_A = tuple(Path(f"C:/Music/A/{name}.mp3") for name in ("a", "b", "c", "d"))
_B = tuple(Path(f"C:/Music/B/{name}.mp3") for name in ("e", "f", "g", "h"))
_C = tuple(Path(f"C:/Music/C/{name}.mp3") for name in ("i", "j"))


def _start_and_pause(qtbot: Any, runs: TrackServerRuns, operation: str, tracks: Any) -> None:
    runs.start(operation, tracks)
    qtbot.waitUntil(lambda: runs._live is not None and runs.job.progress.done == 1)
    assert runs.job.pause()
    qtbot.waitUntil(lambda: runs.paused is not None)


def _menu_items(window: MainWindow) -> dict[str, Any]:
    installer = window.track_menu_controller.installers["library"]
    menu = installer.build()
    assert menu is not None and installer.spec is not None and installer.spec.count == 0
    more = menu_action(menu, "more")
    assert more is not None
    items = {
        key: action
        for action in more.menu().actions()
        if (key := action.objectName().removeprefix(ACTION_PREFIX)).startswith(
            ("continue_server_job", "cancel_server_job")
        )
    }
    if items:
        assert more.isEnabled() and more.menu().isEnabled()
        assert all(action.isEnabled() for action in items.values())
    return items


def test_two_paused_track_menu_jobs_survive_a_restart_and_a_third_job(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    server = _TrackServer()
    window = _track_window(qtbot, factory, server)
    runs = TrackServerRuns(window)
    window.track_menu_controller._server_runs = runs
    _start_and_pause(qtbot, runs, "library.identify", _A)
    # Another job: the paused Identify stays paused (on the shelf), not forgotten.
    _start_and_pause(qtbot, runs, "library.deep_research", _B)
    assert [saved.details["run_id"] for _job, saved in runs.paused_runs()] == ["run-2", "run-1"]
    assert server.runs == {"run-1": "paused", "run-2": "paused"}

    # A restart: both come back, newest first, each with its own Continue and Cancel.
    again = _track_window(qtbot, factory, server)
    restored = again.track_menu_controller._server_runs
    assert restored is not None
    assert [saved.details["run_id"] for _job, saved in restored.paused_runs()] == [
        "run-2",
        "run-1",
    ]
    items = _menu_items(again)
    assert [item.text() for item in items.values()] == [
        "Continue deep research (1 of 4 tracks)…",
        "Cancel deep research (1 of 4 tracks)…",
        "Continue identifying tracks (1 of 4 tracks)…",
        "Cancel identifying tracks (1 of 4 tracks)…",
    ]

    # A third job runs to its end; both paused jobs stay paused and listed.
    server.finish_on_read = True
    restored.start("library.process", _C)
    qtbot.waitUntil(lambda: not restored._runner.busy and server.runs.get("run-3") == "completed")
    assert [saved.details["run_id"] for _job, saved in restored.paused_runs()] == [
        "run-2",
        "run-1",
    ]

    # Each continues and cancels its own run.
    items = _menu_items(again)
    identify = items["continue_server_job_2"]
    with answer_with(start="continue"):
        identify.trigger()
    qtbot.waitUntil(lambda: not restored._runner.busy and server.runs["run-1"] == "completed")
    assert server.sent("/resume") == ["POST /v1/operations/runs/run-1/resume"]
    assert [saved.details["run_id"] for _job, saved in restored.paused_runs()] == ["run-2"]

    cancel = _menu_items(again)["cancel_server_job"]
    with answer_with(cancel=True):
        cancel.trigger()
    qtbot.waitUntil(lambda: server.runs["run-2"] == "cancelled")
    assert server.sent("/cancel") == ["POST /v1/operations/runs/run-2/cancel"]
    assert not restored.paused_runs() and not _menu_items(again)
    qtbot.waitUntil(lambda: not restored._cancels.busy)
    assert _store(path).jobs() == ()


def test_the_same_job_on_other_tracks_leaves_the_paused_one_paused(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    server = _TrackServer()
    window = _track_window(qtbot, factory, server)
    runs = TrackServerRuns(window)
    window.track_menu_controller._server_runs = runs
    _start_and_pause(qtbot, runs, "library.identify", _A)
    server.finish_on_read = True

    with answer_with(start="start_over") as asked:
        runs.start("library.identify", _B)
    qtbot.waitUntil(lambda: not runs._runner.busy and server.runs.get("run-2") == "completed")

    assert not asked  # other tracks: nothing to ask; the paused Identify stays paused
    assert server.runs["run-1"] == "paused" and not server.sent("/cancel")
    assert [saved.details["run_id"] for _job, saved in runs.paused_runs()] == ["run-1"]
    assert any(key.startswith(SHELF_PREFIX) for key in _store(path).jobs())

    # The same operation on the same tracks asks for that one.
    with answer_with(start=None) as asked:
        runs.start("library.identify", _A)
    assert asked and asked[-1].continue_label == "Continue from 1 of 4 tracks"  # type: ignore[union-attr]
