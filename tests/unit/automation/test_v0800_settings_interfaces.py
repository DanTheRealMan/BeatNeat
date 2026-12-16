"""0.8.0 (unreleased): the new settings are read and written through HTTP, MCP, the generic call
and the terminal and named by ``system.capabilities``; the new arguments answer on every interface
(``library.duplicates.user_data.journal``'s ``duplicates_run_id``, the file-ids rewrite's
``fill_missing_ids``, the duplicates audit's ``kept_by_album_scope`` status). The UAT sandbox
only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.settings_profile import V0800_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "findings-0800-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "plex_check_credited_names": "report",
    "duplicates_audit_album_scope": "copies",
    "duplicates_standing_refusal_members": "named_only",
    "duplicates_transient_refusals": "keep",
    "duplicates_receipt_user_data": "ids_only",
    "duplicates_report_stale_percent": 0,
    "plex_agent_match_split_offer": "off",
}
_RUN = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0800-settings")
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def _text(result: Any) -> str:
    return "".join(getattr(item, "text", "") for item in result.content)


def test_the_field_set_and_the_defaults() -> None:
    assert set(_CHANGED) == set(V0800_PROFILE_FIELDS)
    defaults = UserSettings()
    assert defaults.plex_check_credited_names == "accept"
    assert defaults.duplicates_audit_album_scope == "kept_by_album_scope"
    assert defaults.duplicates_standing_refusal_members == "all_members"
    assert defaults.duplicates_transient_refusals == "expire_on_read"
    assert defaults.duplicates_receipt_user_data == "per_group"
    assert defaults.duplicates_report_stale_percent == 50
    assert defaults.plex_agent_match_split_offer == "offer"


def test_every_interface_reads_and_writes_the_new_settings(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["duplicates_audit_album_scope"] == "kept_by_album_scope"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"plex_check_credited_names": "report"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["plex_check_credited_names"] == "report"
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"duplicates_report_stale_percent": 101}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"duplicates_report_stale_percent": 70}})
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    assert '"duplicates_report_stale_percent": 70' in _text(read)

    generic = service.invoke("settings.update", {"changes": dict(_CHANGED)})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    for field in _CHANGED:
        assert field in summary, field
    assert "duplicates_run_id" in capabilities["library.duplicates.user_data.journal"]["summary"]
    assert (
        "fill_missing_ids"
        in (capabilities["plex.artists.agent_mismatch.file_ids.preview"]["summary"])
    )


def test_the_new_arguments_answer_on_every_interface(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        journal = client.post(
            "/v1/library/duplicates/user-data/journal",
            json={"duplicates_run_id": _RUN},
            headers=HEADERS,
        )
        assert journal.status_code == 200, journal.text
        assert journal.json()["journal_run_ids"] == [_RUN]
        short = client.post(
            "/v1/library/duplicates/user-data/journal",
            json={"duplicates_run_id": "abc"},
            headers=HEADERS,
        )
        assert short.status_code == 422
        audit = client.post(
            "/v1/library/duplicates/audit",
            json={"statuses": ["kept_by_album_scope"]},
            headers=HEADERS,
        )
        assert audit.status_code == 200, audit.text
        assert audit.json()["statuses"] == ["kept_by_album_scope"]
    server = create_mcp_server(service)
    mcp_journal = _mcp(server, "library_duplicates_user_data_journal", {"duplicates_run_id": _RUN})
    assert not mcp_journal.is_error, mcp_journal
    assert json.loads(_text(mcp_journal))["duplicates_run_id"] == _RUN
    file_ids = _mcp(
        server,
        "plex_artists_agent_mismatch_file_ids_preview",
        {
            "paths": ["C:/none.mp3"],
            "from_musicbrainz_ids": ["11111111-2222-3333-4444-555555555555"],
            "to_musicbrainz_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            "fill_missing_ids": True,
        },
    )
    # The path is no Library file: refused, and the fill_missing_ids argument is accepted.
    assert not file_ids.is_error, file_ids
    planned = json.loads(_text(file_ids))
    assert planned["fill_missing_ids"] is True and planned["refused_count"] == 1
    mcp_audit = _mcp(server, "library_duplicates_audit", {"statuses": ["kept_by_album_scope"]})
    assert not mcp_audit.is_error, mcp_audit
    generic = service.invoke(
        "library.duplicates.user_data.journal", {"duplicates_run_id": _RUN, "limit": 5}
    )
    assert generic["journal_run_ids"] == [_RUN] and generic["entries"] == []


def test_the_terminal_reads_and_writes_the_new_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"duplicates_transient_refusals": "keep"}}), encoding="utf-8"
    )
    journal = tmp_path / "journal.json"
    journal.write_text(json.dumps({"duplicates_run_id": _RUN}), encoding="utf-8")

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["duplicates_transient_refusals"] == "keep"
    assert (
        main(
            [
                "automation",
                "call",
                "library.duplicates.user_data.journal",
                "--input-file",
                str(journal),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["journal_run_ids"] == [_RUN]
