"""0.8.37 part AI: the AI evidence operations on the automation service, the HTTP API and MCP.

No provider is reached: with the providers off a run is refused before anything is sent, and the
reads answer from the (empty) database."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.runs import RUN_SPECS
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

OPERATIONS = (
    "library.ai_research_report.run",
    "library.ai_research_report.list",
    "library.cover_reading.run",
    "library.cover_reading.list",
    "library.ai_evidence.spend",
)


def test_the_operations_are_cataloged_with_their_effects_and_runs(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    for name in OPERATIONS:
        assert name in catalog, name
    for name in ("library.ai_research_report.run", "library.cover_reading.run"):
        assert catalog[name]["mutates_media"] is False
        assert catalog[name]["mutates_database"] is True
        assert catalog[name]["uses_network"] is True
        spec = RUN_SPECS[name]
        assert (spec.hooks, spec.items, spec.stop, spec.resume) == (
            "items",
            None,
            "between_items",
            "all",
        )
    for name in ("library.ai_research_report.list", "library.cover_reading.list"):
        assert catalog[name]["mutates_database"] is False
        assert catalog[name]["uses_network"] is False


def test_a_run_with_its_provider_off_is_refused_before_anything_is_sent(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    with pytest.raises(ValueError, match="ai_research_report_provider"):
        service.invoke("library.ai_research_report.run", {"count_only": True})
    with pytest.raises(ValueError, match="ai_cover_reading_provider"):
        service.invoke("library.cover_reading.run", {})
    spend = service.invoke("library.ai_evidence.spend", {})
    assert set(spend["features"]) == {"research_report", "cover_reading"}
    report = spend["features"]["research_report"]
    assert report["provider"] == "off" and report["requests"] == 0 and report["cost_usd"] == 0
    assert report["budget"]["month_usd"] == 20.0 and report["budget"]["item_usd"] == 0.5
    service.update_settings(
        {"ai_research_report_provider": "ollama", "ai_research_report_ollama_model": "m:1"}
    )
    counted = service.invoke("library.ai_research_report.run", {"count_only": True})
    assert counted["selected"] == 0 and counted["count_only"] is True
    assert counted["estimated_cost_ceiling_usd"] == 0.0
    listed = service.invoke(
        "library.ai_research_report.list", {"paths": [str(tmp_path / "M" / "x.mp3")]}
    )
    assert listed["tracks"] == [] and len(listed["not_in_library"]) == 1


def test_the_http_routes_and_mcp_tools_reach_them(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path))
    app = create_api_app(service, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(app) as client:
        refused = client.post(
            "/v1/library/ai-research-report/run", json={"count_only": True}, headers=headers
        )
        assert refused.status_code == 400
        assert "ai_research_report_provider" in refused.json()["detail"]
        bad = client.post("/v1/library/cover-reading/run", json={"limit": 0}, headers=headers)
        assert bad.status_code == 422
        spend = client.get("/v1/library/ai-evidence/spend", headers=headers)
        assert spend.status_code == 200 and "features" in spend.json()
    server = create_mcp_server(service)
    tools = {tool.name for tool in asyncio.run(server.list_tools())}
    assert {name.replace(".", "_") for name in OPERATIONS} <= tools
