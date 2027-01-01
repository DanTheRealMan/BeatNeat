"""Crash-safe filesystem-to-inventory projection integration tests."""

import os
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from beatneat.application.file_projection import FileProjectionService
from beatneat.application.metadata_mutation import (
    MetadataMutationExecutor,
    capture_source_identity,
)
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    build_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import (
    InventoryRecordModel,
    ReviewDecisionModel,
    ReviewExecutionSnapshotModel,
)
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewDecisionValues,
)
from beatneat.domain.identification import CandidateProposal
from beatneat.domain.pipeline import IdentificationState, ReviewState


def test_kept_release_values_are_snapshot_authority(tmp_path: Path) -> None:
    setup = _setup(tmp_path, moved=False)
    target = ReviewDecisionTarget(setup.source, setup.candidate_id)
    with setup.session_factory.begin() as session:
        reviews = IdentificationReviewRepository(session)
        old = reviews.get_approved_decision(setup.source, setup.candidate_id)
        assert old is not None and old.kept_release_values == {}
        inventory = session.get(InventoryRecordModel, old.inventory_record_id)
        assert inventory is not None
        inventory.album_artist = "Original release artist"
        inventory.track_number, inventory.track_total = 7, 20
        session.flush()
        reviews.renew_approved_candidates(
            (target,),
            values_by_candidate={
                setup.candidate_id: ReviewDecisionValues(
                    old.proposed_title,
                    old.proposed_artist,
                    old.proposed_album,
                    old.proposed_date,
                    None,
                    None,
                    None,
                    None,
                    keep_current_release_fields=frozenset({"album_artist", "track", "disc"}),
                )
            },
        )
        decision = reviews.get_approved_decision(setup.source, setup.candidate_id)
        assert decision is not None and decision.id != old.id
        assert decision.kept_release_values == {
            "album_artist": "Original release artist",
            "track_number": 7,
            "track_total": 20,
            "disc_number": None,
            "disc_total": None,
        }

    def planned(values: ManagedID3Values):
        original = setup.manifest
        return build_mutation_manifest(
            decision_id=decision.id,
            source=original.source,
            managed_values=values,
            library_root=original.library_root,
            target_relative_path=original.target_relative_path,
            backup_root=original.backup_path.parent.parent,
        )

    values = replace(
        setup.manifest.managed_values,
        album_artist="Original release artist",
        track_number=7,
        track_total=20,
    )
    forged = planned(replace(values, track_number=1))
    auth = MutationAuthorization(forged.manifest_id, True, False, setup.candidate_id)
    with (
        pytest.raises(ValueError, match="exact matching approved"),
        setup.session_factory.begin() as session,
    ):
        ReviewExecutionSnapshotRepository(session).bind(forged, auth)
    with (
        pytest.raises(IntegrityError, match="exact approved release values"),
        setup.session_factory.begin() as session,
    ):
        session.add(
            ReviewExecutionSnapshotModel(
                decision_id=decision.id,
                manifest_id=forged.manifest_id,
                candidate_id=setup.candidate_id,
                source_path=str(setup.source),
                manifest_document=serialize_mutation_manifest(forged),
                apply_authorized=True,
                source_removal_authorized=False,
                created_at=datetime.now(UTC),
            )
        )
    exact = planned(values)
    exact_auth = MutationAuthorization(exact.manifest_id, True, False, setup.candidate_id)
    with setup.session_factory.begin() as session:
        store = ReviewExecutionSnapshotRepository(session)
        store.bind(exact, exact_auth)
        store.require_exact(exact, exact_auth)

    with setup.session_factory.begin() as session:
        inventory = session.get(InventoryRecordModel, decision.inventory_record_id)
        assert inventory is not None
        inventory.track_number = 8
    with pytest.raises(ValueError, match="Approve again"), setup.session_factory.begin() as session:
        IdentificationReviewRepository(session).renew_approved_candidates((target,))


