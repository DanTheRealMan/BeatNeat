"""0.7.80: "Take over writing…" drains the automation API server that holds the writer lease.

A read-only desktop window (``ui/desktop_writer.py``) reads what the server holding the database
writer lease is doing, waits (by default) until it has been idle, asks it to drain and exit
(``automation/drain_client.py``), then takes the lease through ``DesktopWriter.check_change``:
startup recovery first, every change refused meanwhile. After a timeout or a stopped wait, "Let
the server continue" cancels that drain (``cancel_server_drain``). Everything here is synthetic:
temporary databases, two engines standing in for the server's and the desktop's processes, a fake
HTTP transport in place of the server (no request leaves the process) and fake clocks.
"""

from __future__ import annotations

import io
import json
import os
import socket
import urllib.error
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

import beatneat.automation.drain_client as drain_module
from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.drain_client import DrainClient, DrainTarget, resolve_target
from beatneat.automation.lanes import LanePolicy
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.writer_lease import (
    LeaseHolder,
    WriterLease,
    WriterLeaseUnavailableError,
    WriterRecoveringError,
)
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.writer_takeover import (
    API_SERVER_KIND,
    DRAIN_REASON,
    IDLE_CAP_SECONDS,
    IDLE_SECONDS,
    MCP_SERVER_KIND,
    STOPPED_HINT,
    TAKEOVER_WAIT_SECONDS,
    CancelDrainOutcome,
    DrainAccess,
    ServerActivity,
    ServerCheck,
    TakeoverCancellation,
    TakeoverOutcome,
    TakeoverStage,
    cancel_server_drain,
    check_server,
    idle_choice_text,
    take_over_from_server,
    takeover_route,
)

TOKEN = "secret-token-0775"
HOST = socket.gethostname()
T0 = datetime(2026, 10, 19, 12, 0, 0, tzinfo=UTC)
EFFECTS = {
    "review.approve": "writes database",
    "library.full_auto.execute": "writes media and database",
    "plex.compare": "read-only",
}


class _Response:
    def __init__(self, document: object) -> None:
        self._body = json.dumps(document).encode("utf-8")

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_exc: object) -> None:
        pass

    def read(self) -> bytes:
        return self._body


def _http_error(
    url: str, code: int, detail: str, *, kind: str | None = None
) -> urllib.error.HTTPError:
    body = io.BytesIO(json.dumps({"detail": detail}).encode("utf-8"))
    headers = {"X-BeatNeat-Error": kind} if kind is not None else {}
    return urllib.error.HTTPError(url, code, detail, headers, body)  # type: ignore[arg-type]


def _running(operation: str, *, writes: bool, started: datetime) -> dict[str, Any]:
    return {"operation": operation, "writes": writes, "started_at": started.isoformat()}


@dataclass
class _Server:
    """The automation API server behind a fake transport (the lease is a real one)."""

    lease: WriterLease
    pid: int = field(default_factory=os.getpid)
    # The status before the drain request, one per poll (the last one repeats).
    before_drain: list[dict[str, Any]] = field(default_factory=list)
    # Busy documents served after the drain request, in order; then the server exits.
    draining: list[dict[str, Any]] = field(default_factory=list)
    busy_error: Exception | None = None
    drain_error: Exception | None = None
    cancel_error: Exception | None = None
    # The drain has started the process's exit: a cancel is refused (HTTP 400, as the server does).
    exiting: bool = False
    exit_after_drain: bool = True
    keep_draining: bool = False
    alive: bool = True
    requests: list[tuple[str, str, Any]] = field(default_factory=list)
    on_exit: Callable[[], None] | None = None
    drain_requested: bool = False
    # The wall clock the status is compared with, moved on by each status read before the drain.
    now: datetime = T0
    step: timedelta = timedelta(seconds=30)
    status_reads: int = 0

    def document(
        self,
        *,
        drained: bool = False,
        writes: int = 0,
        draining: bool | None = None,
        running: list[dict[str, Any]] | None = None,
        last: tuple[str, datetime] | None = None,
        completed: int = 0,
    ) -> dict[str, Any]:
        draining = self.drain_requested if draining is None else draining
        operations = (
            running
            if running is not None
            else (
                [_running("library.full_auto.execute", writes=True, started=self.now)]
                if writes
                else []
            )
        )
        return {
            "busy": bool(operations),
            "in_flight": len(operations),
            "writes_in_flight": sum(1 for item in operations if item.get("writes")),
            "operations": operations,
            "completed_since_start": completed,
            "last_finished": (
                None
                if last is None
                else {
                    "operation": last[0],
                    "outcome": "completed",
                    "finished_at": last[1].isoformat(),
                }
            ),
            "process": {"pid": self.pid, "started_at": (T0 - timedelta(hours=2)).isoformat()},
            "writer_lease": {"present": True, "held": True, "kind": API_SERVER_KIND},
            "writer": {
                "state": "drained" if drained else ("draining" if draining else "ready"),
                "drain": {"drained": drained} if draining else None,
            },
        }

    def open(self, request: Any, timeout: float) -> _Response:
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        body = None if request.data is None else json.loads(request.data)
        self.requests.append((request.get_method(), request.full_url, body))
        if request.full_url.endswith("/v1/system/drain"):
            if self.drain_error is not None:
                raise self.drain_error
            self.drain_requested = True
            return _Response({"writer": {"state": "draining"}})
        if request.full_url.endswith("/v1/system/drain/cancel"):
            if self.cancel_error is not None:
                raise self.cancel_error
            if self.exiting:
                raise _http_error(request.full_url, 400, "Shutdown started.", kind="writer_exiting")
            cancelled, self.drain_requested = self.drain_requested, False
            return _Response({"writer": {"state": "ready", "drain": None}, "cancelled": cancelled})
        assert request.full_url.endswith("/v1/status/busy"), request.full_url
        if self.busy_error is not None:
            raise self.busy_error
        if not self.drain_requested:
            document = (
                self.before_drain.pop(0)
                if len(self.before_drain) > 1
                else (self.before_drain[0] if self.before_drain else self.document(writes=1))
            )
            # The process answering is the one the test says (it may change mid-way).
            document = {**document, "process": {**document["process"], "pid": self.pid}}
            self.status_reads += 1
            self.now += self.step
            return _Response(document)
        if self.draining:
            return _Response(self.draining.pop(0))
        if self.keep_draining:
            return _Response(self.document(writes=1))
        if self.alive:
            self.exit()
        raise urllib.error.URLError("connection refused")

    def exit(self) -> None:
        """The drained server shuts down: it releases the lease and its process ends."""

        if self.exit_after_drain:
            self.lease.stop()
            self.alive = False
        if self.on_exit is not None:
            self.on_exit()

    def process_exists(self, _pid: int) -> bool:
        return self.alive

    def drains(self) -> list[Any]:
        return [body for method, url, body in self.requests if url.endswith("/v1/system/drain")]

    def cancels(self) -> list[Any]:
        return [body for _method, url, body in self.requests if url.endswith("/drain/cancel")]

    def access(self, **options: Any) -> DrainAccess:
        def client(
            target: DrainTarget,
            *,
            sleep: Callable[[float], None],
            clock: Callable[[], float],
        ) -> DrainClient:
            return DrainClient(
                target,
                opener=self.open,
                sleep=sleep,
                clock=clock,
                process_exists=self.process_exists,
                poll_seconds=0.0,
            )

        defaults: dict[str, Any] = {
            "resolve": lambda **kwargs: resolve_target(environment={}, **kwargs),
            "client": client,
            "lease_retry_interval": 0.0,
            "idle_poll_seconds": 0.0,
            "effects": lambda: EFFECTS,
            "now": lambda: self.now,
        }
        defaults.update(options)
        return DrainAccess(**defaults)


