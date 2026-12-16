"""A desktop and its writer must agree before either starts a change."""

from __future__ import annotations

import json
import logging
import os
import socket
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from beatneat import __version__
from beatneat.automation import desktop_server as transport
from beatneat.automation.activity import ActivityRegistry
from beatneat.automation.api import create_api_app
from beatneat.automation.desktop_versions import COMPATIBLE_READS
from beatneat.automation.service import capability_effects
from beatneat.db.writer_lease import LeaseHolder

_ACCESS = "synthetic-access-for-desktop-tests"
_ENDPOINT = ("127.0.0.1", 1)
_HOLDER = LeaseHolder(transport.API_SERVER_KIND, os.getpid(), f"{socket.gethostname()}:1:fixture")
_VERSION_HEADER = "X-BeatNeat-Desktop-Version"
_BINDING = transport.writer_binding(_HOLDER.holder)
_AUTH = {"Authorization": f"Bearer {_ACCESS}"}
_BOUND = {**_AUTH, transport.DESKTOP_WRITER_HEADER: _BINDING}


@pytest.mark.allow_loopback
def test_writer_aliases_cannot_downgrade_a_bound_write_to_public_access() -> None:
    service = _Service()
    app = create_api_app(service, api_token=_ACCESS)  # type: ignore[arg-type]
    old = "X-MP3-Cleaner-Desktop-Writer"
    new = "X-BeatNeat-Desktop-Writer"
    change = "/v1/operations/review.approve"
    current = {**_AUTH, _VERSION_HEADER: __version__}
    with TestClient(app) as client:
        for headers in (
            {**_AUTH, new: _BINDING},
            {**_AUTH, old: _BINDING},
            {**current, new: _BINDING, old: "wrong"},
            {**current, new: "wrong", old: _BINDING},
            [*current.items(), (new, _BINDING), (new, _BINDING)],
            [*current.items(), (old, _BINDING), (old, _BINDING)],
        ):
            assert client.post(change, headers=headers, json={}).status_code == 409
        assert not service.calls
        for identity in ({old: _BINDING}, {new: _BINDING}, {old: _BINDING, new: _BINDING}):
            result = client.post(change, headers={**current, **identity}, json={})
            assert result.status_code == 200
        assert service.calls == ["review.approve"] * 3


def test_compatible_queries_stay_read_only() -> None:
    effects = capability_effects()
    assert all(effects.get(operation) == "read-only" for operation in COMPATIBLE_READS)