@pytest.mark.parametrize(
    "forgery",
    ['{"album_artist":"Another artist"}', '{"track_number":null}', '{"track":true}', "[]"],
)
def test_raw_review_decision_cannot_forge_release_keeps(tmp_path: Path, forgery: str) -> None:
    setup = _setup(tmp_path, moved=False)
    with (
        pytest.raises(IntegrityError, match="reviewed current values"),
        setup.session_factory.begin() as session,
    ):
        old = session.scalar(
            select(ReviewDecisionModel).where(ReviewDecisionModel.id == setup.manifest.decision_id)
        )
        assert old is not None
        fields = {
            field.name: getattr(old, field.name)
            for field in ReviewDecisionModel.__table__.columns
            if field.name not in {"sequence", "id", "kept_release_values_json"}
        }
        session.add(
            ReviewDecisionModel(id="forged-approval", kept_release_values_json=forgery, **fields)
        )


def test_apply_and_undo_projection_are_durable_and_restart_safe(tmp_path: Path) -> None:
    setup = _setup(tmp_path, moved=True)
    receipt = setup.executor.apply(
        manifest=setup.manifest,
        authorization=MutationAuthorization(
            setup.manifest.manifest_id, True, True, setup.candidate_id
        ),
    )

    FileProjectionService(session_factory=setup.session_factory).project(receipt.operation_id)

    assert setup.store.load_transaction(receipt.operation_id)[-1].event_type == "COMMITTED"
    with setup.session_factory() as session:
        record = InventoryRepository(session).get_by_path(receipt.target_path)
        dossier = IdentificationReviewRepository(session).get_dossier(setup.candidate_id)
    assert record is not None
    assert record.title == "Projected title"
    # 0.8.13 (part X): the Apply wrote the approved identification; the state keeps it (it
    # read not_started until then) while the Review row and the research belong to the old bytes.
    assert record.identification_state is IdentificationState.IDENTIFIED
    assert record.review_state is ReviewState.NOT_READY
    assert record.candidate_count == 0 and record.carried_identification is True
    assert dossier is not None and dossier.candidate.status == "applied"

    undo_receipt = setup.executor.undo(receipt)
    FileProjectionService(session_factory=setup.session_factory).project(undo_receipt.operation_id)

    with setup.session_factory() as session:
        restored = InventoryRepository(session).get_by_path(receipt.source_path)
        stale_target = InventoryRepository(session).get_by_path(receipt.target_path)
    assert restored is not None
    assert restored.title == "Original title"
    # The Undo restores the tags, not the identity of the recording: still identified.
    assert restored.identification_state is IdentificationState.IDENTIFIED
    assert stale_target is None
    assert setup.store.load_transaction(undo_receipt.operation_id)[-1].event_type == "COMMITTED"


