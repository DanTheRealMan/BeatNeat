"""0.8.59: the desktop hands writing to a running automation server.

One process writes the library database at a time (``db/writer_lease.py``). A desktop window that
writes can now hand writing to a read-only automation API server beside it
(``ui/writer_handover.py``): it stops starting changes, lets go of the lease, asks the server to
take it (``system.take_writing``), checks that the server's process holds it and is left
read-only; when the server does not take it in time, the window takes it back and says so.

Everything here is synthetic: a temporary database, two engines standing in for the desktop's and
the server's processes (real leases on the same file), the server's readiness in process and
fake clients where a request would leave the process.
"""

from __future__ import annotations

import json
import os
import socket
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, text

from beatneat import __version__, cli
from beatneat.automation import interface_map
from beatneat.automation.api import create_api_app
from beatneat.automation.desktop_server import (
    API_SERVER_KIND,
    DesktopServerRefused,
    DesktopServerUnavailable,
    PublishedServer,
)
from beatneat.automation.drain_client import DrainClient
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database
from beatneat.db.writer_lease import (
    LeaseHolder,
    WriterLease,
    WriterLeaseUnavailableError,
    live_holder_record,
)
from beatneat.ui.desktop_writer import (
    DESKTOP_WRITER_KIND,
    HANDING_OVER_MESSAGE,
    DesktopHandingOverError,
    DesktopWriter,
)
from beatneat.ui.writer_handover import (
    HANDED_OVER_TITLE,
    HandoverOutcome,
    HandoverStage,
    WaitingServerFound,
    failed_handover,
    find_waiting_server,
    hand_writing_to_server,
    writer_name,
)

TOKEN = "synthetic-token-0859"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
MCP_SERVER_KIND = "automation MCP server"


@dataclass
class _Pair:
    """The desktop's writer and the server's lease and readiness on one database file."""

    paths: AppPaths
    service: AutomationService
    desktop_engine: Engine
    desktop_lease: WriterLease
    writer: DesktopWriter
    server_lease: WriterLease
    readiness: WriterReadiness
    recoveries: list[str] = field(default_factory=list)

    def desktop_write(self) -> None:
        with self.desktop_engine.begin() as connection:
            connection.execute(text("CREATE TABLE IF NOT EXISTS handover_scratch (id INTEGER)"))
            connection.execute(text("INSERT INTO handover_scratch (id) VALUES (1)"))


class _InProcessServer:
    """The waiting server's two requests, answered by its service in this process."""

    def __init__(self, pair: _Pair, *, take: bool = True) -> None:
        self.pair = pair
        self.take = take
        self.requests: list[tuple[str, Any]] = []
        self.on_take: Callable[[], None] | None = None
        self.error: Exception | None = None

    def status(self) -> dict[str, Any]:
        readiness = self.pair.readiness
        return {
            "application_version": __version__,
            "process": {"pid": os.getpid()},
            "writer": readiness.document(),
            "ready": {"writes": readiness.writes_accepted},
        }

    def take_writing(self, *, wait_seconds: float = 0.0) -> dict[str, Any]:
        self.requests.append(("take_writing", wait_seconds))
        if self.on_take is not None:
            self.on_take()
        if self.error is not None:
            raise self.error
        if not self.take:
            return {"taken": False, "message": "not now"}
        return self.pair.service.invoke("system.take_writing", {"wait_seconds": wait_seconds})


@pytest.fixture
def pair(tmp_path: Path) -> Iterator[_Pair]:
    paths = AppPaths.from_base(tmp_path / "app")
    service = AutomationService.open(paths)
    desktop_engine = create_database(paths.database_path)
    recoveries: list[str] = []

    def recover() -> int:
        recoveries.append("desktop")
        return 0

    desktop_lease = WriterLease(
        desktop_engine, kind=DESKTOP_WRITER_KIND, acquire_in_background=False
    )
    # Recovery runs in the calling thread, so its end is seen at once.
    writer = DesktopWriter(desktop_lease, recover=recover, start_thread=lambda target: target())
    assert writer.start() and writer.state == "ready"
    # The server's heartbeat is slowed down: only system.take_writing takes the lease here.
    server_lease = WriterLease(service.engine, kind=API_SERVER_KIND, heartbeat_seconds=3600)
    readiness = WriterReadiness(
        recover=lambda: recoveries.append("server") or {},
        writes_in_flight=service.activity.writes_in_flight,
    )
    readiness.attach(server_lease)
    service.writer_lease = server_lease
    service.writer_readiness = readiness
    service.activity.write_gate = readiness.admit_operation
    assert not server_lease.start()
    assert readiness.state == "read_only"
    built = _Pair(
        paths, service, desktop_engine, desktop_lease, writer, server_lease, readiness, recoveries
    )
    try:
        yield built
    finally:
        server_lease.stop()
        desktop_lease.stop()
        desktop_engine.dispose()
        service.engine.dispose()