class _Service:
    def __init__(self) -> None:
        self.writer_lease = SimpleNamespace(held=True, kind=_HOLDER.kind, holder=_HOLDER.holder)
        self.activity = ActivityRegistry(effects=capability_effects())
        self.calls: list[str] = []

    def system_activity(self) -> dict[str, Any]:
        return {"ready": {"writes": True}, "process": {"pid": _HOLDER.process_id}}

    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(operation)
        return {"called": operation}

    def submit_operation_run(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        self.calls.append("submit")
        return {"run_id": "synthetic"}


@pytest.mark.allow_loopback
def test_old_desktop_writes_never_reach_dispatch_or_create_runs() -> None:
    service = _Service()
    app = create_api_app(service, api_token=_ACCESS)  # type: ignore[arg-type]
    logger = logging.getLogger("beatneat.automation.api")
    with TestClient(app) as client, patch.object(logger, "warning") as warning:
        status = client.get("/v1/status/busy", headers=_BOUND).json()
        assert status.get("application_version") == __version__
        assert status["desktop_writer_binding"] == _BINDING
        for path, body in (
            ("/v1/operations/review.approve", {"arguments": {}}),
            ("/v1/operations/runs/submit", {"operation": "settings.get", "arguments": {}}),
            ("/v1/operations/runs/abc/resume", {}),
            ("/v1/operations/runs/abc/cancel", {}),
            ("/v1/operations/operations.runs.submit", {"arguments": {"operation": "settings.get"}}),
            ("/v1/review-browser/launch", {"desktop_apply": True}),
            ("/v1/review-browser/apply/verification", {}),
            ("/v1/operations/library.export", {}),
            ("/v1/operations/maintenance.database.backup", {}),
            ("/v1/operations/unknown", {}),
        ):
            response = client.post(path, json=body, headers=_BOUND)
            assert response.status_code == 409, path
            detail = response.json()["detail"]
            assert detail["error"] == "desktop_version_mismatch"
            assert "desktop is too old" in detail["message"]
            assert "together" in detail["message"]
        response = client.patch("/v1/settings", json={"changes": {}}, headers=_BOUND)
        assert response.status_code == 409
        warning.assert_called_once_with(detail["message"])
        assert service.activity.snapshot()["completed_since_start"] == 0
        assert not service.calls


@pytest.mark.allow_loopback
def test_version_check_preserves_reads_authentication_binding_and_public_access() -> None:
    service = _Service()
    app = create_api_app(service, api_token=_ACCESS)  # type: ignore[arg-type]
    with TestClient(app) as client:
        change = "/v1/operations/review.approve"
        untrusted = {_VERSION_HEADER: __version__, transport.DESKTOP_WRITER_HEADER: _BINDING}
        assert client.post(change, headers=untrusted, json={}).status_code == 401
        stale = {**_BOUND, transport.DESKTOP_WRITER_HEADER: "wrong"}
        refusal = client.post(change, headers=stale, json={})
        assert refusal.json()["detail"]["error"] == "desktop_writer_changed"
        assert client.get("/v1/status/busy", headers=stale).status_code == 409
        for version in ("0.1.0", "999.0.0", "", "untrusted text"):
            headers = {**_BOUND, _VERSION_HEADER: version}
            refused = client.post(change, headers=headers, json={})
            assert refused.status_code == 409
            assert "untrusted" not in refused.text
            assert _ACCESS not in refused.text
        duplicates = [*_BOUND.items(), (_VERSION_HEADER, __version__), (_VERSION_HEADER, "old")]
        assert client.post(change, headers=duplicates, json={}).status_code == 409
        assert not service.calls
        for read in (
            "settings.get",
            "library.inventory.list",
            "history.list",
            "operations.runs.get",
        ):
            result = client.post(f"/v1/operations/{read}", headers=_BOUND, json={})
            assert result.json() == {"called": read}
        current = {**_BOUND, _VERSION_HEADER: __version__}
        for headers in (_AUTH, current):
            assert client.post(change, headers=headers, json={}).status_code == 200
        assert service.calls[-2:] == ["review.approve"] * 2


def test_new_desktop_stops_changes_before_contacting_an_old_server() -> None:
    publication = transport.PublishedServer(os.getpid(), _ENDPOINT, _ACCESS)
    called: list[str] = []

    def exchange(self: object, method: str, path: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        called.append(path)
        if path == "/v1/status/busy":
            return {
                "desktop_writer_binding": _BINDING,
                "process": {"pid": os.getpid()},
                "ready": {"writes": True},
            }
        return {"called": path}

    with (
        patch.object(transport, "live_holder_record", return_value=_HOLDER),
        patch.object(transport, "read_publication", return_value=publication),
        patch.object(transport.DesktopServer, "_exchange", exchange),
    ):
        server = transport.DesktopServer.connect(Path("synthetic.sqlite"), _HOLDER, object())  # type: ignore[arg-type]
        assert server.call("settings.get", {})["called"] == "/v1/operations/settings.get"
        assert server.get("abc")["called"].startswith("/v1/operations/runs/abc?")
        for action in (
            lambda: server.call("review.approve", {}),
            lambda: server.call("maintenance.database.backup", {}),
            lambda: server.submit("settings.get", {}),
            lambda: server.resume("abc", {}),
            lambda: server.control("abc", "pause"),
            lambda: server._request("POST", "/v1/review-browser/launch", {"desktop_apply": True}),
        ):
            with pytest.raises(
                transport.DesktopServerUnavailable, match=r"server is too old.*together"
            ):
                action()
        assert len(called) == 3


def _refusal(detail: object, status: int = 409) -> str:
    stream = BytesIO(json.dumps({"detail": detail}).encode())
    response = SimpleNamespace(status=status, read=stream.read)
    with patch.object(transport, "_LoopbackConnection") as connection:
        connection.return_value.getresponse.return_value = response
        with pytest.raises(transport.DesktopServerUnavailable) as refused:
            transport._local_exchange(
                _ENDPOINT, _ACCESS, "POST", "/v1/operations/test", {}, timeout=1.0, binding=_BINDING
            )
        headers = connection.return_value.request.call_args.kwargs["headers"]
        assert headers[transport.DESKTOP_WRITER_HEADER] == _BINDING
        assert headers[_VERSION_HEADER] == __version__
        assert stream.tell() <= 16385
    assert not isinstance(refused.value, transport.DesktopServerDisconnected)
    return str(refused.value)


def test_only_the_bounded_plain_refusal_is_shown() -> None:
    sentence = "The preview changed. Check the song and try again."
    assert _refusal({"error": "review_changed", "message": sentence, "extra": _ACCESS}) == sentence
    assert _refusal(sentence, 400) == sentence
    assert _refusal({"message": sentence}, 503) == sentence
    for unsafe in (
        _ACCESS,
        "Bearer synthetic-value",
        "password=visible",
        "private key: value",
        "<img src='file:///unsafe'>",
        "https://example.invalid",
        "C:\\Private\\file",
        "first\nsecond",
        "bad\u202eorder",
        "long " * 4000,
        ["Invalid body"],
    ):
        assert "Refresh the current preview" in _refusal({"message": unsafe})
    assert _ACCESS not in _refusal(_ACCESS, 403)


def test_a_run_refusal_uses_the_same_plain_text_rules() -> None:
    client = transport.DesktopServer(Path("synthetic.sqlite"), _HOLDER, _ENDPOINT, _ACCESS)
    document = {"run_id": "fixture", "status": "refused", "error": {"error": "refused"}}
    sentence = "The preview changed. Check the song and try again."
    with patch.object(client, "submit", return_value=document):
        for message in (sentence, "<b>Unsafe</b>", _ACCESS, "bad\ntext", ["first"]):
            document["error"] = {"error": "refused", "message": message}
            with pytest.raises(ValueError) as refused:
                client.run_operation("review.approve", {}, progress=lambda *_: None)
            if message == sentence:
                assert str(refused.value) == sentence
            else:
                assert "nothing changed" in str(refused.value)
        document.update(status="failed", progress={"events": 1})
        document["error"] = {"error": "refused", "message": _ACCESS}
        with pytest.raises(
            transport.DesktopServerUnavailable, match="ended with status failed"
        ) as failed:
            client.run_operation("review.approve", {}, progress=lambda *_: None)
        assert _ACCESS not in str(failed.value)


def test_a_waiting_server_must_match_before_the_desktop_releases_writing() -> None:
    from unittest.mock import Mock

    from beatneat.ui.writer_handover import WaitingServerFound, hand_writing_to_server

    publication = transport.PublishedServer(os.getpid(), _ENDPOINT, _ACCESS)
    client = transport.WaitingServer(publication)
    waiting = WaitingServerFound(client.pid, client.url, client)
    writer = Mock()
    writer.observe_holder.return_value = None
    writer.take_back.return_value = True
    status = {"process": {"pid": client.pid}, "writer": {"state": "read_only"}}
    with patch.object(client, "_exchange", return_value=status) as exchange:
        result = hand_writing_to_server(writer, waiting, timeout_seconds=0)
        writer.release_for_handover.assert_not_called()
        writer.end_handover.assert_called_once()
        assert result.result == "not_started"
        assert "server is too old" in result.message
        assert "together" in result.message
        with pytest.raises(transport.DesktopServerUnavailable, match="server is too old"):
            client.take_writing()
        assert all(call.args[0] == "GET" for call in exchange.call_args_list)
