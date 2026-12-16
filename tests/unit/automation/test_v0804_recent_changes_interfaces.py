"""0.8.4: ``history.recent_changes`` on every interface (HTTP, MCP, the generic call and the
terminal): the rows the desktop's Home shows, from a real Apply and Undo in the UAT sandbox, with
the row the latest Undo would reverse. Read-only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat import cli
from beatneat.application.home_overview import BATCH_GAP, read_home_overview
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.file_transaction_repository import FileTransactionEventStore

pytestmark = pytest.mark.allow_loopback

TOKEN = "recent-changes-0804-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
OPERATION = "history.recent_changes"


@pytest.fixture
def seeded(tmp_path: Path) -> UatSeedResult:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0804-recent-changes")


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


def _apply(seeded: UatSeedResult, service: AutomationService) -> str:
    service.approve(seeded.source_path, seeded.candidate_id)
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    receipt = service.execute_review_apply(
        seeded.source_path, seeded.candidate_id, confirmation_id=str(preview["confirmation_id"])
    )
    return str(receipt["operation_id"])


def _events(service: AutomationService) -> int:
    return len(FileTransactionEventStore(service.session_factory).list_recent(limit=1_000))


def test_the_catalog_declares_a_read_only_operation(service: AutomationService) -> None:
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    entry = capabilities[OPERATION]
    assert entry["group"] == "history"
    assert entry["mutates_media"] is False and entry["mutates_database"] is False
    assert entry["uses_network"] is False and entry["confirmation"] == "none"
    assert "Home" in entry["summary"]


def test_an_empty_history_has_no_rows_and_nothing_to_undo(service: AutomationService) -> None:
    result = service.invoke(OPERATION, {})

    assert result["changes"] == [] and result["latest_undo"] is None
    assert result["limit"] == 6 and result["media_changed"] is False
    assert result["folding"] == {"batch_gap_seconds": int(BATCH_GAP.total_seconds())}


def test_http_mcp_and_the_generic_call_return_homes_rows_after_an_apply_and_its_undo(
    seeded: UatSeedResult, service: AutomationService
) -> None:
    operation_id = _apply(seeded, service)

    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        applied = client.post("/v1/history/recent-changes", json={}, headers=HEADERS)
        assert applied.status_code == 200, applied.text
        unauthorized = client.post("/v1/history/recent-changes", json={})
        assert unauthorized.status_code == 401
        for body in ({"limit": 0}, {"limit": 51}, {"since": "today"}):
            refused = client.post("/v1/history/recent-changes", json=body, headers=HEADERS)
            assert refused.status_code == 422, (body, refused.text)
    rows = applied.json()["changes"]
    assert len(rows) == 1
    row = rows[0]
    assert row["title"] == "Wrote 1 track"
    assert row["category"] == "tags" and row["journal"] == "file" and not row["is_undo"]
    assert row["operation_id"] == operation_id and row["operation_ids"] == [operation_id]
    assert row["count"] == 1 and not row["undone"]
    assert row["first_at"].endswith("+00:00") and row["path"]
    # The latest Undo of the file journal would reverse exactly this row.
    assert row["latest_undo"] is True and row["undo_operation"] == "review.undo"
    assert applied.json()["latest_undo"] == {
        "index": 0,
        "journal": "file",
        "operation_id": operation_id,
        "operation": "review.undo",
    }

    # The same rows as the desktop's Home reads.
    home = read_home_overview(service.session_factory).changes
    assert [(change.journal, change.operation_ids, change.count) for change in home] == [
        (item["journal"], tuple(item["operation_ids"]), item["count"]) for item in rows
    ]

    # MCP and the generic call give the same result.
    mcp = _mcp(create_mcp_server(service), "history_recent_changes", {})
    assert not mcp.is_error, _text(mcp)
    assert json.loads(_text(mcp)) == applied.json()
    assert service.invoke(OPERATION, {"limit": 6}) == applied.json()

    # Reading changed nothing.
    before = _events(service)
    service.invoke(OPERATION, {"limit": 50})
    assert _events(service) == before

    service.undo_review_apply(operation_id)
    undone = service.invoke(OPERATION, {})
    assert [(item["title"], item["is_undo"], item["undone"]) for item in undone["changes"]] == [
        ("Restored 1 track", True, False),
        ("Wrote 1 track", False, True),
    ]
    # An Undo row is never undone again, and the reversed Apply offers no Undo.
    assert [item["latest_undo"] for item in undone["changes"]] == [False, False]
    assert undone["latest_undo"] is None
    home = read_home_overview(service.session_factory).changes
    assert [(change.is_undo, change.undone) for change in home] == [(True, False), (False, True)]

    one = service.invoke(OPERATION, {"limit": 1})
    assert [item["title"] for item in one["changes"]] == ["Restored 1 track"]
    with pytest.raises(ValueError, match="limit"):
        service.invoke(OPERATION, {"limit": 0})


def test_the_terminal_reads_the_recent_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))

    assert cli.main(["automation", "call", OPERATION]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["changes"] == [] and result["latest_undo"] is None

    request = tmp_path / "recent.json"
    request.write_text(json.dumps({"limit": 3}), encoding="utf-8")
    assert cli.main(["automation", "call", OPERATION, "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)["limit"] == 3
