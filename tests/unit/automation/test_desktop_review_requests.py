"""Confirm and recover server-owned desktop requests using synthetic inputs."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from beatneat.automation import desktop_server
from beatneat.automation.desktop_server import (
    DesktopRequestNeverArrived,
    DesktopRunUnconfirmed,
    DesktopServer,
    DesktopServerDisconnected,
    DesktopServerRefused,
    DesktopServerUnavailable,
)


@pytest.mark.parametrize(
    "operation,status,detail,shown",
    [
        ("review.apply.bulk_preview", 400, "Moved.mp3 is gone.", True),
        (
            "review.apply.preview",
            409,
            {"error": "metadata_mutation_failed", "message": "Moved.mp3 changed.", "cause": "sql"},
            True,
        ),
        ("review.apply.preview", 409, {"message": "Moved.mp3 changed."}, True),
        ("review.apply.preview", 400, "Moved.mp3 <b>markup</b>", False),
        ("review.apply.preview", 400, "Moved.mp3\nInternal trace", False),
        ("review.apply.preview", 400, "Moved.mp3 " + "x" * 16384, False),
        ("review.apply.preview", 500, "Moved.mp3 is gone.", True),
        ("review.apply.execute", 400, "Moved.mp3 is gone.", True),
        ("review.apply.execute", 400, "M:/Music/Moved.mp3 is gone.", False),
    ],
)
def test_only_a_plain_refusal_reaches_the_window(
    monkeypatch: pytest.MonkeyPatch, operation: str, status: int, detail: object, shown: bool
) -> None:
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = status
    response.read.return_value = json.dumps({"detail": detail}).encode()
    monkeypatch.setattr(desktop_server, "_LoopbackConnection", lambda *args, **kw: connection)
    with pytest.raises(DesktopServerUnavailable) as refusal:
        desktop_server._local_exchange(
            ("127.0.0.1", 1),
            "",
            "POST",
            f"/v1/operations/{operation}",
            {},
            timeout=1,
            binding="synthetic",
        )
    assert ("Moved.mp3" in str(refusal.value)) is shown
    assert "sql" not in str(refusal.value)
    connection.close.assert_called_once()


@pytest.mark.parametrize("arrived", [True, False])
@pytest.mark.parametrize("response", [None, 500, 503, 599])
def test_lost_review_reply_checks_exact_identity_without_resubmitting(
    monkeypatch: pytest.MonkeyPatch, arrived: bool, response: int | None
) -> None:
    requests: list[tuple[str, str]] = []
    request_id: str | None = None
    client = object.__new__(DesktopServer)
    client._review_acquisition = 3
    monkeypatch.setattr(client, "_clock", lambda: 0, raising=False)
    monkeypatch.setattr(client, "_sleep", lambda _seconds: None, raising=False)

    def request(method: str, path: str, body: Any = None) -> dict[str, str]:
        nonlocal request_id
        requests.append((method, path))
        if method == "POST":
            assert body["writer_acquisition"] == 3
            request_id = path.rsplit("/", 1)[1]
            assert len(request_id) == 32
            if response is not None:
                raise DesktopServerRefused("Server error after submission", status=response)
            raise DesktopServerDisconnected("Synthetic reply loss")
        assert path == f"/v1/desktop/review/requests/{request_id}"
        if not arrived:
            return {"request_state": "never_arrived"}
        return {"request_state": "started", "run_id": str(request_id), "status": "running"}

    monkeypatch.setattr(client, "_request", request)

    def submit():
        return client._submit_review_request("review.undo", {}, lambda *_args: None, lambda: True)

    if arrived:
        assert submit()["run_id"] == request_id
    else:
        with pytest.raises(ValueError, match="never arrived"):
            submit()
    assert [method for method, _path in requests] == ["POST", "GET"]


def test_review_client_does_not_query_after_an_explicit_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = object.__new__(DesktopServer)
    client._review_acquisition = 3

    def refuse(method: str, *_args: Any) -> None:
        assert method == "POST"
        raise DesktopServerRefused("Refused", status=403)

    monkeypatch.setattr(client, "_request", refuse)
    with pytest.raises(DesktopServerRefused, match="Refused"):
        client._submit_review_request("review.undo", {}, lambda *_args: None, lambda: True)


def test_an_older_server_explains_that_review_requires_an_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = object.__new__(DesktopServer)
    client._review_acquisition = None

    def refuse(*_args: Any) -> None:
        pytest.fail("An old server should be refused before submitting a write.")

    monkeypatch.setattr(client, "_request", refuse)
    with pytest.raises(ValueError, match="Update the background server"):
        client._submit_review_request("review.undo", {}, lambda *_args: None, lambda: True)


def test_review_request_lookup_reattaches_read_only_to_the_replacement_writer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    database = tmp_path / "synthetic.sqlite3"
    previous, current, settings = object(), object(), object()
    client = object.__new__(DesktopServer)
    client._database, client._holder, client._review_settings = database, previous, settings
    identified = "3" * 32

    def disconnected(*_args: Any) -> dict[str, Any]:
        raise DesktopServerUnavailable("The writer changed.")

    def restart(found_db: Path, holder: Any, config: Any, *, status_only: bool) -> DesktopServer:
        assert found_db == database and holder is current
        assert config is settings and status_only
        replacement = object.__new__(DesktopServer)

        def query(method: str, path: str) -> dict[str, str]:
            assert method == "GET"
            assert path == f"/v1/desktop/review/requests/{identified}"
            return {"request_state": "started", "run_id": identified, "status": "interrupted"}

        monkeypatch.setattr(replacement, "_request", query)
        return replacement

    monkeypatch.setattr(client, "_request", disconnected)
    monkeypatch.setattr(client, "connect", restart)
    monkeypatch.setattr(desktop_server, "live_holder_record", lambda found_db: current)
    assert client._review_request_status(identified)["status"] == "interrupted"


@pytest.mark.parametrize("server", ["without the route", "without a bound writer"])
def test_a_tool_never_falls_back_to_a_request_without_a_name(
    monkeypatch: pytest.MonkeyPatch, server: str
) -> None:
    """0.9.10: a server that can't keep the name is refused, and the request is not sent as a
    plain run, whose lost answer could be mistaken for another window's."""

    client = object.__new__(DesktopServer)
    client._review_acquisition = 3 if server == "without the route" else None
    sent: list[str] = []

    def refuse(method: str, path: str, *_args: Any) -> None:
        sent.append(f"{method} {path}")
        raise DesktopServerRefused("Not found", status=404)

    monkeypatch.setattr(client, "_request", refuse)
    name = "ab" * 16
    with pytest.raises(ValueError, match="Update the background server to use this tool"):
        client.run_operation(
            "audio.repair_files.execute",
            {},
            progress=lambda *_args: None,
            control=lambda: None,
            reconnect_while=lambda: True,
            identified_review=True,
            request_id=name,
        )
    route = f"POST /v1/desktop/review/requests/{name}"
    assert sent == ([route] if server == "without the route" else [])


@pytest.mark.parametrize("state", ["never_arrived", "started", "something else"])
def test_a_lost_tool_request_is_looked_for_by_its_own_name(
    monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    client = object.__new__(DesktopServer)
    client._review_acquisition = 3
    monkeypatch.setattr(client, "_clock", lambda: 0, raising=False)
    monkeypatch.setattr(client, "_sleep", lambda _seconds: None, raising=False)
    name, asked = "cd" * 16, []

    def request(method: str, path: str, *_body: Any) -> dict[str, str]:
        asked.append(path)
        if method == "POST":
            raise DesktopServerDisconnected("Synthetic reply loss")
        return {"request_state": state, "run_id": name}

    monkeypatch.setattr(client, "_request", request)

    def submit() -> dict[str, Any]:
        return client._submit_review_request(
            "audio.repair_files.execute", {}, lambda *_args: None, lambda: True, name
        )

    if state == "started":
        assert submit()["run_id"] == name
    else:
        # Only the server's own word that it never came is a refusal; anything else is unknown.
        known = state == "never_arrived"
        with pytest.raises(DesktopRequestNeverArrived if known else DesktopRunUnconfirmed):
            submit()
    assert asked == [f"/v1/desktop/review/requests/{name}"] * 2
