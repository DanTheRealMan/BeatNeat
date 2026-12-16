"""Damaged sources retained for manual review (0.7.40), through the shared automation service.

The synthetic UAT seed's Review proposal is turned into a damaged source by its stored audit, a
second damaged file has no research at all, and a third fails only for a truncated final frame.
Library, Review, Approve All and Full Auto must agree on the one rule (domain.source_damage), and
the HTTP API, MCP and the CLI must return what the shared service returns.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.audio_integrity import AUDIT_VERSION
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.source_damage import DAMAGED_SOURCE_GUIDANCE

MPEG_MISSING = [
    {
        "code": "mpeg_header_missing",
        "severity": "fail",
        "summary": "No consecutive MPEG Layer III audio frames were found near the start.",
    },
    {
        "code": "low_bitrate",
        "severity": "attention",
        "summary": "Bitrate is 32 kbps; review audio quality.",
    },
]
MP4_TRUNCATED = [
    {
        "code": "mp4_structure_invalid",
        "severity": "fail",
        "summary": "The MP4 container or its media-data payload is structurally invalid.",
    }
]
TRUNCATED_FRAME = [
    {
        "code": "truncated_final_frame",
        "severity": "fail",
        "summary": "A final MPEG frame header declares bytes beyond the available audio tail.",
    },
    {
        "code": "very_short_audio",
        "severity": "attention",
        "summary": "Audio duration is only 1.9 seconds.",
    },
]


def _store_audit(service: AutomationService, path: Path, findings: list[dict[str, str]]) -> None:
    state = "fail" if any(item["severity"] == "fail" for item in findings) else "attention"
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        record = repository.get_by_path(path)
        assert record is not None
        assert repository.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=record.size_bytes,
            expected_modified_time_ns=record.modified_time_ns,
            state=state,
            summary=f"{state.title()} · {len(findings)} audit finding(s)",
            findings_document=json.dumps(findings, separators=(",", ":"), sort_keys=True),
            audit_version=AUDIT_VERSION,
            checked_at=datetime(2026, 10, 2, tzinfo=UTC),
        )


def _add_file(service: AutomationService, path: Path, payload: bytes) -> None:
    path.write_bytes(payload)
    identity = path.stat()
    with service.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )


@pytest.fixture
def library(tmp_path: Path) -> tuple[UatSeedResult, AutomationService, Path, Path]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-damaged")
    service = AutomationService.open(seeded.app_paths)
    unresearched = seeded.media_directory / "Cally & Juice - Handlebars_H264_AAC_360p.m4a"
    repairable = seeded.media_directory / "Simpsons - Okily Dokily.mp3"
    _add_file(service, unresearched, b"\0\0\0\x20ftypM4A " + bytes(24))
    _add_file(service, repairable, b"\xff\xfb\x90\x00" + bytes(413))
    _store_audit(service, seeded.source_path, MPEG_MISSING)
    _store_audit(service, unresearched, MP4_TRUNCATED)
    _store_audit(service, repairable, TRUNCATED_FRAME)
    yield seeded, service, unresearched, repairable
    service.close()


def test_inventory_items_carry_the_classification_and_filter_on_it(library: Any) -> None:
    seeded, service, unresearched, repairable = library

    every = {item["path"]: item for item in service.list_inventory(limit=10)["items"]}
    damaged = service.list_inventory(limit=10, pipeline="damaged_source")
    fixable = service.list_inventory(limit=10, pipeline="integrity_repairable")
    failed = service.list_inventory(limit=10, pipeline="integrity_fail")

    assert {item["path"] for item in damaged["items"]} == {
        str(seeded.source_path),
        str(unresearched),
    }
    assert damaged["total"] == 2 and damaged["pipeline"] == "damaged_source"
    assert [item["path"] for item in fixable["items"]] == [str(repairable)]
    assert failed["total"] == 3
    source = every[str(seeded.source_path)]
    assert source["integrity_class"] == "damaged"
    assert source["damaged_source"] is True
    assert source["damage_summary"] == (
        "No MPEG audio header found near the start of the file. "
        "Bit rate 32 kb/s is below the 96 kb/s minimum."
    )
    assert every[str(repairable)]["integrity_class"] == "repairable"
    assert every[str(repairable)]["damaged_source"] is False
    assert every[str(repairable)]["damage_summary"] is None
    assert every[str(repairable)]["damage_findings"] == []
    assert source["damage_findings"] == [
        "No MPEG audio header found near the start of the file.",
        "Bit rate 32 kb/s is below the 96 kb/s minimum.",
    ]
    assert service.get_inventory(unresearched)["damaged_source"] is True
    with pytest.raises(ValueError, match="Unknown inventory pipeline filter"):
        service.list_inventory(pipeline="damaged")


def test_review_lists_damaged_sources_with_and_without_a_proposal(library: Any) -> None:
    seeded, service, unresearched, _repairable = library

    queue = service.list_review(limit=10)
    damaged_queue = service.list_review(limit=10, damaged_only=True)
    listing = service.list_damaged_sources(limit=10)

    assert [item["damaged_source"] for item in queue["items"]] == [True]
    assert queue["items"][0]["damage_summary"].startswith("No MPEG audio header found")
    assert queue["items"][0]["damage_findings"][0] == (
        "No MPEG audio header found near the start of the file."
    )
    assert [item["path"] for item in damaged_queue["items"]] == [str(seeded.source_path)]
    assert listing["total"] == 2 and listing["count"] == 2
    assert listing["guidance"] == DAMAGED_SOURCE_GUIDANCE
    assert listing["media_changed"] is False
    by_path = {item["path"]: item for item in listing["items"]}
    with_proposal = by_path[str(seeded.source_path)]
    without = by_path[str(unresearched)]
    assert with_proposal["has_proposal"] is True
    assert with_proposal["proposal"]["candidate_id"] == seeded.candidate_id
    assert with_proposal["damage_codes"] == ["mpeg_header_missing"]
    assert with_proposal["damage_findings"] == [
        "No MPEG audio header found near the start of the file.",
        "Bit rate 32 kb/s is below the 96 kb/s minimum.",
    ]
    assert without["has_proposal"] is False and without["proposal"] is None
    assert without["review_state"] == "not_ready" and without["candidate_count"] == 0
    assert without["damage_findings"] == [
        "The MP4 container is damaged: its structure or media data could not be read."
    ]
    assert without["automatic_write_allowed"] is False
    assert with_proposal["guidance"] == DAMAGED_SOURCE_GUIDANCE
    # Pages are bounded and ordered by path.
    assert [item["path"] for item in service.list_damaged_sources(limit=1, offset=1)["items"]] == [
        sorted(by_path)[1]
    ]
    with pytest.raises(ValueError, match="pagination"):
        service.list_damaged_sources(limit=0)


def test_approve_all_skips_a_damaged_source(library: Any) -> None:
    seeded, service, _unresearched, _repairable = library

    result = service.approve_all()

    assert result["approved"] == 0
    assert result["skipped_damaged_sources"] == 1
    assert "1 damaged source(s) were left for manual review" in result["message"]
    assert service.list_review(limit=10)["items"][0]["review_state"] == "required"
    # An explicit one-track approval stays the reviewer's decision.
    approved = service.approve(seeded.source_path, seeded.candidate_id)
    assert approved["approved"] is True


def test_approve_all_still_approves_a_healthy_proposal(library: Any) -> None:
    seeded, service, _unresearched, _repairable = library
    _store_audit(service, seeded.source_path, [MPEG_MISSING[1]])

    result = service.approve_all()

    assert result["skipped_damaged_sources"] == 0
    assert result["approved"] == 1


def test_full_auto_refusal_names_the_damage(library: Any) -> None:
    seeded, service, unresearched, repairable = library

    outcome = service._full_auto_source_health_outcome(unresearched)
    assert outcome is not None and outcome["outcome"] == "source_recovery_required"
    assert outcome["classification"]["damaged_source"] is True
    assert outcome["classification"]["damage_summary"].startswith("The MP4 container is damaged")
    review = service.source_recovery_review([seeded.source_path, unresearched])
    assert {item["status"] for item in review["items"]} == {"external_known_good_source_required"}
    # A truncated final frame alone is not a damaged source.
    repairable_outcome = service._full_auto_source_health_outcome(repairable)
    if repairable_outcome is not None:
        assert repairable_outcome["classification"]["damaged_source"] is False
        assert "damage_summary" not in repairable_outcome["classification"]


@pytest.mark.allow_loopback
def test_http_mcp_and_cli_match_the_shared_service(
    library: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service, _unresearched, _repairable = library
    direct = service.list_damaged_sources(limit=10)
    direct_inventory = service.list_inventory(limit=10, pipeline="damaged_source")
    direct_queue = service.list_review(limit=10, damaged_only=True)
    invoked = service.invoke("review.damaged_sources.list", {"limit": 10})
    invoked_inventory = service.invoke(
        "library.inventory.list", {"limit": 10, "pipeline": "damaged_source"}
    )
    invoked_queue = service.invoke("review.queue.list", {"limit": 10, "damaged_only": True})
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(create_api_app(service, api_token="test-token")) as client:
        http = client.get("/v1/review/damaged-sources?limit=10", headers=headers)
        http_inventory = client.get(
            "/v1/library/inventory?limit=10&pipeline=damaged_source", headers=headers
        )
        http_queue = client.get("/v1/review?limit=10&damaged_only=true", headers=headers)
        http_bad = client.get("/v1/library/inventory?pipeline=nonsense", headers=headers)
    assert (http.status_code, http_inventory.status_code, http_queue.status_code) == (
        200,
        200,
        200,
    )
    assert http_bad.status_code == 400

    async def call_mcp() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        async with Client(create_mcp_server(service)) as mcp:
            results = []
            for name, arguments in (
                ("review_list_damaged_sources", {"limit": 10}),
                ("library_list_inventory", {"limit": 10, "pipeline": "damaged_source"}),
                ("review_list", {"limit": 10, "damaged_only": True}),
            ):
                result = await mcp.call_tool(name, arguments)
                assert result.is_error is False
                results.append(dict(result.structured_content or {}))
            return results[0], results[1], results[2]

    mcp_listing, mcp_inventory, mcp_queue = asyncio.run(call_mcp())
    service.close()

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))
    assert (
        main(["automation", "call", "review.damaged_sources.list", "--input", '{"limit":10}']) == 0
    )
    cli = json.loads(capsys.readouterr().out)

    for result in (invoked, http.json(), mcp_listing, cli):
        assert result == direct
    for result in (invoked_inventory, http_inventory.json(), mcp_inventory):
        assert result == direct_inventory
    for result in (invoked_queue, http_queue.json(), mcp_queue):
        assert result == direct_queue
    capabilities = {item["name"]: item for item in service.capabilities()["operations"]}
    listing_capability = capabilities["review.damaged_sources.list"]
    assert listing_capability["mutates_media"] is False
    assert listing_capability["mutates_database"] is False
    assert "damaged_source" in capabilities["library.inventory.list"]["summary"]
    assert "damaged_only" in capabilities["review.queue.list"]["summary"]
    assert "damaged sources" in capabilities["review.approve_all"]["summary"]