class _Threads:
    """``start_thread`` that keeps the target, so the test runs the "thread" when it wants."""

    def __init__(self) -> None:
        self.targets: list[Callable[[], None]] = []

    def __call__(self, target: Callable[[], None]) -> None:
        self.targets.append(target)


@dataclass
class _Setup:
    tmp_path: Path
    server_engine: Engine
    desktop_engine: Engine
    server_lease: WriterLease
    desktop_lease: WriterLease
    writer: DesktopWriter
    threads: _Threads
    recoveries: list[str]
    server: _Server

    @property
    def connection_file(self) -> Path:
        return self.tmp_path / "automation-api.json"

    def publish(self, *, pid: int | None = None, token: bool = True) -> None:
        token_file = self.tmp_path / "automation-api-token.txt"
        if token:
            token_file.write_text(TOKEN + "\n", encoding="utf-8")
        self.connection_file.write_text(
            json.dumps(
                {
                    "url": "http://127.0.0.1:59999",
                    "pid": os.getpid() if pid is None else pid,
                    "token_file": str(token_file),
                }
            ),
            encoding="utf-8",
        )

    @property
    def holder(self) -> LeaseHolder:
        record = self.writer.holder_record
        assert record is not None
        return record

    def check(self, **access: Any) -> ServerCheck | TakeoverOutcome:
        return check_server(
            self.holder,
            connection_file=self.connection_file,
            cancellation=TakeoverCancellation(),
            access=self.server.access(**access),
        )

    def take_over(
        self,
        *,
        cancellation: TakeoverCancellation | None = None,
        progress: Callable[[str], None] | None = None,
        stages: list[tuple[TakeoverStage, str]] | None = None,
        wait_for_idle: bool = False,
        **access: Any,
    ) -> TakeoverOutcome:
        drain_access = self.server.access(**access)
        cancellation = cancellation or TakeoverCancellation()
        check = check_server(
            self.holder,
            connection_file=self.connection_file,
            cancellation=cancellation,
            access=drain_access,
        )
        if isinstance(check, TakeoverOutcome):
            return check

        def report(stage: TakeoverStage, message: str) -> None:
            if stages is not None:
                stages.append((stage, message))
            if progress is not None:
                progress(message)

        return take_over_from_server(
            self.writer,
            check,
            cancellation=cancellation,
            progress=report,
            access=drain_access,
            wait_for_idle=wait_for_idle,
        )

    def time_out(self) -> TakeoverOutcome:
        """A take-over whose drain does not end within its (short) wait."""

        self.server.keep_draining = True
        now = {"value": 0.0}

        def clock() -> float:
            now["value"] += 1.0
            return now["value"]

        outcome = self.take_over(cancellation=TakeoverCancellation(clock=clock), wait_seconds=5)
        assert outcome.result == "timeout", outcome.message
        return outcome

    def cancel(self, holder: LeaseHolder | None = None, **access: Any) -> CancelDrainOutcome:
        return cancel_server_drain(
            self.writer,
            self.holder if holder is None else holder,
            connection_file=self.connection_file,
            access=self.server.access(**access),
        )

    def desktop_factory(self) -> SessionFactory:
        return create_session_factory(self.desktop_engine)


