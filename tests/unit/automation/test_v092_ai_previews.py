"""An AI app may prepare the person's approved changes without extending that decision."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from sqlalchemy import select
from tests.unit.automation.test_review_album_mode import album as album
from tests.unit.automation.test_v092_review_recording import _OTHER, _PRINT, _row, _sound, _writing
from tests.unit.automation.test_v092_writer_recording import _legacy_cover, _outside_picture

from beatneat.automation.ai_app_limits import PREPARES, REFUSED_CODE, allowed_while_off
from beatneat.automation.interface_map import mcp_tools
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService, capability_effects, changes_library
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.pipeline import FingerprintState

pytestmark = [pytest.mark.ai_apps_default, pytest.mark.allow_loopback]

_PREVIEWS = ("review.apply.preview", "review.apply.bulk_preview", "review.album.apply.preview")


@pytest.mark.parametrize("operation", _PREVIEWS)
def test_app_can_prepare_review_on_a_read_only_server(operation: str) -> None:
    assert not changes_library(operation)
    assert capability_effects()[operation] == "read-only"
    assert mcp_tools()[operation.replace(".", "_")].annotations.read_only_hint is True
    assert operation in PREPARES
    assert operation in allowed_while_off()
    assert operation.replace("preview", "execute") not in allowed_while_off()


type Album = tuple[AutomationService, tuple[Path, ...], Path]


def _decisions(service: AutomationService) -> bytes:
    # Snapshot every stored column, including facts, times and the decision and batch IDs.
    table = ReviewDecisionModel.__table__
    with service.session_factory() as session:
        rows = session.execute(select(table).order_by(ReviewDecisionModel.id)).all()
        assert len(rows) >= 2
        return json.dumps([tuple(row) for row in rows], default=str).encode()


def _approved(service: AutomationService, paths: tuple[Path, ...]) -> list[dict[str, str]]:
    with service.session_factory() as session:
        repository = IdentificationReviewRepository(session)
        selections = []
        for path in paths:
            decision = repository.get_latest_decision(path)
            assert decision is not None
            assert repository.get_approved_decision(path, decision.candidate_id) == decision
            selections.append({"path": str(path), "candidate_id": decision.candidate_id})
        return selections


async def _writes_still_refused(
    client: Any, selections: list[dict[str, str]], scope: dict[str, Any], confirmation: str
) -> None:
    item = selections[0]
    path = item["path"]
    # Supply the real confirmation for whichever of the three previews we just used.
    confirm = {"confirmation_id": confirmation}
    writes: dict[str, dict[str, Any]] = {
        "review.apply.execute": {**item, **confirm},
        "review.apply.bulk_execute": {"selections": selections, **confirm},
        "review.album.apply.execute": {**scope, **confirm},
        "review.approve": item,
        "review.approve_values": {"path": path, "title": "Other", "evidence_note": "Other copy"},
        "review.approve_as_is": {"selections": selections},
        "review.approve_all": {},
        "review.approve_all.confirmed": confirm,
        "review.album.approve": scope,
        "review.decisions.record": {"path": path, "kind": "keep", "note": "My choice"},
        "review.unapprove": {"path": path},
        "settings.update": {"changes": {"preferred_genres": []}},
    }
    for operation, arguments in writes.items():
        run = {"operation": operation, "arguments": arguments}
        for tool, payload in (
            (operation.replace(".", "_"), arguments),
            ("operation_call", run),
            ("operations_runs_submit", run),
            ("operation_call", {"operation": "operations.runs.submit", "arguments": run}),
        ):
            result = await client.call_tool(tool, payload)
            assert result.is_error, (tool, operation)
            detail = json.loads(result.content[0].text.partition(": ")[2])
            assert (detail["status"], detail["error"]) == (403, REFUSED_CODE), (tool, operation)


@pytest.mark.parametrize("operation", _PREVIEWS)
@pytest.mark.parametrize("sound", [_PRINT, _OTHER, None], ids=["match", "different", "unknown"])
def test_preview_observes_a_recording_without_deciding_for_the_listener(
    album: Album, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str, sound: str | None
) -> None:
    service, (first, second, _), _other = album
    assert not service.ai_app_access().may_apply
    service.update_settings(
        {"backup_directory": str(tmp_path / "backups"), "path_update_mode": "keep_current"}
    )
    record = _row(service, first)
    with service.session_factory.begin() as session:
        row = session.get(InventoryRecordModel, record.id)
        assert row is not None
        row.fingerprint_state = FingerprintState.READY.value
        row.fingerprint, row.fingerprint_duration_seconds = _PRINT, 52.0
    path = {"path": str(first)}
    inspection = service.invoke("review.album.inspect", path)
    approved = service.invoke(
        "review.album.approve", {**path, "review_id": inspection["review_id"]}
    )
    assert approved["approved"] == 2
    selections = _approved(service, (first, second))
    prior = _decisions(service)
    _outside_picture(first)
    if sound != _PRINT:
        # Preserve a pending recording check saved by an earlier cover writer.
        _legacy_cover(service, first, tmp_path, "blue")
    initial = _row(service, first)
    assert initial.recording_check_pending == (sound != _PRINT)
    before = (first.read_bytes(), second.read_bytes())
    scope = {**path, "review_id": service.invoke("review.album.inspect", path)["review_id"]}
    arguments: dict[str, Any] = {
        "review.apply.preview": selections[0],
        "review.apply.bulk_preview": {"selections": selections},
        "review.album.apply.preview": scope,
    }[operation]
    reads = _sound(monkeypatch, sound)

    async def exercise() -> None:
        async with Client(create_mcp_server(service)) as client:
            preview = await client.call_tool(operation.replace(".", "_"), arguments)
            assert reads == [first], (operation, preview)
            if sound == _PRINT:
                assert not preview.is_error, preview
                confirmation = preview.structured_content["confirmation_id"]
                assert confirmation
                assert _decisions(service) == prior
                await _writes_still_refused(client, selections, scope, confirmation)
            elif operation == "review.apply.bulk_preview" and not preview.is_error:
                assert preview.structured_content["refused"][0]["path"] == str(first)
            else:
                assert preview.is_error

    with _writing(service):
        asyncio.run(exercise())
    current = _row(service, first)
    if sound == _PRINT and operation == "review.album.apply.preview":
        # The outside edit changed the stamps that are part of review_id.
        # Even the writer defers this refresh to the confirmed album execution.
        assert current == initial
        assert service.invoke("review.album.inspect", path)["review_id"] == scope["review_id"]
    elif sound == _PRINT:
        assert (current.size_bytes, current.modified_time_ns) == (
            first.stat().st_size,
            first.stat().st_mtime_ns,
        )
        assert current.modified_time_ns != initial.modified_time_ns
    else:
        assert current.recording_check_pending
        assert current.unresolved_reason == initial.unresolved_reason
    assert current.fingerprint == _PRINT
    assert (first.read_bytes(), second.read_bytes()) == before
    assert _approved(service, (first, second)) == selections
    assert _decisions(service) == prior
    assert not service.ai_app_access().may_apply


def test_read_only_previews_still_require_their_inputs(tmp_path: Path) -> None:
    from tests.unit.automation.test_v0769_writer_readiness import _pair

    from beatneat import cli

    owner, service, holder = _pair(tmp_path)
    lease = cli._start_writer_lease(service, "automation MCP server", "automation mcp")
    try:
        assert not lease.held and not service.ai_app_access().may_apply

        async def exercise() -> None:
            async with Client(create_mcp_server(service)) as client:
                for operation in _PREVIEWS:
                    for tool, arguments in (
                        (operation.replace(".", "_"), {}),
                        ("operation_call", {"operation": operation, "arguments": {}}),
                    ):
                        result = await client.call_tool(tool, arguments)
                        assert result.is_error
                        assert "writer_lease_unavailable" not in result.content[0].text

        asyncio.run(exercise())
    finally:
        lease.stop()
        holder.stop()
        service.close()
        owner.close()


def test_preview_does_not_create_the_missing_decision(album: Album) -> None:
    service, (first, second, _), _other = album
    assert not service.ai_app_access().may_apply
    selections = []
    with service.session_factory() as session:
        repository = IdentificationReviewRepository(session)
        for path in (first, second):
            item = repository.get_queue_item(path)
            assert item is not None and item.top_candidate_id
            assert repository.get_latest_decision(path) is None
            selections.append({"path": str(path), "candidate_id": item.top_candidate_id})
    path_arg = {"path": str(first)}
    scope = service.invoke("review.album.inspect", path_arg)
    arguments = (
        selections[0],
        {"selections": selections},
        {**path_arg, "review_id": scope["review_id"]},
    )
    originals = (first.read_bytes(), second.read_bytes())

    async def exercise() -> None:
        async with Client(create_mcp_server(service)) as client:
            for operation, payload in zip(_PREVIEWS, arguments, strict=True):
                result = await client.call_tool(
                    "operation_call", {"operation": operation, "arguments": payload}
                )
                if not result.is_error:
                    assert operation == "review.apply.bulk_preview"
                    assert len(result.structured_content["refused"]) == 2
                else:
                    assert REFUSED_CODE not in result.content[0].text
                with service.session_factory() as session:
                    repository = IdentificationReviewRepository(session)
                    assert repository.get_latest_decision(first) is None
                    assert repository.get_latest_decision(second) is None

    asyncio.run(exercise())
    assert (first.read_bytes(), second.read_bytes()) == originals