def _server(client: Any) -> WaitingServerFound:
    return WaitingServerFound(os.getpid(), "http://127.0.0.1:1", client)


def _stages() -> tuple[list[HandoverStage], Callable[[HandoverStage, str], None]]:
    seen: list[HandoverStage] = []
    return seen, lambda stage, _text: seen.append(stage)


# ---- the hand-over with real leases ---------------------------------------------------------


def test_the_desktop_hands_its_real_lease_to_the_server_and_becomes_read_only(
    pair: _Pair,
) -> None:
    client = _InProcessServer(pair)
    pair.desktop_write()  # this window writes before the hand-over

    assert pair.writer.begin_handover() is None
    # From now on nothing starts here: the state is read-only, a write is refused before it runs.
    assert pair.writer.state == "read_only" and pair.writer.handing_over
    assert pair.writer.refusal() == HANDING_OVER_MESSAGE
    with pytest.raises(DesktopHandingOverError):
        pair.desktop_write()

    stages, report = _stages()
    outcome = hand_writing_to_server(pair.writer, _server(client), progress=report)

    assert outcome.result == "handed_over" and outcome.title == HANDED_OVER_TITLE
    assert "this window is read-only" in outcome.message
    assert stages[:3] == ["releasing", "asking", "verifying"] and "taking_back" not in stages
    assert client.requests == [("take_writing", 5.0)]
    # The server's own process holds it now (read from the file, without writing).
    record = live_holder_record(pair.paths.database_path)
    assert record is not None and record.kind == API_SERVER_KIND
    assert record.holder == pair.server_lease.holder and pair.server_lease.held
    assert pair.readiness.wait_for_recovery(10) and pair.readiness.writes_accepted
    assert "server" in pair.recoveries
    # The window is read-only beside the server, names it, and its writes are refused.
    assert not pair.writer.handing_over
    assert pair.writer.state == "read_only"
    assert pair.writer.holder_record == record
    assert pair.writer.refusal() is not None
    with pytest.raises(WriterLeaseUnavailableError) as refused:
        pair.desktop_write()
    assert not isinstance(refused.value, DesktopHandingOverError)
    # A change made here later does not take writing back while the server writes.
    assert pair.writer.check_change() is not None and pair.writer.state == "read_only"
    # The server writes.
    with pair.service.engine.begin() as connection:
        connection.execute(text("CREATE TABLE IF NOT EXISTS server_scratch (id INTEGER)"))
        connection.execute(text("INSERT INTO server_scratch (id) VALUES (1)"))


def test_the_desktop_takes_writing_back_when_the_server_does_not_take_it(pair: _Pair) -> None:
    client = _InProcessServer(pair)
    client.error = DesktopServerUnavailable("did not answer")
    assert pair.writer.begin_handover() is None

    stages, report = _stages()
    outcome = hand_writing_to_server(
        pair.writer, _server(client), progress=report, timeout_seconds=0.6
    )

    assert outcome.result == "taken_back"
    assert outcome.title == "This window is writing again"
    assert "within 1 second (it did not answer)" in outcome.message
    assert "taking_back" in stages
    # The window writes again, after its check for interrupted work; the server stays read-only.
    assert pair.writer.state == "ready" and not pair.writer.handing_over
    assert pair.recoveries.count("desktop") == 2  # at the start and when it took writing back
    record = live_holder_record(pair.paths.database_path)
    assert record is not None and record.holder == pair.desktop_lease.holder
    assert not pair.server_lease.acquire() and pair.readiness.state == "read_only"
    pair.desktop_write()


def test_an_older_server_without_the_request_is_named_in_the_take_back(pair: _Pair) -> None:
    client = _InProcessServer(pair)
    client.error = DesktopServerRefused("refused", status=404)
    assert pair.writer.begin_handover() is None

    outcome = hand_writing_to_server(pair.writer, _server(client), timeout_seconds=0.3)

    assert outcome.result == "taken_back"
    assert "an older version" in outcome.message
    assert pair.writer.state == "ready"


