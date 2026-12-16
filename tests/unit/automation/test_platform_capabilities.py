"""Platform limits come from the shared catalog without probing the host."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute

from beatneat import optional_addons
from beatneat.automation import service as service_module
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> AutomationService:
    # The existing SQLite summary is independent of the platform document.
    monkeypatch.setattr(service_module, "_sqlite_library_summary", lambda _folder: {})
    service = AutomationService.__new__(AutomationService)
    service.writer_readiness = None
    return service


@pytest.mark.parametrize(
    ("sys_platform", "family", "validation", "backends", "windows_only"),
    [
        ("win32", "windows", "desktop_validated", ["Windows Credential Manager"], "conditional"),
        ("linux", "linux", "ci_tested", ["Secret Service", "KWallet"], "unavailable"),
        ("darwin", "macos", "native_validation_pending", ["macOS Keychain"], "unavailable"),
        ("freebsd15", "other", "unverified", [], "unavailable"),
    ],
)
def test_platform_capabilities_report_validation_and_limits(
    monkeypatch: pytest.MonkeyPatch,
    service: AutomationService,
    sys_platform: str,
    family: str,
    validation: str,
    backends: list[str],
    windows_only: str,
) -> None:
    monkeypatch.setattr(service_module, "sys", SimpleNamespace(platform=sys_platform))
    platform = service.invoke("system.capabilities")["platform"]
    assert platform["family"] == family
    assert platform["validation"] == validation
    features = platform["features"]
    assert features["credential_store"]["typical_backends"] == backends
    assert features["handle_verified_removal"]["status"] == windows_only
    assert features["network_share_detection"]["status"] == windows_only
    for name in (
        "desktop",
        "playback",
        "credential_store",
        "native_trash",
        "no_replace_promotion",
        "fpcalc",
        "ffmpeg",
    ):
        assert features[name]["status"] == "conditional"
    assert all(feature["reason"].strip() for feature in features.values())


def test_transports_return_the_shared_platform_document_without_listening(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    service: AutomationService,
) -> None:
    monkeypatch.setattr(service_module, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(
        optional_addons, "find_spec", lambda module: object() if module == "numpy" else None
    )
    app = create_api_app(service, api_token="synthetic-token")
    route = next(
        route
        for route in app.routes
        if isinstance(route, APIRoute) and route.path == "/v1/capabilities"
    )
    mcp = create_mcp_server(service)
    tool = mcp._tool_manager.get_tool("system_capabilities")
    assert tool is not None
    monkeypatch.setattr(AutomationService, "open", lambda **_kwargs: service)
    monkeypatch.setattr(AutomationService, "close", lambda _self: None)
    assert main(["automation", "capabilities", "--json"]) == 0
    cli = json.loads(capsys.readouterr().out)
    expected = service.capabilities()["platform"]
    http, mcp_result = route.endpoint(), tool.fn()
    assert http["platform"] == mcp_result["platform"] == cli["platform"] == expected
    addons = http["optional_addons"]
    assert addons == mcp_result["optional_addons"] == cli["optional_addons"]
    assert {row["extra"]: row["installed"] for row in addons} == {
        "audio-analysis": True,
        "speech": False,
        "mood": False,
        "plugins": False,
    }
    assert addons[-1]["manage"] == optional_addons.ADDON_SETUP_GUIDE
    # 0.8.62: the layers around a plugin, the same through every interface.
    isolation = http["isolation"]
    assert isolation == mcp_result["isolation"] == cli["isolation"]
    assert set(isolation) == {"wasm", "os", "os_full", "enforcement", "missing"}
    assert isinstance(isolation["missing"], list)
    # What this system offers stays a candidate until a plugin host here confirmed it.
    assert isolation["enforcement"] in {"candidate", "verified"}
    assert "guided uv installer" in addons[-1]["reason"]


def test_headless_image_reports_its_limits_without_changing_available_operations(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.delenv("BEATNEAT_CONTAINER_PROFILE", raising=False)
    native = service.capabilities()
    monkeypatch.setenv("BEATNEAT_CONTAINER_PROFILE", "headless")
    container = service.capabilities()
    platform = container["platform"]
    assert native["platform"]["family"] == "linux"
    assert platform["family"] == "docker"
    assert platform["validation"] == "container_validated"
    assert container["operations"] == native["operations"]
    for feature in ("desktop", "playback", "credential_store", "native_trash"):
        assert platform["features"][feature]["status"] == "unavailable"
        assert platform["features"][feature]["reason"].strip()
    assert platform["features"]["fpcalc"]["status"] == "conditional"

    monkeypatch.setattr(service_module, "sys", SimpleNamespace(platform="win32"))
    assert service.capabilities()["platform"]["family"] == "windows"
