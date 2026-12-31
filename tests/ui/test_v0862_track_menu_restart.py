"""0.8.62 (round 2): a paused track-menu server job, and research started from anywhere.

Every long job has Start, Pause, Continue and Cancel, and a Pause survives a
restart, whatever started the job.

* A track menu's job on the automation server that pauses (its Pause, or closing the window with
  "Pause it") is kept on disk with its run. After a restart the track menu offers "Continue …"
  and the activity strip shows it paused; Continue continues exactly that run, Start over
  cancels it first and starts again, Cancel cancels it on the server, and a run that is no
  longer paused there is forgotten with a plain reason.
* Deep Research from Review's recheck or the Assistant asks "Continue from N of M" or "Start
  over" when a research is paused, as the Library's and the research page's Start do.

A fake server answers in memory (no network); no research worker runs.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.assistant_tools import ProposalRequest
from beatneat.application.job_checkpoints import JobCheckpointStore, make_checkpoint
from beatneat.automation.desktop_server import (
    FOLLOWED_RUNS,
    DesktopServer,
    DesktopServerRefused,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.track_context_menu import menu_action
from beatneat.ui.track_server_runs import JOB_KEY, TrackServerRuns


class _Server(DesktopServer):
    """A DesktopServer whose runs live in memory: each run reports 1 of 4 tracks done; a run
    asked to pause pauses, a continued or new run completes at its next read."""

    def __init__(self) -> None:
        holder = LeaseHolder(kind="automation API server", process_id=1, holder="here:1:x")
        super().__init__(Path("inventory.sqlite3"), holder, ("127.0.0.1", 9), "x")
        self.runs: dict[str, str] = {}
        # 0.8.62 (round 4): each run's segment (a Continue starts the next one).
        self.segments: dict[str, int] = {}
        self.requests: list[str] = []
        self.resume_outcome: str | None = None
        self.finish_on_read = False
        self._lock = threading.Lock()
        self._changed = threading.Event()

    def _document(self, run_id: str) -> dict[str, Any]:
        status = self.runs.get(run_id, "running")
        return {
            "run_id": run_id,
            "operation": "library.identify",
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
        route = path.split("?")[0]
        with self._lock:
            self.requests.append(f"{method} {route}")
        if route.endswith("/submit"):
            run_id = f"run-{len(self.runs) + 1}"
            self.runs[run_id] = "running"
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
            if self.resume_outcome is not None:
                return {**self._document(run_id), "outcome": self.resume_outcome}
            self.runs[run_id] = "running"
            self.segments[run_id] = self.segments.get(run_id, 1) + 1
            self.finish_on_read = True
        elif method == "GET" and self.runs.get(run_id) == "running":
            if self.finish_on_read:
                self.runs[run_id] = "completed"
            else:
                self._changed.wait(0.05)
        return self._document(run_id)

    def sent(self, verb: str) -> list[str]:
        with self._lock:
            return [request for request in self.requests if request.endswith(verb)]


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


def _window(qtbot: Any, factory: SessionFactory, server: _Server | None) -> MainWindow:
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.writer_lease_controller.connect_tool_server = (  # type: ignore[method-assign]
        lambda **_kwargs: server
    )
    return window


_TRACKS = tuple(Path(f"C:/Music/{name}.mp3") for name in ("a", "b", "c", "d"))


def _paused_run(qtbot: Any, factory: SessionFactory, server: _Server) -> TrackServerRuns:
    """A track menu's Identify of four tracks on the server, paused after the first."""

    window = _window(qtbot, factory, server)
    runs = TrackServerRuns(window)
    window.track_menu_controller._server_runs = runs
    runs.start("library.identify", _TRACKS)
    qtbot.waitUntil(lambda: runs.job.progress.done == 1)
    assert runs.job.pause()
    qtbot.waitUntil(lambda: runs.durable.saved is not None)
    return runs


def _saved(path: Path) -> Any:
    return JobCheckpointStore.beside(path.resolve()).load(JOB_KEY)


def _restarted(qtbot: Any, factory: SessionFactory, server: _Server | None) -> TrackServerRuns:
    window = _window(qtbot, factory, server)
    runs = window.track_menu_controller._server_runs
    assert runs is not None, "the paused track-menu job is restored at start-up"
    return runs