def _write(session_factory: SessionFactory, value: int) -> None:
    with session_factory() as session:
        session.execute(text("CREATE TABLE IF NOT EXISTS scratch_takeover (id INTEGER)"))
        session.execute(text("INSERT INTO scratch_takeover (id) VALUES (:id)"), {"id": value})
        session.commit()


def _lease_kind(engine: Engine) -> str | None:
    with engine.connect() as connection:
        row = connection.execute(text("SELECT kind FROM writer_leases WHERE id = 1")).first()
    return None if row is None else str(row.kind)


def _clock(local: datetime) -> str:
    return local.astimezone().strftime("%H:%M:%S")


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Setup]:
    class NoCredentialStore:
        def get(self, _key: str) -> None:
            return None

    # Never the Windows Credential Manager: a missing token stays missing.
    monkeypatch.setattr(drain_module, "token_store_factory", NoCredentialStore)
    database = tmp_path / "inventory.sqlite3"
    server_engine = create_database(database)
    desktop_engine = create_database(database)
    server_lease = WriterLease(server_engine, kind=API_SERVER_KIND, heartbeat_seconds=3600)
    desktop_lease = WriterLease(
        desktop_engine,
        kind=DESKTOP_WRITER_KIND,
        acquire_in_background=False,
        heartbeat_seconds=3600,
    )
    recoveries: list[str] = []
    threads = _Threads()

    def recover() -> int:
        recoveries.append("recovery")
        return 0

    assert server_lease.start()
    writer = DesktopWriter(desktop_lease, recover=recover, start_thread=threads)
    assert writer.start() is False
    result = _Setup(
        tmp_path,
        server_engine,
        desktop_engine,
        server_lease,
        desktop_lease,
        writer,
        threads,
        recoveries,
        _Server(server_lease),
    )
    try:
        yield result
    finally:
        writer.stop()
        server_lease.stop()
        server_engine.dispose()
        desktop_engine.dispose()


# --- the lease holder's record ---------------------------------------------------------------


def test_a_refused_lease_records_the_other_holder(setup: _Setup) -> None:
    record = setup.desktop_lease.other_holder_record
    assert record == LeaseHolder(API_SERVER_KIND, os.getpid(), setup.server_lease.holder)
    assert record.host == HOST
    assert record.describe() == setup.desktop_lease.other_holder
    assert setup.writer.holder_record == record

    setup.server_lease.stop()
    assert setup.desktop_lease.acquire()
    assert setup.desktop_lease.other_holder_record is None
    assert setup.writer.holder_record is None


def test_a_lease_without_a_record_has_no_holder_record() -> None:
    class BareLease:
        held = False
        other_holder = "automation API server (process 1, h:1:x)"
        on_acquired = None
        admit = None

    writer = DesktopWriter(BareLease(), recover=lambda: 0)  # type: ignore[arg-type]
    assert writer.holder_record is None


# --- which holders have a drain route --------------------------------------------------------


def test_only_a_local_api_server_can_be_drained() -> None:
    server = LeaseHolder(API_SERVER_KIND, 4242, f"{HOST}:4242:abcd1234")
    route = takeover_route(server)
    assert route.available and route.holder == server
    assert route.title == "Take over writing from the automation API server?"
    message = route.message
    # It names the holder, says a running batch finishes first and the server stays stopped.
    assert server.describe() in message
    assert "a batch it is already running finishes first" in message
    # 0.8.20: and that this window starts it again when it closes (the default of
    # restart_drained_server_on_close); with "leave" it stays stopped until started again.
    assert "this window starts it again when it closes" in message
    assert "It stays stopped until it is started again" in (
        takeover_route(server, restart_on_close=False).message
    )
    assert "refuses new writes at once" in message
    assert "within 60 minutes" in message
    assert "within 2 minutes" in takeover_route(server, wait_seconds=120).message

    desktop = LeaseHolder(DESKTOP_WRITER_KIND, 77, f"{HOST}:77:deadbeef")
    route = takeover_route(desktop)
    assert not route.available
    assert "another BeatNeat window" in route.message and "Close that window" in route.message
    assert "asks nothing" in route.message

    mcp = LeaseHolder(MCP_SERVER_KIND, 78, f"{HOST}:78:feedface")
    route = takeover_route(mcp)
    assert not route.available
    assert "automation MCP server" in route.message and "asks nothing" in route.message

    remote = LeaseHolder(API_SERVER_KIND, 79, "another-computer:79:cafe0000")
    route = takeover_route(remote)
    assert not route.available
    assert "another computer (another-computer)" in route.message

    assert not takeover_route(None).available
    assert not takeover_route(LeaseHolder(API_SERVER_KIND, None, f"{HOST}:0:x")).available
    assert not takeover_route(LeaseHolder("maintenance script", 80, f"{HOST}:80:y")).available


# --- what the server is doing ----------------------------------------------------------------


