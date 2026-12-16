"""0.7.55: the 0.7.51 interrupted-Apply rules for cover Applies, Undo and partial backups.

Example (read-only): four cover Applies of one album cohort, Flock of Seagulls
"I Ran", stopped after ``INTENT_RECORDED`` and stayed
``RECOVERY_REQUIRED`` after a later startup recovery: one where file, backup and staged
copy hold exactly the before bytes, two where file and backup hold the
before bytes and there is no staged copy, and one whose file was moved away by a committed
metadata write that started from exactly this Apply's before bytes. The 0.7.51
limits: an Undo interrupted at its intent with its own staged copy, and an Apply whose backup
is partial, stayed recovery-required. Synthetic fixtures only.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.integration.test_v0751_interrupted_apply_recovery import (
    _apply,
    _complete_projection,
    _events,
    _manifest,
    _source_mp3,
    _store,
)

import beatneat.application.artwork_mutation as artwork_mutation_module
import beatneat.application.artwork_recovery as artwork_recovery_module
from beatneat.application import file_recovery as recovery_module
from beatneat.application import metadata_mutation as mutation_module
from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkMutationExecutor,
    ArtworkProvenance,
)
from beatneat.application.artwork_recovery import (
    cover_intent_not_promoted,
    find_superseding_cover_write,
    recover_artwork_transactions,
)
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.interrupted_stage import INTERRUPTED_STAGE_FOLDER, RECEIPT_NAME
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.recovery_attention import RecoveryAttentionService
from beatneat.application.scan_service import ScanService
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.db.artwork_execution_repository import ArtworkExecutionSnapshotRepository
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.domain.scope import OperationScope, ScanRoot

_PNG = b"\x89PNG\r\n\x1a\n" + b"flock-of-seagulls-cover"


@pytest.fixture(autouse=True)
def _portable_verified_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use native recovery where supported. Only simulate removal on other platforms."""
    from beatneat.application.filesystem_safety import removes_verified_files

    if removes_verified_files():
        return

    def remove(path: Path, verifier: Callable[[int], bool]) -> bool:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            if not verifier(descriptor):
                return False
            path.unlink()
            return True
        finally:
            os.close(descriptor)

    monkeypatch.setattr(recovery_module, "remove_verified_file_by_handle", remove)
    monkeypatch.setattr(artwork_recovery_module, "remove_verified_file_by_handle", remove)


# --- cover Applies ---------------------------------------------------------------------------


