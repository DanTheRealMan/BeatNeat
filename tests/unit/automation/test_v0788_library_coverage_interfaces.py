"""0.7.88 part A: library.coverage.audit on every interface, system.status's library_coverage,
the run spec, and a server's automatic rescan after a scan-rule change."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat import cli
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.runs import spec_of
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

TOKEN = "coverage-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def _file(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * 32)
    return path


@pytest.fixture
def paths(tmp_path: Path) -> AppPaths:
    return AppPaths.from_base(tmp_path / "app")


@pytest.fixture
def library(paths: AppPaths, tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    service = AutomationService.open(paths)
    music = tmp_path / "Music"
    _file(music / "Main Library" / "Cracker" / "01 Low.mp3")
    service.add_root(music)
    try:
        yield service, music
    finally:
        service.close()


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def _until(predicate: Callable[[], bool], seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_the_catalog_and_the_run_spec() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    audit = catalog["library.coverage.audit"]
    assert not (audit.mutates_database or audit.mutates_media or audit.uses_network)
    spec = spec_of("library.coverage.audit")
    # 0.8.62: it saves the walk's position (checkpoint hooks), so Continue goes on from there.
    assert (spec.hooks, spec.items, spec.stop, spec.resume, spec.resume_after_stop) == (
        "checkpoint",
        None,
        "between_items",
        "all",
        True,
    )


def test_the_audit_on_every_interface(
    library: tuple[AutomationService, Path],
    paths: AppPaths,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    service, music = library
    service.scan(roots=[music])
    missing = _file(music / "Main Library" / "Cracker" / "01 Low.flac")

    direct = service.invoke("library.coverage.audit", {})
    assert direct["missing_count"] == 1 and direct["missing"]["samples"] == [str(missing)]
    assert direct["rescan"]["needed"] is False
    assert direct["next_steps"][0]["arguments"] == {
        "roots": [str(missing.parent)],
        "recursive": False,
    }
    named = service.invoke(
        "library.coverage.audit",
        {"roots": [str(music / "Main Library")], "sample_limit": 1, "folder_limit": 1},
    )
    assert named["roots"] == [{"path": str(music / "Main Library"), "recursive": True}]

    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post("/v1/library/coverage/audit", json={}, headers=HEADERS)
        assert response.status_code == 200
        assert response.json()["missing_count"] == 1
        refused = client.post(
            "/v1/library/coverage/audit", json={"sample_limit": 0}, headers=HEADERS
        )
        assert refused.status_code == 422

    tool = _mcp(create_mcp_server(service), "library_coverage_audit", {"folder_limit": 5})
    assert not tool.is_error and tool.structured_content["missing_count"] == 1

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    assert cli.main(["automation", "call", "library.coverage.audit"]) == 0
    assert json.loads(capsys.readouterr().out)["missing_count"] == 1


def test_the_audit_as_a_run_stops_between_folders(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    for index in range(450):
        _file(music / f"Folder {index:03d}" / "a.flac")
    stops = {"n": 0}

    def should_stop() -> bool:
        stops["n"] += 1
        return stops["n"] > 300

    progress: list[tuple[int, int, str]] = []
    result = service.library_coverage_audit(
        is_cancelled=should_stop, progress=lambda *update: progress.append(update)
    )
    assert result["status"] == "cancelled" and result["folders_walked"] < 452
    assert progress and "folders" in progress[0][2]


def test_system_status_reports_a_rescan_need(library: tuple[AutomationService, Path]) -> None:
    service, music = library
    first = service.system_status()["library_coverage"]
    assert first["checked"] is False
    assert _until(lambda: service.system_status()["library_coverage"]["checked"])
    status = service.system_status()["library_coverage"]
    # The root was saved but never scanned whole.
    assert status["needed"] is True
    assert status["roots_to_scan"] == [{"path": str(music), "recursive": True}]
    assert status["next_steps"][0]["operation"] == "library.scan"
    assert status["policy"] == "propose"
    service.scan(roots=[music])
    assert service.library_coverage_status()["needed"] is False
    assert service.system_status()["library_coverage"]["needed"] is False


def test_a_server_rescans_automatically_only_when_asked_and_idle(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    submitted: list[tuple[str, dict[str, Any], str]] = []

    def submit(operation: str, arguments: dict[str, Any], *, transport: str) -> dict[str, Any]:
        submitted.append((operation, arguments, transport))
        return {"run_id": "r"}

    monkeypatch.setattr(service.operation_runs, "submit", submit)
    service.writer_readiness = SimpleNamespace(writes_accepted=True)

    service._library_rescan_tick()
    assert submitted == []  # propose (the default) never starts a scan

    service.update_settings({"library_rescan_after_rule_change": "automatic"})
    service.writer_readiness = SimpleNamespace(writes_accepted=False)
    service._library_rescan_tick()
    assert submitted == []  # no writer lease: only proposed

    service.writer_readiness = SimpleNamespace(writes_accepted=True)
    service._library_rescan_tick()
    assert submitted == [
        (
            "library.scan",
            {"roots": [str(music)], "recursive": True},
            "automatic_rescan",
        )
    ]
    service._library_rescan_tick()
    assert len(submitted) == 1  # at most once an hour

    service._auto_rescan_submitted = None
    service.scan(roots=[music])
    service._library_rescan_tick()
    assert len(submitted) == 1  # covered now