def test_the_status_names_running_and_recent_operations(setup: _Setup) -> None:
    server = setup.server
    started = T0 - timedelta(minutes=2, seconds=5)
    finished = T0 - timedelta(seconds=45)
    server.before_drain = [
        server.document(
            running=[
                _running("library.full_auto.execute", writes=True, started=started),
                _running("plex.compare", writes=False, started=T0 - timedelta(seconds=3)),
            ],
            last=("review.approve", finished),
            completed=12,
        )
    ]
    server.step = timedelta(0)
    setup.publish()

    check = setup.check()

    assert isinstance(check, ServerCheck)
    # Reading the status asks nothing of the server.
    assert [method for method, _url, _body in server.requests] == ["GET"]
    activity = check.activity
    assert activity.busy and activity.idle_seconds(T0) is None and activity.recent(T0)
    lines = activity.lines(check.observed_at)
    assert lines[0] == (
        f"Writing now: library.full_auto.execute started {_clock(started)}, 2 min 5 s ago."
    )
    assert (
        lines[1]
        == f"Running now: plex.compare started {_clock(T0 - timedelta(seconds=3))}, 3 s ago."
    )
    assert lines[2] == f"Last finished: review.approve (a write) at {_clock(finished)}, 45 s ago."
    assert lines[3] == "12 operation(s) finished since it started."


def test_idle_is_measured_from_the_last_finished_operation_of_any_kind() -> None:
    def activity(document: dict[str, Any]) -> ServerActivity:
        return ServerActivity.from_document(document, effects=EFFECTS)

    started = {"pid": 1, "started_at": (T0 - timedelta(hours=1)).isoformat()}
    read = {"operation": "plex.compare", "finished_at": (T0 - timedelta(seconds=20)).isoformat()}
    unknown = {"operation": "GET /v1/x", "finished_at": (T0 - timedelta(minutes=9)).isoformat()}

    # A read counts as activity too (a ledger batch's verify step is a read).
    assert activity({"process": started, "last_finished": read}).idle_seconds(T0) == 20.0
    named = activity({"process": started, "last_finished": unknown})
    assert named.idle_seconds(T0) == 540.0 and not named.recent(T0)
    assert "GET /v1/x (an operation)" in named.lines(T0)[0]
    # Nothing finished since the start: idle since the server started.
    fresh = activity({"process": started})
    assert fresh.idle_seconds(T0) == 3600.0
    assert fresh.lines(T0)[0].startswith("No operation has finished since the server started at")
    # An unreadable time is "just now" (never more idle than known).
    assert activity({"process": started, "last_finished": {"operation": "x"}}).idle_seconds(T0) == 0
    assert activity({}).idle_seconds(T0) == 0.0
    # In flight without a list (an older server): busy.
    assert activity({"in_flight": 1}).idle_seconds(T0) is None


def test_a_running_operation_run_is_activity_and_a_paused_one_is_not() -> None:
    """0.7.80 on 0.7.78: a server's operation runs (``operations.runs.submit``) register their
    operation while it runs, with ``run_id``, ``lane`` and ``scope_paths``, and the busy document
    adds ``lanes`` and ``runs``; a paused run is only listed under ``runs``."""

    registry = ActivityRegistry(effects=EFFECTS, lanes=LanePolicy(concurrent=True))
    run_id = "0" * 32
    activity_id = registry.begin(
        "library.full_auto.execute",
        transport="run",
        arguments={"paths": ["C:/Music/a.mp3"]},
        run_id=run_id,
    )
    running = registry.snapshot()
    running["runs"] = {
        "background": True,
        "queued": 0,
        "running": 1,
        "paused": 0,
        "runs": [{"run_id": run_id, "operation": "library.full_auto.execute", "status": "running"}],
    }
    assert running["operations"][0]["run_id"] == run_id and running["lanes"] is not None

    seen = ServerActivity.from_document(running, effects=EFFECTS)
    assert seen.busy and seen.idle_seconds(T0) is None
    assert seen.lines(T0)[0].startswith("Writing now: library.full_auto.execute")

    # The run paused at a safe boundary: nothing in flight, idle since its operation ended.
    registry.end(activity_id, outcome="paused")
    paused = registry.snapshot()
    paused["runs"] = {
        "background": True,
        "queued": 0,
        "running": 0,
        "paused": 1,
        "runs": [{"run_id": run_id, "operation": "library.full_auto.execute", "status": "paused"}],
    }
    assert paused["last_finished"]["run_id"] == run_id
    idle = ServerActivity.from_document(paused, effects=EFFECTS)
    assert not idle.busy
    ended = datetime.fromisoformat(paused["last_finished"]["finished_at"])
    assert idle.idle_seconds(ended + timedelta(minutes=3)) == 180.0
    assert idle.lines(ended)[0].startswith("Last finished: library.full_auto.execute (a write)")


def test_the_choice_text_names_the_idle_rule() -> None:
    text_ = idle_choice_text(DrainAccess(idle_seconds=120, idle_cap_seconds=1800))
    assert "run no operation for 2 min" in text_ and "at most 30 minutes" in text_
    assert "Drain now asks at once" in text_ and "half done" in text_


# --- the take-over ---------------------------------------------------------------------------


def test_a_drained_server_hands_the_lease_to_the_window_after_recovery(setup: _Setup) -> None:
    server = setup.server
    server.draining = [
        server.document(drained=False, writes=1, draining=True),
        server.document(drained=True, draining=True),
    ]
    setup.publish()
    progress: list[str] = []

    outcome = setup.take_over(progress=progress.append)

    assert outcome.result == "taken", outcome.message
    # The drain asked the server to exit once drained, with the desktop's reason.
    assert server.drains() == [{"exit_when_drained": True, "reason": DRAIN_REASON}]
    assert "draining: 1 write(s) in flight (library.full_auto.execute)" in progress
    assert "drained; waiting for the server to exit" in progress
    # The window took the lease; startup recovery runs first and every change is refused.
    assert _lease_kind(setup.server_engine) == DESKTOP_WRITER_KIND
    assert setup.writer.state == "recovering" and len(setup.threads.targets) == 1
    with pytest.raises(WriterRecoveringError):
        _write(setup.desktop_factory(), 1)
    assert setup.recoveries == []
    setup.threads.targets[0]()
    assert setup.recoveries == ["recovery"] and setup.writer.state == "ready"
    _write(setup.desktop_factory(), 2)  # accepted now
    # The token never reaches a message.
    assert all(TOKEN not in text_ for text_ in [outcome.message, *progress])


