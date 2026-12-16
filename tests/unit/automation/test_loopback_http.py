"""A TCP simultaneous open can connect an ephemeral client to its own address."""

from __future__ import annotations

import http.client
import io
import json
import socket
from pathlib import Path
from typing import Any

import pytest

from beatneat.automation import desktop_server, playback_bridge
from beatneat.automation.bridge_export import standalone_source
from beatneat.automation.drain_client import DrainClient, DrainClientError, DrainTarget
from beatneat.installer.steps import health

_ADDRESS = ("127.0.0.1", 51000)
_URL = "http://127.0.0.1:51000"


class _Echo:
    sent = False
    closed = False

    def connect(self, address: tuple[str, int]) -> None:
        assert address == _ADDRESS

    def settimeout(self, timeout: float) -> None:
        pass

    def setsockopt(self, *args: Any) -> None:
        pass

    def getsockname(self) -> tuple[str, int]:
        return _ADDRESS

    def getpeername(self) -> tuple[str, int]:
        return _ADDRESS

    def sendall(self, data: bytes) -> None:
        self.sent = True

    def makefile(self, mode: str) -> io.BytesIO:
        return io.BytesIO(b"GET /v1/status/busy HTTP/1.1\r\n")

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def echo(monkeypatch: pytest.MonkeyPatch) -> _Echo:
    sock = _Echo()
    monkeypatch.setattr(socket, "socket", lambda *args: sock)
    monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: sock)
    return sock


def test_desktop_rejects_its_own_socket_before_sending(echo: _Echo) -> None:
    with pytest.raises(desktop_server.DesktopServerDisconnected):
        desktop_server._local_exchange(
            _ADDRESS, "synthetic", "GET", "/v1/status/busy", None, timeout=1, binding=None
        )
    assert echo.closed and not echo.sent


def test_setup_cannot_see_itself_as_a_live_server(echo: _Echo) -> None:
    assert health(_URL) is None
    assert echo.closed and not echo.sent


def test_a_self_connection_does_not_prove_the_server_has_exited(echo: _Echo) -> None:
    client = DrainClient(DrainTarget(_URL, "synthetic", "argument"))
    with pytest.raises(DrainClientError):
        client.wait(exit_when_drained=True, wait_seconds=0)
    assert echo.closed and not echo.sent


def test_an_unverifiable_peer_does_not_prove_the_server_has_exited(
    echo: _Echo, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unknown() -> tuple[str, int]:
        raise OSError("private failure")

    monkeypatch.setattr(echo, "getpeername", unknown)
    client = DrainClient(DrainTarget(_URL, "synthetic", "argument"))
    with pytest.raises(DrainClientError) as failure:
        client.wait(exit_when_drained=True, wait_seconds=0)
    assert echo.closed and not echo.sent
    assert "private failure" not in str(failure.value)


def test_a_disconnect_during_exit_still_waits_for_the_known_process() -> None:
    replies = iter([io.BytesIO(b'{"process":{"pid":42}}'), None])

    def disconnect(*args: Any, **kwargs: Any) -> io.BytesIO:
        response = next(replies)
        if response is None:
            raise http.client.RemoteDisconnected("server exited")
        return response

    checked: list[int] = []

    def process_exists(pid: int) -> bool:
        checked.append(pid)
        return False

    client = DrainClient(
        DrainTarget(_URL, "synthetic", "argument"),
        opener=disconnect,
        sleep=lambda _: None,
        process_exists=process_exists,
    )
    assert client.wait(exit_when_drained=True, wait_seconds=5) == "exited"
    assert checked == [42]


def test_a_malformed_status_line_is_not_a_successful_drain() -> None:
    def malformed(*args: Any, **kwargs: Any) -> None:
        raise http.client.BadStatusLine("private response")

    client = DrainClient(DrainTarget(_URL, "synthetic", "argument"), opener=malformed)
    with pytest.raises(DrainClientError) as failure:
        client.wait(exit_when_drained=False, wait_seconds=0)
    assert "private response" not in str(failure.value)


@pytest.mark.parametrize("exported", [False, True])
def test_the_playback_bridge_refuses_itself_before_sending(
    echo: _Echo, tmp_path: Path, exported: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    namespace = vars(playback_bridge)
    if exported:
        namespace = {"__name__": "isolated_bridge"}
        exec(standalone_source(), namespace)  # nosec B102 - the packaged code
    client = namespace["PlaybackApiClient"](
        url=_URL, connection_file=tmp_path / "empty", retry_seconds=0
    )
    monkeypatch.setattr(client, "_token", lambda path: "synthetic")
    reply = namespace["handle_message"](
        client, {"id": 1, "method": "tools/call", "params": {"name": "beatneat_readiness"}}
    )
    assert reply["result"]["isError"]
    assert echo.closed and not echo.sent


def test_the_bridge_does_not_repeat_a_post_after_a_malformed_status_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def malformed(*args: Any, **kwargs: Any) -> None:
        raise http.client.BadStatusLine("private response")

    client = playback_bridge.PlaybackApiClient(
        url=_URL, connection_file=tmp_path / "empty", opener=malformed, retry_seconds=1
    )
    monkeypatch.setattr(client, "_token", lambda path: "synthetic")
    response = playback_bridge.handle_message(
        client, {"id": 1, "method": "tools/call", "params": {"name": "library_play_stop"}}
    )
    assert response and response["result"]["isError"] and client.attempts == 1
    assert "private response" not in json.dumps(response)
