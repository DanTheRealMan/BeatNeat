from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.saved_views import SavedViews
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.writer_lease import WriterLeaseUnavailableError

pytestmark = pytest.mark.allow_loopback
_TOKEN = "synthetic-saved-views-token"
_HEADERS = {"Authorization": f"Bearer {_TOKEN}"}
_PREFIX = "library.saved_views"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-saved-views")
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def test_saved_view_contract_across_service_http_mcp_and_cli(
    service: AutomationService,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = {
        "name": "Curated library",
        "layout": {"source": "tracks", "columns": ["filename", "title", "audio_integrity"]},
    }
    saved = service.invoke(f"{_PREFIX}.save", {"view": view})
    identity = {"view_id": saved["view_id"]}
    page = service.invoke(f"{_PREFIX}.read", identity)
    assert page["total"] == 1
    assert [column["key"] for column in page["columns"]] == view["layout"]["columns"]
    assert len(page["rows"][0]) == 3
    with TestClient(create_api_app(service, api_token=_TOKEN)) as client:
        listed = client.post(
            "/v1/library/saved-views/list", json={"source": "tracks"}, headers=_HEADERS
        )
        assert listed.status_code == 200, listed.text
        assert listed.json()["items"] == [saved]
        read = client.post("/v1/library/saved-views/read", json=identity, headers=_HEADERS)
        assert read.status_code == 200, read.text
        assert read.json() == page
        invalid = client.post(
            "/v1/library/saved-views/read", json={**identity, "limit": True}, headers=_HEADERS
        )
        assert invalid.status_code == 422
        target = tmp_path / "report.csv"
        exported = client.post(
            "/v1/library/saved-views/export",
            json={**identity, "target": str(target)},
            headers=_HEADERS,
        )
        assert exported.status_code == 200, exported.text
        run = exported.json()
        generic_target = tmp_path / "generic-http.csv"
        generic = client.post(
            f"/v1/operations/{_PREFIX}.export",
            json={"arguments": {**identity, "target": str(generic_target)}},
            headers=_HEADERS,
        )
        assert generic.status_code == 200, generic.text
        assert generic.json()["operation"] == f"{_PREFIX}.export" and generic.json()["run_id"]
        assert generic.json()["result"]["record_count"] == 1
        assert run["operation"] == f"{_PREFIX}.export" and run["run_id"]
        assert run["result"]["record_count"] == 1
        assert target.read_text(encoding="utf-8-sig").splitlines()[0] == (
            "Filename,Title,Audio integrity"
        )

    server = create_mcp_server(service)

    async def call_mcp(tool: str, arguments: dict[str, Any]) -> Any:
        async with Client(server) as client:
            return await client.call_tool(tool, arguments)

    mcp_result = asyncio.run(call_mcp("library_saved_views_read", identity))
    assert not mcp_result.is_error
    assert json.loads(mcp_result.content[0].text) == page
    mcp_export = asyncio.run(
        call_mcp(
            "operation_call",
            {
                "operation": f"{_PREFIX}.export",
                "arguments": {**identity, "target": str(tmp_path / "generic-mcp.csv")},
            },
        )
    )
    assert not mcp_export.is_error
    mcp_run = json.loads(mcp_export.content[0].text)
    assert mcp_run["operation"] == f"{_PREFIX}.export" and mcp_run["run_id"]
    assert mcp_run["result"]["record_count"] == 1

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: service.paths))
    assert main(["automation", "call", f"{_PREFIX}.read", "--input", json.dumps(identity)]) == 0
    assert json.loads(capsys.readouterr().out) == page
    cli_arguments = {**identity, "target": str(tmp_path / "cli.csv")}
    assert (
        main(["automation", "call", f"{_PREFIX}.export", "--input", json.dumps(cli_arguments)]) == 0
    )
    cli_run = json.loads(capsys.readouterr().out)
    assert cli_run["operation"] == f"{_PREFIX}.export" and cli_run["run_id"]
    assert cli_run["result"]["record_count"] == 1

    assert service.invoke(
        f"{_PREFIX}.delete", {**identity, "expected_revision": saved["revision"]}
    ) == {**identity, "status": "deleted"}
    with pytest.raises(ValueError, match="could not be found"):
        service.invoke(f"{_PREFIX}.read", identity)


