"""0.8.9 (Activity and Tools): ``history.activity`` and ``history.activity.detail`` on every
interface (HTTP, MCP and the generic call): the rows the desktop's Activity shows, from a real
Apply in the UAT sandbox, one row per thing done, and a row's verified steps. Read-only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.db.file_transaction_repository import FileTransactionEventStore

pytestmark = pytest.mark.allow_loopback

TOKEN = "activity-08x-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def seeded(tmp_path: Path) -> UatSeedResult:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v08x-activity")


@pytest.fixture
def service(seeded: UatSeedResult) -> Iterator[AutomationService]:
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


def test_the_catalog_declares_two_read_only_operations(service: AutomationService) -> None:
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    for name in ("history.activity", "history.activity.detail"):
        entry = capabilities[name]
        assert entry["group"] == "history"
        assert entry["mutates_media"] is False and entry["mutates_database"] is False
        assert entry["uses_network"] is False and entry["confirmation"] == "none"
        assert "Activity" in entry["summary"]


def test_an_empty_library_has_no_activity(service: AutomationService) -> None:
    result = service.invoke("history.activity", {})
    titles = [entry["title"] for entry in result["entries"]]
    # The sandbox's seed scanned its folder: one scan row, nothing written.
    assert all(not entry["writes_files"] for entry in result["entries"]), titles
    assert result["filter"] == "everything" and result["media_changed"] is False
    assert result["filters"][0]["key"] == "everything"
    with pytest.raises(ValueError, match="filter"):
        service.invoke("history.activity", {"filter": "everything else"})
    with pytest.raises(ValueError, match="Choose one entry from Activity"):
        service.invoke("history.activity.detail", {"key": "x"})
    with pytest.raises(ValueError, match="no longer in the Activity list"):
        service.invoke("history.activity.detail", {"key": "file:" + "0" * 32})


def test_http_mcp_and_the_generic_call_return_one_row_for_one_apply(
    seeded: UatSeedResult, service: AutomationService
) -> None:
    service.approve(seeded.source_path, seeded.candidate_id)
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    receipt = service.execute_review_apply(
        seeded.source_path, seeded.candidate_id, confirmation_id=str(preview["confirmation_id"])
    )
    operation_id = str(receipt["operation_id"])

    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post(
            "/v1/history/activity", json={"filter": "file_changes"}, headers=HEADERS
        )
        assert response.status_code == 200, response.text
        assert client.post("/v1/history/activity", json={}).status_code == 401
        for body in ({"limit": 0}, {"limit": 1001}, {"filter": "nope"}, {"since": "today"}):
            refused = client.post("/v1/history/activity", json=body, headers=HEADERS)
            assert refused.status_code == 422, (body, refused.text)
        rows = response.json()["entries"]
        assert len(rows) == 1
        row = rows[0]
        assert row["title"] == "Wrote 1 track"
        assert row["operation_ids"] == [operation_id]
        assert row["undo_operation"] == "review.undo" and row["undo_operation_id"] == operation_id
        assert row["at"].endswith("+00:00") and row["writes_files"] is True
        detail = client.post(
            "/v1/history/activity/detail", json={"key": row["key"]}, headers=HEADERS
        )
        assert detail.status_code == 200, detail.text
    steps = detail.json()["steps"]
    assert detail.json()["verified_steps"] == len(steps) >= 7
    assert {step["operation_id"] for step in steps} == {operation_id}
    assert steps[-1]["event_type"] == "COMMITTED"

    mcp = _mcp(create_mcp_server(service), "history_activity", {"filter": "file_changes"})
    assert not mcp.is_error, _text(mcp)
    assert json.loads(_text(mcp))["entries"] == response.json()["entries"]
    mcp_detail = _mcp(create_mcp_server(service), "history_activity_detail", {"key": row["key"]})
    assert json.loads(_text(mcp_detail))["verified_steps"] == len(steps)
    assert service.invoke("history.activity", {"query": "synthetic verified"})["entries"]

    # Reading changed nothing.
    store = FileTransactionEventStore(service.session_factory)
    before = len(store.list_recent(limit=1_000))
    service.invoke("history.activity", {"limit": 1000})
    assert len(store.list_recent(limit=1_000)) == before