def test_the_drain_waits_until_the_server_has_been_idle(setup: _Setup) -> None:
    server = setup.server
    # Each status read is 30 s later. A batch writes, then verifies (a read), then rests.
    approve_done = T0 + timedelta(seconds=30)
    verify_done = T0 + timedelta(seconds=60)
    server.before_drain = [
        server.document(running=[_running("review.approve", writes=True, started=T0)]),
        server.document(running=[_running("review.approve", writes=True, started=T0)]),
        server.document(last=("review.approve", approve_done)),
        server.document(running=[_running("plex.compare", writes=False, started=verify_done)]),
        server.document(last=("plex.compare", verify_done)),
    ]
    setup.publish()
    stages: list[tuple[TakeoverStage, str]] = []

    outcome = setup.take_over(stages=stages, wait_for_idle=True, idle_seconds=120)

    assert outcome.result == "taken", outcome.message
    waits = [message for stage, message in stages if stage == "waiting_for_idle"]
    assert waits[0].startswith("waiting for the server to be idle (an operation is running).")
    assert "Writing now: review.approve" in waits[0]
    assert any("Last finished: plex.compare (a read)" in message for message in waits)
    assert waits[-1] == "the server has been idle for 2 min"
    # The drain came only after the server had run nothing for 120 s: the check read the first
    # document, the wait the other four, then the last one again (the read finished 120 s
    # before that sixth read).
    assert server.status_reads == 6
    assert server.drains() == [{"exit_when_drained": True, "reason": DRAIN_REASON}]
    assert [stage for stage, _m in stages].index("draining") > len(waits) - 1


def test_a_server_idle_long_enough_is_drained_without_waiting(setup: _Setup) -> None:
    server = setup.server
    server.before_drain = [server.document(last=("review.approve", T0 - timedelta(minutes=10)))]
    setup.publish()

    outcome = setup.take_over(wait_for_idle=True, idle_seconds=120)

    assert outcome.result == "taken", outcome.message
    assert server.status_reads == 2  # the check, then one read of the idle wait


def test_a_server_that_never_becomes_idle_is_asked_nothing(setup: _Setup) -> None:
    server = setup.server
    server.before_drain = [server.document(writes=1)]
    setup.publish()
    ticks = {"now": 0.0}

    def clock() -> float:
        ticks["now"] += 60.0
        return ticks["now"]

    outcome = setup.take_over(
        cancellation=TakeoverCancellation(clock=clock),
        wait_for_idle=True,
        idle_seconds=120,
        idle_cap_seconds=600,
    )

    assert outcome.result == "not_idle"
    assert "did not stay idle for 2 min within 10 minutes" in outcome.message
    assert "Writing now: library.full_auto.execute" in outcome.message
    assert "Nothing was asked of the server" in outcome.message
    assert server.drains() == []
    assert setup.writer.state == "read_only"
    assert _lease_kind(setup.server_engine) == API_SERVER_KIND


def test_drain_now_ends_the_idle_wait(setup: _Setup) -> None:
    server = setup.server
    server.before_drain = [server.document(writes=1)]
    setup.publish()
    cancellation = TakeoverCancellation()

    def progress(message: str) -> None:
        if message.startswith("waiting for the server to be idle"):
            cancellation.request_drain_now()

    outcome = setup.take_over(
        cancellation=cancellation, progress=progress, wait_for_idle=True, idle_poll_seconds=30
    )

    assert outcome.result == "taken", outcome.message
    assert len(server.drains()) == 1
    assert server.status_reads == 2  # one wait read, then "Drain now" cut the pause short


def test_stopping_the_idle_wait_asks_nothing(setup: _Setup) -> None:
    server = setup.server
    server.before_drain = [server.document(writes=1)]
    setup.publish()
    cancellation = TakeoverCancellation()

    def progress(message: str) -> None:
        if message.startswith("waiting for the server to be idle"):
            cancellation.request_cancel()

    outcome = setup.take_over(cancellation=cancellation, progress=progress, wait_for_idle=True)

    assert outcome.result == "stopped"
    assert "while waiting for the automation API server to be idle" in outcome.message
    assert "Nothing was asked of the server" in outcome.message
    assert server.drains() == []
    assert setup.writer.state == "read_only"


@pytest.mark.parametrize("problem", ["unreachable", "refused", "another_process"])
def test_a_status_that_fails_during_the_idle_wait_asks_nothing(setup: _Setup, problem: str) -> None:
    server = setup.server
    server.before_drain = [server.document(writes=1)]
    setup.publish()

    def progress(message: str) -> None:
        if not message.startswith("waiting for the server to be idle"):
            return
        if problem == "unreachable":
            server.busy_error = urllib.error.URLError("connection refused")
        elif problem == "refused":
            server.busy_error = _http_error("http://x/v1/status/busy", 401, "Invalid bearer token")
        else:
            server.pid = os.getpid() + 100_000

    outcome = setup.take_over(progress=progress, wait_for_idle=True)

    expected = {
        "unreachable": "unreachable",
        "refused": "refused",
        "another_process": "wrong_server",
    }
    assert outcome.result == expected[problem], outcome.message
    assert "Nothing was asked of the server" in outcome.message
    assert server.drains() == []
    assert setup.writer.state == "read_only"


