"""0.8.11: the starting profile and Always show advanced are read and
written through HTTP, MCP, the generic call and the terminal, named by ``system.capabilities``,
and ``settings.presets`` lists the starting profiles on every interface. The UAT sandbox only."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.settings_presets import PRESETS_BY_KEY
from beatneat.application.settings_profile import V08XS_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

pytestmark = pytest.mark.allow_loopback

TOKEN = "settings-08xs-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v08xs-settings")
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


def test_the_fields_and_their_defaults() -> None:
    assert set(V08XS_PROFILE_FIELDS) == {"settings_starting_profile", "settings_show_advanced"}
    assert UserSettings().settings_starting_profile == "recommended"
    assert UserSettings().settings_show_advanced is False


def test_every_interface_reads_and_writes_the_settings(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert current.json()["settings_starting_profile"] == "recommended"
        assert current.json()["settings_show_advanced"] is False
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"settings_starting_profile": "careful"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["settings_starting_profile"] == "careful"
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"settings_starting_profile": "custom"}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(server, "settings_update", {"changes": {"settings_show_advanced": True}})
    assert not updated.is_error, updated
    read = _mcp(server, "settings_get", {})
    assert '"settings_show_advanced": true' in _text(read)

    generic = service.invoke(
        "settings.update", {"changes": {"settings_starting_profile": "tags_only"}}
    )
    assert generic["settings_starting_profile"] == "tags_only"
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    summary = capabilities["settings.get"]["summary"]
    assert "settings_starting_profile" in summary and "settings_show_advanced" in summary
    assert re.search(r"0\.\d+\.\d+", summary) is None


def test_settings_presets_on_every_interface(service: AutomationService) -> None:
    # Choosing Careful and one value of it, then changing another: one change from the profile.
    service.invoke(
        "settings.update",
        {
            "changes": {
                **dict(PRESETS_BY_KEY["careful"].values),
                "settings_starting_profile": "careful",
                "backup_retention_days": 60,
            }
        },
    )
    expected_change = {"setting": "backup_retention_days", "value": 60, "profile_value": 90}

    generic = service.invoke("settings.presets", {})
    assert generic["chosen"] == "careful"
    # The sandbox's own settings differ from Careful too; each listed one really differs.
    assert expected_change in generic["changed_from_profile"]
    assert all(item["value"] != item["profile_value"] for item in generic["changed_from_profile"])
    assert {item["setting"] for item in generic["changed_from_profile"]} & set(
        PRESETS_BY_KEY["careful"].values
    ) == {"backup_retention_days"}
    assert [item["key"] for item in generic["presets"]] == list(PRESETS_BY_KEY)
    assert generic["presets"][0]["values"] == {}
    careful = next(item for item in generic["presets"] if item["key"] == "careful")
    assert expected_change in careful["write_safety"]

    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.get("/v1/settings/presets", headers=HEADERS)
        assert response.status_code == 200
        assert response.json() == generic
        assert client.get("/v1/settings/presets").status_code == 401

    server = create_mcp_server(service)
    result = _mcp(server, "settings_presets", {})
    assert not result.is_error
    assert json.loads(_text(result)) == generic

    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    presets = capabilities["settings.presets"]
    assert not presets.get("mutates_database") and not presets.get("mutates_media")
    assert re.search(r"0\.\d+\.\d+", presets["summary"]) is None


def test_the_terminal_reads_and_writes_the_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "update.json"
    request.write_text(
        json.dumps({"changes": {"settings_starting_profile": "hands_off"}}), encoding="utf-8"
    )

    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["settings_starting_profile"] == "hands_off"
    assert main(["automation", "call", "settings.presets"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["chosen"] == "hands_off"
    careful = next(item for item in report["presets"] if item["key"] == "careful")
    assert {"setting": "backup_retention_days", "value": 30, "profile_value": 90} in careful[
        "write_safety"
    ]
    # Hands-off's values were not taken: each one differs from the profile.
    assert {item["setting"] for item in report["changed_from_profile"]} >= set(
        PRESETS_BY_KEY["hands_off"].values
    )


def test_saved_profile_preview_and_load_agree_across_interfaces(service: AutomationService) -> None:
    service.invoke("settings.update", {"changes": {"theme": "light"}})
    saved = service.invoke("settings.profile.named.save", {"name": "Evening"})
    assert saved["name"] == "Evening"

    service.invoke("settings.update", {"changes": {"theme": "midnight"}})
    server = create_mcp_server(service)
    result = _mcp(server, "settings_profile_named_preview_load", {"name": "evening"})
    assert not result.is_error
    preview = json.loads(_text(result))
    assert preview["changes"] == [
        {"field": "theme", "current_value": "midnight", "imported_value": "light"}
    ]
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        assert client.get("/v1/settings/profiles").status_code == 401
        before = client.get("/v1/settings/profiles", headers=HEADERS)
        assert before.json()["active"] is None
        bad = client.post(
            "/v1/settings/profiles/load",
            headers=HEADERS,
            json={"name": "Evening", "confirmation_id": "0" * 64},
        )
        assert bad.status_code == 400
        good = client.post(
            "/v1/settings/profiles/load",
            headers=HEADERS,
            json={"name": "Evening", "confirmation_id": preview["confirmation_id"]},
        )
        assert good.status_code == 200, good.text
        assert good.json()["changes"] == preview["changes"]

    generic = service.invoke("settings.profile.named.list", {})
    assert generic["active"] == saved
    assert "theme" not in generic["changed_from_profile"]


def test_the_terminal_lists_named_profiles(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    arguments = tmp_path / "profile.json"
    arguments.write_text(json.dumps({"name": "Evening"}), encoding="utf-8")
    assert (
        main(["automation", "call", "settings.profile.named.save", "--input-file", str(arguments)])
        == 0
    )
    saved = json.loads(capsys.readouterr().out)
    assert saved["name"] == "Evening"
    assert main(["automation", "call", "settings.profile.named.list"]) == 0
    assert json.loads(capsys.readouterr().out)["profiles"] == [saved]
