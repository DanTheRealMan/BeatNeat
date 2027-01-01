"""0.9.10: the reads behind Fingerprint look-alikes: every group at once, for a scope, and again
for only the groups a removal touched. Synthetic paths in a temporary database; no media file."""

from __future__ import annotations

import itertools
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import event

from beatneat.application.duplicate_service import (
    DuplicateAnalysisService,
    LookAlikeCoverage,
    LookAlikeScope,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
)
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository

_NOW = datetime(2026, 7, 26, tzinfo=UTC)


def _library(folder: Path, groups: dict[str, list[str]]) -> tuple[SessionFactory, list[Path]]:
    """Tracks by their fingerprint: each value lists the relative paths that share the key."""

    factory = create_session_factory(create_database(folder / "inventory.sqlite3"))
    paths: list[Path] = []
    with factory.begin() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for payload, names in groups.items():
            for name in names:
                path = folder / "Music" / name
                record = inventory.upsert_discovered_file(
                    path=path, size_bytes=100 + len(paths), modified_time_ns=10, status="ok"
                )
                work.attach_fingerprint(
                    inventory_record_id=record.id,
                    fingerprint_payload=payload,
                    duration_seconds=180.0,
                    generated_at=_NOW,
                    algorithm_version="2",
                )
                paths.append(path)
    return factory, paths


def test_the_whole_result_is_the_paged_result(tmp_path: Path) -> None:
    factory, _paths = _library(
        tmp_path,
        {f"song {index}": [f"B/{index}.mp3", f"A/{index}.flac"] for index in range(7)}
        | {"alone": ["C/alone.mp3"]},
    )
    service = DuplicateAnalysisService(factory)
    ids = service.list_look_alikes().ids
    whole = (*service.read_look_alikes(ids[:3]), *service.read_look_alikes(ids[3:]))
    assert len(whole) == service.count_groups() == 7
    paged = {group.fingerprint_digest: group for group in service.list_groups()}
    assert {group.fingerprint_digest: group for group in whole} == paged
    # By their first path, so a check that is paused goes on where it was.
    first = [str(group.members[0].path) for group in whole]
    assert first == sorted(first)


def test_a_group_with_one_copy_in_the_scope_shows_every_copy(tmp_path: Path) -> None:
    factory, paths = _library(
        tmp_path,
        {
            "low tide": ["Marla/Low Tide.flac", "Loose/Low Tide.mp3"],
            "harbor": ["Marla B/Harbor.flac", "Loose/Harbor.mp3"],
            "ferry": ["Loose/Ferry.flac", "Loose/Sub/Ferry.mp3"],
        },
    )
    service = DuplicateAnalysisService(factory)

    def found(scope: LookAlikeScope) -> list[set[str]]:
        groups = service.read_look_alikes(service.list_look_alikes(scope).ids)
        return [{member.path.name for member in group.members} for group in groups]

    # "Marla" is a folder: "Marla B" beside it is another one.
    assert found(LookAlikeScope(folder=tmp_path / "Music" / "Marla")) == [
        {"Low Tide.flac", "Low Tide.mp3"}
    ]
    assert found(LookAlikeScope(folder=tmp_path / "Music" / "Loose" / "Sub")) == [
        {"Ferry.flac", "Ferry.mp3"}
    ]
    assert found(LookAlikeScope(paths=(paths[3],))) == [{"Harbor.flac", "Harbor.mp3"}]
    assert found(LookAlikeScope(paths=())) == []
    loose = LookAlikeScope(folder=tmp_path / "Music" / "Loose")
    assert service.fingerprint_coverage(loose) == LookAlikeCoverage(4, {})
    with factory.begin() as session:
        first = session.query(InventoryRecordModel).order_by(InventoryRecordModel.id).first()
        assert first is not None
        first.fingerprint_state = "pending"
    assert service.fingerprint_coverage() == LookAlikeCoverage(6, {"waiting": 1})
    listing = service.list_look_alikes(loose)
    assert (listing.coverage.complete, listing.elsewhere) == (True, 1)
    # A chosen file that the Library does not know is counted, not forgotten.
    known = LookAlikeScope(paths=(paths[3], tmp_path / "Music" / "Gone.mp3"))
    assert service.list_look_alikes(known).coverage == LookAlikeCoverage(2, {"missing": 1})


def test_only_the_groups_of_a_removal_are_read_again(tmp_path: Path) -> None:
    factory, paths = _library(
        tmp_path,
        {name: [f"{name}.flac", f"{name}.mp3"] for name in ("low tide", "harbor", "ferry")},
    )
    service = DuplicateAnalysisService(factory)
    harbor, low_tide = (
        next(group for group in service.list_groups() if group.members[0].path == path)
        for path in (paths[2], paths[0])
    )
    asked = [low_tide.key, harbor.key]
    assert service.read_look_alikes(keys=asked) == (low_tide, harbor)
    with factory.begin() as session:
        gone = session.query(InventoryRecordModel).filter_by(path=str(paths[0])).one()
        gone.status = "unavailable"
    assert service.read_look_alikes(keys=asked) == (harbor,)
    assert service.read_look_alikes(keys=["0" * 64 + ":180000"]) == ()


