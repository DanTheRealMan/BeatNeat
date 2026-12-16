"""0.8.64 (review T1011f, and the played-in review's M2 and M3 on this branch): the Plex plays
operations on the generic call, HTTP and MCP.

* ``plex.plays.status`` tells an unreadable plays cache apart from one never read
  (``cache_unreadable``; no ``read_ago`` or ``due`` from an empty cache), the same on every
  interface, and says whether the daily read's history pages named their total.
* ``plex.plays.read`` returns ``started`` and its worker always leaves an outcome: a claim the
  cache can't take is a failed read with a plain message.
* ``plex.plays.cancel`` cancels a running Read all plays again (it stops between pages,
  publishes nothing, keeps the plays already read and records the outcome as cancelled).
* ``library.inventory.list`` with the Plex filter refuses, in words, when the cache can't be read
  (never a count of 0).

The first four tests are Codex's T1016f probes, adapted to this branch (a local ``SECONDS``).
A fake Plex server (no network), a fresh sandbox and synthetic non-SQLite bytes.
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.application.genre_history_support import TRACKS
from tests.unit.application.plex_plays_support import FakeHistory, FakePlex, FakeTrack
from tests.unit.automation.test_v0864_plex_plays_operations import (  # noqa: F401
    HEADERS,
    PLEX_ROOT,
    TOKEN,
    _mcp,
    service,
)

from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import (
    CACHE_SET_ASIDE,
    READ_ALL_AGAIN_CANCELLED,
    PlexPlaysSetup,
)
from beatneat.automation import plex_plays_operations
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.domain.library import LibraryPlexSource

SECONDS = 60
CORRUPT = b"synthetic non-SQLite bytes"
HISTORY = "/status/sessions/history/all"


# ---- Codex T1016f probes -------------------------------------------------------------------------
# The in-memory HTTP/MCP clients use asyncio, which opens a loopback wakeup pair on Windows.
@pytest.mark.allow_loopback
@pytest.mark.parametrize("interface", ["generic", "http", "mcp"])
def test_plex_status_distinguishes_unreadable_from_never_read(
    service: Any,  # noqa: F811
    interface: str,
) -> None:
    keeper = plex_plays_operations.keeper(service)

    def status() -> dict[str, Any]:
        if interface == "http":
            client = TestClient(create_api_app(service, api_token=TOKEN))
            try:
                response = client.get("/v1/plex/plays/status", headers=HEADERS)
                assert response.status_code == 200
                return response.json()
            finally:
                client.close()
        if interface == "mcp":
            return _mcp(create_mcp_server(service), "plex_plays_status")
        return service.invoke("plex.plays.status", {})

    def evidence(result: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in result.items() if k != "last_attempt"}

    missing = status()
    assert missing["configured"] and missing["read_ago"] == "never"
    assert service.invoke("plex.plays.read", {})["status"] == "started"
    assert keeper.wait(SECONDS)
    healthy = status()
    assert healthy["tracks"] == 2 and healthy["read_key"]
    original = keeper.store.path.read_bytes()
    keeper.store.path.write_bytes(CORRUPT)
    try:
        unreadable = status()
    finally:
        keeper.store.path.write_bytes(original)
    assert status()["read_key"] == healthy["read_key"]
    assert evidence(unreadable) != evidence(missing), evidence(unreadable)
    # In words: the cache can't be read; no "never" and no "due" from an empty cache.
    assert missing["cache_unreadable"] is False and healthy["cache_unreadable"] is False
    assert unreadable["cache_unreadable"] is True
    assert unreadable["read_ago"] is None and unreadable["due"] is None
    assert unreadable["read_all_again"]["record_unreadable"] is True
    assert unreadable["read_all_again"]["next_night"] is None


def test_manual_read_reports_a_failed_claim_without_losing_its_outcome(
    service: Any,  # noqa: F811
    monkeypatch: Any,
) -> None:
    keeper = plex_plays_operations.keeper(service)
    store = keeper.store
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_bytes(CORRUPT)
    worker_errors: list[BaseException] = []
    monkeypatch.setattr(threading, "excepthook", lambda args: worker_errors.append(args.exc_value))
    started = service.invoke("plex.plays.read", {})
    assert started["status"] in {"started", "failed"}
    assert keeper.wait(SECONDS)
    status = service.invoke("plex.plays.status", {})
    if status["last_attempt"] is None and started["status"] == "failed":
        assert started["message"]
    else:
        assert not worker_errors, worker_errors
        assert status["last_attempt"] is not None and status["last_attempt"]["status"] == "failed"
    # The plain message. Review T1011g: the damaged cache was set aside (the next read builds
    # a new one), and the status says so.
    assert status["last_attempt"]["message"] == CACHE_SET_ASIDE
    assert status["cache_set_aside"]["file"].startswith(f"{store.path.name}.damaged-")


# ---- whether the history named its total ---------------------------------------------------------
def test_the_status_says_whether_the_history_named_its_total(
    service: AutomationService,  # noqa: F811
) -> None:
    keeper = plex_plays_operations.keeper(service)
    assert service.invoke("plex.plays.status", {})["history_total_named"] is None
    assert service.invoke("plex.plays.read", {})["status"] == "started"
    assert keeper.wait(SECONDS)
    assert service.invoke("plex.plays.status", {})["history_total_named"] is True


# ---- Cancel --------------------------------------------------------------------------------------
@dataclass
class _Held(FakePlex):
    """Holds its first history page until released."""

    entered: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)

    def __call__(self, method: str, url: str, headers: Any, *rest: Any) -> bytes:
        if urlparse(url).path == HISTORY and not self.entered.is_set():
            self.entered.set()
            assert self.release.wait(SECONDS)
        return super().__call__(method, url, headers, *rest)


@pytest.mark.allow_loopback
def test_desktop_controls_the_servers_full_read_and_another_caller_gets_directions(
    service: AutomationService,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    from types import SimpleNamespace

    from beatneat.application.plex_plays import PlexPlaysKeeper
    from beatneat.db.writer_lease import LeaseHolder
    from beatneat.ui.plex_plays_freshness import DesktopPlexPlays

    server_keeper = plex_plays_operations.keeper(service)
    local_keeper = PlexPlaysKeeper(service.paths.data_dir)
    other = SimpleNamespace(paths=service.paths, _settings=service._settings)
    monkeypatch.setattr(
        plex_plays_operations,
        "keeper",
        lambda use: server_keeper if use is service else local_keeper,
    )
    holder = LeaseHolder("automation API server", os.getpid(), "test-host:1:writer")
    monkeypatch.setattr(plex_plays_operations, "live_holder_record", lambda _path: holder)
    held = _Held(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/000 {TRACKS[0].title}.mp3"], plays=4)],
        history=[FakeHistory(1, 2, "1", 1_600_000_000)],
    )
    mapper = PlexPathMapper(str(tmp_path / "Music"), PLEX_ROOT)
    monkeypatch.setattr(
        plex_plays_operations,
        "plays_setup",
        lambda _service: PlexPlaysSetup("config-1", "7", held.client(), mapper),
    )
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        calls: list[str] = []

        def call(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append(operation)
            response = client.post(
                f"/v1/operations/{operation}", json={"arguments": arguments}, headers=HEADERS
            )
            assert response.status_code == 200, response.text
            return response.json()

        lease = SimpleNamespace(
            tool_server_holder=lambda: holder,
            connect_tool_server=lambda *, expected_holder: (
                SimpleNamespace(call=call) if expected_holder == holder else None
            ),
        )
        control = DesktopPlexPlays(
            SimpleNamespace(
                _automation_service_for_window=lambda: other, writer_lease_controller=lease
            )
        )
        assert service.invoke("plex.plays.read", {"again": True})["status"] == "started"
        try:
            assert held.entered.wait(SECONDS)
            refused = plex_plays_operations.pause(other)
            assert refused["status"] == "busy"
            assert "automation API server" in refused["message"]
            assert "plex.plays.pause" in refused["message"]
            assert control.status()["progress"]["again"]
            assert control.pause()["status"] == "pausing"
        finally:
            held.release.set()
            assert server_keeper.wait(SECONDS)
        assert control.status()["read_all_again"]["paused"]
        foreign = PlexPlaysKeeper(service.paths.data_dir).store
        assert foreign.claim("9876-test", 60)
        try:
            refused = control.cancel()
            assert refused["status"] == "busy"
            assert "process 9876" in refused["message"]
            assert "Use the controls in that program" in refused["message"]
            assert refused["plays"]["read_all_again"]["paused"]
        finally:
            foreign.release("9876-test")
        held.entered.clear()
        held.release.clear()
        try:
            assert control.continue_read()["status"] == "started"
            assert held.entered.wait(SECONDS)
            assert control.cancel()["status"] == "cancelling"
        finally:
            held.release.set()
            assert server_keeper.wait(SECONDS)
        assert control.status()["last_attempt"]["status"] == "cancelled"
        assert [name for name in calls if name != "plex.plays.status"] == [
            "plex.plays.pause",
            "plex.plays.continue",
            "plex.plays.cancel",
        ]


def test_the_catalog_names_cancel_as_a_control() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    cancel = catalog["plex.plays.cancel"]
    assert cancel.controls_server and not cancel.mutates_media and not cancel.uses_network
    assert "between pages" in cancel.summary and "Cancel" in cancel.summary
    assert "stop" not in cancel.summary.casefold().replace("stops", "")


@pytest.mark.allow_loopback  # the in-process MCP client's event loop only
def test_the_cancel_tool_is_not_read_only(service: AutomationService) -> None:  # noqa: F811
    server = create_mcp_server(service)

    async def tools() -> dict[str, Any]:
        async with Client(server) as client:
            return {tool.name: tool for tool in (await client.list_tools()).tools}

    found = asyncio.run(tools())
    annotations = found["plex_plays_cancel"].annotations
    assert annotations.read_only_hint is False and annotations.destructive_hint is False


@pytest.mark.allow_loopback
@pytest.mark.parametrize("interface", ["generic", "http", "mcp"])
def test_cancel_a_full_reread_on_every_interface(
    service: AutomationService,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interface: str,
) -> None:
    keeper = plex_plays_operations.keeper(service)
    assert service.invoke("plex.plays.read", {})["status"] == "started"
    assert keeper.wait(SECONDS)
    before = service.invoke("plex.plays.status", {})
    held = _Held(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/000 {TRACKS[0].title}.mp3"], plays=4)],
        history=[FakeHistory(1, 2, "1", 1_600_000_000)],
    )
    mapper = PlexPathMapper(str(tmp_path / "Music"), PLEX_ROOT)
    monkeypatch.setattr(
        plex_plays_operations,
        "plays_setup",
        lambda _service: PlexPlaysSetup("config-1", "7", held.client(), mapper),
    )

    def cancel() -> dict[str, Any]:
        if interface == "http":
            with TestClient(create_api_app(service, api_token=TOKEN)) as client:
                response = client.post("/v1/plex/plays/cancel", headers=HEADERS)
                assert response.status_code == 200
                return response.json()
        if interface == "mcp":
            return _mcp(create_mcp_server(service), "plex_plays_cancel")
        return service.invoke("plex.plays.cancel", {})

    idle = cancel()
    assert idle["status"] == "not_running" and idle["message"]
    assert idle["plays"]["read_key"] == before["read_key"]
    assert service.invoke("plex.plays.read", {"again": True})["status"] == "started"
    assert held.entered.wait(SECONDS)
    asked = cancel()
    assert asked["status"] == "cancelling" and asked["plays"]["reading"]
    held.release.set()
    assert keeper.wait(SECONDS)
    after = service.invoke("plex.plays.status", {})
    assert after["last_attempt"]["status"] == "cancelled"
    assert after["last_attempt"]["message"] == READ_ALL_AGAIN_CANCELLED
    # Nothing published: the plays already read stay.
    assert after["read_key"] == before["read_key"] and after["tracks"] == before["tracks"]
    last = after["read_all_again"]["last"]
    assert last["result"] == "cancelled" and last["message"] == READ_ALL_AGAIN_CANCELLED


@pytest.mark.allow_loopback
def test_pause_and_continue_use_the_same_read_across_interfaces(
    service: AutomationService,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keeper = plex_plays_operations.keeper(service)
    held = _Held(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/000 {TRACKS[0].title}.mp3"], plays=4)],
        history=[FakeHistory(1, 2, "1", 1_600_000_000)],
    )
    mapper = PlexPathMapper(str(tmp_path / "Music"), PLEX_ROOT)
    monkeypatch.setattr(
        plex_plays_operations,
        "plays_setup",
        lambda _service: PlexPlaysSetup("config-1", "7", held.client(), mapper),
    )
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        assert client.post("/v1/plex/plays/pause").status_code == 401
        assert client.post("/v1/plex/plays/continue").status_code == 401
        assert service.invoke("plex.plays.pause", {})["status"] == "not_running"
        assert service.invoke("plex.plays.read", {"again": True})["status"] == "started"
        try:
            assert held.entered.wait(SECONDS)
            paused = client.post("/v1/plex/plays/pause", headers=HEADERS)
            assert paused.status_code == 200
            assert paused.json()["status"] == "pausing"
            assert paused.json()["plays"]["read_all_again"]["paused"]
        finally:
            held.release.set()
            assert keeper.wait(SECONDS)
    answer = _mcp(create_mcp_server(service), "plex_plays_continue")
    assert answer["status"] == "started"
    assert keeper.wait(SECONDS)
    assert not service.invoke("plex.plays.status", {})["read_all_again"]["paused"]


# ---- the Library's Plex filter -------------------------------------------------------------------
def test_the_library_list_refuses_an_unreadable_plex_filter(
    service: AutomationService,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keeper = plex_plays_operations.keeper(service)
    assert service.invoke("plex.plays.read", {})["status"] == "started"
    assert keeper.wait(SECONDS)
    monkeypatch.setattr(
        "beatneat.automation.duplicate_plex_refresh.library_plex_source",
        lambda _settings, cache_dir: LibraryPlexSource(cache_dir, "config-1"),
    )
    listed = service.invoke("library.inventory.list", {"plex": "played"})
    assert listed["total"] == 2
    original = keeper.store.path.read_bytes()
    keeper.store.path.write_bytes(CORRUPT)
    try:
        with pytest.raises(ValueError, match="Plex's plays couldn't be read just now"):
            service.invoke("library.inventory.list", {"plex": "played"})
    finally:
        keeper.store.path.write_bytes(original)
    assert service.invoke("library.inventory.list", {"plex": "played"})["total"] == 2