def test_a_server_that_takes_writing_just_after_the_wait_is_the_writer(pair: _Pair) -> None:
    client = _InProcessServer(pair, take=False)
    assert pair.writer.begin_handover() is None

    def report(stage: HandoverStage, _text: str) -> None:
        if stage == "taking_back":
            # The server's heartbeat takes the lease just before the window takes it back.
            assert pair.server_lease.acquire()

    outcome = hand_writing_to_server(
        pair.writer, _server(client), progress=report, timeout_seconds=0.3
    )

    assert outcome.result == "handed_over"
    assert pair.server_lease.held and pair.writer.state == "read_only"
    assert pair.recoveries.count("desktop") == 1  # never took it back


def test_another_process_taking_writing_first_is_named(pair: _Pair) -> None:
    client = _InProcessServer(pair, take=False)
    engine = create_database(pair.paths.database_path)
    third = WriterLease(engine, kind=MCP_SERVER_KIND, heartbeat_seconds=3600)
    client.on_take = lambda: third.acquire() or None
    assert pair.writer.begin_handover() is None
    try:
        outcome = hand_writing_to_server(pair.writer, _server(client), timeout_seconds=5.0)
    finally:
        holder = third.holder
        third.release()
        engine.dispose()

    assert outcome.result == "held_by_other" and outcome.warning
    assert "the MCP server on this computer took it first" in outcome.message
    assert not pair.writer.handing_over and pair.writer.state == "read_only"
    assert pair.writer.holder_record is not None and pair.writer.holder_record.holder == holder


def test_nothing_writing_is_explained_never_left_silent() -> None:
    @dataclass
    class _Stuck:
        lease_holder_id: str | None = "here:1:token"
        ended: int = 0

        def release_for_handover(self) -> None:
            pass

        def observe_holder(self) -> LeaseHolder | None:
            return None

        def end_handover(self) -> None:
            self.ended += 1

        def take_back(self) -> bool:
            return False

    class _Silent:
        def status(self) -> dict[str, Any]:
            # It disappears only after the desktop has released its lease.
            return _busy("read_only", pid=os.getpid())

        def take_writing(self, *, wait_seconds: float = 0.0) -> dict[str, Any]:
            raise DesktopServerUnavailable("no")

    slept: list[float] = []
    ticks = iter(range(10_000))
    outcome = hand_writing_to_server(
        _Stuck(),
        _server(_Silent()),
        timeout_seconds=2.0,
        sleep=slept.append,
        clock=lambda: float(next(ticks)),
    )
    assert outcome.result == "no_writer" and outcome.warning
    assert outcome.title == "Nothing is writing now"
    assert "the server takes writing by itself within about 20 seconds" in outcome.message
    assert "the next change made here takes it back" in outcome.message

    failed = failed_handover(_Stuck(), _server(_Silent()), RuntimeError("boom"))
    assert failed.result == "no_writer" and "RuntimeError" in failed.message


def test_a_failed_hand_over_takes_writing_back(pair: _Pair) -> None:
    client = _InProcessServer(pair)
    assert pair.writer.begin_handover() is None
    pair.writer.release_for_handover()

    outcome = failed_handover(pair.writer, _server(client), OSError("broken"))

    assert outcome.result == "taken_back" and "OSError" in outcome.message
    assert pair.writer.state == "ready"


# ---- a write in progress, and what the desktop writer refuses -------------------------------


def test_the_hand_over_starts_only_while_this_window_writes(pair: _Pair) -> None:
    assert pair.writer.begin_handover() is None
    assert pair.writer.begin_handover() == HANDING_OVER_MESSAGE  # one at a time
    pair.writer.end_handover()
    assert pair.writer.state == "ready"
    pair.desktop_write()  # cancelled before letting go: this window writes on
    with pytest.raises(RuntimeError):
        pair.writer.release_for_handover()  # never without begin_handover

    pair.desktop_lease.release()
    assert pair.writer.state == "read_only"
    assert "nothing to hand over" in (pair.writer.begin_handover() or "")


