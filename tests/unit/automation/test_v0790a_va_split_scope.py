"""0.7.90 (part A): the Various Artists split repair touches only decided Various Artists tags.

Example: 0.7.89's ``plex.various_artists_splits.repair`` regrouped under Various
Artists tracks whose Various Artists tags nobody had decided (raw compilation tags of hits
collections, identification not started or unresolved). Such tracks "often belong to
artists and original albums which should not fall under the Various Artists grouping". With
``plex_various_artists_split_repair_scope`` decided_only (default) the audit reports them as
"needs research", the preview never selects them, the check calls them ``va_needs_research`` and
the post-write syncs leave them where Plex has them; ``all`` is 0.7.89's behaviour. Synthetic MP3
files, a temporary database and in-process fake Plex servers only.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from tests.unit.automation.test_v0789_va_splits import (
    _item,
    _jukebox,
    _mp3,
    _splitting,
    _World,
)
from tests.unit.automation.test_v0789_va_splits import (
    world as world,
)

from beatneat.application.plex_artist_audit import expected_album_artist
from beatneat.application.plex_check import STATUSES, misfile_verdict
from beatneat.application.release_policy import VA_ORIGINAL_MARKER, VERIFIED_AS_IS_REASON
from beatneat.application.various_artists_decisions import (
    convention_albums,
    decided_paths,
    is_convention_album,
)
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.repositories import normalize_path


def _record(service: AutomationService, path: Path) -> InventoryRecordModel:
    with service.session_factory() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        assert record is not None
        session.expunge(record)
        return record


def _applied(
    service: AutomationService, path: Path, *, album_artist: str | None, summary: str = "x"
) -> None:
    """An applied candidate: BeatNeat wrote the file with this album artist."""

    record = _record(service, path)
    with service.session_factory.begin() as session:
        session.add(
            IdentificationCandidateModel(
                id=str(uuid.uuid4()),
                inventory_record_id=record.id,
                provider="musicbrainz-deep-research",
                title="t",
                artist="a",
                album="The Best Of Jukebox Rock",
                album_artist=album_artist,
                confidence_score=0.99,
                rank=1,
                status="applied",
                query_summary=summary,
                retrieved_at=datetime.now(UTC),
            )
        )


def _verified(service: AutomationService, path: Path) -> None:
    """A reviewer kept the tags as they are ("Verified correct as is")."""

    record = _record(service, path)
    with service.session_factory.begin() as session:
        session.add(
            ReviewDecisionModel(
                id=str(uuid.uuid4()),
                batch_id=str(uuid.uuid4()),
                inventory_record_id=record.id,
                candidate_id="candidate-1",
                path=str(path),
                decision="kept_unresolved",
                reason=f"{VERIFIED_AS_IS_REASON}: the folder names the album",
                provider="musicbrainz-deep-research",
                proposed_title="t",
                proposed_artist="a",
                confidence_score=0.9,
                decided_at=datetime(2026, 10, 30, 12, 0, 0),
                origin="manual",
            )
        )


def test_the_default_scope_is_decided_only() -> None:
    settings = UserSettings()
    assert settings.plex_various_artists_split_repair_scope == "decided_only"
    assert settings.plex_various_artists_convention_albums == "Comedy, Test Tones"
    assert "va_needs_research" in STATUSES
    assert convention_albums("Comedy, Test Tones") == frozenset({"comedy", "test tones"})
    assert is_convention_album("  test   TONES ", convention_albums("Test Tones"))
    with pytest.raises(ValueError):
        UserSettings(plex_various_artists_convention_albums="Comedy, comedy")


def test_the_rules_leave_undecided_various_artists_tags_where_plex_has_them() -> None:
    # Undecided: no expected album artist, no split, va_needs_research.
    assert expected_album_artist("Various Artists", "Guy Mitchell", va_authority="enforce") == (
        "Various Artists"
    )
    assert (
        expected_album_artist(
            "Various Artists", "Guy Mitchell", va_authority="enforce", va_decided=False
        )
        is None
    )
    verdict = misfile_verdict(
        artist="Guy Mitchell",
        album_artist="Various Artists",
        plex_artist="Guy Mitchell",
        various_original=False,
        similarity=0.6,
        va_decided=False,
    )
    assert (verdict.misfiled, verdict.reason) == (False, "va_needs_research")
    decided = misfile_verdict(
        artist="Guy Mitchell",
        album_artist="Various Artists",
        plex_artist="Guy Mitchell",
        various_original=False,
        similarity=0.6,
    )
    assert (decided.misfiled, decided.reason) == (True, "va_split")


def test_decided_paths_written_researched_and_verified(world: _World) -> None:
    files = _jukebox(world)
    service = world.service
    _applied(service, files["jodie"], album_artist="Various Artists")
    _applied(service, files["guy"], album_artist=None, summary=f"x; {VA_ORIGINAL_MARKER}.")
    _verified(service, files["dels"])
    found = decided_paths(service.session_factory)
    assert found == {normalize_path(path) for path in files.values()}
    # An applied candidate naming an act is no Various Artists decision.
    other = _mp3(
        world.music / "Main Library" / "Other" / "01 A - B.mp3",
        title="B",
        artist="A",
        number=1,
    )
    service.scan(roots=[world.music])
    _applied(service, other, album_artist="The Act")
    assert normalize_path(other) not in decided_paths(
        service.session_factory, normalized_paths=[normalize_path(other)]
    )


def test_the_check_calls_an_undecided_split_needs_research(world: _World) -> None:
    files = _jukebox(world)
    world.service.update_settings({"plex_various_artists_split_repair_scope": "decided_only"})
    _applied(world.service, files["jodie"], album_artist="Various Artists")
    result = world.service.invoke(
        "plex.check",
        {"paths": [str(files["jodie"]), str(files["guy"])], "verify_artwork": False},
    )
    assert _item(result, files["jodie"])["status"] == "va_split"
    assert _item(result, files["guy"])["status"] == "va_needs_research"
    assert result["va_split_count"] == 1 and result["va_needs_research_count"] == 1
    world.service.update_settings({"plex_various_artists_split_repair_scope": "all"})
    again = world.service.invoke(
        "plex.check",
        {"paths": [str(files["guy"])], "verify_artwork": False},
    )
    assert _item(again, files["guy"])["status"] == "va_split"


def test_the_audit_reports_undecided_splits_as_needs_research(world: _World) -> None:
    files = _jukebox(world)
    world.service.update_settings({"plex_various_artists_split_repair_scope": "decided_only"})
    _applied(world.service, files["jodie"], album_artist="Various Artists")
    audit = world.service.invoke("plex.various_artists_splits.audit", {"limit": 10})
    assert audit["scope"] == "decided_only"
    assert audit["counts"]["split_tracks"] == 1
    assert audit["paths"] == [str(files["jodie"])]
    research = audit["needs_research"]
    assert research["counts"]["needs_research_tracks"] == 1
    assert audit["counts"]["needs_research_tracks"] == 1
    assert audit["counts"]["va_tagged_undecided"] >= 1
    assert research["items"][0]["paths"] == [str(files["guy"])]
    assert research["next_step"]["operation"] == "library.deep_research"
    preview = world.service.invoke("plex.various_artists_splits.repair.preview", {})
    assert preview["paths"] == [str(files["jodie"])]
    assert preview["needs_research_track_count"] == 1
    assert preview["settings"]["plex_various_artists_split_repair_scope"] == "decided_only"
    # The scope is bound into the confirmation.
    world.service.update_settings({"plex_various_artists_split_repair_scope": "all"})
    widened = world.service.invoke("plex.various_artists_splits.repair.preview", {})
    assert set(widened["paths"]) == {str(files["jodie"]), str(files["guy"])}
    assert widened["confirmation_id"] != preview["confirmation_id"]


def test_a_convention_album_is_decided_by_its_title(world: _World) -> None:
    folder = world.music / "Main Library" / "Comedy"
    path = _mp3(
        folder / "01 Bob Newhart - The Driving Instructor.mp3",
        title="The Driving Instructor",
        artist="Bob Newhart",
        number=1,
        album="Comedy",
    )
    world.service.scan(roots=[world.music])
    plex = world.plex
    plex.artist("41", "Bob Newhart")
    plex.album("5001", "Comedy", "41")
    plex.track(
        "9", [world.plex_path(path)], title="The Driving Instructor", album_key="5001",
        artist="Bob Newhart", date="1960-01-01",
    )  # fmt: skip
    world.service.update_settings({"plex_various_artists_split_repair_scope": "decided_only"})
    result = world.service.invoke("plex.check", {"paths": [str(path)], "verify_artwork": False})
    assert _item(result, path)["status"] == "va_split"
    world.service.update_settings({"plex_various_artists_convention_albums": ""})
    again = world.service.invoke("plex.check", {"paths": [str(path)], "verify_artwork": False})
    assert _item(again, path)["status"] == "va_needs_research"


def test_the_post_write_sync_leaves_an_undecided_track_where_plex_has_it(tmp_path: Path) -> None:
    service, _library, plex, files = _splitting(
        tmp_path, plex_various_artists_split_repair_scope="decided_only"
    )
    try:
        _applied(service, files["jodie"], album_artist="Various Artists")
        paths = [files["jodie"], files["guy"]]
        comparison = service.compare_plex(paths)
        undecided = [
            item for item in comparison["items"] if item.get("various_artists_undecided") is True
        ]
        assert [item["source_path"] for item in undecided] == [str(files["guy"])]
        preview = service.preview_plex_sync(paths)
        service.execute_plex_sync(
            paths,
            confirmation_id=str(preview["confirmation_id"]),
            allowed_fields={"artist", "album_artist", "album"},
        )
    finally:
        service.close()
    assert plex.album_of(files["jodie"]) == "203795"
    assert plex.album_of(files["guy"]) == "318512"