def test_one_fingerprint_with_two_lengths_is_two_groups(tmp_path: Path) -> None:
    factory, paths = _library(
        tmp_path, {"low tide": ["a.mp3", "b.mp3"], "harbor": ["c.mp3", "d.mp3"]}
    )
    with factory.begin() as session:
        first, second = session.query(FingerprintModel).order_by(FingerprintModel.id).all()
        second.duration_ms = first.duration_ms + 1_500
        session.flush()
        second.fingerprint_digest = first.fingerprint_digest
    service = DuplicateAnalysisService(factory)
    groups = service.read_look_alikes(service.list_look_alikes().ids)
    assert len({group.fingerprint_digest for group in groups}) == 1
    assert len({group.key for group in groups}) == 2
    for group, mine in zip(groups, (paths[:2], paths[2:]), strict=True):
        assert service.read_look_alikes(keys=[group.key]) == (group,)
        assert [member.path for member in group.members] == mine


def test_a_page_of_groups_takes_the_same_few_reads_for_any_number_of_copies(
    tmp_path: Path,
) -> None:
    factory, _paths = _library(
        tmp_path,
        {f"song {index}": [f"{index} {copy}.mp3" for copy in range(4)] for index in range(12)},
    )
    service = DuplicateAnalysisService(factory)
    engine = factory.kw["bind"]
    ids = service.list_look_alikes().ids

    def reads(count: int) -> int:
        statements: list[str] = []

        def note(_c, _cursor, statement, _p, _ctx, _many):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", note)
        try:
            assert len(service.read_look_alikes(ids[:count])) == count
        finally:
            event.remove(engine, "before_cursor_execute", note)
        assert sum("FROM scan_roots" in statement for statement in statements) == 1
        return sum(statement.lstrip().startswith("SELECT") for statement in statements)

    # Exclusions and displayed members share the same saved folders for this page.
    assert reads(12) == reads(1) <= 8


@pytest.mark.parametrize("state", ["required", "approved", "not_required", "applied"])
@pytest.mark.parametrize("with_run", [False, True])
def test_the_leading_proposal_of_many_files_is_the_one_each_file_lists_first(
    tmp_path: Path, state: str, with_run: bool
) -> None:
    statuses = ("proposed", "selected", "applied", "rejected")
    cases = [
        combination
        for size in (0, 1, 2, 3)
        for combination in itertools.combinations_with_replacement(statuses, size)
    ]
    factory, paths = _library(tmp_path, {f"{n}": [f"{n}.mp3"] for n in range(len(cases))})
    with factory.begin() as session:
        records = session.query(InventoryRecordModel).order_by(InventoryRecordModel.id).all()
        for number, (record, combination) in enumerate(zip(records, cases, strict=True)):
            record.review_state = state
            runs = [str(uuid.UUID(int=(number + 1) * 1000 + n)) for n in range(2)]
            if with_run:
                session.add_all(
                    IdentificationRunModel(
                        id=run,
                        inventory_record_id=record.id,
                        fingerprint_id=record.current_fingerprint_id,
                        source_size_bytes=record.size_bytes,
                        source_modified_time_ns=record.modified_time_ns,
                        resolver_version="1",
                        scoring_policy_version="1",
                        status="completed",
                        created_at=_NOW,
                        started_at=_NOW,
                        completed_at=_NOW,
                    )
                    for run in runs
                )
                session.flush()
                record.current_identification_run_id = runs[0]
            for place, status in enumerate(combination):
                session.add(
                    IdentificationCandidateModel(
                        id=str(uuid.UUID(int=(number + 1) * 1000 + 100 - place)),
                        inventory_record_id=record.id,
                        # The second one is of an older run: it is not current any more.
                        identification_run_id=runs[place == 1] if with_run else None,
                        provider="musicbrainz",
                        title=f"Song {number} {place}",
                        artist="Marla Voss feat. Ines Holt",
                        album=None if place == 2 else "Paper Moons",
                        # The better release makes up for a lower score.
                        confidence_score=(0.80, 0.90, 0.75)[place],
                        release_confidence_score=(None, 0.45, 0.50)[place],
                        rank=(2, 1, 1)[place],
                        status=status,
                        query_summary="",
                        retrieved_at=_NOW,
                    )
                )
    with factory() as session:
        reviews = IdentificationReviewRepository(session)
        ids = {record.path: record.id for record in session.query(InventoryRecordModel)}
        leading = reviews.leading_candidates(list(ids.values()))
        for path in paths:
            listed = reviews.list_current_candidates(path, limit=1)
            first = leading.get(ids[str(path)])
            if not listed:
                assert first is None, path
                continue
            assert first is not None, path
            assert (
                first.title,
                first.artist,
                first.album,
                first.confidence_score,
                first.provider,
                first.status,
            ) == (
                listed[0].title,
                listed[0].artist,
                listed[0].album,
                listed[0].confidence_score,
                listed[0].provider,
                listed[0].status,
            )
        assert leading
