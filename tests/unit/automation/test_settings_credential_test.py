"""Credential operation parity using a temporary database and synthetic provider only."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application import credential_test
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.providers import outgoing
from beatneat.providers.http import HttpResponse

# The Windows asyncio event loop uses a temporary loopback socket pair.
pytestmark = pytest.mark.allow_loopback

_TOKEN = "synthetic-automation-token"
_KEY = "synthetic-provider-credential"


@pytest.mark.parametrize("provider", ["discogs", "acoustid", "acoustid_user"])
def test_saved_credential_result_matches_across_http_mcp_and_cli(
    tmp_path, monkeypatch, capsys, caplog, provider, packaged_acoustid
):
    if provider != "discogs":
        packaged_acoustid.write_bytes(b"A1b2C3d4E5")
    paths = AppPaths.from_base(tmp_path / "credential-test")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))
    monkeypatch.setattr(credential_test, "_RETRY_AT", {})
    requests = []

    class FakeStore:
        def resolve(self, reference):
            assert (
                reference
                == {
                    "discogs": "keyring:test/discogs",
                    "acoustid_user": "keyring:beatneat/acoustid-user",
                }[provider]
            )
            return _KEY

    class FakeTransport:
        def __init__(self, **_options):
            pass

        def send(self, request):
            requests.append(request)
            body = {"username": _KEY}
            if provider != "discogs":
                assert request.headers["Acoustid-App-Key"] == "A1b2C3d4E5"
                body = {
                    "status": "ok",
                    "key": {"state": "approved"},
                    "submissions": [],
                    "echo": "A1b2C3d4E5",
                }
            return HttpResponse(200, {}, json.dumps(body).encode())

    monkeypatch.setattr(credential_test, "SecureCredentialResolver", FakeStore)
    monkeypatch.setattr(outgoing, "UrllibTransport", FakeTransport)
    arguments = {"provider": provider}
    service = AutomationService.open(paths)
    try:
        service.update_settings(
            {"online_lookup_enabled": True, "discogs_credential_ref": "keyring:test/discogs"}
        )
        app = create_api_app(service, api_token=_TOKEN)
        headers = {"Authorization": f"Bearer {_TOKEN}"}
        with TestClient(app) as client:
            assert client.post("/v1/settings/credentials/test", json=arguments).status_code == 401
            assert not requests
            invalid = client.post(
                "/v1/settings/credentials/test", headers=headers, json={"provider": _KEY}
            )
            assert invalid.status_code == 422
            assert _KEY not in invalid.text
            generic = "/v1/operations/settings.credentials.test"
            invalid = client.post(generic, headers=headers, json={"arguments": {"provider": _KEY}})
            assert invalid.status_code == 400
            assert _KEY not in invalid.text
            invalid = client.post(generic, headers=headers, json={"arguments": _KEY})
            assert invalid.status_code == 422
            assert _KEY not in invalid.text
            assert not requests
            response = client.post(
                "/v1/settings/credentials/test",
                json=arguments,
                headers=headers,
            )
            assert response.status_code == 200
            http = response.json()

        async def mcp_result():
            async with Client(create_mcp_server(service)) as client:
                malformed = await client.call_tool("settings_credentials_test", {"provider": _KEY})
                assert malformed.is_error
                assert _KEY not in malformed.model_dump_json()
                for invalid in (_KEY, {"provider": _KEY}):
                    malformed = await client.call_tool(
                        "operation_call",
                        {"operation": "settings.credentials.test", "arguments": invalid},
                    )
                    assert malformed.is_error
                    assert _KEY not in malformed.model_dump_json()
                reply = await client.call_tool("settings_credentials_test", arguments)
                assert not reply.is_error
                return reply.structured_content

        assert asyncio.run(mcp_result()) == http
    finally:
        service.close()

    command = ["automation", "call", "settings.credentials.test", "--input"]
    assert main([*command, json.dumps({"provider": _KEY})]) == 2
    assert _KEY not in repr(capsys.readouterr())
    assert main([*command, json.dumps(arguments)]) == 0
    cli = capsys.readouterr()
    assert json.loads(cli.out) == http
    assert http["status"] == "ok"
    assert len(requests) == 3
    assert _KEY not in repr((http, cli, caplog.text))
    assert "A1b2C3d4E5" not in repr((requests, http, cli, caplog.text))
