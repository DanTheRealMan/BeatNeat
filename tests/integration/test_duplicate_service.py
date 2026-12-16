"""Read-only duplicate-candidate analysis integration tests."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import event

from beatneat.application.duplicate_service import (
    DuplicateAnalysisService,
    DuplicateCandidateGroup,
    DuplicateCandidateMember,
    DuplicateKeepAssessment,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal


def test_duplicate_analysis_groups_only_current_identical_fingerprints(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = (tmp_path / "a.mp3", tmp_path / "b.mp3", tmp_path / "different.mp3")
    now = datetime(2026, 7, 26, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        records = tuple(
            inventory.upsert_discovered_file(
                path=path,
                size_bytes=100 + index,
                modified_time_ns=10 + index,
                status="ok",
            )
            for index, path in enumerate(paths)
        )
        for record, payload in zip(records, ("shared", "shared", "different"), strict=True):
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload=payload,
                duration_seconds=180.0,
                generated_at=now,
                algorithm_version="2",
            )
        session.commit()

    service = DuplicateAnalysisService(session_factory)
    assert service.count_groups() == 1
    groups = service.list_groups()

    assert len(groups) == 1
    group = groups[0]
    assert group.evidence_kind == "identical_chromaprint"
    assert group.algorithm == "chromaprint"
    assert group.algorithm_version == "2"
    assert group.duration_ms == 180_000
    assert group.total_members == 2
    assert not group.members_truncated
    assert not group.source_removal_authorized
    assert tuple(member.path for member in group.members) == paths[:2]
    assert tuple(member.size_bytes for member in group.members) == (100, 101)
    assert all(not path.exists() for path in paths)
    with pytest.raises(ValueError, match="cannot authorize source removal"):
        replace(group, source_removal_authorized=True)


@pytest.mark.parametrize("singletons", [8, 256])
def test_duplicate_count_limits_metadata_reads_to_ready_fingerprint_groups(
    tmp_path: Path, singletons: int
) -> None:
    engine = create_database(tmp_path / "duplicates.sqlite3")
    factory = create_session_factory(engine)
    now = datetime(2026, 7, 26, tzinfo=UTC)
    with factory.begin() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for index in range(singletons + 3):
            row = inventory.upsert_discovered_file(
                path=tmp_path / f"synthetic-{index}.mp3",
                size_bytes=100,
                modified_time_ns=index + 1,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=row.id,
                fingerprint_payload="shared" if index < 3 else f"unique-{index}",
                duration_seconds=180.0,
                generated_at=now,
                algorithm_version="2",
            )
            if index == 1:
                available_member = row.id
            if index == 2:
                item = session.get(InventoryRecordModel, row.id)
                assert item is not None
                item.status = "unavailable"

    with engine.begin() as connection:
        connection.exec_driver_sql("ANALYZE")
    plans: list[tuple[str, ...]] = []

    def explain(_conn, cursor, statement, parameters, _context, _executemany):
        if "inventory_records" in statement and "GROUP BY" in statement:
            plan = cursor.connection.execute("EXPLAIN QUERY PLAN " + statement, parameters)
            plans.append(tuple(row[3] for row in plan))

    analysis = DuplicateAnalysisService(factory, video_tracks="leave_out")
    event.listen(engine, "before_cursor_execute", explain)
    try:
        assert analysis.count_groups() == 1
    finally:
        event.remove(engine, "before_cursor_execute", explain)

    assert len(plans) == 2
    for plan in plans:
        assert any(
            "COVERING INDEX ix_inventory_records_current_fingerprint" in step for step in plan
        ), plan
        assert any(
            "SEARCH inventory_records USING INDEX ix_inventory_records_current_fingerprint" in step
            for step in plan
        ), plan
    assert analysis.list_groups()[0].total_members == 2

    with factory.begin() as session:
        item = session.get(InventoryRecordModel, available_member)
        assert item is not None
        item.status = "unavailable"
    assert analysis.count_groups() == 0
    assert analysis.list_groups() == ()


def test_duplicate_group_rejects_repeated_canonical_file_identity(tmp_path: Path) -> None:
    path = (tmp_path / "Aphrodite's Child - The Four Horsemen.mp3").resolve()
    members = tuple(
        DuplicateCandidateMember(
            inventory_record_id=index,
            path=path if index == 1 else tmp_path / "unused" / ".." / path.name,
            size_bytes=100,
            modified_time_ns=index,
        )
        for index in (1, 2)
    )
    assessments = tuple(
        DuplicateKeepAssessment(
            inventory_record_id=index,
            score=50,
            rank=1,
            recommended=False,
            tied_best=True,
            reasons=("Synthetic evidence",),
        )
        for index in (1, 2)
    )

    with pytest.raises(ValueError, match="unique canonical files"):
        DuplicateCandidateGroup(
            fingerprint_digest="a" * 64,
            algorithm="chromaprint",
            algorithm_version="2",
            duration_ms=180_000,
            total_members=2,
            members=members,
            members_truncated=False,
            keep_assessments=assessments,
        )


def test_duplicate_groups_sort_globally_before_limit(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = tuple(tmp_path / f"track-{index}.mp3" for index in range(5))
    now = datetime(2026, 7, 26, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        records = tuple(
            inventory.upsert_discovered_file(
                path=path,
                size_bytes=100,
                modified_time_ns=index + 1,
                status="ok",
            )
            for index, path in enumerate(paths)
        )
        for record, payload in zip(records, ("pair", "pair", "trio", "trio", "trio"), strict=True):
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload=payload,
                duration_seconds=180.0,
                generated_at=now,
                algorithm_version="2",
            )
        session.commit()

    service = DuplicateAnalysisService(session_factory)
    smallest = service.list_groups(limit=1, sort_column=0, descending=False)
    largest = service.list_groups(limit=1, sort_column=0, descending=True)

    assert smallest[0].total_members == 2
    assert largest[0].total_members == 3
    anchor = smallest[0].members[0]
    assert service.list_groups(limit=1, anchor=anchor) == smallest
    assert service.list_groups(anchor=replace(anchor, size_bytes=anchor.size_bytes + 1)) == ()
    assert service.list_groups(anchor=replace(anchor, path=paths[-1])) == ()
    assert service.list_groups(anchor=replace(anchor, modified_time_ns=0)) == ()
    with pytest.raises(ValueError, match="sort column"):
        service.list_groups(sort_column=5)


def test_duplicate_members_include_their_current_identified_song_identity(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = (
        tmp_path / "Collective Soul - December.mp3",
        tmp_path / "Collective Soul - Spit Me Out.mp3",
    )
    now = datetime(2026, 8, 9, tzinfo=UTC)
    proposal = CandidateProposal(
        provider="musicbrainz",
        provider_recording_id="recording-december",
        provider_release_id="release-hints-allegations",
        title="December",
        artist="Collective Soul",
        album="Collective Soul",
        release_group_id="group-collective-soul",
        release_date="1995-03-14",
        original_release_date="1995-03-14",
        edition="Original album",
        source_url="https://musicbrainz.org/recording/recording-december",
        confidence_score=0.94,
        recording_confidence_score=0.94,
        release_confidence_score=0.90,
        rank=1,
        query_summary="Shared Chromaprint identified both files as the same recording.",
        retrieved_at=now,
        evidence=(),
    )
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        review = IdentificationReviewRepository(session)
        for index, path in enumerate(paths):
            record = inventory.upsert_discovered_file(
                path=path,
                size_bytes=100 + index,
                modified_time_ns=10 + index,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="same-recording",
                duration_seconds=273.0,
                generated_at=now,
                algorithm_version="2",
            )
            review.replace_candidates(path, (proposal,))
        session.commit()

    members = DuplicateAnalysisService(session_factory).list_groups()[0].members

    assert [member.path.name for member in members] == [path.name for path in paths]
    assert {member.identified_title for member in members} == {"December"}
    assert {member.identified_artist for member in members} == {"Collective Soul"}
    assert {member.identified_album for member in members} == {"Collective Soul"}
    assert {member.identification_confidence_score for member in members} == {0.94}
    assert {member.identification_provider for member in members} == {"musicbrainz"}
