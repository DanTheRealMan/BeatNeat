"""Plugins that propose: every plugin operation through the API, MCP and the command line.

Parity holds without exception: the same preview and confirmation, the same refusals. The
desktop-only switches are refused by ``settings.update``.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from mcp import Client
from tests.plugin_fixtures import Reviewer, build_package, expected_runtime, reviewed_entry

from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

_METHODS = (
    "plugins_list",
    "plugins_get",
    "plugins_journal",
    "plugins_install_preview",
    "plugins_install_execute",
    "plugins_update_preview",
    "plugins_update_execute",
    "plugins_enable",
    "plugins_disable",
    "plugins_permissions_preview",
    "plugins_permissions_set",
    "plugins_remove_preview",
    "plugins_remove_execute",
    "plugins_sandbox_preview",
    "plugins_sandbox_remove",
)
CONFIRMATION = "c" * 64


def _mock_service() -> Mock:
    service = Mock(spec=AutomationService)
    for name in _METHODS:
        getattr(service, name).return_value = {"method": name}
    return service


def test_the_catalog_marks_writes_and_their_confirmations() -> None:
    operations = {
        item.name: item for item in _CAPABILITIES if item.name.startswith("system.plugins")
    }
    assert len(operations) == 15
    for name, item in operations.items():
        assert item.mutates_media is False, name
        assert item.uses_network is False, name
    for name in ("list", "get", "journal", "sandbox.preview", "sandbox.remove"):
        assert operations[f"system.plugins.{name}"].mutates_database is False
    # Remove plugin sandbox: a preview, then its confirmation; no database change.
    assert operations["system.plugins.sandbox.preview"].confirmation == "none"
    assert operations["system.plugins.sandbox.remove"].confirmation == "preview_id"
    assert operations["system.plugins.sandbox.remove"].changes_system is True
    assert not any(
        item.changes_system for name, item in operations.items() if "sandbox" not in name
    )
    # Each preview stores its single-use confirmation (the review's hardening).
    for name in ("install.preview", "update.preview", "permissions.preview", "remove.preview"):
        assert operations[f"system.plugins.{name}"].mutates_database is True
        assert operations[f"system.plugins.{name}"].confirmation == "none"
    for name in ("install.execute", "update.execute", "permissions.set", "remove.execute"):
        assert operations[f"system.plugins.{name}"].confirmation == "preview_id"
        assert operations[f"system.plugins.{name}"].mutates_database is True


def test_api_routes_delegate_to_the_shared_service() -> None:
    service = _mock_service()
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    package = {"package_path": "D:/Plugins/example-tag-tidy-1.2.0.mp3cplugin"}
    with TestClient(app) as client:
        assert client.get("/v1/system/plugins/list").status_code == 401
        for route in (
            "/v1/system/plugins/list",
            "/v1/system/plugins/get?plugin_id=example-tag-tidy",
            "/v1/system/plugins/journal?plugin_id=example-tag-tidy&limit=5",
        ):
            assert client.get(route, headers=headers).status_code == 200, route
        posts = (
            ("/v1/system/plugins/install/preview", {**package, "grants": ["write_reports"]}),
            ("/v1/system/plugins/install/execute", {**package, "confirmation_id": CONFIRMATION}),
            ("/v1/system/plugins/update/preview", {**package, "plugin_id": "example-tag-tidy"}),
            (
                "/v1/system/plugins/update/execute",
                {**package, "plugin_id": "example-tag-tidy", "confirmation_id": CONFIRMATION},
            ),
            ("/v1/system/plugins/enable", {"plugin_id": "example-tag-tidy"}),
            ("/v1/system/plugins/disable", {"plugin_id": "example-tag-tidy"}),
            (
                "/v1/system/plugins/permissions/preview",
                {"plugin_id": "example-tag-tidy", "grants": []},
            ),
            (
                "/v1/system/plugins/permissions/set",
                {"plugin_id": "example-tag-tidy", "grants": ["write_reports"]},
            ),
            ("/v1/system/plugins/remove/preview", {"plugin_id": "example-tag-tidy"}),
            (
                "/v1/system/plugins/remove/execute",
                {"plugin_id": "example-tag-tidy", "confirmation_id": CONFIRMATION},
            ),
            ("/v1/system/plugins/sandbox/remove", {"confirmation_id": CONFIRMATION}),
        )
        assert client.get("/v1/system/plugins/sandbox/preview", headers=headers).status_code == 200
        assert (
            client.post(
                "/v1/system/plugins/sandbox/remove", json={"confirmation_id": "x"}, headers=headers
            ).status_code
            == 422
        )
        for route, body in posts:
            response = client.post(route, json=body, headers=headers)
            assert response.status_code == 200, (route, response.text)
        bad_id = client.post(
            "/v1/system/plugins/enable", json={"plugin_id": "Not Valid"}, headers=headers
        )
        bad_confirmation = client.post(
            "/v1/system/plugins/install/execute",
            json={**package, "confirmation_id": "short"},
            headers=headers,
        )
        service.plugins_enable.side_effect = ValueError("Plugins are off.")
        refused = client.post(
            "/v1/system/plugins/enable", json={"plugin_id": "example-tag-tidy"}, headers=headers
        )
    assert {bad_id.status_code, bad_confirmation.status_code} == {422}
    assert refused.status_code == 400 and "Plugins are off" in refused.text
    service.plugins_install_preview.assert_called_once_with(
        Path(package["package_path"]), grants=["write_reports"]
    )
    service.plugins_journal.assert_called_once_with(plugin_id="example-tag-tidy", limit=5, offset=0)
    service.plugins_remove_execute.assert_called_once_with(
        "example-tag-tidy", confirmation_id=CONFIRMATION
    )
    service.plugins_sandbox_remove.assert_called_once_with(confirmation_id=CONFIRMATION)
    service.plugins_sandbox_preview.assert_called_once_with()


def test_mcp_tools_delegate_with_safety_annotations() -> None:
    service = _mock_service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert tools["system_plugins_list"].annotations.read_only_hint is True
            # A preview stores its single-use confirmation, so it is not read-only.
            assert tools["system_plugins_install_preview"].annotations.read_only_hint is False
            assert tools["system_plugins_install_execute"].annotations.read_only_hint is False
            assert tools["system_plugins_remove_execute"].annotations.read_only_hint is False
            result = await client.call_tool(
                "system_plugins_permissions_set",
                {"plugin_id": "example-tag-tidy", "grants": [], "confirmation_id": None},
            )
            assert result.is_error is False
            result = await client.call_tool("system_plugins_journal", {})
            assert result.is_error is False
            sandbox = tools["system_plugins_sandbox_remove"].annotations
            assert sandbox.read_only_hint is False and sandbox.destructive_hint is True
            assert tools["system_plugins_sandbox_preview"].annotations.read_only_hint is True
            result = await client.call_tool(
                "system_plugins_sandbox_remove", {"confirmation_id": CONFIRMATION}
            )
            assert result.is_error is False

    asyncio.run(exercise())
    service.plugins_sandbox_remove.assert_called_once_with(confirmation_id=CONFIRMATION)
    service.plugins_permissions_set.assert_called_once_with(
        "example-tag-tidy", [], confirmation_id=None
    )
    service.plugins_journal.assert_called_once_with(plugin_id=None, limit=100, offset=0)


def test_generic_invoke_installs_with_parity_and_refuses_the_desktop_switches(
    tmp_path: Path,
) -> None:
    reviewer = Reviewer()
    package = build_package(tmp_path, Ed25519PrivateKey.generate())
    reviewer.entries.append(reviewed_entry(package))
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    service.plugin_trust = reviewer.authority()
    try:
        preview = service.invoke(
            "system.plugins.install.preview", {"package_path": str(package.path)}
        )
        assert preview["plugin"]["version"] == "1.2.0"
        receipt = service.invoke(
            "system.plugins.install.execute",
            {"package_path": str(package.path), "confirmation_id": preview["confirmation_id"]},
        )
        assert receipt["installed"] is True
        # Plugins are off by default: installed, disabled.
        assert service.invoke("system.plugins.list", {})["plugins"][0]["state"] == "disabled"
        journal = service.invoke("system.plugins.journal", {"plugin_id": "example-tag-tidy"})
        assert journal["entries"][0]["origin"] == "automation"
        for field in ("plugin_automation_installs", "plugins_developer_mode"):
            with pytest.raises(ValueError, match="desktop"):
                service.invoke("settings.update", {"changes": {field: False}})
        removal = service.invoke("system.plugins.remove.preview", {"plugin_id": "example-tag-tidy"})
        service.invoke(
            "system.plugins.remove.execute",
            {"plugin_id": "example-tag-tidy", "confirmation_id": removal["confirmation_id"]},
        )
        assert service.invoke("system.plugins.get", {"plugin_id": "example-tag-tidy"})["state"] == (
            "removed"
        )
    finally:
        service.close()


def test_cli_generic_call_lists_plugins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path / "app"))
    )
    assert main(["automation", "call", "system.plugins.list", "--input", "{}"]) == 0
    listing = json.loads(capsys.readouterr().out)
    assert listing["plugins"] == [] and listing["plugins_allowed"] == "off"
    assert listing["runtime"] == expected_runtime()
    assert listing["reviewed_list"]["available"] is False
    assert (
        main(["automation", "call", "system.plugins.enable", "--input", '{"plugin_id": "x"}']) != 0
    )
    assert "Plugins are off" in capsys.readouterr().err
    assert main(["automation", "call", "system.plugins.get", "--input", '{"plugin_id": "x"}']) != 0
    assert "No plugin with this id" in capsys.readouterr().err


def test_remove_plugin_sandbox_through_every_interface_needs_its_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    runtime = paths.data_dir / "plugins" / "host" / "runtime-0123456789abcdef"
    runtime.mkdir(parents=True)
    (runtime / "python.exe").write_bytes(b"synthetic")
    service = AutomationService.open(paths)
    try:
        preview = service.invoke("system.plugins.sandbox.preview", {})
        assert preview["runtime_exists"] is True and preview["profiles"] == []
        with pytest.raises(ValueError, match="Preview again"):
            service.invoke("system.plugins.sandbox.remove", {"confirmation_id": "0" * 64})
        # Taking nothing from a plugin, it is allowed while automation may not install.
        result = service.invoke(
            "system.plugins.sandbox.remove", {"confirmation_id": preview["confirmation_id"]}
        )
        assert result["runtime_removed"] is True and not runtime.parent.exists()
        assert result["message"].startswith("Removed the runtime folder")
    finally:
        service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    assert main(["automation", "call", "system.plugins.sandbox.preview", "--input", "{}"]) == 0
    assert json.loads(capsys.readouterr().out)["empty"] is True