class _Cover:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.file_store = _store(tmp_path)
        self.session_factory: sessionmaker[Session] = self.file_store._session_factory
        self.store = ArtworkTransactionEventStore(self.session_factory)
        self.source = _source_mp3(tmp_path / "library" / "Flock Of Seagulls - I Ran.mp3")
        self.original = self.source.read_bytes()
        self.backup_root = (tmp_path / "backups").resolve()
        self.backup_root.mkdir(parents=True, exist_ok=True)
        ScanService(
            self.session_factory, inspector=inspect_mp3, batch_size=1, progress_every=1
        ).scan(OperationScope(roots=(ScanRoot(self.source.parent, recursive=False),)))

    def interrupt(self, monkeypatch: pytest.MonkeyPatch, *, stage: str) -> str:
        """Stop a cover Apply after its intent, as a killed process would."""

        context_id = "cover-candidate"
        provenance = ArtworkProvenance(
            provider_key="itunes",
            provider_name="Apple iTunes",
            candidate_id="artwork-1",
            context_id=context_id,
            expected_url="https://is1-ssl.mzstatic.com/image/a.jpg",
            final_url="https://is1-ssl.mzstatic.com/image/a.jpg",
            payload_sha256=hashlib.sha256(_PNG).hexdigest(),
        )
        decision_id = str(uuid5(NAMESPACE_URL, f"cover:{self.source}"))
        with self.session_factory.begin() as session:
            if session.get(ReviewDecisionModel, decision_id) is None:
                session.add(
                    ReviewDecisionModel(
                        id=decision_id,
                        batch_id=str(uuid5(NAMESPACE_URL, f"cover-batch:{self.source}")),
                        inventory_record_id=1,
                        candidate_id=context_id,
                        path=str(self.source),
                        decision="approved",
                        reason=None,
                        provider="test",
                        provider_recording_id=None,
                        provider_release_id=None,
                        proposed_title="I Ran",
                        proposed_artist="A Flock of Seagulls",
                        proposed_album=None,
                        confidence_score=1.0,
                        decided_at=datetime.now(UTC),
                    )
                )
        authorization = ArtworkMutationAuthorization(decision_id, context_id, True)
        with self.session_factory.begin() as session:
            ArtworkExecutionSnapshotRepository(session).bind(
                source=self.source, provenance=provenance, authorization=authorization
            )
        real_copy = artwork_mutation_module._copy_from_open_handle
        copies: list[Path] = []

        def copy(source: Path, descriptor: int, destination: Path) -> None:
            copies.append(destination)
            if stage == "partial_backup" and len(copies) == 1:
                destination.write_bytes(self.original[: len(self.original) // 3])
                raise SystemExit("simulated stop while copying the backup")
            real_copy(source, descriptor, destination)

        def killed(staged: Path, *_args: Any, **_kwargs: Any) -> None:
            data = Path(staged).read_bytes()
            if stage == "prefix":
                Path(staged).write_bytes(data[: len(data) // 2])
            elif stage == "larger":
                Path(staged).write_bytes(data + b"\x00half-written cover" * 64)
            elif stage == "none":
                Path(staged).unlink()
            raise SystemExit("simulated stop while embedding the cover")

        with monkeypatch.context() as patch:
            patch.setattr(artwork_mutation_module, "_copy_from_open_handle", copy)
            patch.setattr(artwork_mutation_module, "replace_artwork_in_staged_copy", killed)
            with pytest.raises(SystemExit):
                ArtworkMutationExecutor(event_store=self.store).apply(
                    source=self.source,
                    artwork=EmbeddedArtwork(_PNG, "image/png"),
                    backup_directory=self.backup_root,
                    provenance=provenance,
                    authorization=authorization,
                )
        operation_id = next(
            event.operation_id
            for event in self.store.list_incomplete()
            if event.event_type == "INTENT_RECORDED"
        )
        return operation_id

    def close(self, operation_id: str) -> None:
        """The state a startup recovery left: INTENT_RECORDED, RECOVERY_REQUIRED."""

        latest = self.store.list_events(operation_id)[-1]
        self.store.append(
            operation_id=operation_id,
            transaction_kind="artwork_apply",
            event_type="RECOVERY_REQUIRED",
            payload=latest.payload,
        )

    def events(self, operation_id: str) -> list[str]:
        return [event.event_type for event in self.store.list_events(operation_id)]

    def staged(self, operation_id: str) -> Path:
        return Path(str(self.store.list_events(operation_id)[0].payload["staged_path"]))

    def backup(self, operation_id: str) -> Path:
        return Path(str(self.store.list_events(operation_id)[0].payload["backup_path"]))

    def attention(self) -> RecoveryAttentionService:
        return RecoveryAttentionService(
            file_store=self.file_store,
            artwork_store=self.store,
            bulk_store=BulkFileTransactionEventStore(self.session_factory),
        )


def test_startup_sets_aside_the_cover_stage_holding_the_before_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """3df64c17: file, backup and staged copy hold exactly the before bytes."""

    case = _Cover(tmp_path)
    operation_id = case.interrupt(monkeypatch, stage="exact")
    staged = case.staged(operation_id)
    assert staged.read_bytes() == case.original

    summary = recover_artwork_transactions(case.store)

    assert (summary.recovered_not_promoted, summary.interrupted_stages_set_aside) == (1, 1)
    assert case.events(operation_id) == ["INTENT_RECORDED", "RECOVERED_NOT_PROMOTED"]
    record = case.store.list_events(operation_id)[-1].payload["interrupted_stage"]
    assert isinstance(record, dict)
    folder = case.backup_root / INTERRUPTED_STAGE_FOLDER / operation_id
    assert record["reason"] == "not_larger_than_source"
    assert record["recovery_path"] == str(folder / staged.name.lstrip("."))
    assert Path(record["recovery_path"]).read_bytes() == case.original
    receipt = json.loads((folder / RECEIPT_NAME).read_text(encoding="utf-8"))
    assert receipt["copy_kind"] == "staged_copy"
    assert receipt["operation_id"] == operation_id
    assert not staged.exists()
    assert case.source.read_bytes() == case.original
    assert case.backup(operation_id).read_bytes() == case.original


@pytest.mark.parametrize("stage", ["exact", "prefix", "none"])
def test_the_production_records_are_rechecked_and_recorded_not_promoted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    """3df64c17 (a staged copy), 7cd9ba48 and a2c535b9 (none), already RECOVERY_REQUIRED."""

    case = _Cover(tmp_path)
    operation_id = case.interrupt(monkeypatch, stage=stage)
    case.close(operation_id)
    assert cover_intent_not_promoted(case.store.list_events(operation_id)) is not None
    assert [item.stage for item in case.attention().inspect().items] == [
        "Interrupted before promotion"
    ]

    summary = recover_artwork_transactions(case.store)

    assert summary.rechecked_not_promoted == 1
    assert summary.interrupted_stages_set_aside == (0 if stage == "none" else 1)
    assert case.events(operation_id) == [
        "INTENT_RECORDED",
        "RECOVERY_REQUIRED",
        "RECOVERY_CLEANUP_INTENT",
        "RECOVERED_NOT_PROMOTED",
    ]
    assert not case.staged(operation_id).exists()
    assert case.source.read_bytes() == case.original
    assert case.attention().inspect().items == ()
    again = recover_artwork_transactions(case.store)
    assert (again.rechecked_not_promoted, again.superseded, again.examined) == (0, 0, 0)


def test_history_reconciles_an_interrupted_cover_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _Cover(tmp_path)
    operation_id = case.interrupt(monkeypatch, stage="exact")
    case.close(operation_id)
    service = case.attention()
    (item,) = service.inspect().items
    assert item.category == "artwork"
    assert item.resolution_options == ("reconcile_inventory", "open_in_review")
    assert item.interrupted_stage_path == str(case.staged(operation_id))

    result = service.reconcile_inventory(
        [operation_id],
        project_file=lambda _op: pytest.fail("nothing to project"),
        project_artwork=lambda _op: pytest.fail("nothing to project"),
    )

    assert (result.reconciled, result.resolutions) == (1, {"not_promoted": 1})
    assert result.items[0].interrupted_stage_recovery_path is not None
    assert case.events(operation_id)[-1] == "RECOVERED_NOT_PROMOTED"


def test_a_larger_cover_stage_stays_for_attention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _Cover(tmp_path)
    operation_id = case.interrupt(monkeypatch, stage="larger")
    staged_bytes = case.staged(operation_id).read_bytes()
    case.close(operation_id)
    before = case.events(operation_id)

    recover_artwork_transactions(case.store)

    assert case.events(operation_id) == before
    assert case.staged(operation_id).read_bytes() == staged_bytes
    assert not (case.backup_root / INTERRUPTED_STAGE_FOLDER).exists()


def test_a_cover_whose_file_changed_stays_for_attention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _Cover(tmp_path)
    operation_id = case.interrupt(monkeypatch, stage="exact")
    case.source.write_bytes(case.original + b"edited elsewhere")

    recover_artwork_transactions(case.store)

    assert case.events(operation_id) == ["INTENT_RECORDED", "RECOVERY_REQUIRED"]
    assert case.staged(operation_id).read_bytes() == case.original


def test_a_partial_cover_backup_is_set_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _Cover(tmp_path)
    operation_id = case.interrupt(monkeypatch, stage="partial_backup")
    backup = case.backup(operation_id)
    partial = backup.read_bytes()
    assert 0 < len(partial) < len(case.original)

    recover_artwork_transactions(case.store)

    latest = case.store.list_events(operation_id)[-1]
    assert latest.event_type == "RECOVERED_NOT_PROMOTED"
    record = latest.payload["interrupted_stage"]
    assert isinstance(record, dict)
    assert record["reason"] == "partial_backup_prefix_of_source"
    assert Path(record["recovery_path"]).read_bytes() == partial
    assert not backup.exists()


def test_a_cover_apply_superseded_by_a_later_metadata_write_is_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """42993572: the committed metadata write 1beba8f9 moved the file from its before bytes."""

    case = _Cover(tmp_path)
    operation_id = case.interrupt(monkeypatch, stage="none")
    case.close(operation_id)
    # Before the later write nothing proves it superseded; it is provably not promoted.
    assert find_superseding_cover_write(case.store, case.store.list_events(operation_id)) is None
    # A later metadata write starts from exactly the cover Apply's before bytes and moves it.
    manifest = _manifest(
        tmp_path, case.source, label="later", target="A Flock of Seagulls - I Ran.mp3"
    )
    receipt = _apply(case.file_store, manifest, moved=True)
    _complete_projection(case.file_store, receipt.operation_id)
    assert not case.source.exists()

    evidence = find_superseding_cover_write(case.store, case.store.list_events(operation_id))
    assert evidence is not None and evidence.superseded_by == receipt.operation_id
    summary = recover_artwork_transactions(case.store)

    assert (summary.rechecked_not_promoted, summary.superseded) == (0, 1)
    latest = case.store.list_events(operation_id)[-1]
    assert latest.event_type == "RECOVERY_REQUIRED"
    assert latest.payload["recovery_resolution"] == "superseded"
    assert latest.payload["superseded_by_operation_id"] == receipt.operation_id
    assert latest.payload["superseded_by_kind"] == "metadata"
    assert case.store.list_attention() == ()
    assert case.backup(operation_id).read_bytes() == case.original


# --- the 0.7.51 limits: an interrupted Undo, a partial backup --------------------------------


def test_an_apply_with_a_partial_backup_is_not_promoted_and_can_be_applied_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source_mp3(tmp_path / "library" / "Song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source, label="partial-backup", target="Renamed.mp3")
    real_backup = mutation_module._create_or_reuse_verified_backup

    def killed(*, source: Path, source_descriptor: int, backup: Path, **_: Any) -> None:
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(original[: len(original) // 2])
        raise SystemExit("simulated stop while copying the backup")

    monkeypatch.setattr(mutation_module, "_create_or_reuse_verified_backup", killed)
    with pytest.raises(SystemExit):
        _apply(store, manifest, moved=True)
    monkeypatch.setattr(mutation_module, "_create_or_reuse_verified_backup", real_backup)
    operation_id = store.list_recent(limit=1)[0].operation_id

    summary = recover_file_transactions(store)

    assert (summary.recovered_not_promoted, summary.interrupted_stages_set_aside) == (1, 1)
    latest = store.load_transaction(operation_id)[-1]
    assert latest.event_type == "RECOVERED_NOT_PROMOTED"
    record = latest.payload["interrupted_stage"]
    assert isinstance(record, dict)
    assert record["reason"] == "partial_backup_prefix_of_source"
    assert not manifest.backup_path.exists()
    assert source.read_bytes() == original
    # The partial copy no longer blocks the manifest's backup slot: the decision applies.
    again = _apply(store, manifest, moved=True)
    assert again.target_path == manifest.target_path
    assert manifest.backup_path.read_bytes() == original


@pytest.mark.parametrize("copy", ["staged", "safety"])
def test_an_undo_interrupted_at_its_intent_is_not_promoted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, copy: str
) -> None:
    source = _source_mp3(tmp_path / "library" / "Song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source, label=f"undo-{copy}")
    receipt = _apply(store, manifest, moved=False)
    _complete_projection(store, receipt.operation_id)
    written = source.read_bytes()
    real_copy = mutation_module._durable_copy
    calls: list[Path] = []

    def killed(source_path: Path, destination: Path) -> None:
        calls.append(destination)
        wanted = 1 if copy == "safety" else 2
        if len(calls) == wanted:
            data = Path(source_path).read_bytes()
            destination.write_bytes(data[: len(data) // 2])
            raise SystemExit("simulated stop while copying")
        real_copy(source_path, destination)

    monkeypatch.setattr(mutation_module, "_durable_copy", killed)
    with pytest.raises(SystemExit):
        MetadataMutationExecutor(event_store=store).undo(receipt)
    monkeypatch.setattr(mutation_module, "_durable_copy", real_copy)
    undo_id = next(
        event.operation_id
        for event in store.list_recent(limit=5)
        if event.transaction_kind == "file_undo"
    )
    partial = calls[-1]
    assert partial.exists()
    for event_type in ("RECOVERY_INTENT", "RECOVERY_REQUIRED"):
        latest = store.load_transaction(undo_id)[-1]
        store.append(
            operation_id=undo_id,
            parent_operation_id=receipt.operation_id,
            transaction_kind="file_undo",
            event_type=event_type,  # type: ignore[arg-type]
            payload=latest.payload,
        )

    summary = recover_file_transactions(store)

    assert (summary.rechecked_not_promoted, summary.interrupted_stages_set_aside) == (1, 1)
    assert _events(store, undo_id)[-2:] == ["RECOVERY_INTENT", "RECOVERED_NOT_PROMOTED"]
    record = store.load_transaction(undo_id)[-1].payload["interrupted_stage"]
    assert isinstance(record, dict)
    assert record["reason"] == (
        "not_larger_than_backup" if copy == "staged" else "partial_undo_safety_prefix_of_file"
    )
    assert not partial.exists()
    assert source.read_bytes() == written
    # The Apply can be undone again.
    MetadataMutationExecutor(event_store=store).undo(receipt)
    assert source.read_bytes() == original


def test_a_cover_stage_left_beside_a_superseded_apply_is_set_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """3df64c17 today: its staged copy is still there and a later write rewrote the file."""

    case = _Cover(tmp_path)
    operation_id = case.interrupt(monkeypatch, stage="exact")
    case.close(operation_id)
    staged = case.staged(operation_id)
    manifest = _manifest(tmp_path, case.source, label="later-in-place")
    receipt = _apply(case.file_store, manifest, moved=False)
    _complete_projection(case.file_store, receipt.operation_id)
    assert case.source.read_bytes() != case.original
    assert cover_intent_not_promoted(case.store.list_events(operation_id)) is None

    summary = recover_artwork_transactions(case.store)

    assert (summary.rechecked_not_promoted, summary.superseded) == (0, 1)
    latest = case.store.list_events(operation_id)[-1]
    assert latest.payload["recovery_resolution"] == "superseded"
    assert latest.payload["superseded_by_operation_id"] == receipt.operation_id
    record = latest.payload["interrupted_stage"]
    assert isinstance(record, dict)
    assert record["reason"] == "superseded_never_promoted"
    assert Path(record["recovery_path"]).read_bytes() == case.original
    assert not staged.exists()


@pytest.mark.skipif(
    os.name != "nt",
    reason="Mapped drives and UNC paths are Windows; only there does a path key fold case.",
)
def test_a_mapped_drive_and_its_unc_path_have_one_path_key() -> None:
    """Cover writes journal the resolved UNC path, metadata writes the mapped drive's path."""

    from beatneat.filesystem import path_identity

    roots = ((r"\\nas\media" + "\\", "M:\\"),)
    unc = r"\\nas\Media\Music\Assorted\A Flock Of Seagulls - I Ran.mp3"
    drive = r"M:\Music\Assorted\A Flock of Seagulls - I Ran.mp3"
    assert path_identity.path_key(unc, roots) == path_identity.path_key(drive, roots)
    assert path_identity.path_key(unc, ()) != path_identity.path_key(drive, ())


def test_the_superseded_rules_compare_a_mapped_drive_and_its_unc_path_as_one_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rules compare journaled paths through ``file_path_key``: another spelling of the
    same file's folder (a mapped drive's UNC path) is the same file."""

    case = _Cover(tmp_path)
    operation_id = case.interrupt(monkeypatch, stage="none")
    case.close(operation_id)
    manifest = _manifest(tmp_path, case.source, label="later-elsewhere", target="Moved.mp3")
    receipt = _apply(case.file_store, manifest, moved=True)
    _complete_projection(case.file_store, receipt.operation_id)
    # The same file, journaled under another spelling of its folder.
    alias = tmp_path / "alias-drive"
    real_key = artwork_recovery_module.file_path_key

    def aliased(path: str | Path) -> str:
        text = str(path)
        library = str(case.source.parent)
        return real_key(text.replace(str(alias), library))

    writes = case.store.committed_writes_from
    monkeypatch.setattr(
        case.store,
        "committed_writes_from",
        lambda size, sha: tuple(
            replace_path(write, str(alias / case.source.name)) for write in writes(size, sha)
        ),
    )
    assert find_superseding_cover_write(case.store, case.store.list_events(operation_id)) is None
    monkeypatch.setattr(artwork_recovery_module, "file_path_key", aliased)
    evidence = find_superseding_cover_write(case.store, case.store.list_events(operation_id))
    assert evidence is not None and evidence.superseded_by == receipt.operation_id


def replace_path(write: Any, path: str) -> Any:
    from dataclasses import replace

    return replace(write, before=replace(write.before, path=path))
