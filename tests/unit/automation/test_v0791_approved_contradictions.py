"""0.7.91 (rule ay): approved copies that contradict a later decision.

``library.approved_contradictions.audit`` lists the approved copies (written or verified) whose
album, edition or album-artist spelling contradicts the copy of the same recording decided last;
``.rewrite.preview`` binds the rewrites and ``.rewrite.execute`` writes them through
``review.approve_values`` and the normal Apply path. The UAT sandbox's synthetic file is the older
copy; the deciding copy is a database row. HTTP, MCP and the generic call reach every operation.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3
from sqlalchemy import select

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)

pytestmark = pytest.mark.allow_loopback

_RECORDING = "11111111-0000-4000-8791-000000000001"
_EARLY = datetime(2026, 10, 1, tzinfo=UTC)
_LATE = datetime(2026, 10, 30, tzinfo=UTC)


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0791-contradictions")
    opened = AutomationService.open(seeded.app_paths)
    try:
        opened.update_settings(
            {
                "online_lookup_enabled": False,
                "embed_artwork": False,
                "backup_directory": str(seeded.backup_directory),
                "plex_enabled": False,
                # 0.7.96: the deciding copy is a database row without a fingerprint, linked by
                # the recording id alone; the rewrite path is tested under 0.7.94's identity
                # (the aligned pair identity is test_v0796a_approved_contradictions.py's).
                "approved_contradictions_identity": "linked",
            }
        )
        yield opened
    finally:
        opened.close()


def _applied(
    session: Any,
    record: InventoryRecordModel,
    *,
    album: str,
    album_artist: str,
    decided_at: datetime,
) -> None:
    run = session.scalar(
        select(IdentificationRunModel).where(
            IdentificationRunModel.inventory_record_id == record.id
        )
    )
    candidate_id = str(uuid.uuid4())
    session.add(
        IdentificationCandidateModel(
            id=candidate_id,
            inventory_record_id=record.id,
            identification_run_id=None if run is None else run.id,
            provider="musicbrainz-deep-research",
            provider_recording_id=_RECORDING,
            title=record.title,
            artist=record.artist,
            album=album,
            album_artist=album_artist,
            confidence_score=0.95,
            rank=99,
            status="applied",
            query_summary="Deep Research.",
            retrieved_at=decided_at,
        )
    )
    session.flush()
    session.add(
        ReviewDecisionModel(
            id=str(uuid.uuid4()),
            batch_id=str(uuid.uuid4()),
            inventory_record_id=record.id,
            candidate_id=candidate_id,
            path=record.path,
            decision="approved",
            reason=None,
            provider="musicbrainz-deep-research",
            provider_recording_id=_RECORDING,
            proposed_title=record.title or "Song",
            proposed_artist=record.artist or "Artist",
            proposed_album=album,
            confidence_score=0.95,
            decided_at=decided_at,
            origin="manual",
        )
    )


def _with_contradiction(service: AutomationService) -> tuple[Path, str, str]:
    """The sandbox file was approved on "Old Hits" (early); a copy of the same recording was
    decided later on "The Original Album" by "The Artist"."""

    with service.session_factory() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        record.album = "Old Hits"
        record.album_artist = "Various Artists"
        source = Path(record.path)
        _applied(
            session, record, album="Old Hits", album_artist="Various Artists", decided_at=_EARLY
        )
        later = InventoryRecordModel(
            path=str(source.with_name("later-copy.mp3")),
            normalized_path=str(source.with_name("later-copy.mp3")).casefold().replace("\\", "/"),
            filename="later-copy.mp3",
            size_bytes=1,
            modified_time_ns=1,
            status="ok",
            discovered_at=record.discovered_at,
            title=record.title,
            artist=record.artist,
            album="The Original Album",
            album_artist="The Artist",
            date="1971",
            artwork_count=0,
        )
        session.add(later)
        session.flush()
        _applied(
            session,
            later,
            album="The Original Album",
            album_artist="The Artist",
            decided_at=_LATE,
        )
        session.commit()
        return source, str(record.title), str(record.artist)


def test_the_audit_lists_the_older_copy_with_its_rewrite(service: AutomationService) -> None:
    source, _title, _artist = _with_contradiction(service)

    audit = service.invoke("library.approved_contradictions.audit", {})

    (item,) = audit["items"]
    assert item["path"] == str(source)
    assert set(item["reasons"]) >= {"album", "album_artist"}
    assert item["proposed"] == {
        "album": "The Original Album",
        "album_artist": "The Artist",
        "date": "1971",
    }
    assert item["basis"] == "recording_id"
    assert item["decided_by"]["path"].endswith("later-copy.mp3")
    assert audit["counts"]["album"] == 1
    assert audit["media_changed"] is False
    assert audit["next_step"]["operation"] == "library.approved_contradictions.rewrite.preview"


def test_the_rewrite_goes_through_the_normal_write_path(service: AutomationService) -> None:
    source, title, artist = _with_contradiction(service)
    before = source.read_bytes()

    preview = service.invoke(
        "library.approved_contradictions.rewrite.preview", {"paths": [str(source)]}
    )
    assert preview["executable"] is True and preview["confirmation_id"]
    assert source.read_bytes() == before  # the preview writes nothing
    result = service.invoke(
        "library.approved_contradictions.rewrite.execute",
        {
            "paths": [str(source)],
            "confirmation_id": preview["confirmation_id"],
            "synchronize_plex": False,
        },
    )

    assert result["counts"] == {"written": 1, "skipped": 0, "total": 1}
    (written,) = result["written"]
    target = Path(written["target_path"] or source)
    assert target.name == source.name  # the file name and folder are kept
    tags = ID3(target)
    assert str(tags["TALB"]) == "The Original Album"
    assert str(tags["TPE2"]) == "The Artist"
    assert str(tags["TIT2"]) == title and str(tags["TPE1"]) == artist
    assert written["operation_id"]
    # The copy is now consistent: the audit no longer lists it.
    assert service.invoke("library.approved_contradictions.audit", {})["items"] == []


def test_a_changed_preview_or_report_only_refuses(service: AutomationService) -> None:
    source, _title, _artist = _with_contradiction(service)
    preview = service.invoke(
        "library.approved_contradictions.rewrite.preview", {"paths": [str(source)]}
    )
    with pytest.raises(ValueError, match="does not match"):
        service.invoke(
            "library.approved_contradictions.rewrite.execute",
            {"paths": [str(source)], "confirmation_id": "0" * 32},
        )
    service.update_settings({"approved_copy_contradictions": "report_only"})
    report = service.invoke(
        "library.approved_contradictions.rewrite.preview", {"paths": [str(source)]}
    )
    assert report["executable"] is False
    with pytest.raises(ValueError, match="current setting reports contradictions"):
        service.invoke(
            "library.approved_contradictions.rewrite.execute",
            {"paths": [str(source)], "confirmation_id": preview["confirmation_id"]},
        )


TOKEN = "approved-contradictions-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def test_every_interface_reaches_the_operations(service: AutomationService) -> None:
    source, _title, _artist = _with_contradiction(service)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        audit = client.post("/v1/library/approved-contradictions/audit", json={}, headers=HEADERS)
        assert audit.status_code == 200, audit.text
        assert audit.json()["count"] == 1
        preview = client.post(
            "/v1/library/approved-contradictions/rewrite/preview",
            json={"paths": [str(source)]},
            headers=HEADERS,
        )
        assert preview.status_code == 200 and preview.json()["confirmation_id"]

    async def call() -> Any:
        async with Client(create_mcp_server(service)) as mcp:
            return await mcp.call_tool("library_approved_contradictions_audit", {})

    result = asyncio.run(call())
    assert not result.is_error, result
    assert '"count": 1' in json.dumps(result.structured_content or {}) or "count" in str(result)
    capabilities = {item["name"] for item in service.capabilities()["operations"]}
    assert {
        "library.approved_contradictions.audit",
        "library.approved_contradictions.rewrite.preview",
        "library.approved_contradictions.rewrite.execute",
    } <= capabilities