def test_a_paused_track_menu_job_survives_a_restart_and_continue_resumes_that_run(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    server = _Server()
    _paused_run(qtbot, factory, server)
    saved = _saved(path)
    assert saved is not None
    assert saved.details == {"operation": "library.identify", "run_id": "run-1", "segment": 1}
    assert (saved.done, saved.total, saved.paths()) == (1, 4, _TRACKS)

    runs = _restarted(qtbot, factory, server)
    window = runs._window
    assert runs.job.state == "stopped" and runs.job.can_continue() and runs.job.can_cancel()
    assert "1 of 4 tracks done" in runs.job.line()
    installer = window.track_menu_controller.installers["library"]
    menu = installer.build()
    assert menu is not None and installer.spec is not None and installer.spec.count == 0
    more = menu_action(menu, "more")
    assert more is not None and more.isEnabled() and more.menu().isEnabled()
    item = menu_action(more.menu(), "continue_server_job")
    assert item is not None and item.isEnabled()
    assert item.text() == "Continue identifying tracks (1 of 4 tracks)…"
    rename = menu_action(menu, "rename")
    assert rename is not None and not rename.isEnabled()

    with answer_with(start="continue") as asked:
        item.trigger()
    assert asked[-1].continue_label == "Continue from 1 of 4 tracks"  # type: ignore[union-attr]
    qtbot.waitUntil(lambda: not runs._runner.busy)
    assert server.sent("/resume") == ["POST /v1/operations/runs/run-1/resume"]
    assert not server.sent("/submit")[1:]  # only the first window submitted
    assert server.runs["run-1"] == "completed"
    assert _saved(path) is None


def test_start_over_from_the_track_menu_cancels_the_paused_run_then_starts_fresh(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    server = _Server()
    _paused_run(qtbot, factory, server)
    runs = _restarted(qtbot, factory, server)
    server.finish_on_read = True

    with answer_with(start="start_over"):
        runs.start("library.identify", _TRACKS)
    qtbot.waitUntil(lambda: not runs._runner.busy)

    assert server.runs == {"run-1": "cancelled", "run-2": "completed"}
    cancel = server.requests.index("POST /v1/operations/runs/run-1/cancel")
    assert (
        cancel
        < len(server.requests) - server.requests[::-1].index("POST /v1/operations/runs/submit") - 1
    )
    assert _saved(path) is None


def test_cancel_of_the_restored_job_cancels_its_run_on_the_server(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    server = _Server()
    _paused_run(qtbot, factory, server)
    runs = _restarted(qtbot, factory, server)

    installer = runs._window.track_menu_controller.installers["review"]
    menu = installer.build()
    assert menu is not None and installer.spec is not None and installer.spec.count == 0
    cancel = menu_action(menu, "cancel_server_job")
    assert cancel is not None and cancel.isEnabled()
    with answer_with(cancel=False):
        cancel.trigger()
    assert not server.sent("/cancel")
    with answer_with(cancel=True):
        cancel.trigger()
    # 0.8.62 (round 4): the job goes once the server confirms the Cancel.
    qtbot.waitUntil(lambda: runs.job.state == "idle")
    assert server.sent("/cancel") == ["POST /v1/operations/runs/run-1/cancel"]
    assert server.runs["run-1"] == "cancelled"
    assert _saved(path) is None and runs.paused is None


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("completed", "it finished on the background server meanwhile"),
        ("cancelled", "it was cancelled on the background server"),
        ("continued", "it was already continued elsewhere"),
        ("not_writer", "the background server no longer holds the database writer"),
    ],
)
def test_a_run_no_longer_paused_on_the_server_is_forgotten_with_a_plain_reason(
    qtbot: Any, database: tuple[Path, SessionFactory], change: str, reason: str
) -> None:
    path, factory = database
    server = _Server()
    _paused_run(qtbot, factory, server)
    if change in {"completed", "cancelled"}:
        server.runs["run-1"] = change
    elif change == "continued":
        # Home continued it a moment before: the server's single-winner Continue says so.
        server.resume_outcome = "already_continued"
    runs = _restarted(qtbot, factory, None if change == "not_writer" else server)
    window = runs._window

    assert runs.job.continue_()
    qtbot.waitUntil(lambda: not runs._runner.busy)

    ending = {
        "continued": " (Home's Running and next or another window).",
        "not_writer": " (Home's Running and next still lists it).",
    }.get(change, ".")
    said = f"Identifying tracks can't continue from here: {reason}{ending}"
    assert window.status_label.text() == said
    assert _saved(path) is None and runs.paused is None
    if change != "continued":
        assert not server.sent("/resume")  # checked first: nothing was continued


def test_closing_the_window_with_pause_it_keeps_the_track_menu_job_for_continue(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    server = _Server()
    window = _window(qtbot, factory, server)
    window._user_settings = window._user_settings.model_copy(
        update={"server_job_on_window_close": "pause"}
    )
    runs = TrackServerRuns(window)
    window.track_menu_controller._server_runs = runs
    runs.start("library.identify", _TRACKS)
    qtbot.waitUntil(lambda: runs.job.progress.done == 1 and runs._live is not None)

    window.close()

    assert server.sent("/pause") == ["POST /v1/operations/runs/run-1/pause"]
    saved = _saved(path)
    assert saved is not None and saved.details["run_id"] == "run-1"
    assert (saved.done, saved.total) == (1, 4)
    qtbot.waitUntil(lambda: not runs._runner.busy)
    assert _restarted(qtbot, factory, server).paused is not None


def test_closing_with_keep_running_keeps_no_track_menu_checkpoint(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    server = _Server()
    window = _window(qtbot, factory, server)
    runs = TrackServerRuns(window)
    window.track_menu_controller._server_runs = runs
    runs.start("library.identify", _TRACKS)
    qtbot.waitUntil(lambda: runs._live is not None)

    window.close()

    assert not server.sent("/pause") and _saved(path) is None
    server.finish_on_read = True
    qtbot.waitUntil(lambda: not runs._runner.busy)


# ---- Deep Research from Review and the Assistant ------------------------------------------------


def _paused_research(window: MainWindow, tmp_path: Path) -> tuple[Path, ...]:
    """A Deep Research an earlier session paused at 2 of 5 tracks, restored."""

    tracks = tuple((tmp_path / "Music" / f"{index}.mp3").absolute() for index in range(5))
    controller = window.identification_controller
    controller.durable.store.save(
        make_checkpoint("identification", tracks[2:], total=5, details={"mode": "deep_research"})
    )
    controller.restore_paused()
    assert controller.job.state == "stopped"
    return tracks


def _recording_starts(window: MainWindow) -> list[tuple[tuple[Path, ...], str]]:
    started: list[tuple[tuple[Path, ...], str]] = []

    def start(paths: tuple[Path, ...], _settings: Any, *, mode: str = "", **_: Any) -> None:
        started.append((paths, mode))

    window.identification_controller.start_identification_paths = start  # type: ignore[method-assign]
    return started


@pytest.mark.parametrize("answer", [None, "start_over"])
def test_reviews_recheck_asks_continue_or_start_over_when_research_is_paused(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path, answer: str | None
) -> None:
    _path, factory = database
    window = _window(qtbot, factory, None)
    _paused_research(window, tmp_path)
    started = _recording_starts(window)
    window._deep_research_settings_ready = lambda: True  # type: ignore[method-assign]
    albums = (tmp_path / "Album" / "01.mp3",)

    with answer_with(start=answer) as asked:  # type: ignore[arg-type]
        began = window.review_selection_controller.start_review_deep_research(albums)

    assert asked and asked[-1].continue_label == "Continue from 2 of 5 tracks"  # type: ignore[union-attr]
    if answer is None:
        assert not began and not started
        assert "a research is paused" in window.review_page.review_action_status.text()
    else:
        assert began and started == [(albums, "deep_research")]
        assert window.identification_controller.durable.saved is None


def test_the_assistants_deep_research_asks_first_and_can_continue_the_paused_one(
    qtbot: Any, database: tuple[Path, SessionFactory], tmp_path: Path
) -> None:
    _path, factory = database
    window = _window(qtbot, factory, None)
    _paused_research(window, tmp_path)
    started = _recording_starts(window)
    hooks = window.assistant_hooks
    offered = (str(tmp_path / "Other" / "x.mp3"),)
    hooks.assistant_research_plan = lambda _request: (  # type: ignore[method-assign]
        None,
        tuple(Path(item) for item in offered),
    )
    request = ProposalRequest(paths=offered, reason="test")

    with answer_with(start=None):
        outcome = hooks.start_assistant_research(request)
    assert not outcome.started and "a research is paused" in outcome.message
    assert not started

    # Continue: the paused research goes on instead (its own Continue), nothing new starts.
    continued: list[bool] = []
    job = window.identification_controller.job

    def go_on() -> bool:
        continued.append(True)
        job.busy = lambda: True
        return True

    job.on_continue = go_on
    with answer_with(start="continue"):
        outcome = hooks.start_assistant_research(request)
    assert continued == [True] and not started
    assert not outcome.started and "continues instead" in outcome.message
