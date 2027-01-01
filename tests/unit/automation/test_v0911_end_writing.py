"""0.9.11: a background server ends its running changes before it gives writing back, says once what
it waits for, and a stop signal runs the same steps."""

from __future__ import annotations

import signal
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
import uvicorn

from beatneat import cli
from beatneat.application import recovery_availability
from beatneat.automation import end_writing, stop_signal
from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.db.writer_lease import WriterDrainingError

APPLY, READ = "library.tags.batch.apply", "system.status"


class _Server:
    """The parts of a service that the end of a server asks."""

    def __init__(self) -> None:
        self.activity = ActivityRegistry(effects={APPLY: "writes media", READ: "reads"})
        self.writer_readiness: Any = WriterReadiness(
            recover=lambda: None, writes_in_flight=self.activity.writes_in_flight
        )
        self.asked: list[str] = []
        self.operation_runs = SimpleNamespace(pause_live_runs=lambda: self.asked.append("runs"))


def _finish(server: _Server, wait: float = 5.0) -> tuple[bool, list[str]]:
    said: list[str] = []
    return end_writing.finish_writes(
        server, label="automation api", wait_seconds=wait, report=said.append
    ), said


def test_nothing_is_said_or_asked_when_nothing_is_written() -> None:
    server = _Server()
    server.activity.begin(READ, transport="http")
    began = time.monotonic()
    assert _finish(server) == (True, [])
    assert time.monotonic() - began < 0.5
    assert not server.asked


def test_a_running_change_is_asked_to_stop_and_waited_for() -> None:
    server = _Server()
    running = server.activity.begin(APPLY, transport="http")
    refused: list[str] = []

    def stops() -> None:
        while not server.asked:
            time.sleep(0.01)
        with pytest.raises(WriterDrainingError) as new:
            server.writer_readiness.admit_operation(APPLY)
        refused.append(str(new.value))
        server.activity.end(running)

    change = threading.Thread(target=stops)
    change.start()
    finished, said = _finish(server)
    change.join()
    assert finished and server.asked == ["runs"]
    assert said == [f"automation api: closing once {APPLY} has reached a safe point"]
    assert "is closing and accepts no new writes" in refused[0]


def test_a_change_that_does_not_stop_is_named_and_the_role_is_kept() -> None:
    server = _Server()
    server.activity.begin(APPLY, transport="http")
    finished, said = _finish(server, 0.2)
    assert not finished
    assert len(said) == 2 and "did not stop in time" in said[1]
    # The second look of the same end does not wait all over again.
    began = time.monotonic()
    assert _finish(server, 30)[0] is False
    assert time.monotonic() - began < 1
    assert end_writing.time_left(server) == 0


class _Repairing:
    """A server that still repairs interrupted work at the first three looks."""

    ends_by: float | None = None

    def __init__(self) -> None:
        self._looks = iter((True, True, True))

    def refuse_new_writes(self, ends_by: float) -> float:
        return ends_by

    @property
    def recovering(self) -> bool:
        return next(self._looks, False)


def test_a_repair_of_interrupted_work_is_asked_to_stop_and_waited_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server()
    server.writer_readiness = _Repairing()
    asked: list[bool] = []
    monkeypatch.setattr(recovery_availability, "ask_to_stop", lambda: asked.append(True))
    finished, said = _finish(server)
    assert finished and asked
    assert "the repair of interrupted work" in said[0]


# ---- the stop signal ---------------------------------------------------------------------------


@pytest.fixture
def signals(monkeypatch: pytest.MonkeyPatch) -> None:
    """As on Linux and macOS, also where the tests run on Windows."""

    monkeypatch.setattr(stop_signal, "_SENT_HERE", True)
    monkeypatch.setattr(stop_signal, "ask_recovery_to_stop", lambda _service: None)


def test_a_stop_signal_starts_the_closing_steps_once(signals: None) -> None:
    before = signal.getsignal(signal.SIGTERM), uvicorn.Server.handle_exit
    ended = threading.Event()
    threads: list[threading.Thread] = []

    def end() -> None:
        threads.append(threading.current_thread())
        ended.set()

    with stop_signal.ends_on_stop_signal(end):
        signal.raise_signal(signal.SIGTERM)
        signal.raise_signal(signal.SIGTERM)
        assert ended.wait(5)
    assert len(threads) == 1 and threads[0] is not threading.main_thread()
    assert (signal.getsignal(signal.SIGTERM), uvicorn.Server.handle_exit) == before


