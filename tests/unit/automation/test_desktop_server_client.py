from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from beatneat import __version__
from beatneat.automation.access import CONNECTION_SCHEMA, publish_secret_file
from beatneat.automation.api import create_api_app
from beatneat.automation.desktop_server import (
    DESKTOP_WRITER_HEADER,
    DesktopServer,
    DesktopServerUnavailable,
    writer_binding,
)
from beatneat.config import UserSettings
from beatneat.db.writer_lease import LeaseHolder

_FAKE_ACCESS = "synthetic-test-access"


def _publish(folder: Path, holder: LeaseHolder, url: str) -> UserSettings:
    token = folder / "access.txt"
    publish_secret_file(token, _FAKE_ACCESS)
    publish_secret_file(
        folder / "automation-api.json",
        json.dumps(
            {
                "schema": CONNECTION_SCHEMA,
                "url": url,
                "pid": holder.process_id,
                "token_file": str(token),
            }
        ),
    )
    return UserSettings(
        automation_token_file=str(token),
        automation_token_file_enabled=True,
        automation_playback_token_enabled=False,
    )


def _local_holder() -> LeaseHolder:
    return LeaseHolder("automation API server", os.getpid(), f"{socket.gethostname()}:1:fixture")


@pytest.mark.parametrize(
    "url",
    [
        "http://example.invalid:45891",
        "http://127.0.0.1:45891@192.0.2.1:45891",
        "http://127.0.0.1:45891?unexpected=route",
        "http://127.0.0.1:45891/other/service",
    ],
)
def test_publication_only_accepts_the_local_api_origin(tmp_path, monkeypatch, url):
    holder = _local_holder()
    settings = _publish(tmp_path, holder, url)
    monkeypatch.setattr(
        "beatneat.automation.desktop_server.live_holder_record", lambda _database: holder
    )
    monkeypatch.setattr(
        "beatneat.automation.desktop_server.read_token_file",
        lambda _path: pytest.fail("Invalid publication must be refused before reading the token"),
    )
    with pytest.raises(DesktopServerUnavailable) as unavailable:
        DesktopServer.connect(tmp_path / "inventory.sqlite", holder, settings)
    assert "Take over writing" not in str(unavailable.value)
    assert "full API access" in str(unavailable.value)


def test_holder_handoff_prevents_request_after_connection(tmp_path, monkeypatch):
    holder = _local_holder()
    current = holder
    settings = _publish(tmp_path, holder, "http://127.0.0.1:45891")
    monkeypatch.setattr(
        "beatneat.automation.desktop_server.live_holder_record", lambda _database: current
    )
    calls: list[str] = []

    # 0.8.62: a request carries its own timeout (a close's Pause waits at most 3 s).
    def exchange(self, _method, path, _body=None, *, timeout=None):
        calls.append(path)
        return {
            "application_version": __version__,
            "desktop_writer_binding": writer_binding(holder.holder),
            "process": {"pid": holder.process_id},
            "ready": {"writes": True},
        }

    monkeypatch.setattr(DesktopServer, "_exchange", exchange)
    client = DesktopServer.connect(tmp_path / "inventory.sqlite", holder, settings)
    client.call("plex.sync.preview", {})
    current = LeaseHolder(holder.kind, holder.process_id, holder.holder + "-new")
    with pytest.raises(DesktopServerUnavailable):
        client.call("plex.sync.preview", {})
    assert calls == ["/v1/status/busy", "/v1/operations/plex.sync.preview"]


@pytest.mark.parametrize(
    ("message", "kind"),
    [
        ("The file has changed since Apply.", "transaction"),
        ("The backup no longer matches the verified original.", "transaction"),
        ("This confirmation was already used.", "refused"),
        ("Internal diagnostic", "unexpected"),
    ],
)
def test_failed_review_undo_shows_the_saved_refusal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, message: str, kind: str
) -> None:
    from beatneat.application.metadata_mutation import MetadataMutationError
    from beatneat.automation.runs import error_document

    client = DesktopServer(tmp_path / "test.sqlite", _local_holder(), ("127.0.0.1", 9), "")
    client._review_acquisition = 3
    error = {
        "transaction": MetadataMutationError,
        "refused": ValueError,
        "unexpected": RuntimeError,
    }

    def refused(method: str, path: str, _body: Any) -> dict[str, Any]:
        assert method == "POST"
        return {
            "run_id": path.rsplit("/", 1)[1],
            "status": "failed",
            "error": error_document(error[kind](message)),
        }

    monkeypatch.setattr(client, "_request", refused)
    with pytest.raises(DesktopServerUnavailable) as caught:
        client.run_operation("review.undo", {}, progress=lambda *_: None, identified_review=True)
    if kind == "unexpected":
        assert message not in str(caught.value)
    else:
        assert str(caught.value) == message


@pytest.mark.allow_loopback
def test_authenticated_header_rejects_changed_lease_before_dispatch():
    holder = _local_holder()

    class Service:
        writer_lease = SimpleNamespace(held=True, kind=holder.kind, holder=holder.holder)

        def system_activity(self) -> dict[str, Any]:
            return {"ready": {"writes": True}}

        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            return {"called": operation, "arguments": arguments}

    service = Service()
    client = TestClient(create_api_app(service, api_token=_FAKE_ACCESS))  # type: ignore[arg-type]
    headers = {
        "Authorization": f"Bearer {_FAKE_ACCESS}",
        DESKTOP_WRITER_HEADER: writer_binding(holder.holder),
    }
    status = client.get("/v1/status/busy", headers=headers)
    assert status.json()["desktop_writer_binding"] == writer_binding(holder.holder)
    service.writer_lease.holder += "-new"
    response = client.post("/v1/operations/plex.sync.preview", headers=headers, json={})
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "desktop_writer_changed"
    assert "fixture" not in response.text


@pytest.mark.parametrize(
    "operation", ["plex.sync.preview", "plex.folder_sync.preview", "plex.folder_sync.execute"]
)
def test_plex_sync_routes_advance_progress_from_a_server_run(operation):
    from beatneat.automation.runs import spec_of

    spec = spec_of(operation)
    assert spec.hooks == "plex_sync"
    assert spec.stop == "between_items"
    if operation.endswith(".execute"):
        assert spec.preview == "plex.folder_sync.preview"


@pytest.mark.allow_loopback
def test_the_local_exchange_connects_to_the_loopback_address_without_a_name_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0.8.64: a Tools conversion's connect waited in the system's name lookup (``getaddrinfo``,
    which no timeout bounds) for 127.0.0.1 for more than ten minutes in a Qt test lane; the
    local server's address is connected to directly."""

    import http.server
    import threading

    from beatneat.automation import desktop_server

    seen: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.headers.get("Authorization", ""))
            body = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: Any) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()

    def no_lookup(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the local exchange asked for a name lookup")

    monkeypatch.setattr(socket, "getaddrinfo", no_lookup)
    try:
        document = desktop_server._local_exchange(
            server.server_address[:2],
            _FAKE_ACCESS,
            "GET",
            "/health",
            None,
            timeout=10.0,
            binding=None,
        )
    finally:
        server.shutdown()
        server.server_close()
        serving.join(timeout=10)
    assert document == {"ok": True}
    assert seen == [f"Bearer {_FAKE_ACCESS}"]