def test_projection_sql_and_updated_event_roll_back_together_then_resume(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    setup = _setup(tmp_path, moved=False)
    receipt = setup.executor.apply(
        manifest=setup.manifest,
        authorization=MutationAuthorization(
            setup.manifest.manifest_id, True, False, setup.candidate_id
        ),
    )
    service = FileProjectionService(session_factory=setup.session_factory)
    real_append = service._event_store.append_in_session

    def fail_after_append(*args, **kwargs):  # type: ignore[no-untyped-def]
        result = real_append(*args, **kwargs)
        if kwargs.get("event_type") == "PROJECTION_UPDATED":
            raise RuntimeError("simulated projection transaction crash")
        return result

    monkeypatch.setattr(service._event_store, "append_in_session", fail_after_append)
    with pytest.raises(RuntimeError, match="projection transaction crash"):
        service.project(receipt.operation_id)

    assert setup.store.load_transaction(receipt.operation_id)[-1].event_type == "PROJECTION_INTENT"
    with setup.session_factory() as session:
        record = InventoryRepository(session).get_by_path(receipt.source_path)
        dossier = IdentificationReviewRepository(session).get_dossier(setup.candidate_id)
    assert record is not None and record.title == "Original title"
    assert dossier is not None and dossier.candidate.status == "selected"

    resumed = FileProjectionService(session_factory=setup.session_factory)
    summary = resumed.recover_pending()
    assert summary.completed == 1 and summary.failed == 0
    assert setup.store.load_transaction(receipt.operation_id)[-1].event_type == "COMMITTED"
    with setup.session_factory() as session:
        record = InventoryRepository(session).get_by_path(receipt.target_path)
    assert record is not None and record.title == "Projected title"


def test_projection_accepts_smb_timestamp_normalization_when_bytes_match(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path, moved=True)
    receipt = setup.executor.apply(
        manifest=setup.manifest,
        authorization=MutationAuthorization(
            setup.manifest.manifest_id, True, True, setup.candidate_id
        ),
    )
    target_stat = receipt.target_path.stat()
    normalized_mtime = target_stat.st_mtime_ns - (target_stat.st_mtime_ns % 1_000_000_000)
    os.utime(receipt.target_path, ns=(target_stat.st_atime_ns, normalized_mtime))

    FileProjectionService(session_factory=setup.session_factory).project(receipt.operation_id)

    assert setup.store.load_transaction(receipt.operation_id)[-1].event_type == "COMMITTED"
    with setup.session_factory() as session:
        record = InventoryRepository(session).get_by_path(receipt.target_path)
    assert record is not None
    assert record.modified_time_ns == receipt.target_path.stat().st_mtime_ns
    assert record.modified_time_ns != receipt.after.modified_time_ns


def test_projection_finishes_when_committed_target_is_verified_but_backup_was_pruned(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path, moved=True)
    receipt = setup.executor.apply(
        manifest=setup.manifest,
        authorization=MutationAuthorization(
            setup.manifest.manifest_id, True, True, setup.candidate_id
        ),
    )
    receipt.backup_path.unlink()

    FileProjectionService(session_factory=setup.session_factory).project(receipt.operation_id)

    assert setup.store.load_transaction(receipt.operation_id)[-1].event_type == "COMMITTED"
    with setup.session_factory() as session:
        record = InventoryRepository(session).get_by_path(receipt.target_path)
    assert record is not None and record.title == "Projected title"


def test_projection_absorbs_unprocessed_target_discovered_by_interleaved_rescan(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path, moved=True)
    receipt = setup.executor.apply(
        manifest=setup.manifest,
        authorization=MutationAuthorization(
            setup.manifest.manifest_id, True, True, setup.candidate_id
        ),
    )
    target_stat = receipt.target_path.stat()
    with setup.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=receipt.target_path,
            size_bytes=target_stat.st_size,
            modified_time_ns=target_stat.st_mtime_ns,
            status="pending",
        )

    FileProjectionService(session_factory=setup.session_factory).project(receipt.operation_id)

    assert setup.store.load_transaction(receipt.operation_id)[-1].event_type == "COMMITTED"
    with setup.session_factory() as session:
        source = InventoryRepository(session).get_by_path(receipt.source_path)
        target = InventoryRepository(session).get_by_path(receipt.target_path)
        dossier = IdentificationReviewRepository(session).get_dossier(setup.candidate_id)
    assert source is not None and source.status == "unavailable"
    assert target is not None and target.title == "Projected title"
    assert dossier is not None and dossier.candidate.status == "applied"


