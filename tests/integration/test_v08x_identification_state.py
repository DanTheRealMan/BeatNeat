"""0.8.13 part X: every path that writes or accepts an identification sets the state.

``identification_state`` (``db.identification_carry``): research sets identified, ambiguous or
unresolved; Review's approve and approve-values set identified and its keep sets unresolved; and
now the Apply of an approval keeps the file identified (it read not_started after every write,
and "ready to identify" once a fingerprint run reached it), an Undo and a transaction-only
write keep the state they found, and a new fingerprint of the same audio keeps it too. Library
processing still researches a written file's new bytes as before. Synthetic files only.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1
from tests.integration.test_file_projection import _candidate

from beatneat.application.file_projection import FileProjectionService
from beatneat.application.library_processing import _needs_identification
from beatneat.application.metadata_mutation import (
    MetadataMutationExecutor,
    capture_source_identity,
)
from beatneat.application.mutation_plan import MutationAuthorization, build_mutation_manifest
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ManualValuesApproval,
    ReviewDecisionValues,
)
from beatneat.domain.pipeline import IdentificationState, ReviewState

_FINGERPRINT = "AQAAE0mUaEkSRZEGAAAA"
_OTHER_AUDIO = "AQAAE0mUaEkSRZEGBBBB"


def _library(tmp_path: Path) -> tuple[SessionFactory, Path]:
    source = tmp_path / "library" / "incoming" / "song.mp3"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\xff\xfb\x90\x64" + b"audio")
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Original title"]))
    tags.add(TPE1(encoding=3, text=["Original artist"]))
    tags.add(TALB(encoding=3, text=["Original album"]))
    tags.save(source)
    stat = source.stat()
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=source, size_bytes=stat.st_size, modified_time_ns=stat.st_mtime_ns, status="ok"
        )
        inventory.mark_inspected(
            path=source,
            status="ok",
            error_message=None,
            title="Original title",
            artist="Original artist",
            album="Original album",
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=180.0,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
    return factory, source


def _research(factory: SessionFactory, source: Path, *proposals: int, matched: bool = False) -> str:
    """Fingerprint and research the file (one run), storing ``proposals`` candidates."""

    now = datetime.now(UTC)
    with factory.begin() as session:
        record = InventoryRepository(session).get_by_path(source)
        assert record is not None
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=record.id,
            fingerprint_payload=_FINGERPRINT,
            duration_seconds=180.0,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=record.id,
            resolver_version="test-resolver",
            scoring_policy_version="test-policy",
            now=now,
        )
        candidates = IdentificationReviewRepository(session).replace_candidates(
            source,
            tuple(_proposal(rank) for rank in proposals),
            identification_run_id=run.id,
            review_required=not matched,
        )
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition=(
                "unresolved"
                if not proposals
                else "current_metadata"
                if matched
                else "review_required"
            ),
            summary="Synthetic research.",
            now=now,
        )
    return candidates[0].id if candidates else ""


def _proposal(rank: int):  # type: ignore[no-untyped-def]
    from dataclasses import replace

    base = _candidate()
    return replace(base, rank=rank, provider_recording_id=f"recording-{rank}")


def _record(factory: SessionFactory, path: Path) -> InventoryRecord:
    with factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return record


def _apply(factory: SessionFactory, tmp_path: Path, source: Path, candidate_id: str) -> Path:
    with factory() as session:
        decision = IdentificationReviewRepository(session).get_approved_decision(
            source, candidate_id
        )
    assert decision is not None
    manifest = build_mutation_manifest(
        decision_id=decision.id,
        source=capture_source_identity(source),
        managed_values=ManagedID3Values(
            title=decision.proposed_title,
            artist=decision.proposed_artist,
            album_artist=decision.proposed_artist,
            album=decision.proposed_album,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=decision.proposed_date,
            genre=None,
        ),
        library_root=(tmp_path / "library").resolve(),
        target_relative_path=PureWindowsPath("Projected artist/Projected title.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    authorization = MutationAuthorization(manifest.manifest_id, True, True, candidate_id)
    with factory.begin() as session:
        ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
    store = FileTransactionEventStore(factory)
    receipt = MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest, authorization=authorization
    )
    FileProjectionService(session_factory=factory).project(receipt.operation_id)
    return receipt.target_path


def test_research_sets_identified_ambiguous_or_unresolved(tmp_path: Path) -> None:
    factory, source = _library(tmp_path)

    _research(factory, source, 1)
    one = _record(factory, source)
    _research(factory, source, 1, 2)
    several = _record(factory, source)
    _research(factory, source)
    none = _record(factory, source)
    _research(factory, source, 1, matched=True)
    matched = _record(factory, source)

    assert one.identification_state is IdentificationState.IDENTIFIED
    assert several.identification_state is IdentificationState.AMBIGUOUS
    assert none.identification_state is IdentificationState.UNRESOLVED
    assert matched.identification_state is IdentificationState.IDENTIFIED
    assert matched.review_state is ReviewState.NOT_READY
    assert not any(item.carried_identification for item in (one, several, none, matched))


def test_review_approve_values_and_keep_set_the_state(tmp_path: Path) -> None:
    factory, source = _library(tmp_path)
    candidate_id = _research(factory, source, 1, 2)
    with factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(source, candidate_id)
    approved = _record(factory, source)

    candidate_id = _research(factory, source, 1, 2)
    with factory.begin() as session:
        IdentificationReviewRepository(session).keep_unresolved(
            source, candidate_id, reason="Verified by the reviewer."
        )
    kept = _record(factory, source)

    _research(factory, source, 1, 2)
    current = _record(factory, source)
    with factory.begin() as session:
        IdentificationReviewRepository(session).approve_manual_values(
            source,
            ManualValuesApproval(
                values=ReviewDecisionValues(
                    title="Own title",
                    artist="Own artist",
                    album="Own album",
                    date=None,
                    genre=None,
                    composer=None,
                    producer=None,
                    publisher=None,
                ),
                evidence_note="The booklet names these values.",
                supplied_fields=("title", "artist", "album"),
                source_size_bytes=current.size_bytes,
                source_modified_time_ns=current.modified_time_ns,
            ),
        )
    own_values = _record(factory, source)

    assert approved.identification_state is IdentificationState.IDENTIFIED
    assert approved.review_state is ReviewState.APPROVED and approved.identified_at is not None
    assert kept.identification_state is IdentificationState.UNRESOLVED
    assert kept.review_state is ReviewState.REJECTED
    assert own_values.identification_state is IdentificationState.IDENTIFIED


def test_the_apply_of_an_approval_keeps_the_file_identified(tmp_path: Path) -> None:
    factory, source = _library(tmp_path)
    candidate_id = _research(factory, source, 1)
    with factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(source, candidate_id)
    approved_at = _record(factory, source).identified_at

    target = _apply(factory, tmp_path, source, candidate_id)
    written = _record(factory, target)

    assert written.identification_state is IdentificationState.IDENTIFIED
    assert written.identified_at == approved_at
    # The written bytes still need their fingerprint and research; the Review row is gone.
    assert written.fingerprint_state.value == "not_started"
    assert written.review_state is ReviewState.NOT_READY and written.candidate_count == 0
    assert written.carried_identification is True
    # Library processing researches the written bytes exactly as before the fix.
    assert _needs_identification(written) is True


def test_a_new_fingerprint_of_the_same_audio_keeps_it_and_other_audio_resets_it(
    tmp_path: Path,
) -> None:
    factory, source = _library(tmp_path)
    candidate_id = _research(factory, source, 1)
    with factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(source, candidate_id)
    target = _apply(factory, tmp_path, source, candidate_id)

    def fingerprint(payload: str) -> InventoryRecord:
        with factory.begin() as session:
            inventory = InventoryRepository(session)
            claimed = inventory.mark_fingerprint_running(target)
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=claimed.id,
                fingerprint_payload=payload,
                duration_seconds=180.0,
                generated_at=datetime.now(UTC),
                expected_size_bytes=claimed.size_bytes,
                expected_modified_time_ns=claimed.modified_time_ns,
            )
        return _record(factory, target)

    same = fingerprint(_FINGERPRINT)
    other = fingerprint(_OTHER_AUDIO)

    assert same.fingerprint_state.value == "ready"
    assert same.identification_state is IdentificationState.IDENTIFIED
    assert other.identification_state is IdentificationState.NOT_STARTED


def test_interrupted_fingerprinting_keeps_a_carried_state(tmp_path: Path) -> None:
    factory, source = _library(tmp_path)
    candidate_id = _research(factory, source, 1)
    with factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(source, candidate_id)
    target = _apply(factory, tmp_path, source, candidate_id)
    with factory.begin() as session:
        InventoryRepository(session).mark_fingerprint_running(target)
    with factory.begin() as session:
        IdentificationWorkRepository(session).recover_interrupted(now=datetime.now(UTC))

    record = _record(factory, target)
    assert record.fingerprint_state.value == "queued"
    assert record.identification_state is IdentificationState.IDENTIFIED


def test_the_undo_keeps_the_identification(tmp_path: Path) -> None:
    factory, source = _library(tmp_path)
    candidate_id = _research(factory, source, 1)
    with factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(source, candidate_id)
    with factory() as session:
        decision = IdentificationReviewRepository(session).get_approved_decision(
            source, candidate_id
        )
    assert decision is not None
    target = _apply(factory, tmp_path, source, candidate_id)
    store = FileTransactionEventStore(factory)
    applied = [event for event in store.list_incomplete(limit=10)]
    assert applied == []  # the Apply committed
    from beatneat.application.metadata_mutation import receipt_from_event

    operation_id = next(
        event.operation_id
        for event in _committed_events(factory)
        if event.transaction_kind == "file_apply"
    )
    receipt = receipt_from_event(store.load_transaction(operation_id)[-1])
    undo = MetadataMutationExecutor(event_store=store).undo(receipt)
    FileProjectionService(session_factory=factory).project(undo.operation_id)

    restored = _record(factory, source)
    assert restored.title == "Original title"
    assert restored.identification_state is IdentificationState.IDENTIFIED
    assert not target.exists()


def _committed_events(factory: SessionFactory):  # type: ignore[no-untyped-def]
    from sqlalchemy import select

    from beatneat.db.models import FileTransactionEventModel

    with factory() as session:
        return list(
            session.scalars(
                select(FileTransactionEventModel).where(
                    FileTransactionEventModel.event_type == "COMMITTED"
                )
            )
        )


def test_a_write_that_identifies_nothing_keeps_the_state_it_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, source = _library(tmp_path)
    candidate_id = _research(factory, source, 1)
    with factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(source, candidate_id)
        session.get(InventoryRecordModel, 1).identification_state = "unresolved"  # type: ignore[union-attr]
    # A transaction-only decision (an artist-name unification, a release-identity repair)
    # consumes no candidate: the projection keeps the state the write found.
    monkeypatch.setattr(
        IdentificationReviewRepository, "mark_decision_applied", lambda *_a, **_k: False
    )
    target = _apply(factory, tmp_path, source, candidate_id)

    assert _record(factory, target).identification_state is IdentificationState.UNRESOLVED


def test_an_external_change_still_resets_the_identification(tmp_path: Path) -> None:
    factory, source = _library(tmp_path)
    candidate_id = _research(factory, source, 1)
    with factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidate(source, candidate_id)
    target = _apply(factory, tmp_path, source, candidate_id)
    stat = target.stat()
    with factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=target,
            size_bytes=stat.st_size + 1,
            modified_time_ns=stat.st_mtime_ns + int(timedelta(seconds=5).total_seconds() * 1e9),
            status="ok",
        )

    assert _record(factory, target).identification_state is IdentificationState.NOT_STARTED


def test_needs_identification_ignores_a_settled_current_run(tmp_path: Path) -> None:
    factory, source = _library(tmp_path)
    _research(factory, source)
    unresolved = _record(factory, source)
    _research(factory, source, 1)
    identified = _record(factory, source)

    assert unresolved.identification_state is IdentificationState.UNRESOLVED
    assert _needs_identification(unresolved) is False
    assert _needs_identification(identified) is False
