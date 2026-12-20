"""Bounded durable multi-file Apply and compensating Undo tests."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
from mutagen.id3 import ID3, TIT2, TPE1

from beatneat.application.bulk_file_recovery import recover_bulk_file_transactions
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationError,
    BulkMetadataMutationExecutor,
    BulkMutationAuthorization,
    BulkMutationMember,
    BulkMutationPlan,
)
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    SourceIdentity,
    build_mutation_manifest,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository


def test_bulk_apply_and_restart_safe_batch_undo(tmp_path: Path) -> None:
    session_factory, plan = _setup_plan(tmp_path, count=2)
    file_store = FileTransactionEventStore(session_factory)
    progress: list[tuple[int, int, str]] = []
    executor = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(session_factory),
        file_event_store=file_store,
        project=lambda operation_id: _complete_projection(file_store, operation_id),
        progress=lambda completed, total, path: progress.append((completed, total, path)),
    )
    originals = {
        member.manifest.source.path: member.manifest.source.sha256_hex for member in plan.members
    }

    receipt = executor.apply(plan=plan, authorization=_authorize(plan))

    assert len(receipt.member_receipts) == 2
    assert all(ID3(path).getall("TIT2")[0].text == ["Reviewed title"] for path in originals)
    restarted = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(session_factory),
        file_event_store=file_store,
        project=lambda operation_id: _complete_projection(file_store, operation_id),
        progress=lambda completed, total, path: progress.append((completed, total, path)),
    )
    durable = restarted.latest_undoable_receipt()
    assert durable is not None and durable.operation_id == receipt.operation_id

    undo = restarted.undo(durable)

    assert len(undo.member_receipts) == 2
    assert [(completed, total) for completed, total, _path in progress] == [
        (1, 2),
        (2, 2),
        (1, 2),
        (2, 2),
    ]
    assert all(_digest(path) == digest for path, digest in originals.items())
    assert restarted.latest_undoable_receipt() is None


def test_bulk_apply_compensates_every_completed_member_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, plan = _setup_plan(tmp_path, count=3)
    file_store = FileTransactionEventStore(session_factory)
    originals = {
        member.manifest.source.path: member.manifest.source.sha256_hex for member in plan.members
    }
    original_apply = MetadataMutationExecutor.apply
    calls = 0

    def fail_second(self: MetadataMutationExecutor, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected batch member failure")
        return original_apply(self, **kwargs)

    monkeypatch.setattr(MetadataMutationExecutor, "apply", fail_second)
    executor = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(session_factory),
        file_event_store=file_store,
        project=lambda operation_id: _complete_projection(file_store, operation_id),
    )

    # 0.8.62: the message names the file, the reason and what was put back, in plain words.
    with pytest.raises(
        BulkMetadataMutationError,
        match=r"Bulk Apply stopped at file 2 of 3, song-1\.mp3: the file system refused a step",
    ) as raised:
        executor.apply(plan=plan, authorization=_authorize(plan))

    # 0.7.48: the error names the member whose own Apply failed, for isolation.
    error = raised.value
    assert (error.failed_member_index, error.completed_members, error.compensated) == (1, 1, True)
    assert error.failed_member_operation_id is not None and error.operation_id is not None
    assert isinstance(error.__cause__, OSError)
    assert all(_digest(path) == digest for path, digest in originals.items())
    assert not BulkFileTransactionEventStore(session_factory).list_incomplete()
    with session_factory() as session:
        latest = session.query(ReviewDecisionModel).count()
    assert latest == 3


def test_bulk_plan_and_authorization_reject_ambiguous_scope(tmp_path: Path) -> None:
    _session_factory, plan = _setup_plan(tmp_path, count=2)
    with pytest.raises(ValueError, match="distinct"):
        BulkMutationPlan.build((plan.members[0], plan.members[0]))
    forged = BulkMutationAuthorization(
        plan_id="0" * 64,
        apply_authorized=True,
        manifest_ids=tuple(member.manifest.manifest_id for member in plan.members),
        source_removal_manifest_ids=(),
    )
    session_factory = create_session_factory(create_database(tmp_path / "other.sqlite3"))
    executor = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(session_factory),
        file_event_store=FileTransactionEventStore(session_factory),
        project=lambda _operation_id: None,
    )
    with pytest.raises(BulkMetadataMutationError, match="does not match") as refused:
        executor.apply(plan=plan, authorization=forged)
    # A refusal before any file was touched names no member and no compensation.
    assert refused.value.compensated is None and refused.value.failed_member_index is None


@pytest.mark.parametrize("committed_members", [0, 1, 2])
def test_interrupted_bulk_apply_is_restart_reconciled(
    tmp_path: Path, committed_members: int
) -> None:
    session_factory, plan = _setup_plan(tmp_path, count=2)
    bulk_store = BulkFileTransactionEventStore(session_factory)
    file_store = FileTransactionEventStore(session_factory)
    originals = {
        member.manifest.source.path: member.manifest.source.sha256_hex for member in plan.members
    }
    batch_id = uuid4().hex
    member_operation_ids = tuple(uuid4().hex for _member in plan.members)
    payload = {
        "plan_id": plan.plan_id,
        "manifest_ids": [member.manifest.manifest_id for member in plan.members],
        "member_operation_ids": list(member_operation_ids),
        "member_count": len(plan.members),
    }
    bulk_store.append(
        operation_id=batch_id,
        transaction_kind="bulk_file_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
    )
    file_executor = MetadataMutationExecutor(event_store=file_store)
    for index in range(committed_members):
        member = plan.members[index]
        receipt = file_executor.apply(
            manifest=member.manifest,
            authorization=MutationAuthorization(
                member.manifest.manifest_id,
                True,
                member.manifest.requires_source_removal,
                member.review_candidate_id,
            ),
            operation_id=member_operation_ids[index],
        )
        _complete_projection(file_store, receipt.operation_id)

    summary = recover_bulk_file_transactions(
        event_store=bulk_store,
        file_event_store=file_store,
        project=lambda operation_id: _complete_projection(file_store, operation_id),
    )

    latest = bulk_store.load_transaction(batch_id)[-1]
    if committed_members == len(plan.members):
        assert summary.recovered_committed == 1
        assert latest.event_type == "RECOVERED_COMMITTED"
        assert all(ID3(path).getall("TIT2")[0].text == ["Reviewed title"] for path in originals)
    else:
        assert summary.recovered_rolled_back == 1
        assert latest.event_type == (
            "RECOVERED_ROLLED_BACK" if committed_members else "ROLLED_BACK"
        )
        assert all(_digest(path) == digest for path, digest in originals.items())


def test_interrupted_bulk_undo_resumes_remaining_exact_restores(tmp_path: Path) -> None:
    session_factory, plan = _setup_plan(tmp_path, count=2)
    bulk_store = BulkFileTransactionEventStore(session_factory)
    file_store = FileTransactionEventStore(session_factory)
    originals = {
        member.manifest.source.path: member.manifest.source.sha256_hex for member in plan.members
    }
    executor = BulkMetadataMutationExecutor(
        event_store=bulk_store,
        file_event_store=file_store,
        project=lambda operation_id: _complete_projection(file_store, operation_id),
    )
    receipt = executor.apply(plan=plan, authorization=_authorize(plan))
    undo_batch_id = uuid4().hex
    undo_ids = tuple(uuid4().hex for _receipt in receipt.member_receipts)
    payload = {
        "plan_id": plan.plan_id,
        "manifest_ids": [member.manifest.manifest_id for member in plan.members],
        "member_operation_ids": [value.operation_id for value in receipt.member_receipts],
        "undo_operation_ids": list(undo_ids),
        "member_count": len(plan.members),
    }
    bulk_store.append(
        operation_id=undo_batch_id,
        parent_operation_id=receipt.operation_id,
        transaction_kind="bulk_file_undo",
        event_type="INTENT_RECORDED",
        payload=payload,
    )
    last_index = len(receipt.member_receipts) - 1
    partial = MetadataMutationExecutor(event_store=file_store).undo(
        receipt.member_receipts[last_index], operation_id=undo_ids[last_index]
    )
    _complete_projection(file_store, partial.operation_id)

    summary = recover_bulk_file_transactions(
        event_store=bulk_store,
        file_event_store=file_store,
        project=lambda operation_id: _complete_projection(file_store, operation_id),
    )

    assert summary.recovered_committed == 1
    assert bulk_store.load_transaction(undo_batch_id)[-1].event_type == "RECOVERED_COMMITTED"
    assert all(_digest(path) == digest for path, digest in originals.items())


def _setup_plan(tmp_path: Path, *, count: int) -> tuple[object, BulkMutationPlan]:
    library = (tmp_path / "library").resolve()
    backup = (tmp_path / "backups").resolve()
    library.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    members: list[BulkMutationMember] = []
    for index in range(count):
        source = library / f"song-{index}.mp3"
        _write_source(source, title=f"Old title {index}")
        decision_id = str(uuid5(NAMESPACE_URL, f"bulk-decision:{tmp_path}:{index}"))
        candidate_id = f"candidate-{index}"
        manifest = build_mutation_manifest(
            decision_id=decision_id,
            source=_identity(source),
            managed_values=ManagedID3Values(
                title="Reviewed title",
                artist="Reviewed artist",
                album_artist="Reviewed artist",
                album="Reviewed album",
                track_number=index + 1,
                track_total=count,
                disc_number=1,
                disc_total=1,
                date="2026",
                genre="Test",
            ),
            library_root=library,
            target_relative_path=PureWindowsPath(source.name),
            backup_root=backup,
        )
        authorization = MutationAuthorization(
            manifest.manifest_id,
            True,
            False,
            candidate_id,
        )
        with session_factory.begin() as session:
            session.add(
                ReviewDecisionModel(
                    id=decision_id,
                    batch_id=str(uuid5(NAMESPACE_URL, f"bulk-batch:{decision_id}")),
                    inventory_record_id=index + 1,
                    candidate_id=candidate_id,
                    path=str(source),
                    decision="approved",
                    reason=None,
                    provider="synthetic",
                    provider_recording_id=None,
                    provider_release_id=None,
                    proposed_title=manifest.managed_values.title,
                    proposed_artist=manifest.managed_values.artist,
                    proposed_album=manifest.managed_values.album,
                    proposed_date=manifest.managed_values.date,
                    proposed_genre=manifest.managed_values.genre,
                    proposed_composer=manifest.managed_values.composer,
                    proposed_producer=manifest.managed_values.producer,
                    proposed_publisher=manifest.managed_values.publisher,
                    confidence_score=0.99,
                    decided_at=datetime(2026, 8, 3, tzinfo=UTC),
                )
            )
            session.flush()
            ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
        members.append(BulkMutationMember(manifest, candidate_id))
    return session_factory, BulkMutationPlan.build(members)


def _authorize(plan: BulkMutationPlan) -> BulkMutationAuthorization:
    return BulkMutationAuthorization(
        plan_id=plan.plan_id,
        apply_authorized=True,
        manifest_ids=tuple(member.manifest.manifest_id for member in plan.members),
        source_removal_manifest_ids=tuple(
            member.manifest.manifest_id
            for member in plan.members
            if member.manifest.requires_source_removal
        ),
    )


def _complete_projection(store: FileTransactionEventStore, operation_id: str) -> None:
    latest = store.load_transaction(operation_id)[-1]
    for event_type in ("PROJECTION_INTENT", "PROJECTION_UPDATED", "COMMITTED"):
        latest = store.append(
            operation_id=operation_id,
            parent_operation_id=latest.parent_operation_id,
            transaction_kind=latest.transaction_kind,
            event_type=event_type,  # type: ignore[arg-type]
            payload=latest.payload,
        )


def _write_source(path: Path, *, title: str) -> None:
    path.write_bytes(b"\xff\xfb\x90\x64" + b"synthetic-audio")
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=["Old artist"]))
    tags.save(path)


def _identity(path: Path) -> SourceIdentity:
    value = path.stat()
    return SourceIdentity(
        path=path.resolve(),
        size_bytes=value.st_size,
        modified_time_ns=value.st_mtime_ns,
        sha256_hex=_digest(path),
    )


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_failed_compensation_says_recovery_is_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, plan = _setup_plan(tmp_path, count=3)
    file_store = FileTransactionEventStore(session_factory)
    original_apply = MetadataMutationExecutor.apply
    calls = 0

    def fail_third(self: MetadataMutationExecutor, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        if calls == 3:
            raise OSError("injected batch member failure")
        return original_apply(self, **kwargs)

    def broken_undo(self: MetadataMutationExecutor, *_args: object, **_kwargs: object) -> None:
        raise OSError("injected restore failure")

    monkeypatch.setattr(MetadataMutationExecutor, "apply", fail_third)
    monkeypatch.setattr(MetadataMutationExecutor, "undo", broken_undo)
    executor = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(session_factory),
        file_event_store=file_store,
        project=lambda operation_id: _complete_projection(file_store, operation_id),
    )

    with pytest.raises(
        BulkMetadataMutationError, match="could not all be put back; they need recovery"
    ) as raised:
        executor.apply(plan=plan, authorization=_authorize(plan))

    error = raised.value
    assert (error.failed_member_index, error.completed_members, error.compensated) == (2, 2, False)
