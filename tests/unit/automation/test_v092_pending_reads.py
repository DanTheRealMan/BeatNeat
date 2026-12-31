"""A reader can tell when a listener needs to check the recording before approving."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from tests.unit.automation.test_review_album_mode import album as album
from tests.unit.automation.test_v092_review_recording import (
    _PRINT,
    Approval,
    _row,
    _sound,
    _touch,
)
from tests.unit.automation.test_v092_review_recording import approved as approved
from tests.unit.automation.test_v092_writer_recording import _legacy_cover

from beatneat.application.assistant_tools import AssistantToolbox
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel
from beatneat.db.writer_lease import WriterLease
from beatneat.domain.assistant import ToolCall
from beatneat.domain.pipeline import (
    PROPOSAL_CHECK_PENDING,
    RECORDING_CHECK_REASONS,
    FingerprintState,
)

_FLAG = "recording_check_pending"


def _mark(service: AutomationService, path: Path, reason: str | None) -> None:
    record = _row(service, path)
    with service.session_factory.begin() as session:
        row = session.get(InventoryRecordModel, record.id)
        assert row is not None
        row.unresolved_reason = reason


def test_every_pending_reason_is_reported_on_the_same_reads_without_measuring(
    approved: Approval, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed, service = approved
    path = seed.source_path
    reads = _sound(monkeypatch, None)
    for reason in (*RECORDING_CHECK_REASONS, None, "Check the recording."):
        _mark(service, path, reason)
        before = _row(service, path)
        pending = before.recording_check_pending
        page = service.invoke("review.queue.page", {"state": "approved"})["rows"]
        listing = service.invoke("review.queue.list", {})["items"]
        detail = service.invoke("library.inventory.get", {"path": str(path)})
        for row in (page[0], listing[0], detail):
            assert row["path"] == str(path)
            assert row[_FLAG] is pending
        assert not reads and before == _row(service, path)


def test_assistant_track_and_queue_keep_the_flag_without_disclosing_paths(
    approved: Approval, tmp_path: Path
) -> None:
    seed, service = approved
    source = seed.source_path
    service.unapprove(source)
    _touch(source)
    _legacy_cover(service, source, tmp_path, "blue")
    toolbox = AssistantToolbox(service.invoke)
    reference = toolbox.track_reference(str(source))
    for pending in (True, False):
        detail = toolbox.run(ToolCall("details", "track_details", {"track": reference}))
        queue = toolbox.run(ToolCall("queue", "review_queue", {}))
        for outcome in (detail, queue):
            assert not outcome.result.is_error
            assert source.name not in outcome.result.content
        assert json.loads(detail.result.content)[_FLAG] is pending
        assert json.loads(queue.result.content)["proposals"][0][_FLAG] is pending
        _mark(service, source, None)


@pytest.mark.ai_apps_default
@pytest.mark.allow_loopback
def test_pending_check_is_readable_through_http_mcp_and_the_local_command(
    approved: Approval,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seed, service = approved
    path = seed.source_path
    _mark(service, path, PROPOSAL_CHECK_PENDING)
    assert not service.ai_app_access().may_apply
    track = {"path": str(path)}
    page = {"state": "approved"}
    before = _row(service, path)
    reads = _sound(monkeypatch, None)
    with TestClient(create_api_app(service, api_token="test-key")) as client:
        client.headers.update({"Authorization": "Bearer test-key"})
        assert client.get("/v1/library/inventory/item", params=track).json()[_FLAG] is True
        assert client.post("/v1/review/queue/page", json=page).json()["rows"][0][_FLAG] is True
        assert client.get("/v1/review").json()["items"][0][_FLAG] is True

    async def exercise() -> None:
        async with Client(create_mcp_server(service)) as client:
            for tool, arguments, key in (
                ("library_get_inventory", track, None),
                ("review_queue_page", page, "rows"),
                ("review_list", {}, "items"),
            ):
                reply = await client.call_tool(tool, arguments)
                assert not reply.is_error
                result = reply.structured_content
                assert (result if key is None else result[key][0])[_FLAG] is True

    asyncio.run(exercise())
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seed.app_paths))
    for operation, arguments, key in (
        ("library.inventory.get", track, None),
        ("review.queue.page", page, "rows"),
        ("review.queue.list", {}, "items"),
    ):
        assert main(["automation", "call", operation, "--input", json.dumps(arguments)]) == 0
        result = json.loads(capsys.readouterr().out)
        assert (result if key is None else result[key][0])[_FLAG] is True
    assert not reads and _row(service, path) == before


def test_matching_check_does_not_invalidate_the_album_confirmation(
    album: tuple[AutomationService, tuple[Path, ...], Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, (first, second, outlier), other = album
    service.update_settings(
        {"backup_directory": str(tmp_path / "backups"), "path_update_mode": "keep_current"}
    )
    identity = _row(service, first).id
    with service.session_factory.begin() as session:
        row = session.get(InventoryRecordModel, identity)
        assert row is not None
        row.fingerprint_state = FingerprintState.READY.value
        row.fingerprint, row.fingerprint_duration_seconds = _PRINT, 52.0
    path = {"path": str(first)}
    view = service.invoke("review.album.inspect", path)
    approved = service.invoke("review.album.approve", {**path, "review_id": view["review_id"]})
    assert approved["approved"] == 2
    _touch(first)
    _legacy_cover(service, first, tmp_path, "blue")
    before = {p: p.read_bytes() for p in (first, second, outlier, other)}
    reads = _sound(monkeypatch, _PRINT)
    marked = service.invoke("review.album.inspect", path)
    assert [t["proposal"][_FLAG] for t in marked["tracks"]] == [True, False, False]
    assert not reads
    scope = {**path, "review_id": marked["review_id"]}
    lease = WriterLease(service.engine, kind="test", acquire_in_background=False)
    try:
        assert lease.start()
        service.writer_lease = lease
        preview = service.invoke("review.album.apply.preview", scope)
        assert reads == [first]
        checked = service.invoke("review.album.inspect", path)
        assert checked["tracks"][0]["proposal"][_FLAG] is False
        assert checked["review_id"] == marked["review_id"]
        result = service.invoke(
            "review.album.apply.execute",
            {**scope, "confirmation_id": preview["confirmation_id"]},
        )
        assert len(result["member_receipts"]) == 2
        assert first.read_bytes() != before[first] and second.read_bytes() != before[second]
        assert outlier.read_bytes() == before[outlier] and other.read_bytes() == before[other]
        service.undo_bulk_review_apply(result["operation_id"])
        assert all(p.read_bytes() == content for p, content in before.items())
    finally:
        lease.stop()
        service.writer_lease = None
