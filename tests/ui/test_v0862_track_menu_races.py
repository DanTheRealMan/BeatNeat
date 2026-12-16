"""0.8.62 (round 4, review T0991): a paused track-menu job is bound to the segment that paused.

* A stale Cancel or Start over can never end a segment another client continued meanwhile: it
  carries the paused segment (the server's guard), nothing of the live segment is cancelled, the
  entry is forgotten with a plain reason and Start over starts nothing.
* Continue of a run that another client continued and that paused again under the same id is not
  continued silently: the entry takes the new counts and says so.
* Cancel succeeds, and the checkpoint goes, only when the server confirms it: without the writer,
  when the server can't be reached, or while another Cancel is on its way, the job stays paused.
* A Cancel asked while a Pause was on its way reaches the server against the paused segment.

A fake server answers in memory with the real server's segment guard; barriers are events inside
its requests (no sleeps decide an outcome).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.job_checkpoints import JobCheckpointStore
from beatneat.automation.desktop_server import (
    FOLLOWED_RUNS,
    DesktopServer,
    DesktopServerRefused,
    DesktopServerUnavailable,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.track_server_runs import JOB_KEY, TrackServerRuns, shelf_key

_HOLDER = LeaseHolder(kind="automation API server", process_id=1, holder="here:1:x")


class _Server(DesktopServer):
    """Runs in memory with segments and the paused-segment guard of ``operations.runs.cancel``.
    A run reports ``done`` of 4 tracks; a Pause pauses it; a Continue starts the next segment;
    ``gates`` hold a request (``entered`` says it arrived) until the test releases it."""

    def __init__(self) -> None:
        super().__init__(Path("inventory.sqlite3"), _HOLDER, ("127.0.0.1", 9), "x")
        self.runs: dict[str, str] = {}
        self.segments: dict[str, int] = {}
        self.done: dict[str, int] = {}
        self.requests: list[str] = []
        self.finish_on_read = False
        self.unreachable: set[str] = set()
        self.broken: set[str] = set()
        self.gates: dict[str, threading.Event] = {}
        self.entered: dict[str, threading.Event] = {}
        self.after_pause: list[Any] = []
        self._lock = threading.Lock()

    def gate(self, verb: str) -> tuple[threading.Event, threading.Event]:
        release, arrived = threading.Event(), threading.Event()
        self.gates[verb], self.entered[verb] = release, arrived
        return release, arrived

    def _document(self, run_id: str) -> dict[str, Any]:
        status = self.runs.get(run_id, "running")
        return {
            "run_id": run_id,
            "operation": "library.identify",
            "status": status,
            "segment": self.segments.get(run_id, 1),
            "progress": {"done": self.done.get(run_id, 1), "total": 4},
            "controls": {
                "pause": status == "running",
                "cancel": True,
                "resume": status == "paused",
            },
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
        del body, timeout
        route = path.split("?")[0]
        verb = route.rsplit("/", 1)[-1] if "/runs/" in route else route
        with self._lock:
            self.requests.append(f"{method} {path}")
        if verb in self.broken:
            raise RuntimeError("an answer that can't be read")
        if verb in self.unreachable:
            raise DesktopServerUnavailable("The local automation server did not answer.")
        if verb in self.gates:
            self.entered[verb].set()
            assert self.gates.pop(verb).wait(10), f"test did not release {verb}"
        if route.endswith("/submit"):
            run_id = f"run-{len(self.runs) + 1}"
            self.runs[run_id] = "running"
            return self._document(run_id)
        run_id = route.rsplit("/runs/", 1)[1].split("/")[0]
        if route.endswith("/pause"):
            self.runs[run_id] = "paused"
            for hook in self.after_pause:
                hook()
        elif route.endswith("/cancel"):
            guard = path.split("paused_segment=")[1] if "paused_segment=" in path else None
            if guard is not None and (
                self.runs.get(run_id) != "paused" or self.segments.get(run_id, 1) != int(guard)
            ):
                raise DesktopServerRefused(
                    f"Operation run {run_id} is no longer on paused segment {guard}.", status=400
                )
            self.runs[run_id] = "cancelled"
        elif route.endswith("/resume"):
            self.runs[run_id] = "running"
            self.segments[run_id] = self.segments.get(run_id, 1) + 1
            self.finish_on_read = True
        elif method == "GET" and self.runs.get(run_id) == "running" and self.finish_on_read:
            self.runs[run_id] = "completed"
        return self._document(run_id)

    def sent(self, verb: str) -> list[str]:
        with self._lock:
            return [item for item in self.requests if item.split("?")[0].endswith(verb)]

    def continued_elsewhere(self, run_id: str, *, paused_again: bool = False) -> None:
        """Another client (Home, another window) continued the run: its next segment runs (or
        paused again, further on)."""

        self.segments[run_id] = self.segments.get(run_id, 1) + 1
        self.runs[run_id] = "paused" if paused_again else "running"
        if paused_again:
            self.done[run_id] = 3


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


class _Connector:
    def __init__(self, server: _Server | None) -> None:
        self.server = server

    def __call__(self, **_kwargs: Any) -> _Server | None:
        return self.server


def _window(qtbot: Any, factory: SessionFactory, server: _Server) -> tuple[MainWindow, _Connector]:
    window = MainWindow(factory)
    qtbot.addWidget(window)
    connector = _Connector(server)
    window.writer_lease_controller.connect_tool_server = connector  # type: ignore[method-assign]
    return window, connector


_A = tuple(Path(f"C:/Music/A/{name}.mp3") for name in ("a", "b", "c", "d"))
_B = tuple(Path(f"C:/Music/B/{name}.mp3") for name in ("e", "f", "g", "h"))


def _request_pause(
    qtbot: Any, runs: TrackServerRuns, server: _Server, tracks: tuple[Path, ...] = _A
) -> None:
    # Hold this run's first long poll until the click. A shared event stayed set after
    # the first pause and every later poll flooded Qt with another progress signal.
    release, arrived = server.gate(f"run-{len(server.runs) + 1}")
    try:
        runs.start("library.identify", tracks)
        qtbot.waitUntil(
            lambda: arrived.is_set() and runs._live is not None and runs.job.progress.done == 1
        )
        assert runs.job.pause()
    finally:
        release.set()


def _paused(
    qtbot: Any, runs: TrackServerRuns, server: _Server, tracks: tuple[Path, ...] = _A
) -> None:
    _request_pause(qtbot, runs, server, tracks)
    qtbot.waitUntil(lambda: runs.paused is not None)


def _setup(
    qtbot: Any, factory: SessionFactory
) -> tuple[MainWindow, _Connector, _Server, TrackServerRuns]:
    server = _Server()
    window, connector = _window(qtbot, factory, server)
    runs = TrackServerRuns(window)
    window.track_menu_controller._server_runs = runs
    _paused(qtbot, runs, server)
    return window, connector, server, runs


def _saved(path: Path, key: str = JOB_KEY) -> Any:
    return JobCheckpointStore.beside(path.resolve()).load(key)


# ---- a stale entry never ends another client's segment ------------------------------------------


def test_a_stale_cancel_never_ends_a_segment_another_client_continued(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    window, _connector, server, runs = _setup(qtbot, factory)
    assert runs.paused is not None and runs.paused.details["segment"] == 1
    server.continued_elsewhere("run-1")  # segment 2 runs for another client

    assert runs.job.cancel()
    qtbot.waitUntil(lambda: not runs._cancels.busy and runs.job.state != "cancelling")

    assert server.runs["run-1"] == "running" and server.segments["run-1"] == 2
    # Every Cancel carried the paused segment it was meant for.
    assert server.sent("/cancel") == ["POST /v1/operations/runs/run-1/cancel?paused_segment=1"]
    assert runs.paused is None and _saved(path) is None
    said = window.status_label.text()
    assert said.startswith("Identifying tracks was not cancelled: it was already continued")
    assert "nothing was cancelled" in said


def test_a_stale_start_over_starts_nothing_and_cancels_no_live_segment(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    window, _connector, server, runs = _setup(qtbot, factory)
    server.continued_elsewhere("run-1")

    with answer_with(start="start_over"):
        runs.start("library.identify", _A)
    qtbot.waitUntil(lambda: not runs._runner.busy)

    assert server.runs == {"run-1": "running"}  # no fresh run was submitted
    assert len(server.sent("/submit")) == 1
    assert server.sent("/cancel") == ["POST /v1/operations/runs/run-1/cancel?paused_segment=1"]
    assert runs.paused is None and _saved(path) is None
    assert window.status_label.text().startswith("Start over did not start: it was already")


def test_start_over_starts_fresh_only_after_the_paused_segment_ended(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    _path, factory = database
    _built, _connector, server, runs = _setup(qtbot, factory)
    server.finish_on_read = True

    with answer_with(start="start_over"):
        runs.start("library.identify", _A)
    qtbot.waitUntil(lambda: not runs._runner.busy)

    assert server.runs == {"run-1": "cancelled", "run-2": "completed"}
    # The Cancel named the segment that paused (the server's guard), and came first.
    assert server.sent("/cancel") == ["POST /v1/operations/runs/run-1/cancel?paused_segment=1"]
    order = [item.split("?")[0] for item in server.requests]
    assert order.index("POST /v1/operations/runs/run-1/cancel") < len(order) - 1 - order[
        ::-1
    ].index("POST /v1/operations/runs/submit")


def test_a_stale_cancel_of_a_shelved_job_never_ends_a_live_segment(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    window, _connector, server, runs = _setup(qtbot, factory)
    _paused(qtbot, runs, server, _B)  # run-1 goes to the shelf, run-2 paused at the front
    entry = runs.shelf[0]
    server.continued_elsewhere("run-1")

    assert entry.job.cancel()
    qtbot.waitUntil(lambda: not runs._cancels.busy and entry.job.state != "cancelling")

    assert server.runs["run-1"] == "running"
    assert server.sent("/cancel") == ["POST /v1/operations/runs/run-1/cancel?paused_segment=1"]
    assert entry not in runs.shelf and _saved(path, shelf_key("run-1")) is None
    assert "nothing was cancelled" in window.status_label.text()


def test_continue_of_a_run_that_paused_again_elsewhere_is_not_continued_silently(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    window, _connector, server, runs = _setup(qtbot, factory)
    server.continued_elsewhere("run-1", paused_again=True)  # segment 2, paused at 3 of 4

    assert runs.job.continue_()
    qtbot.waitUntil(lambda: not runs._runner.busy)

    assert not server.sent("/resume")
    saved = _saved(path)
    assert saved is not None and saved.details["segment"] == 2
    assert (saved.done, saved.total) == (3, 4)
    assert runs.paused is not None and runs.job.state == "stopped"
    assert window.status_label.text() == (
        "Identifying tracks was continued elsewhere and paused again at 3 of 4 tracks done. "
        "Continue again to go on from there."
    )

    # Continue again goes on from there: exactly that run, once.
    assert runs.job.continue_()
    qtbot.waitUntil(lambda: not runs._runner.busy)
    assert server.sent("/resume") == ["POST /v1/operations/runs/run-1/resume"]
    assert server.runs["run-1"] == "completed" and _saved(path) is None


# ---- Cancel succeeds only when the server confirms it -------------------------------------------


def test_cancel_without_the_writer_keeps_the_paused_job(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    window, connector, server, runs = _setup(qtbot, factory)
    connector.server = None

    assert runs.job.cancel()
    qtbot.waitUntil(lambda: runs.job.state == "stopped")

    assert not server.sent("/cancel") and server.runs["run-1"] == "paused"
    assert _saved(path) is not None and runs.paused is not None
    said = window.status_label.text()
    assert said.startswith("Identifying tracks was not cancelled: the automation server no longer")
    assert "cancelled on the automation server" not in said


def test_cancel_the_server_cannot_answer_keeps_the_paused_job(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    window, _connector, server, runs = _setup(qtbot, factory)
    server.unreachable.add("cancel")

    assert runs.job.cancel()
    qtbot.waitUntil(lambda: runs.job.state == "stopped")

    assert server.runs["run-1"] == "paused" and _saved(path) is not None
    assert window.status_label.text() == (
        "Identifying tracks was not cancelled: the automation server could not be reached. "
        "It stays paused here; Cancel again later."
    )


def test_a_cancel_whose_request_fails_keeps_the_job_paused_and_says_so(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    window, _connector, server, runs = _setup(qtbot, factory)
    server.broken.add("cancel")

    assert runs.job.cancel()
    qtbot.waitUntil(lambda: runs.job.state == "stopped")

    assert server.runs["run-1"] == "paused" and _saved(path) is not None
    assert runs.paused is not None
    assert window.status_label.text() == (
        "Identifying tracks was not cancelled: the automation server's answer could not be "
        "read. It stays paused here; Cancel again later."
    )


def test_a_second_cancel_while_the_first_is_on_its_way_keeps_its_job(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    window, _connector, server, runs = _setup(qtbot, factory)
    _paused(qtbot, runs, server, _B)  # run-1 on the shelf, run-2 paused at the front
    assert len(server.sent("/run-2")) == 1  # one held status poll before Pause
    shelved = runs.shelf[0]
    release, arrived = server.gate("cancel")

    try:
        assert shelved.job.cancel()  # its Cancel waits inside the server
        qtbot.waitUntil(arrived.is_set)
        assert runs.job.cancel()  # the front job's Cancel while the first is on its way
        assert runs.job.state == "stopped"
        assert window.status_label.text().startswith(
            "Identifying tracks was not cancelled: another Cancel is already on its way"
        )
    finally:
        release.set()
    qtbot.waitUntil(lambda: not runs._cancels.busy and shelved.job.state == "idle")

    assert server.runs == {"run-1": "cancelled", "run-2": "paused"}
    assert _saved(path) is not None and runs.paused is not None  # the front job is kept
    assert _saved(path, shelf_key("run-1")) is None


def test_a_cancel_queued_behind_a_pause_reaches_the_paused_segment(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    server = _Server()
    window, _connector = _window(qtbot, factory, server)
    runs = TrackServerRuns(window)
    release, arrived = server.gate("pause")

    _request_pause(qtbot, runs, server)
    qtbot.waitUntil(arrived.is_set)  # the Pause is on its way
    assert runs.job.cancel()  # Cancel now, queued behind the Pause's answer
    release.set()
    qtbot.waitUntil(lambda: not runs._runner.busy)

    assert server.runs["run-1"] == "cancelled"
    assert server.sent("/cancel") == ["POST /v1/operations/runs/run-1/cancel?paused_segment=1"]
    assert _saved(path) is None and runs.paused is None
    assert window.status_label.text().endswith("Identifying tracks cancelled.")


def test_a_paused_answer_to_a_cancel_keeps_the_job_and_says_so(
    qtbot: Any, database: tuple[Path, SessionFactory]
) -> None:
    path, factory = database
    server = _Server()
    window, _connector = _window(qtbot, factory, server)
    runs = TrackServerRuns(window)
    release, arrived = server.gate("pause")
    server.unreachable.add("cancel")  # the queued Cancel can't reach the server

    _request_pause(qtbot, runs, server)
    qtbot.waitUntil(arrived.is_set)
    assert runs.job.cancel()
    release.set()
    qtbot.waitUntil(lambda: not runs._runner.busy)

    assert server.runs["run-1"] == "paused"
    assert _saved(path) is not None and runs.paused is not None
    assert "was not cancelled: the automation server paused it instead" in (
        window.status_label.text()
    )


# ---- the client: a Cancel queued behind a Pause is never lost ------------------------------------


def test_run_operation_sends_a_cancel_queued_behind_a_pause_against_the_paused_segment() -> None:
    server = _Server()
    wanted: list[str | None] = ["pause"]
    clicked = threading.Event()
    server.after_pause.append(clicked.set)

    def control() -> str | None:
        # Pause first; once the Pause reached the server, the user's Cancel is queued.
        return "cancel" if clicked.is_set() else wanted[0]

    result = server.run_operation(
        "library.identify", {"paths": ["a.mp3"]}, progress=lambda *_args: None, control=control
    )

    assert server.sent("/pause") == ["POST /v1/operations/runs/run-1/pause"]
    assert server.sent("/cancel") == ["POST /v1/operations/runs/run-1/cancel?paused_segment=1"]
    assert result["desktop_cancelled"] is True and result["desktop_paused_run_id"] is None


def test_run_operation_reports_the_segment_that_paused() -> None:
    server = _Server()
    server.segments["run-1"] = 1
    result = server.run_operation(
        "library.identify",
        {"paths": ["a.mp3"]},
        progress=lambda *_args: None,
        control=lambda: "pause",
    )
    assert result["desktop_paused_run_id"] == "run-1"
    assert result["desktop_paused_segment"] == 1 and result["desktop_cancelled"] is False