def test_no_connection_file_asks_nothing(setup: _Setup) -> None:
    outcome = setup.take_over()

    assert outcome.result == "no_connection"
    assert str(setup.connection_file) in outcome.message
    assert "Nothing was asked of the server" in outcome.message
    assert setup.server.requests == []
    assert setup.writer.state == "read_only"
    assert _lease_kind(setup.server_engine) == API_SERVER_KIND


def test_a_connection_file_of_another_server_asks_nothing(setup: _Setup) -> None:
    setup.publish(pid=os.getpid() + 100_000)

    outcome = setup.take_over()

    assert outcome.result == "wrong_server"
    assert "an earlier or another server" in outcome.message
    assert setup.server.requests == []
    assert setup.writer.state == "read_only"


def test_a_server_answering_as_another_process_is_not_drained(setup: _Setup) -> None:
    setup.publish()
    setup.server.pid = os.getpid() + 100_000

    outcome = setup.take_over()

    assert outcome.result == "wrong_server"
    assert setup.server.drains() == []
    assert setup.writer.state == "read_only"


def test_no_token_asks_nothing(setup: _Setup) -> None:
    setup.publish(token=False)

    outcome = setup.take_over()

    assert outcome.result == "no_token"
    assert "No full-access API token" in outcome.message
    assert setup.server.requests == []
    assert setup.writer.state == "read_only"


def test_an_unreachable_server_leaves_the_window_read_only(setup: _Setup) -> None:
    setup.publish()
    setup.server.busy_error = urllib.error.URLError("connection refused")

    outcome = setup.take_over()

    assert outcome.result == "unreachable"
    assert "http://127.0.0.1:59999 did not answer" in outcome.message
    assert setup.server.drains() == []
    assert setup.writer.state == "read_only"
    assert _lease_kind(setup.server_engine) == API_SERVER_KIND


def test_a_drain_request_that_fails_in_transit_says_so(setup: _Setup) -> None:
    setup.publish()
    setup.server.drain_error = urllib.error.URLError("connection reset")

    outcome = setup.take_over()

    assert outcome.result == "unreachable"
    assert "may not have received it" in outcome.message
    assert setup.writer.state == "read_only"


@pytest.mark.parametrize("stage", ["busy", "drain"])
def test_a_refused_token_leaves_the_window_read_only(setup: _Setup, stage: str) -> None:
    setup.publish()
    url = "http://127.0.0.1:59999/v1/status/busy"
    error = _http_error(url, 401, "Invalid bearer token")
    if stage == "busy":
        setup.server.busy_error = error
    else:
        setup.server.drain_error = error

    outcome = setup.take_over()

    assert outcome.result == "refused"
    assert "HTTP 401" in outcome.message and "Invalid bearer token" in outcome.message
    assert "was not accepted" in outcome.message and "the published token file" in outcome.message
    assert TOKEN not in outcome.message
    assert "Nothing was asked of the server" in outcome.message
    assert setup.server.drain_requested is False
    assert setup.writer.state == "read_only"


def test_a_drain_that_times_out_leaves_the_window_read_only(setup: _Setup) -> None:
    setup.publish()
    setup.server.keep_draining = True
    now = {"value": 0.0}

    def clock() -> float:
        now["value"] += 1.0
        return now["value"]

    outcome = setup.take_over(cancellation=TakeoverCancellation(clock=clock), wait_seconds=5)

    assert outcome.result == "timeout"
    assert "has not exited within 1 minute" in outcome.message
    assert STOPPED_HINT in outcome.message
    assert outcome.left_draining == setup.holder  # the notice offers to cancel this drain
    # The server was asked once and keeps draining: no cancel, the lease still the server's.
    assert len(setup.server.drains()) == 1
    assert not any(url.endswith("/cancel") for _m, url, _b in setup.server.requests)
    assert setup.writer.state == "read_only"
    assert _lease_kind(setup.server_engine) == API_SERVER_KIND
    with pytest.raises(WriterLeaseUnavailableError):
        _write(setup.desktop_factory(), 1)


def test_stopping_the_wait_leaves_the_server_draining(setup: _Setup) -> None:
    setup.publish()
    setup.server.keep_draining = True
    cancellation = TakeoverCancellation()

    def progress(message: str) -> None:
        if message.startswith("draining"):
            cancellation.request_cancel()

    outcome = setup.take_over(cancellation=cancellation, progress=progress)

    assert outcome.result == "stopped"
    assert "Stopped waiting" in outcome.message and STOPPED_HINT in outcome.message
    assert outcome.left_draining == setup.holder
    assert len(setup.server.drains()) == 1
    assert setup.writer.state == "read_only"
    assert _lease_kind(setup.server_engine) == API_SERVER_KIND


def test_stopped_before_the_drain_asks_nothing(setup: _Setup) -> None:
    setup.publish()
    cancellation = TakeoverCancellation()
    cancellation.request_cancel()

    outcome = setup.take_over(cancellation=cancellation)

    assert outcome.result == "stopped"
    assert setup.server.drains() == []
    assert outcome.left_draining is None  # nothing to cancel


def test_another_process_taking_the_lease_first_is_named(setup: _Setup) -> None:
    setup.publish()
    restarted = WriterLease(setup.server_engine, kind=API_SERVER_KIND, heartbeat_seconds=3600)
    setup.server.on_exit = lambda: restarted.acquire() or None
    try:
        outcome = setup.take_over()

        assert outcome.result == "held_by_other"
        assert restarted.holder in outcome.message and "took the" in outcome.message
        assert setup.writer.state == "read_only"
        assert setup.recoveries == []
    finally:
        restarted.stop()


