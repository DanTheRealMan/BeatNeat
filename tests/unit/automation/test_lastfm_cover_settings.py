"""All clients share the desktop confirmation boundary for Last.fm images."""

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
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings
from beatneat.db.settings_repository import UserSettingsRepository


@pytest.mark.allow_loopback
def test_only_desktop_settings_can_turn_lastfm_covers_on(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    paths = AppPaths.from_base(tmp_path)
    arguments = {"changes": {"lastfm_enabled": True, "tag_names_allow_overwrite": True}}
    refusal = "Turn on Last.fm covers once in desktop Settings"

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
        assert not actual["lastfm_enabled"]
        assert not actual["tag_names_allow_overwrite"]
        local = {row["name"] for row in app.capabilities()["desktop_only_interactions"]}
        assert "settings.lastfm.enable_covers" in local

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "settings-change.json"
    request.write_text(json.dumps(arguments), encoding="utf-8")
    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) != 0
    shown = capsys.readouterr()
    assert refusal in shown.out + shown.err


def test_clients_can_keep_or_turn_off_lastfm_and_profiles_skip_only_this_field(
    tmp_path: Path,
) -> None:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path))) as app:
        enabled = UserSettings(lastfm_enabled=True, tag_names_allow_overwrite=True)
        with app.session_factory.begin() as session:
            UserSettingsRepository(session).save(enabled)
        assert app.invoke("settings.update", {"changes": {"lastfm_enabled": True}})[
            "lastfm_enabled"
        ]
        app.invoke("settings.profile.named.save", {"name": "Covers"})
        path = tmp_path / "preferences.json"
        SettingsProfileService().export(enabled, path)
        actual = app.invoke(
            "settings.update",
            {"changes": {"lastfm_enabled": False, "tag_names_allow_overwrite": False}},
        )
        assert not actual["lastfm_enabled"]
        with pytest.raises(ValueError, match="desktop Settings"):
            app.invoke("settings.update", {"changes": {"lastfm_enabled": True}})

        for read, apply, args in (
            (
                "settings.profile.preview_import",
                "settings.profile.apply_import",
                {"source": str(path)},
            ),
            (
                "settings.profile.named.preview_load",
                "settings.profile.named.load",
                {"name": "Covers"},
            ),
        ):
            app.invoke("settings.update", {"changes": {"tag_names_allow_overwrite": False}})
            preview = app.invoke(read, args)
            assert "Last.fm covers were left off" in preview["warnings"][0]
            result = app.invoke(apply, {**args, "confirmation_id": preview["confirmation_id"]})
            assert "Last.fm covers were left off" in result["warnings"][0]
            stored = app.invoke("settings.get")
            assert stored["tag_names_allow_overwrite"]
            assert not stored["lastfm_enabled"]
