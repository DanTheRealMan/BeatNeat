"""0.7.50: every release-identity operation is reachable through the API, MCP and CLI facades."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

_METHODS = (
    "audit_release_ids",
    "preview_release_id_repair",
    "execute_release_id_repair",
    "undo_release_id_repair",
)
OPERATION = "a" * 32


def _mock_service() -> Mock:
    service = Mock(spec=AutomationService)
    for name in _METHODS:
        getattr(service, name).return_value = {"method": name}
    return service


def test_the_capability_catalog_names_the_operations_and_their_effects() -> None:
    capabilities = {capability.name: capability for capability in _CAPABILITIES}

    audit = capabilities["library.release_ids.audit"]
    preview = capabilities["library.release_ids.repair.preview"]
    execute = capabilities["library.release_ids.repair.execute"]
    undo = capabilities["library.release_ids.repair.undo"]
    assert not audit.mutates_media and not audit.mutates_database
    assert not preview.mutates_media and not preview.mutates_database
    assert execute.mutates_media and execute.mutates_database
    assert execute.confirmation == "preview_id"
    assert undo.mutates_media and undo.mutates_database


def test_api_routes_delegate_to_the_shared_facade() -> None:
    service = _mock_service()
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    files = {"paths": ["M:/Music/a.mp3"]}
    with TestClient(app) as client:
        assert client.post("/v1/library/release-ids/audit", json={}).status_code == 401
        calls = (
            ("/v1/library/release-ids/audit", {"statuses": ["set_release"], "limit": 50}),
            ("/v1/library/release-ids/repair/preview", {**files, "include_unverified": True}),
            ("/v1/library/release-ids/repair/execute", {**files, "confirmation_id": "c"}),
            ("/v1/library/release-ids/repair/undo", {"operation_id": OPERATION}),
        )
        for route, body in calls:
            response = client.post(route, json=body, headers=headers)
            assert response.status_code == 200, (route, response.text)
        missing = client.post("/v1/library/release-ids/repair/execute", json=files, headers=headers)
        too_many = client.post(
            "/v1/library/release-ids/repair/preview",
            json={"paths": [f"M:/{index}.mp3" for index in range(257)]},
            headers=headers,
        )
        bad_status = client.post(
            "/v1/library/release-ids/audit", json={"statuses": ["stale"]}, headers=headers
        )
        short_undo = client.post(
            "/v1/library/release-ids/repair/undo", json={"operation_id": "abc"}, headers=headers
        )
        service.preview_release_id_repair.side_effect = ValueError("Choose a backup directory.")
        refused = client.post("/v1/library/release-ids/repair/preview", json=files, headers=headers)
        schema = client.get("/openapi.json").json()
    assert missing.status_code == 400 and refused.status_code == 400
    assert {too_many.status_code, bad_status.status_code, short_undo.status_code} == {422}
    assert "/v1/library/release-ids/repair/execute" in schema["paths"]
    service.audit_release_ids.assert_called_once_with(
        paths=None, folder=None, statuses=["set_release"], limit=50, offset=0, report=False
    )
    service.execute_release_id_repair.assert_called_once_with(
        confirmation_id="c",
        paths=[Path("M:/Music/a.mp3")],
        include_unverified=False,
        check_plex_albums=True,
    )
    service.undo_release_id_repair.assert_called_once_with(OPERATION)


def test_mcp_tools_delegate_with_safety_annotations() -> None:
    service = _mock_service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            for name in ("library_release_ids_audit", "library_release_ids_repair_preview"):
                assert tools[name].annotations.read_only_hint is True, name
            for name in ("library_release_ids_repair_execute", "library_release_ids_repair_undo"):
                annotations = tools[name].annotations
                assert annotations.read_only_hint is False and annotations.destructive_hint
            calls: dict[str, dict[str, Any]] = {
                "library_release_ids_audit": {"report": True, "folder": "M:/Music"},
                "library_release_ids_repair_preview": {"paths": ["M:/a.mp3"]},
                "library_release_ids_repair_execute": {
                    "paths": ["M:/a.mp3"],
                    "confirmation_id": "c",
                    "check_plex_albums": False,
                },
                "library_release_ids_repair_undo": {"operation_id": OPERATION},
            }
            for name, arguments in calls.items():
                result = await client.call_tool(name, arguments)
                assert result.is_error is False, name

    asyncio.run(exercise())
    service.audit_release_ids.assert_called_once_with(
        paths=None, folder=Path("M:/Music"), statuses=None, limit=200, offset=0, report=True
    )
    service.execute_release_id_repair.assert_called_once_with(
        confirmation_id="c",
        paths=[Path("M:/a.mp3")],
        include_unverified=False,
        check_plex_albums=False,
    )
    service.undo_release_id_repair.assert_called_once_with(OPERATION)


def test_the_generic_invoke_reaches_the_shared_operations() -> None:
    service = Mock(spec=AutomationService)
    service.writer_readiness = None
    service.session_factory = Mock()
    service.audit_release_ids.return_value = {"ok": True}
    service.preview_release_id_repair.return_value = {"ok": True}
    service.execute_release_id_repair.return_value = {"ok": True}
    service.undo_release_id_repair.return_value = {"ok": True}

    invoke = AutomationService.invoke
    invoke(service, "library.release_ids.audit", {"statuses": ["unverified"], "offset": 5})
    invoke(service, "library.release_ids.repair.preview", {"paths": ["M:/a.mp3"]})
    invoke(
        service,
        "library.release_ids.repair.execute",
        {"paths": ["M:/a.mp3"], "confirmation_id": "c", "include_unverified": True},
    )
    invoke(service, "library.release_ids.repair.undo", {"operation_id": OPERATION})

    service.audit_release_ids.assert_called_once_with(
        paths=None, folder=None, statuses=["unverified"], limit=200, offset=5, report=False
    )
    service.preview_release_id_repair.assert_called_once_with(
        paths=[Path("M:/a.mp3")], include_unverified=False, check_plex_albums=True
    )
    service.execute_release_id_repair.assert_called_once_with(
        confirmation_id="c",
        paths=[Path("M:/a.mp3")],
        include_unverified=True,
        check_plex_albums=True,
    )
    service.undo_release_id_repair.assert_called_once_with(OPERATION)


def test_cli_generic_call_audits_a_real_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-release-ids-cli")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))

    audit = json.dumps({"statuses": ["ok", "set_release"]})
    assert main(["automation", "call", "library.release_ids.audit", "--input", audit]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["read_only"] is True and result["written_files_total"] == 0

    repair = json.dumps({"paths": [str(seeded.source_path)]})
    assert (
        main(["automation", "call", "library.release_ids.repair.preview", "--input", repair]) == 0
    )
    preview = json.loads(capsys.readouterr().out)
    assert preview["confirmation_id"] is None
    assert preview["refused"][0]["reason"] == "not_written_by_the_tool"