def test_projection_records_a_write_whose_target_a_scan_already_found(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path, moved=True)
    receipt = setup.executor.apply(
        manifest=setup.manifest,
        authorization=MutationAuthorization(
            setup.manifest.manifest_id, True, True, setup.candidate_id
        ),
    )
    target_stat = receipt.target_path.stat()
    with setup.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=receipt.target_path,
            size_bytes=target_stat.st_size,
            modified_time_ns=target_stat.st_mtime_ns,
            status="ok",
        )

    def reject_stale_decision(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise ValueError("simulated superseding Review decision")

    monkeypatch.setattr(
        IdentificationReviewRepository,
        "mark_decision_applied",
        reject_stale_decision,
    )

    FileProjectionService(session_factory=setup.session_factory).project(receipt.operation_id)

    # 0.9.11: the file is exactly what was written, so the change is done and keeps its Undo.
    final = setup.store.load_transaction(receipt.operation_id)[-1]
    assert final.event_type == "COMMITTED"
    assert "recovery_resolution" not in final.payload
    with setup.session_factory() as session:
        found = InventoryRepository(session).get_by_path(receipt.target_path)
    assert found is not None and found.title == "Projected title"


def test_projection_does_not_carry_identification_from_another_snapshot(tmp_path: Path) -> None:
    setup = _setup(tmp_path, moved=False)
    receipt = setup.executor.apply(
        manifest=setup.manifest,
        authorization=MutationAuthorization(
            setup.manifest.manifest_id, True, False, setup.candidate_id
        ),
    )
    with setup.session_factory.begin() as session:
        model = session.scalars(select(InventoryRecordModel)).one()
        model.size_bytes += 1
    FileProjectionService(session_factory=setup.session_factory).project(receipt.operation_id)
    with setup.session_factory() as session:
        projected = InventoryRepository(session).get_by_path(setup.source)
    assert projected is not None and projected.title == "Projected title"
    assert projected.identification_state is IdentificationState.NOT_STARTED


def test_projection_unconditionally_invalidates_equal_stat_inventory_state(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path, moved=False)
    before_stat = setup.source.stat()

    with setup.session_factory.begin() as session:
        InventoryRepository(session).relocate_discovered_file(
            source_path=setup.source,
            target_path=setup.source,
            size_bytes=before_stat.st_size,
            modified_time_ns=before_stat.st_mtime_ns,
            status="ok",
        )

    with setup.session_factory() as session:
        record = InventoryRepository(session).get_by_path(setup.source)
    assert record is not None
    assert record.identification_state is IdentificationState.NOT_STARTED
    assert record.review_state is ReviewState.NOT_READY


class _Setup:
    def __init__(
        self,
        *,
        session_factory,  # type: ignore[no-untyped-def]
        store: FileTransactionEventStore,
        executor: MetadataMutationExecutor,
        source: Path,
        manifest,  # type: ignore[no-untyped-def]
        candidate_id: str,
    ) -> None:
        self.session_factory = session_factory
        self.store = store
        self.executor = executor
        self.source = source
        self.manifest = manifest
        self.candidate_id = candidate_id


def _setup(tmp_path: Path, *, moved: bool) -> _Setup:
    source = tmp_path / "library" / "incoming" / "song.mp3"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\xff\xfb\x90\x64" + b"audio")
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Original title"]))
    tags.add(TPE1(encoding=3, text=["Original artist"]))
    tags.add(TALB(encoding=3, text=["Original album"]))
    tags.save(source)
    stat = source.stat()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=source,
            size_bytes=stat.st_size,
            modified_time_ns=stat.st_mtime_ns,
            status="pending",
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
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        review = IdentificationReviewRepository(session)
        candidate = review.replace_candidates(source, (_candidate(),))[0]
        review.approve_candidate(source, candidate.id)
    with session_factory() as session:
        decision = IdentificationReviewRepository(session).get_approved_decision(
            source, candidate.id
        )
    assert decision is not None
    relative = (
        PureWindowsPath("Projected artist/Projected title.mp3")
        if moved
        else PureWindowsPath("incoming/song.mp3")
    )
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
        target_relative_path=relative,
        backup_root=(tmp_path / "backups").resolve(),
    )
    authorization = MutationAuthorization(manifest.manifest_id, True, moved, candidate.id)
    with session_factory.begin() as session:
        ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
    store = FileTransactionEventStore(session_factory)
    return _Setup(
        session_factory=session_factory,
        store=store,
        executor=MetadataMutationExecutor(event_store=store),
        source=source,
        manifest=manifest,
        candidate_id=candidate.id,
    )


def _candidate() -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz",
        provider_recording_id="recording-projection",
        provider_release_id="release-projection",
        title="Projected title",
        artist="Projected artist",
        album="Projected album",
        release_group_id="group-projection",
        release_date="2026-01-01",
        original_release_date="2026-01-01",
        edition="Test edition",
        source_url="https://musicbrainz.org/release/release-projection",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=0.99,
        rank=1,
        query_summary="Projection integration candidate.",
        retrieved_at=datetime(2026, 7, 31, tzinfo=UTC),
        evidence=(),
    )