def test_a_server_that_stops_answering_but_still_runs_is_not_taken_over(setup: _Setup) -> None:
    setup.publish()
    server = setup.server
    server.exit_after_drain = False  # the process keeps running and keeps its lease

    def busy_after_drain(request: Any, timeout: float) -> _Response:
        if server.drain_requested and request.full_url.endswith("/v1/status/busy"):
            raise urllib.error.URLError("timed out")
        return original(request, timeout)

    original = server.open
    server.open = busy_after_drain  # type: ignore[method-assign]

    outcome = setup.take_over(lease_retry_seconds=0)

    assert outcome.result == "held_by_other"
    assert "stopped answering" in outcome.message and STOPPED_HINT in outcome.message
    assert setup.writer.state == "read_only"
    assert _lease_kind(setup.server_engine) == API_SERVER_KIND


def test_the_lease_is_retried_while_the_exited_server_releases_it(setup: _Setup) -> None:
    setup.publish()
    server = setup.server
    server.exit_after_drain = False
    releases: list[str] = []

    class ReleasingLater(TakeoverCancellation):
        def sleep(self, seconds: float) -> None:
            if server.drain_requested and server.lease.held:
                server.lease.stop()  # the exiting process releases the lease a moment later
                releases.append("released")

    def busy_after_drain(request: Any, timeout: float) -> _Response:
        if server.drain_requested and request.full_url.endswith("/v1/status/busy"):
            raise urllib.error.URLError("connection refused")
        return original(request, timeout)

    original = server.open
    server.open = busy_after_drain  # type: ignore[method-assign]

    outcome = setup.take_over(cancellation=ReleasingLater(), lease_retry_seconds=30)

    assert outcome.result == "taken", outcome.message
    assert releases == ["released"]
    assert setup.writer.state == "recovering"


# --- "Let the server continue (cancel the drain)" after a timeout or a stopped wait ----------


def test_cancelling_the_drain_lets_the_server_accept_writes_again(setup: _Setup) -> None:
    setup.publish()
    timed_out = setup.time_out()
    assert timed_out.left_draining is not None
    progress: list[str] = []

    outcome = cancel_server_drain(
        setup.writer,
        timed_out.left_draining,
        connection_file=setup.connection_file,
        progress=progress.append,
        access=setup.server.access(),
    )

    assert outcome.result == "cancelled" and outcome.cancelled, outcome.message
    assert outcome.title == "The server accepts writes again" and not outcome.warning
    assert "accepts writes again" in outcome.message and "stays read-only" in outcome.message
    # The server was checked (its process is the lease holder's) before the one cancel request.
    methods = [(method, url.rsplit("/v1/", 1)[1]) for method, url, _body in setup.server.requests]
    assert methods[-2:] == [("GET", "status/busy"), ("POST", "system/drain/cancel")]
    assert setup.server.cancels() == [{}]
    assert setup.server.drain_requested is False
    assert progress == [
        "checking the automation API server at http://127.0.0.1:59999",
        "asking the automation API server to cancel its drain",
    ]
    # The window stays read-only; the lease is still the server's; the token is never shown.
    assert setup.writer.state == "read_only"
    assert _lease_kind(setup.server_engine) == API_SERVER_KIND
    assert all(TOKEN not in text_ for text_ in [outcome.message, *progress])


def test_a_server_that_is_not_draining_says_so(setup: _Setup) -> None:
    setup.publish()
    setup.time_out()
    assert setup.cancel().cancelled

    outcome = setup.cancel()  # cancelled elsewhere (or twice): nothing to cancel

    assert outcome.result == "not_draining" and not outcome.warning
    assert outcome.title == "The server was not draining"
    assert "was not draining" in outcome.message
    assert len(setup.server.cancels()) == 2


@pytest.mark.parametrize(
    ("status", "kind", "expected"),
    [
        (400, "writer_exiting", "exiting"),
        # 0.9.7: the text alone no longer counts, even an older server's exact words.
        (400, None, "refused"),
        (400, "other", "refused"),
        (400, "", "refused"),
        (503, None, "refused"),
    ],
)
def test_only_the_exit_header_reports_a_started_exit(
    setup: _Setup, status: int, kind: str | None, expected: str
) -> None:
    setup.publish()
    setup.time_out()
    setup.server.cancel_error = _http_error(
        "http://127.0.0.1:59999/v1/system/drain/cancel",
        status,
        "The server is already exiting; start it again instead.",
        kind=kind,
    )
    outcome = setup.cancel()
    assert outcome.result == expected
    assert outcome.warning is (expected == "refused")
    assert setup.server.drain_requested and setup.writer.state == "read_only"


@pytest.mark.parametrize("kind", [None, "unrelated"])
def test_an_uncoded_or_unrelated_cancel_refusal_cannot_imply_exit(
    setup: _Setup, kind: str | None
) -> None:
    setup.publish()
    setup.time_out()
    setup.server.cancel_error = _http_error(
        "http://127.0.0.1:59999/v1/system/drain/cancel",
        400,
        "We cannot tell whether the server is already exiting.",
        kind=kind,
    )
    outcome = setup.cancel()
    assert outcome.result == "refused" and outcome.warning
    assert setup.server.drain_requested and setup.writer.state == "read_only"


