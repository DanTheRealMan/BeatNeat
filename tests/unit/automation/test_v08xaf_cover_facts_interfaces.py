"""The cover facts (0.8.14) on every interface: the HTTP API, MCP, the generic call and the
terminal read, start, report, cancel and summarize the same way; the settings round-trip.
Temporary synthetic files only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.automation.cover_facts_support import picture, track

from beatneat import cli
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

TOKEN = "cover-facts-af-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def _seed(paths: AppPaths, music: Path) -> None:
    track(music / "A" / "01.mp3", title="One", cover=picture(600, seed=1))
    track(music / "A" / "02.mp3", title="Two", cover=picture(200, seed=2))
    track(music / "B" / "01.mp3", title="Solo", album="Small", cover=picture(120, seed=3))
    service = AutomationService.open(paths)
    try:
        service.add_root(music)
        service.update_settings({"cover_facts_at_scan": "off"})
        service.scan(roots=[music])
    finally:
        service.close()


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    paths = AppPaths.from_base(tmp_path / "app")
    _seed(paths, tmp_path / "Music")
    opened = AutomationService.open(paths)
    try:
        yield opened
    finally:
        opened.close()


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def _json(result: Any) -> Any:
    return json.loads("".join(getattr(item, "text", "") for item in result.content))


def test_http_reads_reports_and_summarizes(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        status = client.get("/v1/library/cover-facts/status", headers=HEADERS)
        assert status.status_code == 200, status.text
        assert status.json()["coverage"]["tracks_without_facts"] == 3
        counted = client.post(
            "/v1/library/cover-facts/read", json={"count_only": True}, headers=HEADERS
        )
        assert counted.status_code == 200 and counted.json()["selected"] == 3
        refused = client.post("/v1/library/cover-facts/read", json={"workers": 9}, headers=HEADERS)
        assert refused.status_code == 422
        unknown = client.post("/v1/library/cover-facts/read", json={"odd": 1}, headers=HEADERS)
        assert unknown.status_code == 422
        read = client.post("/v1/library/cover-facts/read", json={"workers": 1}, headers=HEADERS)
        assert read.status_code == 200, read.text
        assert read.json()["stored"] == 3 and read.json()["workers"] == 1
        summary = client.post(
            "/v1/library/cover-facts/summary", json={"filter": "all"}, headers=HEADERS
        )
        assert summary.status_code == 200, summary.text
        body = summary.json()
        assert body["total"] == 2 and body["mixed_albums"] == 1 and body["small_albums"] == 1
        small = client.post(
            "/v1/library/cover-facts/summary", json={"filter": "small"}, headers=HEADERS
        )
        assert [row["album"] for row in small.json()["albums"]] == ["Small"]
        cancelled = client.post("/v1/library/cover-facts/cancel", headers=HEADERS)
        assert cancelled.status_code == 200 and cancelled.json() == {"cancelled": [], "count": 0}
        started = client.post(
            "/v1/library/cover-facts/start", json={"reread": True}, headers=HEADERS
        )
        assert started.status_code == 200, started.text
        assert started.json()["started"] and started.json()["run"]["run_id"]
        assert client.get("/v1/library/cover-facts/status").status_code == 401


def test_mcp_tools_do_the_same(service: AutomationService) -> None:
    server = create_mcp_server(service)
    counted = _json(_mcp(server, "library_cover_facts_read", {"count_only": True}))
    assert counted["selected"] == 3
    read = _json(_mcp(server, "library_cover_facts_read", {}))
    assert read["stored"] == 3
    status = _json(_mcp(server, "library_cover_facts_status", {}))
    assert status["coverage"]["tracks_with_facts"] == 3 and not status["running"]
    summary = _json(_mcp(server, "library_cover_facts_summary", {"min_pixels": 700}))
    assert summary["small_albums"] == 2 and summary["min_pixels"] == 700
    assert _json(_mcp(server, "library_cover_facts_cancel", {}))["count"] == 0
    started = _json(_mcp(server, "library_cover_facts_start", {"limit": 1, "reread": True}))
    assert started["run"]["status"] in {"running", "completed", "queued"}


def test_the_generic_call_and_settings(service: AutomationService) -> None:
    assert service.invoke("library.cover_facts.read", {})["stored"] == 3
    updated = service.invoke(
        "settings.update",
        {"changes": {"cover_facts_read_workers": 4, "cover_facts_at_scan": "off"}},
    )
    assert updated["cover_facts_read_workers"] == 4 and updated["cover_facts_at_scan"] == "off"
    assert service.invoke("library.cover_facts.status", {})["workers"] == 4
    with pytest.raises(ValueError):
        service.invoke("settings.update", {"changes": {"cover_facts_read_workers": 0}})


def test_the_terminal_reads_reports_and_summarizes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    _seed(paths, tmp_path / "Music")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    assert cli.main(["automation", "call", "library.cover_facts.status"]) == 0
    assert json.loads(capsys.readouterr().out)["coverage"]["tracks_without_facts"] == 3
    # A one-shot start runs the read in the foreground to its end.
    assert cli.main(["automation", "call", "library.cover_facts.start"]) == 0
    started = json.loads(capsys.readouterr().out)
    assert started["run"]["status"] == "completed"
    request = tmp_path / "summary.json"
    request.write_text(json.dumps({"filter": "mixed"}), encoding="utf-8")
    assert (
        cli.main(
            ["automation", "call", "library.cover_facts.summary", "--input-file", str(request)]
        )
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["total"] == 1 and summary["albums"][0]["album"] == "Glasshouse"
    assert cli.main(["automation", "call", "library.cover_facts.cancel"]) == 0
    assert json.loads(capsys.readouterr().out)["count"] == 0
