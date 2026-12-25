from __future__ import annotations

import asyncio
import json
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.settings_profile import SettingsProfileService
from beatneat.automation.api import create_api_app
from beatneat.automation.interface_map import http_routes_by_operation, mcp_tools_by_operation
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

_OPERATION = "review.recognition.get"


def test_evidence_read_is_available_and_desktop_approval_is_explicit(tmp_path: Path) -> None:
    app = AutomationService.open(
        AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", tmp_path / "inventory.sqlite3")
    )
    try:
        capabilities = app.capabilities()
        catalog = {row["name"]: row for row in capabilities["operations"]}
        assert catalog[_OPERATION]["mutates_database"] is False
        assert catalog[_OPERATION]["mutates_media"] is False
        assert catalog[_OPERATION]["uses_network"] is False
        assert set(http_routes_by_operation()[_OPERATION]) == {"GET /v1/review/recognition/get"}
        assert set(mcp_tools_by_operation()[_OPERATION]) == {"review_recognition_get"}
        assert app.invoke(_OPERATION, {"path": str(tmp_path / "unindexed.mp3")}) == {
            "evidence": None
        }
        local = {row["name"] for row in capabilities["desktop_only_interactions"]}
        assert "review.recognition.approve_excerpt" in local
        assert "review.recognition.approve_excerpt" not in catalog
        with pytest.raises(ValueError, match="require the desktop"):
            app.open_desktop_recognition_pilot()
    finally:
        app.close()


def test_recognition_settings_default_to_off_zero_and_stay_local_on_profile_import(
    tmp_path: Path,
) -> None:
    defaults = UserSettings()
    assert defaults.commercial_recognition == "off"
    assert defaults.commercial_recognition_invoice_microunits is None
    assert defaults.commercial_recognition_spending_limit_microunits == 0
    current = UserSettings(
        commercial_recognition="on",
        commercial_recognition_invoice_microunits=6500,
        commercial_recognition_spending_limit_microunits=25_000,
    )
    service = SettingsProfileService()
    path = tmp_path / "preferences.json"
    service.export(current, path)
    document = path.read_text(encoding="utf-8")
    assert '"schema": "mp3-cleaner-settings-profile-v116"' in document
    assert "commercial_recognition" not in document
    preview = service.preview_import(path, current)
    assert preview.settings.commercial_recognition == "on"
    assert preview.settings.commercial_recognition_invoice_microunits == 6500
    assert preview.settings.commercial_recognition_spending_limit_microunits == 25_000


@pytest.mark.allow_loopback
@pytest.mark.parametrize(
    "changes",
    [
        {"commercial_recognition": "on"},
        {"commercial_recognition_spending_limit_microunits": 25_000},
        {"commercial_recognition_invoice_microunits": 1},
    ],
)
def test_automation_can_read_paid_recognition_settings_but_cannot_approve_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    changes: dict[str, object],
) -> None:
    paths = AppPaths.from_base(tmp_path)
    arguments = {"changes": changes}
    refusal = "desktop Settings"

    with closing(AutomationService.open(paths)) as app:
        token = "synthetic"
        headers = {"Authorization": f"Bearer {token}"}
        with TestClient(create_api_app(app, api_token=token)) as client:
            for response in (
                client.patch("/v1/settings", json=arguments, headers=headers),
                client.post(
                    "/v1/operations/settings.update",
                    json={"arguments": arguments},
                    headers=headers,
                ),
            ):
                assert response.status_code == 400
                assert refusal in response.text
        server = create_mcp_server(app)

        async def check_mcp() -> None:
            async with Client(server) as client:
                calls: tuple[tuple[str, dict[str, Any]], ...] = (
                    ("settings_update", arguments),
                    ("operation_call", {"operation": "settings.update", "arguments": arguments}),
                )
                for name, parameters in calls:
                    result = await client.call_tool(name, parameters)
                    assert result.is_error
                    assert refusal in str(result.content)

        asyncio.run(check_mcp())
        actual = app.invoke("settings.get")
        assert actual["commercial_recognition"] == "off"
        assert actual["commercial_recognition_spending_limit_microunits"] == 0

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "settings-change.json"
    request.write_text(json.dumps(arguments), encoding="utf-8")
    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) != 0
    shown = capsys.readouterr()
    assert refusal in shown.out + shown.err