def test_while_handing_over_nothing_here_takes_writing_back(pair: _Pair) -> None:
    assert pair.writer.begin_handover() is None
    pair.writer.release_for_handover()
    # Neither a write's retry nor a change's check takes the freed lease for this window.
    pair.desktop_lease._last_attempt = 0.0
    with pytest.raises(WriterLeaseUnavailableError) as refused:
        pair.desktop_write()
    assert str(refused.value) == HANDING_OVER_MESSAGE
    assert pair.writer.check_change() == HANDING_OVER_MESSAGE
    assert live_holder_record(pair.paths.database_path) is None
    assert pair.writer.take_back() and pair.writer.state == "ready"


# ---- the server's operation, on every surface ------------------------------------------------


def test_system_take_writing_takes_a_free_lease_and_never_a_live_one(pair: _Pair) -> None:
    refused = pair.service.invoke("system.take_writing", {})
    assert refused["taken"] is False
    assert refused["writer"]["state"] == "read_only"
    assert refused["other_writer"] == {"kind": DESKTOP_WRITER_KIND, "on_this_computer": True}
    assert "The desktop app on this computer is writing" in refused["message"]
    assert "Hand writing to the server" in refused["message"]
    assert pair.writer.state == "ready"

    with pytest.raises(ValueError, match="between 0 and 60"):
        pair.service.invoke("system.take_writing", {"wait_seconds": 61})

    pair.desktop_lease.release()
    taken = pair.service.invoke("system.take_writing", {"wait_seconds": 1})
    assert taken["taken"] is True
    assert taken["writer"]["lease_held"] is True
    assert taken["writer"]["state"] in {"recovering", "ready"}
    assert "writing now" in taken["message"]
    again = pair.service.invoke("system.take_writing", {})
    assert again["taken"] is True  # already the writer


def test_system_take_writing_is_refused_while_draining_and_without_a_server(
    pair: _Pair, tmp_path: Path
) -> None:
    pair.readiness.request_drain(exit_when_drained=False)
    with pytest.raises(ValueError, match="draining"):
        pair.service.invoke("system.take_writing", {})
    pair.readiness.cancel_drain()

    other = AutomationService.open(AppPaths.from_base(tmp_path / "other"))
    try:
        with pytest.raises(ValueError, match="running automation API or MCP server"):
            other.invoke("system.take_writing", {})
    finally:
        other.engine.dispose()


@pytest.mark.allow_loopback
def test_system_take_writing_over_http_and_its_catalog_entry(pair: _Pair) -> None:
    with TestClient(create_api_app(pair.service, api_token=TOKEN)) as client:
        refused = client.post("/v1/system/take-writing", json={}, headers=HEADERS)
        too_long = client.post(
            "/v1/system/take-writing", json={"wait_seconds": 120}, headers=HEADERS
        )
        pair.desktop_lease.release()
        taken = client.post("/v1/system/take-writing", json={"wait_seconds": 1}, headers=HEADERS)
        generic = client.post(
            "/v1/operations/system.take_writing", json={"arguments": {}}, headers=HEADERS
        )
    assert refused.status_code == 200 and refused.json()["taken"] is False
    assert too_long.status_code == 422
    assert taken.status_code == 200 and taken.json()["taken"] is True
    assert generic.status_code == 200 and generic.json()["taken"] is True

    capability = {item.name: item for item in _CAPABILITIES}["system.take_writing"]
    assert capability.controls_server and not capability.mutates_database
    assert interface_map.http_routes_by_operation()["system.take_writing"]
    tool = interface_map.mcp_tools()["system_take_writing"]
    assert set((tool.parameters or {}).get("properties", {})) == {"wait_seconds"}
    assert tool.annotations is not None and tool.annotations.read_only_hint is False


def test_the_terminal_command_take_writing(monkeypatch: pytest.MonkeyPatch) -> None:
    parser = cli.build_parser()
    args = parser.parse_args(
        ["automation", "take-writing", "--wait", "5", "--url", "http://127.0.0.1:9", "--json"]
    )
    assert args.automation_command == "take-writing" and args.wait_seconds == 5.0
    answers: list[dict[str, Any]] = [{"taken": True, "writer": {"state": "recovering"}}]
    calls: list[float] = []

    def take_writing(_client: DrainClient, *, wait_seconds: float = 0.0) -> dict[str, Any]:
        calls.append(wait_seconds)
        return answers[0]

    monkeypatch.setattr(DrainClient, "take_writing", take_writing)
    args.token = "synthetic"
    assert cli._run_take_writing(args) == 0 and calls == [5.0]
    answers[0] = {"taken": False, "message": "The desktop app on this computer is writing"}
    assert cli._run_take_writing(args) == 1
    args.wait_seconds = 61.0
    assert cli._run_take_writing(args) == 2
    assert len(calls) == 2