def test_review_filters_are_named_preferences_only(service: AutomationService) -> None:
    source = {"source": "review"}
    request = {
        "view": {
            "name": "Album review",
            "layout": {
                **source,
                "state": "decide",
                "text": "  station    to  station ",
                "facets": ["issue:low", "change:album", "issue:low"],
            },
        }
    }
    stored = service.invoke(f"{_PREFIX}.save", request)
    assert stored["layout"] == {
        **source,
        "state": "decide",
        "text": "station to station",
        "facets": ["change:album", "issue:low"],
    }
    views = service.invoke(f"{_PREFIX}.list", source)
    assert views["items"] == [stored] and views["columns"] == []
    assert service.invoke(f"{_PREFIX}.list", {"source": "tracks"})["items"] == []
    with pytest.raises(ValueError, match="Review filter presets"):
        service.invoke(f"{_PREFIX}.read", {"view_id": stored["view_id"]})
    with pytest.raises(ValueError):
        service.invoke(
            f"{_PREFIX}.save",
            {"view": {"name": "Bad", "layout": {**source, "facets": ["../dossier"]}}},
        )


def test_view_selection_and_preference_writes_fail_closed(service: AutomationService) -> None:
    layout = {"source": "tracks", "columns": ["title"]}
    saved = service.invoke(f"{_PREFIX}.save", {"view": {"name": "Original", "layout": layout}})
    for arguments in ({}, {"view_id": saved["view_id"], "layout": layout}):
        with pytest.raises(ValueError, match="saved view ID or provide a draft"):
            service.invoke(f"{_PREFIX}.read", arguments)

    service.derived_writes_gate = lambda: False
    with pytest.raises(WriterLeaseUnavailableError):
        service.invoke(f"{_PREFIX}.save", {"view": {"name": "Refused", "layout": layout}})
    with pytest.raises(WriterLeaseUnavailableError):
        service.invoke(
            f"{_PREFIX}.delete",
            {"view_id": saved["view_id"], "expected_revision": saved["revision"]},
        )
    assert service.invoke(f"{_PREFIX}.list", {"source": "tracks"})["items"] == [saved]
    assert service.invoke(f"{_PREFIX}.read", {"view_id": saved["view_id"]})["total"] == 1


def test_older_track_sort_uses_a_column_key_when_stored(service: AutomationService) -> None:
    saved = service.invoke(
        f"{_PREFIX}.save",
        {"view": {"name": "Artists", "layout": {"source": "tracks", "sort_column": 2}}},
    )
    assert saved["layout"]["sort_key"] == "artist"
    assert "sort_column" not in saved["layout"]
    assert service.invoke(f"{_PREFIX}.list", {"source": "tracks"})["items"] == [saved]


def test_views_without_an_exact_plex_reader_hide_unavailable_columns(
    service: AutomationService,
) -> None:
    listing = service.invoke(f"{_PREFIX}.list", {"source": "tracks"})
    assert not any(column["key"].startswith("plex_") for column in listing["columns"])
    assert "Plex facts" in listing["columns_message"]
    page = service.invoke(
        f"{_PREFIX}.read",
        {"layout": {"source": "tracks", "columns": ["title", "plex_rating"]}},
    )
    assert [column["key"] for column in page["columns"]] == ["title"]
    assert len(page["rows"][0]) == 1


def test_export_stop_and_continue_keep_the_original_view_and_destination(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    advance = threading.Event()
    original = SavedViews._track_rows
    rendered: list[int] = []

    def gated(self, rows, layout):
        started.set()
        if not advance.wait(timeout=10):
            raise TimeoutError("The test never released its synthetic projection.")
        rendered.extend(row["_inventory_id"] for row in rows)
        return original(self, rows, layout)

    monkeypatch.setattr(SavedViews, "_track_rows", gated)
    preference = service.invoke(
        f"{_PREFIX}.save",
        {"view": {"name": "CSV view", "layout": {"source": "tracks", "columns": ["filename"]}}},
    )
    service.operation_runs.background = True
    output = tmp_path / "export.csv"
    document = service.submit_operation_run(
        f"{_PREFIX}.export",
        {"target": str(output), "view_id": preference["view_id"]},
    )
    run_id = document["run_id"]
    try:
        assert started.wait(timeout=10)
        assert not output.exists()
        service.stop_operation_run(run_id)
    finally:
        advance.set()
    paused = service.get_operation_run(run_id, wait_seconds=10)
    assert paused["status"] == "paused" and paused["stop_reason"] == "paused", paused
    assert paused["progress"]["done"] == paused["progress"]["total"] == 1
    assert not output.exists()
    with pytest.raises(ValueError, match="original saved view and CSV destination"):
        service.resume_operation_run(run_id, arguments={"target": str(tmp_path / "other.csv")})
    service.invoke(
        f"{_PREFIX}.delete",
        {"view_id": preference["view_id"], "expected_revision": preference["revision"]},
    )
    service.resume_operation_run(run_id)
    finished = service.get_operation_run(run_id, wait_seconds=10)
    assert finished["status"] == "completed" and finished["run_id"] == run_id, finished
    assert finished["result"]["record_count"] == 1
    assert len(rendered) == 1
    assert output.read_text(encoding="utf-8-sig").splitlines()[0] == "Filename"