def test_a_start_that_takes_too_long_after_a_stop_signal_ends_with_the_role(
    signals: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, ended = _Server(), threading.Event()
    monkeypatch.setattr(stop_signal, "SIGNAL_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(stop_signal, "end_with_the_role", ended.set)
    before = signal.getsignal(signal.SIGTERM)
    with stop_signal.ends_in_time(server) as asked:
        assert not asked()
        signal.raise_signal(signal.SIGTERM)
        assert asked()
        assert ended.wait(5)
        with pytest.raises(WriterDrainingError):
            server.writer_readiness.admit_operation(APPLY)
    assert signal.getsignal(signal.SIGTERM) is before


def test_a_start_that_ends_in_time_after_a_stop_signal_closes_as_always(
    signals: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    ended = threading.Event()
    monkeypatch.setattr(stop_signal, "SIGNAL_WAIT_SECONDS", 0.5)
    monkeypatch.setattr(stop_signal, "end_with_the_role", ended.set)
    with stop_signal.ends_in_time(_Server()) as asked:
        signal.raise_signal(signal.SIGTERM)
        assert asked()
    assert not ended.wait(0.8)


def test_a_change_runs_until_its_thread_has_ended_also_when_its_request_was_given_up() -> None:
    server = _Server()
    working, goes_on, ended = threading.Event(), threading.Event(), threading.Event()

    def works(activity_id: str) -> None:
        with server.activity.on_this_thread(activity_id):
            working.set()
            goes_on.wait(5)
        ended.set()

    with server.activity.track(APPLY, transport="http") as activity_id:
        threading.Thread(target=works, args=(activity_id,), daemon=True).start()
        assert working.wait(5)
    assert end_writing.writes_running(server) == (APPLY,)
    assert _finish(server, wait=0.1)[0] is False
    goes_on.set()
    assert ended.wait(5) and end_writing.writes_running(server) == ()
    with pytest.raises(RuntimeError), server.activity.on_this_thread(activity_id):
        raise AssertionError("nobody waits for this answer, and the server closes")


async def _app(_scope: Any, _receive: Any, _send: Any) -> None:
    raise NotImplementedError


@pytest.mark.allow_loopback
def test_the_closing_steps_of_a_web_server_run_after_a_stop_signal(signals: None) -> None:
    """uvicorn sends the signal to its own process again once it has ended its requests."""

    server = uvicorn.Server(
        uvicorn.Config(_app, port=0, lifespan="off", timeout_graceful_shutdown=30)
    )
    ended = threading.Event()

    def stop() -> None:
        while not server.started:
            time.sleep(0.01)
        signal.raise_signal(signal.SIGTERM)

    stopping = threading.Thread(target=stop, daemon=True)
    with stop_signal.ends_on_stop_signal(ended.set):
        stopping.start()
        server.run()
        assert ended.wait(5)
    stopping.join()
    # Docker waits ten seconds in all, so uvicorn must not wait longer for a request.
    assert server.config.timeout_graceful_shutdown == 7


def test_a_stopped_server_closes_its_library_before_it_gives_writing_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server()
    steps: list[Any] = []
    monkeypatch.setattr("os._exit", lambda code: steps.append(code))
    monkeypatch.setattr(cli, "_flush_recovery_figures", lambda: None)
    monkeypatch.setattr(cli, "_stop_keeping_recovery_figures", lambda: None)
    monkeypatch.setattr(cli, "finish_writes", lambda *_a, **_k: steps.append("finished") or True)
    server.close = lambda: steps.append("closed")  # type: ignore[attr-defined]

    def give_back(*, wait_seconds: float) -> None:
        assert 0 < wait_seconds <= end_writing.SIGNAL_WAIT_SECONDS
        steps.append("given back")

    cli._exit_drained_process(
        SimpleNamespace(stop=give_back), server, wait_seconds=end_writing.SIGNAL_WAIT_SECONDS
    )
    assert steps == ["finished", "closed", "given back", 0]