# ---- finding the waiting server -------------------------------------------------------------


@dataclass
class _Status:
    document: dict[str, Any]
    error: Exception | None = None

    def status(self) -> dict[str, Any]:
        if self.error is not None:
            raise self.error
        return self.document

    def take_writing(self, *, wait_seconds: float = 0.0) -> dict[str, Any]:
        raise AssertionError("the probe never asks the server to take writing")


def _published(pid: int = 4242) -> PublishedServer:
    return PublishedServer(pid, ("127.0.0.1", 8765), "synthetic")


def _find(
    status: _Status,
    *,
    published: PublishedServer | Exception | None = None,
    alive: bool = True,
    own_pid: int = 1,
) -> WaitingServerFound | None:
    def read(_settings: UserSettings) -> PublishedServer:
        found = _published() if published is None else published
        if isinstance(found, Exception):
            raise found
        return found

    return find_waiting_server(
        UserSettings(),
        read=read,
        connect=lambda _published: status,
        process_exists=lambda _pid: alive,
        own_pid=own_pid,
    )


def _busy(state: str, pid: int = 4242) -> dict[str, Any]:
    return {"application_version": __version__, "process": {"pid": pid}, "writer": {"state": state}}


def test_only_a_read_only_server_that_answers_as_its_published_process_is_offered() -> None:
    found = _find(_Status(_busy("read_only")))
    assert found is not None and found.pid == 4242 and found.url == "http://127.0.0.1:8765"
    assert found.same_server(_find(_Status(_busy("read_only"))))
    assert not found.write_refusal
    legacy = _busy("read_only")
    del legacy["application_version"]
    older = _find(_Status(legacy))
    assert older is not None and "server is too old" in older.write_refusal
    # No published connection, this very process, a process that has ended.
    assert _find(_Status(_busy("read_only")), published=DesktopServerUnavailable("x")) is None
    assert _find(_Status(_busy("read_only")), own_pid=4242) is None
    assert _find(_Status(_busy("read_only")), alive=False) is None
    # It does not answer, or another process answers.
    assert _find(_Status({}, error=DesktopServerUnavailable("x"))) is None
    assert _find(_Status(_busy("read_only", pid=99))) is None
    # It is draining, or it writes already.
    for state in ("draining", "drained", "ready", "recovering", "no_lease"):
        assert _find(_Status(_busy(state))) is None, state


def test_the_lease_observe_reads_who_writes_without_writing(pair: _Pair) -> None:
    writes: list[str] = []

    @event.listens_for(pair.service.engine, "before_cursor_execute")
    def capture(_conn, _cursor, statement, _parameters, _context, _many):  # type: ignore[no-untyped-def]
        if statement.lstrip().split(" ", 1)[0].upper() in {"INSERT", "UPDATE", "DELETE"}:
            writes.append(statement)

    record = pair.server_lease.observe()
    assert record is not None and record.holder == pair.desktop_lease.holder
    assert pair.server_lease.other_holder_record == record and not pair.server_lease.held
    own = pair.desktop_lease.observe()
    assert own is not None and own.holder == pair.desktop_lease.holder
    assert pair.desktop_lease.held  # its own row: still held
    pair.desktop_lease.release()
    assert pair.server_lease.observe() is None
    assert pair.server_lease.other_holder_record is None
    assert writes == []


def test_writer_names_are_plain() -> None:
    host = socket.gethostname()
    assert writer_name(LeaseHolder(API_SERVER_KIND, 1, f"{host}:1:a")) == (
        "the automation server on this computer"
    )
    assert writer_name(LeaseHolder(MCP_SERVER_KIND, 1, "elsewhere:1:a")) == (
        "the MCP server on another computer"
    )
    assert writer_name(LeaseHolder(DESKTOP_WRITER_KIND, 1, f"{host}:1:a")) == (
        "another BeatNeat window"
    )
    assert writer_name(None) == "another BeatNeat process"
    outcome = HandoverOutcome("handed_over", HANDED_OVER_TITLE, "m")
    assert outcome.handed_over and not outcome.warning
    for words in (HANDING_OVER_MESSAGE, outcome.title):
        assert "lease" not in words.casefold()
    assert json.dumps(outcome.message)
