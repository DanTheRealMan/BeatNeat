"""0.7.56: a cover Undo interrupted at its intent is resolved by the exact-source-identity rule.

v0.7.55 left one interrupted-write case for attention: a cover (artwork) Undo stopped after
``INTENT_RECORDED`` with its own staged copy beside the file. The Undo copies the file to its
safety copy (``<Apply backup folder>/undo-<id>/``), then the Apply's retained backup to
``.<name>.<id>.undo.stage``, and records ``PREPARED`` only after both verified and
``PROMOTION_INTENT`` before any rename. When the file still holds exactly the Apply's after bytes
nothing was undone; the Undo's own incomplete copy (a prefix of the backup, or a partial safety
copy) is moved to ``interrupted-stage`` with a receipt and the Undo closes
``RECOVERED_NOT_PROMOTED``, so the cover can be undone again. Synthetic fixtures only.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import pytest
from tests.integration.test_v0755_interrupted_cover_and_undo_recovery import (
    _PNG,
    _Cover,
    _portable_verified_delete,
)

import beatneat.application.artwork_mutation as artwork_mutation_module
from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkMutationExecutor,
    ArtworkProvenance,
)
from beatneat.application.artwork_recovery import recover_artwork_transactions
from beatneat.application.interrupted_stage import INTERRUPTED_STAGE_FOLDER, RECEIPT_NAME
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.db.artwork_execution_repository import ArtworkExecutionSnapshotRepository
from beatneat.db.models import ReviewDecisionModel

__all__ = ["_portable_verified_delete"]  # the shared autouse fixture


class _CoverUndo(_Cover):
    def commit_apply(self) -> str:
        """A committed, projected cover Apply of the file."""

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
        receipt = ArtworkMutationExecutor(event_store=self.store).apply(
            source=self.source,
            artwork=EmbeddedArtwork(_PNG, "image/png"),
            backup_directory=self.backup_root,
            provenance=provenance,
            authorization=authorization,
        )
        latest = self.store.list_events(receipt.operation_id)[-1]
        for event_type in ("PROJECTION_INTENT", "PROJECTION_UPDATED", "COMMITTED"):
            latest = self.store.append(
                operation_id=receipt.operation_id,
                transaction_kind="artwork_apply",
                event_type=event_type,
                payload=latest.payload,
                occurred_at=datetime.now(UTC),
            )
        self.written = self.source.read_bytes()
        assert self.written != self.original
        return receipt.operation_id

    def interrupt_undo(self, monkeypatch: pytest.MonkeyPatch, apply_id: str, *, stage: str) -> str:
        """Stop the Undo after its intent while it copies, as a killed process would."""

        real_copy = artwork_mutation_module._copy_from_stable_handle
        copies: list[Path] = []

        def copy(source: Path, destination: Path) -> None:
            copies.append(destination)
            if len(copies) == 1:  # the safety copy of the file
                if stage == "partial_safety":
                    destination.write_bytes(source.read_bytes()[:1000])
                    raise SystemExit("simulated stop while copying the safety copy")
                real_copy(source, destination)
                return
            data = source.read_bytes()  # the staged copy of the Apply's backup
            if stage == "stage_prefix":
                destination.write_bytes(data[: len(data) // 2])
            elif stage == "stage_complete":
                real_copy(source, destination)
            elif stage == "stage_foreign":
                destination.write_bytes(b"not the backup" * 16)
            raise SystemExit("simulated stop while staging the Undo")

        with monkeypatch.context() as patch:
            patch.setattr(artwork_mutation_module, "_copy_from_stable_handle", copy)
            with pytest.raises(SystemExit):
                ArtworkMutationExecutor(event_store=self.store).undo(apply_id)
        return next(
            event.operation_id
            for event in self.store.list_incomplete()
            if event.transaction_kind == "artwork_undo"
        )

    def apply_backup(self, apply_id: str) -> Path:
        return Path(str(self.store.list_events(apply_id)[0].payload["backup_path"]))


@pytest.mark.parametrize("stage", ["stage_prefix", "stage_complete"])
def test_an_interrupted_cover_undo_sets_its_staged_copy_aside_and_can_run_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    case = _CoverUndo(tmp_path)
    apply_id = case.commit_apply()
    undo_id = case.interrupt_undo(monkeypatch, apply_id, stage=stage)
    staged = case.staged(undo_id)
    safety = case.backup(undo_id)
    assert staged.exists() and safety.read_bytes() == case.written
    staged_bytes = staged.read_bytes()

    summary = recover_artwork_transactions(case.store)

    assert (summary.recovered_not_promoted, summary.interrupted_stages_set_aside) == (1, 1)
    assert case.events(undo_id) == ["INTENT_RECORDED", "RECOVERED_NOT_PROMOTED"]
    record = case.store.list_events(undo_id)[-1].payload["interrupted_stage"]
    assert isinstance(record, dict)
    folder = case.backup_root / INTERRUPTED_STAGE_FOLDER / undo_id
    assert record["reason"] == "undo_stage_prefix_of_backup"
    assert Path(record["recovery_path"]).parent == folder
    assert Path(record["recovery_path"]).read_bytes() == staged_bytes
    receipt = json.loads((folder / RECEIPT_NAME).read_text(encoding="utf-8"))
    assert receipt["copy_kind"] == "staged_copy" and receipt["operation_id"] == undo_id
    assert not staged.exists()
    assert case.source.read_bytes() == case.written  # nothing was undone
    assert case.apply_backup(apply_id).read_bytes() == case.original
    assert safety.read_bytes() == case.written  # the exact safety copy is left as it is

    # The Apply can be undone again, now completely.
    ArtworkMutationExecutor(event_store=case.store).undo(apply_id)
    assert case.source.read_bytes() == case.original


def test_a_partial_safety_copy_of_an_interrupted_cover_undo_is_set_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _CoverUndo(tmp_path)
    apply_id = case.commit_apply()
    undo_id = case.interrupt_undo(monkeypatch, apply_id, stage="partial_safety")
    safety = case.backup(undo_id)
    assert len(safety.read_bytes()) == 1000

    recover_artwork_transactions(case.store)

    assert case.events(undo_id) == ["INTENT_RECORDED", "RECOVERED_NOT_PROMOTED"]
    record = case.store.list_events(undo_id)[-1].payload["interrupted_stage"]
    assert isinstance(record, dict)
    assert record["reason"] == "partial_undo_safety_prefix_of_file"
    folder = case.backup_root / INTERRUPTED_STAGE_FOLDER / undo_id
    receipt = json.loads((folder / RECEIPT_NAME).read_text(encoding="utf-8"))
    assert receipt["copy_kind"] == "partial_undo_safety"
    assert not safety.exists() and case.source.read_bytes() == case.written


@pytest.mark.parametrize("change", ["foreign_stage", "file_changed", "backup_changed"])
def test_what_the_rule_cannot_prove_stays_for_attention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    case = _CoverUndo(tmp_path)
    apply_id = case.commit_apply()
    undo_id = case.interrupt_undo(
        monkeypatch,
        apply_id,
        stage="stage_foreign" if change == "foreign_stage" else "stage_prefix",
    )
    staged = case.staged(undo_id)
    if change == "file_changed":
        case.source.write_bytes(case.written + b"\x00later bytes")
    elif change == "backup_changed":
        backup = case.apply_backup(apply_id)
        backup.write_bytes(backup.read_bytes()[:-1] + b"\x01")
    left = staged.read_bytes()

    recover_artwork_transactions(case.store)

    assert case.events(undo_id) == ["INTENT_RECORDED", "RECOVERY_REQUIRED"]
    assert "interrupted_stage" not in case.store.list_events(undo_id)[-1].payload
    assert staged.read_bytes() == left  # never deleted, never moved
    assert not (case.backup_root / INTERRUPTED_STAGE_FOLDER / undo_id).exists()
