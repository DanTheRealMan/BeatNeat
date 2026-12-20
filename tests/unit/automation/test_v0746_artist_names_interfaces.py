"""0.7.46: every artist-name operation is reachable through the API, MCP and CLI facades."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

_METHODS = (
    "audit_artist_names",
    "artist_name_overrides",
    "set_artist_name_override",
    "remove_artist_name_override",
    "artist_name_authority",
    "preview_artist_name_unify",
    "execute_artist_name_unify",
    "undo_artist_name_unify",
    "artist_name_journal",
)
OPERATION = "a" * 32


def _mock_service() -> Mock:
    service = Mock(spec=AutomationService)
    for name in _METHODS:
        getattr(service, name).return_value = {"method": name}
    return service


def test_api_routes_delegate_to_the_shared_facade() -> None:
    service = _mock_service()
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    identities = {"identity_ids": ["k:eagles"]}
    with TestClient(app) as client:
        assert client.post("/v1/library/artist-names/audit", json={}).status_code == 401
        calls = (
            ("post", "/v1/library/artist-names/audit", {"classes": ["auto"], "limit": 50}),
            ("get", "/v1/library/artist-names/overrides", None),
            ("post", "/v1/library/artist-names/overrides", {"canonical": "Eagles"}),
            ("post", "/v1/library/artist-names/overrides/remove", {"identity_id": "k:eagles"}),
            ("post", "/v1/library/artist-names/authority", {"limit": 10}),
            ("post", "/v1/library/artist-names/unify/preview", identities),
            (
                "post",
                "/v1/library/artist-names/unify/execute",
                {**identities, "confirmation_id": "c"},
            ),
            ("post", "/v1/library/artist-names/unify/undo", {"operation_id": OPERATION}),
            ("post", "/v1/library/artist-names/journal", {"kinds": ["unify"]}),
        )
        for method, route, body in calls:
            response = (
                client.get(route, headers=headers)
                if method == "get"
                else client.post(route, json=body, headers=headers)
            )
            assert response.status_code == 200, (route, response.text)
        missing = client.post(
            "/v1/library/artist-names/unify/execute", json=identities, headers=headers
        )
        too_many = client.post(
            "/v1/library/artist-names/unify/preview",
            json={"paths": [f"M:/{index}.mp3" for index in range(257)]},
            headers=headers,
        )
        bad_class = client.post(
            "/v1/library/artist-names/audit", json={"classes": ["merged"]}, headers=headers
        )
        bad_unify_class = client.post(
            "/v1/library/artist-names/unify/preview",
            json={**identities, "classes": ["keep_separate"]},
            headers=headers,
        )
        schema = client.get("/openapi.json").json()
    assert missing.status_code == 400
    assert {too_many.status_code, bad_class.status_code, bad_unify_class.status_code} == {422}
    assert "/v1/library/artist-names/unify/execute" in schema["paths"]
    service.audit_artist_names.assert_called_once_with(
        classes=["auto"],
        query=None,
        identity_ids=None,
        limit=50,
        offset=0,
        report=False,
        refresh=False,
    )
    service.set_artist_name_override.assert_called_once_with("Eagles", identity_id=None, note=None)
    service.remove_artist_name_override.assert_called_once_with("k:eagles")
    service.preview_artist_name_unify.assert_called_once_with(
        paths=None,
        identity_ids=["k:eagles"],
        classes=None,
        synchronize_plex=True,
        merge_plex_artists=True,
        merge_album_splits=True,
    )
    service.execute_artist_name_unify.assert_called_once_with(
        confirmation_id="c",
        paths=None,
        identity_ids=["k:eagles"],
        classes=None,
        synchronize_plex=True,
        merge_plex_artists=True,
        merge_album_splits=True,
    )
    service.undo_artist_name_unify.assert_called_once_with(OPERATION, synchronize_plex=True)
    service.artist_name_journal.assert_called_once_with(limit=100, kinds=["unify"])


def test_mcp_tools_delegate_with_safety_annotations() -> None:
    service = _mock_service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            for name in (
                "library_artist_names_audit",
                "library_artist_names_overrides_list",
                "library_artist_names_authority_list",
                "library_artist_names_unify_preview",
                "library_artist_names_journal",
            ):
                assert tools[name].annotations.read_only_hint is True, name
            for name in ("library_artist_names_unify_execute", "library_artist_names_unify_undo"):
                annotations = tools[name].annotations
                assert annotations.read_only_hint is False and annotations.destructive_hint
            override = tools["library_artist_names_overrides_set"].annotations
            assert override.read_only_hint is False and override.destructive_hint is False
            calls = {
                "library_artist_names_audit": {"report": True, "classes": ["review"]},
                "library_artist_names_overrides_list": {},
                "library_artist_names_overrides_set": {
                    "canonical": "Eagles",
                    "identity_id": "k:eagles",
                },
                "library_artist_names_overrides_remove": {"identity_id": "k:eagles"},
                "library_artist_names_authority_list": {},
                "library_artist_names_unify_preview": {"paths": ["M:/a.mp3"]},
                "library_artist_names_unify_execute": {
                    "paths": ["M:/a.mp3"],
                    "confirmation_id": "c",
                },
                "library_artist_names_unify_undo": {"operation_id": OPERATION},
                "library_artist_names_journal": {"limit": 5},
            }
            for name, arguments in calls.items():
                result = await client.call_tool(name, arguments)
                assert result.is_error is False, name

    asyncio.run(exercise())
    service.audit_artist_names.assert_called_once_with(
        classes=["review"],
        query=None,
        identity_ids=None,
        limit=100,
        offset=0,
        report=True,
        refresh=False,
    )
    service.execute_artist_name_unify.assert_called_once_with(
        confirmation_id="c",
        paths=[Path("M:/a.mp3")],
        identity_ids=None,
        classes=None,
        synchronize_plex=True,
        merge_plex_artists=True,
        merge_album_splits=True,
    )
    service.set_artist_name_override.assert_called_once_with(
        "Eagles", identity_id="k:eagles", note=None
    )
    service.artist_name_journal.assert_called_once_with(limit=5, kinds=None)


def test_cli_generic_call_reaches_the_shared_operations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path / "app"))
    )

    assert main(["automation", "call", "library.artist_names.overrides.list", "--input", "{}"]) == 0
    overrides = json.loads(capsys.readouterr().out)
    assert overrides["items"][0]["canonical"] == "Bachman\u2013Turner Overdrive"

    arguments = json.dumps({"canonical": "Eagles", "note": "reviewer"})
    assert (
        main(["automation", "call", "library.artist_names.overrides.set", "--input", arguments])
        == 0
    )
    assert json.loads(capsys.readouterr().out)["identity_id"] == "k:eagles"

    assert main(["automation", "call", "library.artist_names.journal", "--input", "{}"]) == 0
    journal = json.loads(capsys.readouterr().out)
    assert [item["state"] for item in journal["items"]] == ["SET"]

    audit = json.dumps({"classes": ["auto"]})
    assert main(["automation", "call", "library.artist_names.audit", "--input", audit]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["read_only"] is True and result["sources"]["plex"]["status"] == "not_configured"

    unify = json.dumps({"identity_ids": ["k:eagles"]})
    assert main(["automation", "call", "library.artist_names.unify.preview", "--input", unify]) != 0
    assert "backup directory" in capsys.readouterr().err
