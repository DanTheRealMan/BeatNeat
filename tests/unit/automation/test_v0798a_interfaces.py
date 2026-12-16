"""0.7.98 part A: the user-data carry's settings are read and written through HTTP,
MCP, the generic call and the terminal and named by ``system.capabilities``; the past-removals
operations (``library.duplicates.user_data.*``) answer on every interface. The UAT sandbox only;
the Plex backup is a tiny synthetic SQLite file."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.automation.test_v0798a_user_data_restore import plex_backup

from beatneat.application.settings_profile import V0798A_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "duplicate-user-data-0798a-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
_CHANGED: dict[str, object] = {
    "duplicate_copies_carry_user_data": "carry_best_effort",
    "duplicate_copies_user_data_target": "same_class",
    "duplicate_copies_user_data_rating": "prefer_highest",
    "duplicate_copies_user_data_play_counts": "highest",
    "duplicate_copies_user_data_tags": "all",
    "duplicate_copies_user_data_file_frames": "same_format_only",
}
_OPERATIONS = (
    "library.duplicates.user_data.audit",
    "library.duplicates.user_data.restore.preview",
    "library.duplicates.user_data.restore.execute",
    "library.duplicates.user_data.restore.undo",
    "library.duplicates.user_data.journal",
)


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0798a")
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


def _backup(tmp_path: Path) -> Path:
    return plex_backup(
        tmp_path / "com.plexapp.plugins.library.db-2026-10-28",
        [{"id": 1, "guid": "local://1", "file": "/music/a.mp3"}],
    )


def test_the_field_set_and_the_defaults() -> None:
    assert set(_CHANGED) == set(V0798A_PROFILE_FIELDS)
    defaults = UserSettings()
    assert defaults.duplicate_copies_carry_user_data == "carry_or_refuse"
    assert defaults.duplicate_copies_user_data_target == "playlist_target"
    assert defaults.duplicate_copies_user_data_rating == "prefer_kept"
    assert defaults.duplicate_copies_user_data_play_counts == "add"
    assert defaults.duplicate_copies_user_data_tags == "user_added"
    assert defaults.duplicate_copies_user_data_file_frames == "same_or_fmps"


def test_every_interface_reads_and_writes_the_new_settings(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.json()["duplicate_copies_carry_user_data"] == "carry_or_refuse"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"duplicate_copies_user_data_rating": "prefer_removed"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["duplicate_copies_user_data_rating"] == "prefer_removed"
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"duplicate_copies_user_data_tags": "moods"}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(
        server, "settings_update", {"changes": {"duplicate_copies_user_data_play_counts": "off"}}
    )
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    text = "".join(getattr(item, "text", "") for item in read.content)
    assert '"duplicate_copies_user_data_play_counts": "off"' in text

    generic = service.invoke("settings.update", {"changes": _CHANGED})
    assert {field: generic[field] for field in _CHANGED} == _CHANGED
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    for field in _CHANGED:
        assert field in summary, field
    for name in _OPERATIONS:
        assert name in capabilities, name
    assert capabilities["library.duplicates.user_data.audit"]["mutates_media"] is False
    assert capabilities["library.duplicates.user_data.audit"]["mutates_database"] is False
    assert capabilities["library.duplicates.user_data.restore.execute"]["mutates_media"] is True
    assert capabilities["library.duplicates.user_data.restore.undo"]["confirmation"] == (
        "operation_id"
    )


def test_the_operations_answer_and_refuse_on_every_interface(
    service: AutomationService, tmp_path: Path
) -> None:
    service.update_settings({"plex_windows_root": str(tmp_path), "plex_server_root": "/music"})
    backup = _backup(tmp_path)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        audit = client.post(
            "/v1/library/duplicates/user-data/audit",
            json={"backup_path": str(backup)},
            headers=HEADERS,
        )
        assert audit.status_code == 200, audit.text
        assert audit.json()["read_only"] is True
        missing = client.post(
            "/v1/library/duplicates/user-data/audit",
            json={"backup_path": str(tmp_path / "missing.db")},
            headers=HEADERS,
        )
        assert missing.status_code == 400
        journal = client.post("/v1/library/duplicates/user-data/journal", json={}, headers=HEADERS)
        assert journal.status_code == 200 and journal.json()["count"] == 0
        nothing = client.post(
            "/v1/library/duplicates/user-data/restore/undo",
            json={"operation_id": "0" * 32},
            headers=HEADERS,
        )
        assert nothing.status_code == 400
        preview = client.post(
            "/v1/library/duplicates/user-data/restore/preview",
            json={"backup_path": str(backup)},
            headers=HEADERS,
        )
        assert preview.status_code == 200 and preview.json()["confirmation_id"] is None
        bad = client.post(
            "/v1/library/duplicates/user-data/audit",
            json={"backup_path": str(backup), "statuses": ["lost"]},
            headers=HEADERS,
        )
        assert bad.status_code == 422
    server = create_mcp_server(service)
    listed = _mcp(server, "library_duplicates_user_data_journal", {})
    assert not listed.is_error, listed
    audited = _mcp(server, "library_duplicates_user_data_audit", {"backup_path": str(backup)})
    assert not audited.is_error, audited
    refused = _mcp(server, "library_duplicates_user_data_restore_undo", {})
    assert refused.is_error
    with pytest.raises(ValueError, match="Nothing to restore"):
        service.invoke(
            "library.duplicates.user_data.restore.execute",
            {"backup_path": str(backup), "confirmation_id": "0" * 64},
        )


def test_the_terminal_runs_the_audit_and_the_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps(
            {
                "changes": {
                    "duplicate_copies_carry_user_data": "off",
                    "plex_windows_root": str(tmp_path),
                    "plex_server_root": "/music",
                }
            }
        ),
        encoding="utf-8",
    )
    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["duplicate_copies_carry_user_data"] == "off"
    audit = tmp_path / "audit.json"
    audit.write_text(json.dumps({"backup_path": str(_backup(tmp_path))}), encoding="utf-8")
    assert (
        main(
            [
                "automation",
                "call",
                "library.duplicates.user_data.audit",
                "--input-file",
                str(audit),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["counts"]["removals_not_restored"] == 0
    assert main(["automation", "call", "library.duplicates.user_data.journal"]) == 0
    assert json.loads(capsys.readouterr().out)["count"] == 0