def test_a_server_that_has_started_exiting_refuses_and_the_next_change_takes_the_lease(
    setup: _Setup,
) -> None:
    setup.publish()
    setup.time_out()
    setup.server.exiting = True

    outcome = setup.cancel()

    assert outcome.result == "exiting" and not outcome.warning
    assert outcome.title == "The server is already exiting"
    assert "already started exiting" in outcome.message
    assert "the next change made here takes the database writer lease" in outcome.message
    assert setup.server.drain_requested is True  # still draining: the drain was not cancelled
    assert setup.writer.state == "read_only"

    setup.server.exit()  # the exiting server ends and releases the lease
    assert setup.writer.check_change() is not None  # the next change takes it: recovery first
    assert setup.writer.state == "recovering"
    assert _lease_kind(setup.server_engine) == DESKTOP_WRITER_KIND


@pytest.mark.parametrize("case", ["no_connection", "connection_file", "answering_server"])
def test_the_cancel_goes_only_to_the_lease_holders_process(setup: _Setup, case: str) -> None:
    holder = setup.holder
    if case == "connection_file":
        setup.publish(pid=os.getpid() + 100_000)
    else:
        setup.publish()
    if case == "answering_server":
        setup.server.pid = os.getpid() + 100_000
    if case == "no_connection":
        setup.connection_file.unlink()

    outcome = setup.cancel(holder)

    expected = {
        "no_connection": ("no_connection", "beatneat automation drain --cancel"),
        "connection_file": ("wrong_server", "an earlier or another server"),
        "answering_server": ("wrong_server", f"process {holder.process_id} holds"),
    }[case]
    assert outcome.result == expected[0] and expected[1] in outcome.message
    assert outcome.warning and outcome.title == "Drain not cancelled"
    assert "Nothing was asked of the server" in outcome.message
    assert setup.server.cancels() == []


def test_no_token_and_an_unreachable_server_ask_nothing(setup: _Setup) -> None:
    setup.publish(token=False)
    outcome = setup.cancel()
    assert outcome.result == "no_token" and setup.server.requests == []

    setup.publish()
    setup.server.busy_error = urllib.error.URLError("connection refused")
    outcome = setup.cancel()
    assert outcome.result == "unreachable" and outcome.warning
    assert "did not answer" in outcome.message
    assert "If it has exited, the next change made here takes" in outcome.message
    assert setup.server.cancels() == []


def test_another_holder_of_the_lease_is_not_asked(setup: _Setup) -> None:
    setup.publish()
    drained = setup.holder
    setup.server_lease.stop()
    restarted = WriterLease(setup.server_engine, kind=API_SERVER_KIND, heartbeat_seconds=3600)
    try:
        assert restarted.acquire()
        assert setup.desktop_lease.acquire() is False  # the window learns the new holder

        outcome = setup.cancel(drained)

        assert outcome.result == "wrong_server"
        assert restarted.holder in outcome.message and drained.holder in outcome.message
        assert setup.server.requests == []
    finally:
        restarted.stop()


def test_a_window_holding_the_lease_has_no_drain_to_cancel(setup: _Setup) -> None:
    setup.publish()
    drained = setup.holder
    setup.server_lease.stop()
    assert setup.writer.check_change() is not None  # took the lease; recovering

    outcome = setup.cancel(drained)

    assert outcome.result == "not_read_only" and not outcome.warning
    assert outcome.title == "No drain to cancel"
    assert setup.server.requests == []


def test_a_refused_or_lost_cancel_request_says_the_drain_may_continue(setup: _Setup) -> None:
    setup.publish()
    setup.time_out()
    url = "http://127.0.0.1:59999/v1/system/drain/cancel"
    setup.server.cancel_error = _http_error(url, 403, "This token may not cancel a drain")

    outcome = setup.cancel()

    assert outcome.result == "refused" and outcome.warning
    assert "HTTP 403" in outcome.message and "was not accepted" in outcome.message
    assert "Its drain was not cancelled" in outcome.message and TOKEN not in outcome.message

    setup.server.cancel_error = urllib.error.URLError("connection reset")
    outcome = setup.cancel()

    assert outcome.result == "unreachable"
    assert "may not have received it and may still be draining" in outcome.message
    assert setup.server.drain_requested is True


# --- the saved take-over times (0.7.80 settings) -------------------------------------------------


def test_the_saved_take_over_times_set_the_waits_and_keep_the_transport() -> None:
    def resolve(**_options: Any) -> DrainTarget:
        return DrainTarget("http://127.0.0.1:59999", TOKEN, "token_file")

    access = DrainAccess(resolve=resolve, idle_poll_seconds=0.5)
    saved = access.with_settings(
        UserSettings(desktop_takeover_wait_minutes=5, desktop_takeover_idle_seconds=30)
    )

    assert (saved.wait_seconds, saved.idle_seconds) == (300.0, 30.0)
    assert saved.resolve is resolve and saved.idle_poll_seconds == 0.5
    assert saved.idle_cap_seconds == IDLE_CAP_SECONDS  # the cap stays fixed
    # The settings' defaults are the module's defaults.
    defaults = DrainAccess().with_settings(UserSettings())
    assert (defaults.wait_seconds, defaults.idle_seconds) == (TAKEOVER_WAIT_SECONDS, IDLE_SECONDS)
    # The idle time stays below the fixed cap, or the idle wait could never succeed.
    with pytest.raises(ValueError):
        UserSettings(desktop_takeover_idle_seconds=int(IDLE_CAP_SECONDS))
