"""0.8.63: giving an approval back never revives an overruled one, and never races.

Three rules of ``review.rolled_back_approvals.*``, each proved through the real service on a
synthetic failed Bulk Apply:

* **Anything newer wins.** Whatever the owner or an agent decided or did about the file after the
  approval, wherever that is kept (``db/later_intent``), leaves the file out.
* **One unit per file.** The file is read again after the progress callback and compared again
  inside the write transaction, at its start and just before its commit. A file that changed
  anywhere on the way keeps its record as it was, and its approval is not given back.
* **Undo puts back exactly what was, or nothing.** The whole row, the candidates, the file and every
  later intent must be as the give-back left them.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from tests.unit.automation.test_v0861_repair_on_apply import (
    _second_track,
    _seeded,
    _truncate_seeded,
)
from tests.unit.automation.test_v0863_rolled_back_approvals import (
    EXECUTE,
    PREVIEW,
    UNDO,
    _approved_paths,
    _failed_bulk_apply_as_in_0861,
    _library,
    _use_put_back_for_the_test_batch,
)

import beatneat.automation.rolled_back_approval_operations as operations
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    deserialize_mutation_manifest,
)
from beatneat.automation.rolled_back_approval_operations import (
    LEFT_OUT_REASONS,
    NOT_IN_LIBRARY,
    NOT_IN_LIBRARY_REASONS,
)
from beatneat.automation.service import AutomationService
from beatneat.db import sqlite_library
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ReviewDecisionModel,
    ReviewExecutionSnapshotModel,
)
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.reviewer_decision_repository import ReviewerDecisionRepository

RELEASE = "0fe19fd1-9dc1-4ed5-9ec2-6a2d1f3c4b5a"


# ---- helpers -------------------------------------------------------------------------------------


def _stranded(
    tmp_path: Path, name: str, monkeypatch: pytest.MonkeyPatch, *, count: int = 2
) -> tuple[AutomationService, list[dict[str, str]]]:
    """``count - 1`` files a failed Bulk Apply put back without their approvals."""

    service, selections = _library(tmp_path, name, count)
    _failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=count - 1)
    return service, selections


def _record(session: Session, path: str) -> InventoryRecordModel:
    record = session.scalar(select(InventoryRecordModel).where(InventoryRecordModel.path == path))
    assert record is not None
    return record


def _rows(service: AutomationService, path: str) -> tuple[Any, ...]:
    """The record's whole row and its candidates: what must never change by accident."""

    with service.session_factory() as session:
        row = (
            session.execute(
                text("SELECT * FROM inventory_records WHERE path = :path"), {"path": path}
            )
            .mappings()
            .one()
        )
        candidates = session.execute(
            text(
                "SELECT id, status, identification_run_id FROM identification_candidates "
                "WHERE inventory_record_id = :record ORDER BY id"
            ),
            {"record": row["id"]},
        ).all()
    return tuple(row.items()), tuple(tuple(item) for item in candidates)


def _journal_events(service: AutomationService) -> int:
    with service.session_factory() as session:
        return int(session.scalar(text("SELECT count(*) FROM approval_restore_events")) or 0)


def _flip(path: Path) -> None:
    """Other bytes of the same size, with the modification time put back."""

    stat = path.stat()
    data = path.read_bytes()
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def _replace(path: Path) -> None:
    """Another file of the same bytes, size and time at the same path."""

    stat = path.stat()
    other = path.with_name(f"{path.stem} replacement{path.suffix}")
    other.write_bytes(path.read_bytes())
    os.utime(other, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    os.replace(other, path)


def _execute(service: AutomationService, preview: dict[str, Any], **extra: Any) -> dict[str, Any]:
    try:
        return service.execute_rolled_back_approvals(
            confirmation_id=str(preview["confirmation_id"]), **extra
        )
    except KeyboardInterrupt:  # it would end the test process, not the test
        pytest.fail("A Ctrl+C came through, and the run's result is lost.")


# ---- anything newer wins -------------------------------------------------------------------------


Later = Callable[[AutomationService, str, str], None]


def _standing(kind: str, **fields: Any) -> Later:
    def record(service: AutomationService, path: str, _candidate: str) -> None:
        with service.session_factory.begin() as session:
            ReviewerDecisionRepository(session).record(
                _record(session, path), kind=kind, note="A later decision.", **fields
            )

    return record


def _keep(service: AutomationService, path: str, _candidate: str) -> None:
    kept = service.keep_reviewed(Path(path), note="Keep the original tags.")
    assert kept["decision"]["kind"] == "keep"


def _review_decision(provider: str, decision: str) -> Later:
    def record(service: AutomationService, path: str, candidate: str) -> None:
        with service.session_factory.begin() as session:
            session.add(
                ReviewDecisionModel(
                    id=str(uuid.uuid4()),
                    batch_id=str(uuid.uuid4()),
                    inventory_record_id=_record(session, path).id,
                    candidate_id=candidate,
                    path=path,
                    decision=decision,
                    reason=None if decision == "approved" else "Kept as it is.",
                    provider=provider,
                    proposed_title="Another title",
                    proposed_artist="Another artist",
                    confidence_score=1.0,
                    decided_at=datetime.now(UTC),
                    origin="manual",
                )
            )

    return record


def _decision_event(event: str) -> Later:
    """A standing decision from before the approval, whose standing changed after it."""

    def record(service: AutomationService, path: str, _candidate: str) -> None:
        with service.session_factory.begin() as session:
            repository = ReviewerDecisionRepository(session)
            decision = repository.record(
                _record(session, path),
                kind="cover",
                note="An older cover.",
                document={"cover": {"kind": "keep_current"}},
            )
            session.execute(text("DROP TRIGGER IF EXISTS reviewer_decision_update_guard"))
            for trigger in session.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                    "AND tbl_name = 'reviewer_decisions'"
                )
            ).all():
                session.execute(text(f"DROP TRIGGER {trigger[0]}"))
            session.execute(
                text("UPDATE reviewer_decisions SET decided_at = '2026-01-01 00:00:00.000000'")
            )
            repository.append_event(decision.id, event, reason="test", message="Changed.")

    return record


def _selected_elsewhere(service: AutomationService, path: str, candidate: str) -> None:
    with service.session_factory.begin() as session:
        source = session.get_one(IdentificationCandidateModel, candidate)
        session.add(
            IdentificationCandidateModel(
                id=str(uuid.uuid4()),
                inventory_record_id=source.inventory_record_id,
                provider="musicbrainz",
                title="Another proposal",
                artist=source.artist,
                confidence_score=0.9,
                rank=2,
                status="selected",
                query_summary="Chosen later.",
                retrieved_at=source.retrieved_at,
            )
        )


def _researched(service: AutomationService, path: str, candidate: str) -> None:
    with service.session_factory.begin() as session:
        source = session.get_one(IdentificationCandidateModel, candidate)
        run = session.get_one(IdentificationRunModel, source.identification_run_id)
        session.add(
            IdentificationRunModel(
                id=str(uuid.uuid4()),
                inventory_record_id=run.inventory_record_id,
                fingerprint_id=run.fingerprint_id,
                source_size_bytes=run.source_size_bytes,
                source_modified_time_ns=run.source_modified_time_ns,
                resolver_version=run.resolver_version,
                scoring_policy_version=run.scoring_policy_version,
                status="completed",
                created_at=datetime.now(UTC),
            )
        )


def _review_state(state: str) -> Later:
    def change(service: AutomationService, path: str, _candidate: str) -> None:
        with service.session_factory.begin() as session:
            _record(session, path).review_state = state

    return change


def _confirmed_again(service: AutomationService, path: str, candidate: str) -> None:
    """The same approval bound to another exact change: an Apply confirmed again."""

    with service.session_factory.begin() as session:
        snapshot = session.scalar(
            select(ReviewExecutionSnapshotModel).where(
                ReviewExecutionSnapshotModel.source_path == path
            )
        )
        assert snapshot is not None
        manifest = deserialize_mutation_manifest(snapshot.manifest_document)
        from beatneat.application.mutation_plan import build_mutation_manifest

        other = build_mutation_manifest(
            decision_id=manifest.decision_id,
            source=manifest.source,
            managed_values=manifest.managed_values,
            library_root=manifest.library_root,
            target_relative_path=manifest.target_relative_path,
            backup_root=Path(manifest.backup_path).parent.parent / "another",
        )
        ReviewExecutionSnapshotRepository(session).bind(
            other, MutationAuthorization(other.manifest_id, True, False, candidate)
        )


def _sql(*statements: str) -> Later:
    def run(service: AutomationService, path: str, candidate: str) -> None:
        with service.session_factory.begin() as session:
            record = _record(session, path)
            session.execute(text("PRAGMA defer_foreign_keys=ON"))
            for statement in statements:
                names = {
                    "record": record.id,
                    "path": path,
                    "normalized": record.normalized_path,
                    "candidate": candidate,
                    "id": uuid.uuid4().hex,
                    "uuid": str(uuid.uuid4()),
                    "now": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f"),
                    "iso": datetime.now(UTC).isoformat(),
                }
                clause = text(statement)
                session.execute(
                    clause, {name: names[name] for name in clause._bindparams if name in names}
                )

    return run


def _written_again(service: AutomationService, path: str, candidate: str) -> None:
    """Approved and applied again, then undone on request: the same bytes, and a later write."""

    with service.session_factory.begin() as session:
        record = _record(session, path)
        chosen = session.get_one(IdentificationCandidateModel, candidate)
        record.current_identification_run_id = chosen.identification_run_id
        chosen.status = "proposed"
        record.review_state = "required"
        record.candidate_count = 1
    service.approve(Path(path), candidate)
    preview = service.preview_review_apply(Path(path), candidate)
    receipt = service.execute_review_apply(
        Path(path),
        candidate,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )
    service.undo_review_apply(str(receipt["operation_id"]))


LATER: dict[str, tuple[Later, str]] = {
    "keep": (_keep, "newer_decision"),
    "hold": (_standing("hold"), "newer_decision"),
    "own_values": (
        _standing("values", document={"values": {"title": "Mine"}}),
        "newer_decision",
    ),
    "chosen_candidate": (_standing("candidate", release_id=RELEASE), "newer_decision"),
    "rejected_release": (_standing("reject", release_id=RELEASE), "newer_decision"),
    "cover_after_the_apply": (
        _standing("cover", document={"cover": {"kind": "keep_current"}}),
        "newer_decision",
    ),
    "revoked_standing_decision": (_decision_event("revoked"), "newer_decision"),
    "approved_again": (
        _review_decision("musicbrainz-deep-research", "approved"),
        "newer_decision",
    ),
    "kept_unresolved": (
        _review_decision("musicbrainz-deep-research", "kept_unresolved"),
        "newer_decision",
    ),
    "own_values_approved": (_review_decision("manual-values", "approved"), "newer_decision"),
    "tag_edit_approved": (_review_decision("genre-repair", "approved"), "newer_decision"),
    "another_proposal_selected": (_selected_elsewhere, "newer_decision"),
    "researched": (_researched, "researched_since"),
    "review_state_rejected": (_review_state("rejected"), "newer_decision"),
    "review_state_required": (_review_state("required"), "researched_since"),
    "apply_confirmed_again": (_confirmed_again, "newer_decision"),
    "cover_approved": (
        _sql(
            "INSERT INTO artwork_authorizations (id, candidate_id, source_path, authorized_at) "
            "VALUES (:uuid, :candidate, :path, :now)"
        ),
        "newer_decision",
    ),
    "planned_batch": (
        _sql(
            "INSERT INTO tranche_jobs (tranche_id, name, status, step, document_sha256, "
            "settings_document, steps_document, item_count, created_at, updated_at) VALUES "
            "(lower(hex(zeroblob(16))), 'Plan', 'paused', 'plan', "
            "lower(hex(zeroblob(32))), '{}', '{}', 1, :iso, :iso)",
            "INSERT INTO tranche_job_items (tranche_id, item_index, path, current_path, "
            "inventory_record_id, decision, pilot, state, decision_document, detail_document, "
            "updated_at) VALUES (lower(hex(zeroblob(16))), 0, :path, :path, :record, 'hold', 0, "
            "'pending', '{}', '{}', :iso)",
        ),
        "newer_decision",
    ),
    "browser_apply": (
        _sql(
            "INSERT INTO operation_runs (run_id, operation, lane, status, transport, "
            "arguments_document, progress_document, segments_document, segment, item_count, "
            "submitted_at, started_at, updated_at) VALUES "
            "(lower(hex(zeroblob(16))), 'review.apply.execute', 'write', 'running', "
            "'browser_review', '{}', '{}', '[]', 1, 1, :iso, :iso, :iso)",
            "INSERT INTO browser_apply_consents (run_id, origin, identity, "
            "authorization_revision, settings_sha256, plan_sha256, records_json) VALUES "
            "(lower(hex(zeroblob(16))), 'http://127.0.0.1:8765', '0123456789abcdef01234567', 1, "
            "lower(hex(zeroblob(32))), lower(hex(zeroblob(32))), '[' || :record || ']')",
        ),
        "newer_decision",
    ),
    "removed_and_restored": (
        _sql(
            "INSERT INTO duplicate_recovery_events (operation_id, event_index, transaction_kind, "
            "event_type, payload_document, occurred_at) VALUES (:id, 1, 'library_delete', "
            "'STARTED', json_object('source_path', :path, 'message', 'Removing it.'), :now)"
        ),
        "newer_decision",
    ),
    "moved_and_back": (
        _sql(
            "INSERT INTO inventory_path_history (inventory_record_id, normalized_path, path, "
            "reason, recorded_at) VALUES (:record, :normalized, :path, 'apply', :now)"
        ),
        "moved",
    ),
    "written_and_undone": (_written_again, "written_since"),
    "outside_change_observed": (
        _sql("UPDATE inventory_records SET outside_change_observed_at_ns = 1 WHERE id = :record"),
        "file_changed",
    ),
}


@pytest.mark.parametrize("name", sorted(LATER))
def test_a_later_intent_leaves_the_file_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Every place a later intent is kept: preview leaves the file out with the reason, and an
    Execute confirmed before that intent changes nothing."""

    later, reason = LATER[name]
    service, selections = _stranded(tmp_path, "later", monkeypatch)
    path, candidate = selections[0]["path"], selections[0]["candidate_id"]
    with closing(service):
        confirmed = service.invoke(PREVIEW, {})
        assert [item["path"] for item in confirmed["items"]] == [path]
        later(service, path, candidate)
        before = _rows(service, path)

        preview = service.invoke(PREVIEW, {})
        assert preview["items"] == [], name
        left = [item for item in preview["left_out"] if item["path"] == path]
        assert left and left[0]["reason"] == reason, (name, left)
        for item in left:
            assert item["reason_text"].startswith(LEFT_OUT_REASONS[item["reason"]].rstrip("."))
        with pytest.raises(ValueError, match=r"Nothing to give back|changed since the preview"):
            service.invoke(EXECUTE, {"confirmation_id": confirmed["confirmation_id"]})
        assert _rows(service, path) == before
        assert path not in _approved_paths(service)
        assert _journal_events(service) == 0


@pytest.mark.parametrize("name", ["keep", "hold", "approved_again", "researched", "cover_approved"])
def test_an_intent_recorded_while_execute_runs_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """The facts are asked again inside the transaction: an intent that lands after the last
    read of the file leaves it out."""

    later, reason = LATER[name]
    service, selections = _stranded(tmp_path, "during", monkeypatch)
    path, candidate = selections[0]["path"], selections[0]["candidate_id"]
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        real, reads = operations.read_source, []

        def then_decide(source: Path) -> Any:
            found = real(source)
            reads.append(source)
            if len(reads) == 2:  # the confirmation's check, then the give-back's own
                later(service, path, candidate)
            return found

        monkeypatch.setattr(operations, "read_source", then_decide)
        result = _execute(service, preview)
        assert (result["restored_count"], result["status"]) == (0, "left_out")
        assert [item["reason"] for item in result["left_out"]] == [reason]
        assert path not in _approved_paths(service) and _journal_events(service) == 0


def test_a_cover_chosen_before_the_apply_does_not_stand_against_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Production (records 1978 and 2029): the cover was pinned a moment after the values were
    approved, and the Apply was confirmed weeks later, with it. It chooses a picture, not tags."""

    service, selections = _library(tmp_path, "cover", 2)
    path = selections[0]["path"]
    with closing(service):
        _standing("cover", document={"cover": {"kind": "keep_current"}})(service, path, "")
        _failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=1)
        assert [item["path"] for item in service.invoke(PREVIEW, {})["items"]] == [path]


def test_an_earlier_run_s_approved_proposal_is_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Production (record 136252 and nine more): research that replaced an earlier run left that
    run's approved proposal selected. It is no choice made since."""

    service, selections = _stranded(tmp_path, "earlier", monkeypatch)
    path, candidate = selections[0]["path"], selections[0]["candidate_id"]
    with closing(service):
        with service.session_factory.begin() as session:
            source = session.get_one(IdentificationCandidateModel, candidate)
            run = session.get_one(IdentificationRunModel, source.identification_run_id)
            earlier = IdentificationRunModel(
                id=str(uuid.uuid4()),
                inventory_record_id=run.inventory_record_id,
                fingerprint_id=run.fingerprint_id,
                source_size_bytes=run.source_size_bytes,
                source_modified_time_ns=run.source_modified_time_ns,
                resolver_version=run.resolver_version,
                scoring_policy_version=run.scoring_policy_version,
                status="completed",
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
            session.add(earlier)
            session.flush()
            session.add(
                IdentificationCandidateModel(
                    id=str(uuid.uuid4()),
                    inventory_record_id=source.inventory_record_id,
                    identification_run_id=earlier.id,
                    provider="musicbrainz",
                    title="An earlier proposal",
                    artist=source.artist,
                    confidence_score=0.9,
                    rank=1,
                    status="selected",
                    query_summary="Chosen earlier.",
                    retrieved_at=datetime(2026, 1, 1, tzinfo=UTC),
                )
            )
        assert [item["path"] for item in service.invoke(PREVIEW, {})["items"]] == [path]


def test_the_reason_says_what_is_newer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, selections = _stranded(tmp_path, "words", monkeypatch)
    path = selections[0]["path"]
    with closing(service):
        _keep(service, path, "")
        [left] = service.invoke(PREVIEW, {})["left_out"]
    assert left["reason_text"].startswith(
        "A newer decision exists for this file, so its earlier approval is not brought back: "
        "its current tags were kept as reviewed on "
    )


def test_an_approval_the_checkpoint_kept_is_not_given_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.62's batches say whether they kept each approval. One that did is left out, whatever
    its candidate says now."""

    service, selections = _library(tmp_path, "kept", 2)
    path, candidate = selections[0]["path"], selections[0]["candidate_id"]
    with closing(service):
        from beatneat.application.metadata_mutation import (
            MetadataMutationError,
            MetadataMutationExecutor,
        )

        original, calls = MetadataMutationExecutor.apply, []

        def refuse_second(self: MetadataMutationExecutor, **kwargs: Any) -> Any:
            calls.append(1)
            if len(calls) == 2:
                raise MetadataMutationError("The writer refused the file.")
            return original(self, **kwargs)

        plan = service.preview_bulk_review_apply(selections)
        with monkeypatch.context() as patch:
            _use_put_back_for_the_test_batch(patch)
            patch.setattr(MetadataMutationExecutor, "apply", refuse_second)
            with pytest.raises(Exception, match="Bulk Apply stopped"):
                service.execute_bulk_review_apply(
                    selections,
                    confirmation_id=str(plan["confirmation_id"]),
                    source_removal_confirmation_id=plan["source_removal_confirmation_id"],
                    synchronize_plex=False,
                )
        # 0.8.62 kept the approval. Something else cleared it since.
        with service.session_factory.begin() as session:
            session.get_one(IdentificationCandidateModel, candidate).status = "applied"
            from beatneat.db.repositories import InventoryRepository

            stat = Path(path).stat()
            InventoryRepository(session).relocate_discovered_file(
                source_path=Path(path),
                target_path=Path(path),
                size_bytes=stat.st_size,
                modified_time_ns=stat.st_mtime_ns,
                status="ok",
            )
        preview = service.invoke(PREVIEW, {})
    assert preview["items"] == []
    assert [(item["path"], item["reason"]) for item in preview["left_out"]] == [
        (path, "kept_by_checkpoint")
    ]


# ---- the bytes are proved ------------------------------------------------------------------------


@pytest.mark.parametrize("digest", [None, "", "abc"])
def test_without_the_journal_s_full_digest_nothing_is_offered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, digest: str | None
) -> None:
    service, selections = _stranded(tmp_path, "digest", monkeypatch)
    real = operations.find_put_backs
    monkeypatch.setattr(
        operations,
        "find_put_backs",
        lambda session: [replace(item, before_sha256=digest) for item in real(session)],
    )
    with closing(service):
        preview = service.invoke(PREVIEW, {})
    assert preview["items"] == []
    assert [(item["path"], item["reason"]) for item in preview["left_out"]] == [
        (selections[0]["path"], "evidence_missing")
    ]


def _repaired_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, confirmed: bool
) -> tuple[AutomationService, str]:
    """A real Bulk Apply that trims a truncated final frame first, stops at its second file and
    puts back the tags and the trim. ``confirmed``: the approval was bound to the bytes from
    before the trim at the confirmation, as the desktop's Apply binds it."""

    seeded, service = _seeded(tmp_path, "repaired")
    healthy, candidate = _second_track(service, seeded, "Healthy.mp3", "Healthy Title")
    _truncate_seeded(service, seeded)
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(healthy), "candidate_id": candidate},
    ]
    original = seeded.source_path.read_bytes()
    if confirmed:
        import json

        plan = service.preview_bulk_review_apply(selections)
        with service.session_factory.begin() as session:
            for document, item in zip(plan["confirmation_manifests"], selections, strict=True):
                manifest = deserialize_mutation_manifest(
                    json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                )
                ReviewExecutionSnapshotRepository(session).bind(
                    manifest,
                    MutationAuthorization(manifest.manifest_id, True, False, item["candidate_id"]),
                )
    _failed_bulk_apply_as_in_0861(service, selections, monkeypatch, failing=1)
    assert seeded.source_path.read_bytes() == original
    return service, str(seeded.source_path)


def test_a_repair_this_apply_ran_and_undid_is_proved_by_its_confirmations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, path = _repaired_batch(tmp_path, monkeypatch, confirmed=True)
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        [item] = preview["items"]
        assert item["path"] == path and item["file"]["state"] == "before_repairs"
        [repair] = item["repairs_put_back"]
        assert repair["kind"] == "final_frames"
        assert repair["before_sha256"] == item["file"]["sha256"]
        assert " UTC, with the repair Apply ran first. Its approval" in item["reason_text"]
        result = service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        assert result["restored_count"] == 1 and path in _approved_paths(service)


def test_a_repair_no_confirmation_ties_to_this_apply_is_not_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Adjacent digests alone prove nothing: an earlier, unrelated repair could end in the bytes
    this Apply started from."""

    service, path = _repaired_batch(tmp_path, monkeypatch, confirmed=False)
    with closing(service):
        preview = service.invoke(PREVIEW, {})
    assert preview["items"] == []
    assert [(item["path"], item["reason"]) for item in preview["left_out"]] == [
        (path, "repair_unproved")
    ]


@pytest.mark.parametrize(
    ("column", "shift"),
    [
        # Made before the approval was confirmed for this Apply: another repair's.
        ("created_at", timedelta(days=-30)),
        # Undone long after the batch ended, or before it: not by its compensation.
        ("undone_at", timedelta(days=1)),
        ("undone_at", timedelta(days=-1)),
    ],
)
def test_a_repair_outside_this_apply_is_not_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, column: str, shift: timedelta
) -> None:
    service, _path = _repaired_batch(tmp_path, monkeypatch, confirmed=True)
    with closing(service):
        assert service.invoke(PREVIEW, {})["items"]
        with service.session_factory.begin() as session:
            for trigger in session.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                    "AND tbl_name = 'audio_repair_receipts'"
                )
            ).all():
                session.execute(text(f"DROP TRIGGER {trigger[0]}"))
            value = session.scalar(text(f"SELECT {column} FROM audio_repair_receipts"))
            moved = datetime.fromisoformat(str(value)) + shift
            session.execute(
                text(f"UPDATE audio_repair_receipts SET {column} = :value"),
                {"value": moved.isoformat()},
            )
        preview = service.invoke(PREVIEW, {})
    assert preview["items"] == []
    assert [item["reason"] for item in preview["left_out"]] == ["repair_unproved"]


# ---- one unit per file ---------------------------------------------------------------------------


@pytest.mark.parametrize("change", [_flip, _replace])
def test_a_file_changed_between_preview_and_execute_stops_execute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: Callable[[Path], None]
) -> None:
    service, selections = _stranded(tmp_path, "between", monkeypatch)
    path = selections[0]["path"]
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        change(Path(path))
        before = _rows(service, path)
        with pytest.raises(ValueError, match=r"Nothing to give back|changed since the preview"):
            service.invoke(EXECUTE, {"confirmation_id": preview["confirmation_id"]})
        assert _rows(service, path) == before and _journal_events(service) == 0


@pytest.mark.parametrize("change", [_flip, _replace])
@pytest.mark.parametrize(("boundary", "target", "kept"), [(0, 0, 1), (0, 1, 0), (1, 1, 0)], ids=str)
def test_a_file_changed_at_a_progress_boundary_is_left_out(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[Path], None],
    boundary: int,
    target: int,
    kept: int,
) -> None:
    """At each progress call, the file about to be given back, or a later one, changes: that
    file is left out, unchanged in the database, and the other one is given back."""

    service, selections = _stranded(tmp_path, "boundary", monkeypatch, count=3)
    changed, other = selections[target]["path"], selections[kept]["path"]
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = _rows(service, changed)

        def progress(done: int, _total: int, _message: str) -> None:
            if done == boundary:
                change(Path(changed))

        result = _execute(service, preview, progress=progress)
        assert [item["path"] for item in result["restored"]] == [other]
        [left] = result["left_out"]
        assert (left["path"], left["reason"]) == (changed, "file_changed_since_preview")
        assert left["reason_text"] == LEFT_OUT_REASONS["file_changed_since_preview"]
        assert result["status"] == "partial" and _rows(service, changed) == before
        assert _approved_paths(service) >= {other} and changed not in _approved_paths(service)


@pytest.mark.parametrize("change", [_flip, _replace])
def test_a_file_changed_between_the_hash_and_the_transaction_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: Callable[[Path], None]
) -> None:
    service, selections = _stranded(tmp_path, "hash", monkeypatch)
    path = selections[0]["path"]
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = _rows(service, path)
        real, reads = operations.read_source, []

        def then_change(source: Path) -> Any:
            found = real(source)
            reads.append(source)
            if len(reads) == 2:
                change(source)
            return found

        monkeypatch.setattr(operations, "read_source", then_change)
        result = _execute(service, preview)
        assert result["restored_count"] == 0
        assert [item["reason"] for item in result["left_out"]] == ["file_changed_since_preview"]
        assert _rows(service, path) == before and _journal_events(service) == 0


@pytest.mark.parametrize("change", [_flip, _replace])
def test_a_file_changed_after_the_record_s_write_rolls_it_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: Callable[[Path], None]
) -> None:
    """The last comparison comes after the record changed and was journaled, before the commit."""

    service, selections = _stranded(tmp_path, "commit", monkeypatch)
    path = selections[0]["path"]
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = _rows(service, path)
        real = operations.restore_approval

        def then_change(session: Session, facts: Any) -> Any:
            kept = real(session, facts)
            change(Path(path))
            return kept

        monkeypatch.setattr(operations, "restore_approval", then_change)
        result = _execute(service, preview)
        assert result["restored_count"] == 0
        assert [item["reason"] for item in result["left_out"]] == ["file_changed_since_preview"]
        assert _rows(service, path) == before and _journal_events(service) == 0


def test_a_file_gone_at_the_progress_boundary_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _stranded(tmp_path, "gone", monkeypatch)
    path = selections[0]["path"]
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = _rows(service, path)
        result = _execute(service, preview, progress=lambda done, _t, _m: Path(path).unlink(True))
        assert result["restored_count"] == 0 and _rows(service, path) == before


def test_one_confirmation_gives_back_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A second Execute, at once or after an Undo, is refused: the confirmation names one state
    of the give-backs' own journal too."""

    service, selections = _stranded(tmp_path, "once", monkeypatch)
    path = selections[0]["path"]
    with closing(service):
        stranded = _rows(service, path)
        preview = service.invoke(PREVIEW, {})
        result = _execute(service, preview)
        given = _rows(service, path)
        with pytest.raises(ValueError, match="Nothing to give back"):
            _execute(service, preview)
        assert _rows(service, path) == given
        assert service.invoke(UNDO, {"run_id": result["run_id"]})["undone_count"] == 1
        assert _rows(service, path) == stranded
        with pytest.raises(ValueError, match="changed since the preview"):
            _execute(service, preview)
        assert _rows(service, path) == stranded
        # An Undo is a choice too: it is not announced again, and can be chosen again.
        assert service.rolled_back_approvals_notice()["count"] == 0
        assert [item["path"] for item in service.invoke(PREVIEW, {})["items"]] == [path]


def test_the_second_execute_checks_the_file_as_the_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _stranded(tmp_path, "second", monkeypatch)
    path = selections[0]["path"]
    with closing(service):
        first = _execute(service, service.invoke(PREVIEW, {}))
        service.invoke(UNDO, {"run_id": first["run_id"]})
        preview = service.invoke(PREVIEW, {})
        before = _rows(service, path)
        result = _execute(
            service, preview, progress=lambda done, _t, _m: _flip(Path(path)) if not done else None
        )
        assert result["restored_count"] == 0 and _rows(service, path) == before


# ---- a failure on one file never loses the run ---------------------------------------------------


def _given(result: dict[str, Any]) -> list[str]:
    return [str(item["path"]) for item in result["restored"]]


def _undo_takes_back(service: AutomationService, result: dict[str, Any], paths: list[str]) -> None:
    """Undo, by the result's own run id, sees exactly the files that were given back."""

    assert result["undo"] == {"operation": UNDO, "arguments": {"run_id": result["run_id"]}}
    undone = service.invoke(UNDO, result["undo"]["arguments"])
    assert sorted(item["path"] for item in undone["results"]) == sorted(paths)
    assert (undone["undone_count"], undone["left_count"]) == (len(paths), 0)


def test_a_record_marked_unavailable_while_execute_runs_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its file is still there, so only the database says it left the library."""

    service, selections = _stranded(tmp_path, "unavailable", monkeypatch, count=4)
    first, second, third = (item["path"] for item in selections[:3])
    with closing(service):
        preview = service.invoke(PREVIEW, {})

        def progress(done: int, _total: int, _message: str) -> None:
            if done == 1:
                with service.session_factory.begin() as session:
                    record = _record(session, second)
                    record.status = "unavailable"
                    record.error_message = "Moved to the recovery folder."

        result = _execute(service, preview, progress=progress)
        assert _given(result) == [first, third] and result["status"] == "partial"
        [left] = result["left_out"]
        assert (left["path"], left["reason"]) == (second, "unavailable")
        assert left["reason_text"] == (f"{NOT_IN_LIBRARY}: {NOT_IN_LIBRARY_REASONS['unavailable']}")
        assert Path(second).is_file()
        _undo_takes_back(service, result, [first, third])


@pytest.mark.parametrize("reason", sorted({**LEFT_OUT_REASONS, **NOT_IN_LIBRARY_REASONS}))
def test_every_reason_has_plain_words(reason: str) -> None:
    found = operations._Classified()
    found.leave({"path": "a.mp3"}, reason, "what was found")
    assert found.left_out[0]["reason_text"].endswith(": what was found.")


def test_every_reason_the_database_gives_has_plain_words() -> None:
    import inspect
    import re

    import beatneat.db.later_intent as intents
    import beatneat.db.rolled_back_approvals as approvals

    named = set(re.findall(r'Blocked\(\s*"(\w+)"', inspect.getsource(approvals)))
    named |= set(re.findall(r'LaterIntent\(\s*"(\w+)"', inspect.getsource(intents)))
    named |= set(re.findall(r'Blocked\(\s*"(\w+)"', inspect.getsource(operations)))
    named |= set(re.findall(r'return "(\w+)"', inspect.getsource(approvals._row_problem)))
    assert len(named) > 15
    assert named <= {*LEFT_OUT_REASONS, *NOT_IN_LIBRARY_REASONS}


@pytest.mark.parametrize("raised_at", [0, 1, 2])
def test_a_raising_progress_callback_leaves_out_its_file_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raised_at: int
) -> None:
    service, selections = _stranded(tmp_path, "callback", monkeypatch, count=4)
    paths = [item["path"] for item in selections[:3]]
    others = [path for index, path in enumerate(paths) if index != raised_at]
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = _rows(service, paths[raised_at])

        def progress(done: int, _total: int, _message: str) -> None:
            if done == raised_at:
                raise OSError("The window was closed.")

        result = _execute(service, preview, progress=progress)
        assert _given(result) == others and result["status"] == "partial"
        [left] = result["left_out"]
        assert (left["path"], left["reason"]) == (paths[raised_at], "failed")
        assert left["reason_text"] == (
            LEFT_OUT_REASONS["failed"].rstrip(".")
            + ": OSError: The window was closed (the log has the details)."
        )
        assert _rows(service, paths[raised_at]) == before
        _undo_takes_back(service, result, others)


def test_a_progress_callback_raising_at_the_end_keeps_the_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _stranded(tmp_path, "callback-end", monkeypatch, count=3)
    paths = [item["path"] for item in selections[:2]]
    with closing(service):

        def progress(done: int, total: int, _message: str) -> None:
            if done == total:
                raise RuntimeError("The window was closed.")

        result = _execute(service, service.invoke(PREVIEW, {}), progress=progress)
        assert _given(result) == paths and result["status"] == "completed"
        _undo_takes_back(service, result, paths)


def test_a_locked_database_at_the_second_file_stops_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("beatneat.db.engine._SQLITE_BUSY_TIMEOUT_MILLISECONDS", 400)
    service, selections = _stranded(tmp_path, "locked", monkeypatch, count=4)
    first, second, third = (item["path"] for item in selections[:3])
    other = sqlite_library.connect(
        str(service.engine.url.database), isolation_level=None, timeout=5
    )
    with closing(service), closing(other):
        preview = service.invoke(PREVIEW, {})
        before = _rows(service, second)

        def progress(done: int, _total: int, _message: str) -> None:
            if done == 1:
                other.execute("BEGIN IMMEDIATE")
            elif other.in_transaction:
                other.execute("ROLLBACK")

        result = _execute(service, preview, progress=progress)
        assert _given(result) == [first] and result["status"] == "partial"
        assert [(item["path"], item["reason"]) for item in result["left_out"]] == [
            (second, "database_busy"),
            (third, "database_busy"),
        ]
        assert result["left_out"][0]["reason_text"] == LEFT_OUT_REASONS["database_busy"]
        assert _rows(service, second) == before
        _undo_takes_back(service, result, [first])


def test_only_failures_offer_nothing_to_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _stranded(tmp_path, "only-failures", monkeypatch)
    path = selections[0]["path"]
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = _rows(service, path)

        def broken(_session: Session, _facts: Any) -> Any:
            raise KeyError("a defect")

        monkeypatch.setattr(operations, "restore_approval", broken)
        result = _execute(service, preview)
        assert (result["status"], result["restored"]) == ("left_out", [])
        assert [item["reason"] for item in result["left_out"]] == ["failed"]
        assert result["undo"] is None and len(result["run_id"]) == 32
        with pytest.raises(ValueError, match="nothing to undo"):
            service.invoke(UNDO, {"run_id": result["run_id"]})
        assert _rows(service, path) == before and _journal_events(service) == 0


@pytest.mark.parametrize("cancelled", [False, True], ids=["error", "cancel"])
@pytest.mark.parametrize("moment", ["after_the_record", "before_the_commit"])
def test_undo_never_sees_what_a_failed_file_left_uncommitted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moment: str, cancelled: bool
) -> None:
    """The failure comes after the record changed, or after it was journaled too: the one
    transaction rolls back, so neither the record nor the journal holds anything of it."""

    error: BaseException = KeyboardInterrupt() if cancelled else RuntimeError("a defect")
    service, selections = _stranded(tmp_path, "uncommitted", monkeypatch, count=3)
    first, second = (item["path"] for item in selections[:2])
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = _rows(service, second)
        real_restore, real_check = operations.restore_approval, operations.require_unchanged
        checks: list[Path] = []

        def restore(session: Session, facts: Any) -> Any:
            kept = real_restore(session, facts)
            if moment == "after_the_record" and facts.path == second:
                raise error
            return kept

        def check(source: Any) -> None:
            real_check(source)
            checks.append(source.path)
            if moment == "before_the_commit" and len(checks) == 4:
                raise error

        with monkeypatch.context() as patch:
            patch.setattr(operations, "restore_approval", restore)
            patch.setattr(operations, "require_unchanged", check)
            result = _execute(service, preview)
        assert _given(result) == [first] and result["status"] == "partial"
        assert [(item["path"], item["reason"]) for item in result["left_out"]] == [
            (second, "cancelled" if cancelled else "failed")
        ]
        assert _rows(service, second) == before and _journal_events(service) == 2
        _undo_takes_back(service, result, [first])


@pytest.mark.parametrize("cancelled", [False, True], ids=["error", "cancel"])
def test_a_file_committed_before_the_failure_is_reported_as_given_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancelled: bool
) -> None:
    from beatneat.db.plex_repair_journal import RepairJournal

    error: BaseException = KeyboardInterrupt() if cancelled else RuntimeError("a defect")
    service, selections = _stranded(tmp_path, "committed", monkeypatch, count=3)
    first, second = (item["path"] for item in selections[:2])
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        real, calls = RepairJournal.append_built, []

        def then_fail(self: RepairJournal, *args: Any, **kwargs: Any) -> Any:
            written = real(self, *args, **kwargs)
            calls.append(written)
            if len(calls) == 2:
                raise error
            return written

        with monkeypatch.context() as patch:
            patch.setattr(RepairJournal, "append_built", then_fail)
            result = _execute(service, preview)
        assert _given(result) == [first, second] and result["left_out"] == []
        _undo_takes_back(service, result, [first, second])


def test_a_cancel_stops_the_rest_and_keeps_the_run_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ctrl+C: the files before it keep their approvals back, no file after it is touched."""

    service, selections = _stranded(tmp_path, "cancel", monkeypatch, count=4)
    first, second, third = (item["path"] for item in selections[:3])
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        before = _rows(service, second), _rows(service, third)
        seen: list[int] = []

        def progress(done: int, _total: int, _message: str) -> None:
            seen.append(done)
            if done == 1:
                raise KeyboardInterrupt

        result = _execute(service, preview, progress=progress)
        assert _given(result) == [first] and result["status"] == "partial"
        assert [(item["path"], item["reason"]) for item in result["left_out"]] == [
            (second, "cancelled"),
            (third, "cancelled"),
        ]
        assert seen[:2] == [0, 1] and 2 not in seen
        assert (_rows(service, second), _rows(service, third)) == before
        _undo_takes_back(service, result, [first])


# ---- one confirmation serves once, also when two runs overlap ------------------------------------


def test_one_confirmation_serves_once_when_two_executes_overlap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second Execute of the same confirmation gives the file back and is undone while the
    first one is between its checks and its write: everything is as previewed again, and the
    confirmation is used."""

    service, selections = _stranded(tmp_path, "overlap", monkeypatch)
    path = selections[0]["path"]
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        stranded = _rows(service, path)

        def progress(done: int, _total: int, _message: str) -> None:
            if done == 0:
                other = _execute(service, preview)
                assert other["restored_count"] == 1
                assert service.invoke(UNDO, {"run_id": other["run_id"]})["undone_count"] == 1
                assert _rows(service, path) == stranded

        result = _execute(service, preview, progress=progress)
        assert (result["status"], result["restored"], result["undo"]) == ("left_out", [], None)
        assert [item["reason"] for item in result["left_out"]] == ["changed_since_preview"]
        assert "ran meanwhile" in result["left_out"][0]["reason_text"]
        assert _rows(service, path) == stranded and _journal_events(service) == 3


@pytest.mark.parametrize("undone", ["another run", "this run"])
def test_a_give_back_or_undo_between_two_files_ends_the_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undone: str
) -> None:
    service, selections = _stranded(tmp_path, "overlap-mid", monkeypatch, count=3)
    first, second = (item["path"] for item in selections[:2])
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        stranded = _rows(service, second)
        [record_id] = [i["record_id"] for i in preview["items"] if i["path"] == second]

        def progress(done: int, _total: int, _message: str) -> None:
            if done != 1:
                return
            if undone == "another run":
                alone = service.invoke(PREVIEW, {"record_ids": [record_id]})
                run_id = _execute(service, alone, record_ids=[record_id])["run_id"]
            else:
                with service.session_factory() as session:
                    run_id = session.scalar(text("SELECT run_id FROM approval_restore_events"))
            assert service.invoke(UNDO, {"run_id": run_id})["undone_count"] == 1

        result = _execute(service, preview, progress=progress)
        assert _given(result) == [first]
        assert [(item["path"], item["reason"]) for item in result["left_out"]] == [
            (second, "changed_since_preview")
        ]
        assert _rows(service, second) == stranded


# ---- Undo: exactly, or not at all ----------------------------------------------------------------


def test_undo_puts_back_the_whole_row_exactly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _stranded(tmp_path, "exact", monkeypatch, count=3)
    paths = [item["path"] for item in selections[:2]]
    with closing(service):
        before = [_rows(service, path) for path in paths]
        result = _execute(service, service.invoke(PREVIEW, {}))
        assert [_rows(service, path) for path in paths] != before
        undone = service.invoke(UNDO, {"run_id": result["run_id"]})
        assert (undone["undone_count"], undone["left_count"]) == (2, 0)
        # pipeline_updated_at included: every column, and every candidate.
        assert [_rows(service, path) for path in paths] == before


def _approve_fresh(service: AutomationService, path: str, candidate: str) -> None:
    service.approve(Path(path), candidate)


def _write(service: AutomationService, path: str, candidate: str) -> None:
    service.approve(Path(path), candidate)
    preview = service.preview_review_apply(Path(path), candidate)
    service.execute_review_apply(
        Path(path),
        candidate,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )


AFTER: dict[str, tuple[Later, str]] = {
    "approved_afresh": (_approve_fresh, "a newer decision exists for it"),
    "kept": (_keep, "a newer decision exists for it"),
    "held": (_standing("hold"), "a newer decision exists for it"),
    "researched": (_researched, "it was researched again"),
    "cover_approved": (LATER["cover_approved"][0], "a cover was approved for it"),
    "planned_batch": (LATER["planned_batch"][0], "a planned batch decided about it"),
    "browser_apply": (LATER["browser_apply"][0], "its Apply was confirmed in the browser"),
    "apply_confirmed": (_confirmed_again, "its Apply was confirmed"),
    "moved_and_back": (LATER["moved_and_back"][0], "it was moved or renamed"),
    "removed_and_restored": (
        LATER["removed_and_restored"][0],
        "it was removed from the library, or restored to it",
    ),
    "withdrawn": (
        lambda service, path, _candidate: service.unapprove(Path(path)) and None,
        "Its Review state or its Library record changed",
    ),
    "another_column": (
        _sql("UPDATE inventory_records SET genre = 'Another' WHERE id = :record"),
        "Its Review state or its Library record changed",
    ),
    "same_three_fields": (
        _sql(
            "UPDATE inventory_records SET pipeline_updated_at = '2026-01-01 00:00:00.000000' "
            "WHERE id = :record"
        ),
        "Its Review state or its Library record changed",
    ),
    "another_candidate": (
        _sql(
            "INSERT INTO identification_candidates (id, inventory_record_id, provider, title, "
            "artist, confidence_score, rank, status, query_summary, retrieved_at) VALUES "
            "(:uuid, :record, 'musicbrainz', 'T', 'A', 0.5, 9, 'proposed', 'S', :now)"
        ),
        "Its Review state or its Library record changed",
    ),
    "written": (_write, ""),
}


@pytest.mark.parametrize("name", sorted(AFTER))
def test_undo_changes_nothing_once_anything_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    change, words = AFTER[name]
    service, selections = _stranded(tmp_path, "after", monkeypatch)
    path, candidate = selections[0]["path"], selections[0]["candidate_id"]
    with closing(service):
        result = _execute(service, service.invoke(PREVIEW, {}))
        change(service, path, candidate)
        before = _rows(service, path)
        undone = service.invoke(UNDO, {"run_id": result["run_id"]})
        assert (undone["undone_count"], undone["left_count"]) == (0, 1), name
        [left] = undone["results"]
        assert left["state"] == "left" and words in left["message"], left["message"]
        assert _rows(service, path) == before


@pytest.mark.parametrize("change", [_flip, _replace, lambda path: path.unlink()])
def test_undo_leaves_a_file_that_changed_since(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: Callable[[Path], None]
) -> None:
    service, selections = _stranded(tmp_path, "undo-file", monkeypatch)
    path = selections[0]["path"]
    with closing(service):
        result = _execute(service, service.invoke(PREVIEW, {}))
        change(Path(path))
        before = _rows(service, path)
        undone = service.invoke(UNDO, {"run_id": result["run_id"]})
        assert (undone["undone_count"], undone["left_count"]) == (0, 1)
        assert _rows(service, path) == before


@pytest.mark.parametrize("moment", ["after_the_hash", "before_the_commit"])
def test_undo_leaves_a_file_that_changes_while_it_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moment: str
) -> None:
    service, selections = _stranded(tmp_path, "undo-race", monkeypatch)
    path = selections[0]["path"]
    with closing(service):
        result = _execute(service, service.invoke(PREVIEW, {}))
        before = _rows(service, path)
        real_read, real_undo = operations.read_source, operations.undo_restore

        def read(source: Path) -> Any:
            found = real_read(source)
            if moment == "after_the_hash":
                _flip(source)
            return found

        def undo(session: Session, started: Any) -> None:
            real_undo(session, started)
            if moment == "before_the_commit":
                _flip(Path(path))

        monkeypatch.setattr(operations, "read_source", read)
        monkeypatch.setattr(operations, "undo_restore", undo)
        undone = service.invoke(UNDO, {"run_id": result["run_id"]})
        assert (undone["undone_count"], undone["left_count"]) == (0, 1)
        assert _rows(service, path) == before


def test_a_decision_recorded_while_undo_runs_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, selections = _stranded(tmp_path, "undo-decide", monkeypatch)
    path, candidate = selections[0]["path"], selections[0]["candidate_id"]
    with closing(service):
        result = _execute(service, service.invoke(PREVIEW, {}))
        real = operations.read_source

        def then_approve(source: Path) -> Any:
            found = real(source)
            service.approve(Path(path), candidate)
            return found

        monkeypatch.setattr(operations, "read_source", then_approve)
        undone = service.invoke(UNDO, {"run_id": result["run_id"]})
        assert (undone["undone_count"], undone["left_count"]) == (0, 1)
        assert path in _approved_paths(service)


def test_the_give_back_holds_the_write_lock_from_its_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another writer cannot slip in between the checks and the commit: its write waits (here,
    with no patience, it is refused)."""

    service, _selections = _stranded(tmp_path, "lock", monkeypatch)
    database = str(service.engine.url.database)
    refused: list[str] = []
    real = operations.restore_approval

    def other_writer(session: Session, facts: Any) -> Any:
        connection = sqlite_library.connect(database, timeout=0, isolation_level=None)
        try:
            connection.execute("BEGIN IMMEDIATE")
        except sqlite_library.operational_error_types() as error:
            refused.append(str(error))
        finally:
            connection.close()
        return real(session, facts)

    with closing(service):
        preview = service.invoke(PREVIEW, {})
        monkeypatch.setattr(operations, "restore_approval", other_writer)
        assert _execute(service, preview)["restored_count"] == 1
    assert refused == ["database is locked"]


def test_the_journal_keeps_what_undo_stands_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db.plex_repair_journal import RepairJournal
    from beatneat.db.rolled_back_approvals import APPROVAL_RESTORE_SPEC, RESTORED_COLUMNS

    service, selections = _stranded(tmp_path, "kept-journal", monkeypatch)
    path = Path(selections[0]["path"])
    with closing(service):
        result = _execute(service, service.invoke(PREVIEW, {}))
        [entry] = RepairJournal(service.session_factory, APPROVAL_RESTORE_SPEC).run_entries(
            result["run_id"]
        )
    started = entry.started
    assert set(started["before"]) == set(started["after"]) == set(RESTORED_COLUMNS)
    assert started["file"]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert set(started["file"]) == {"size_bytes", "modified_time_ns", "sha256", "file_id"}
    assert len(started["row"]["sha256"]) == len(started["candidates_sha256"]) == 64
    assert "review_state" in started["row"]["columns"]
    assert set(started["authority"]) >= {
        "review_decisions",
        "reviewer_decisions",
        "reviewer_decision_events",
        "confirmed_applies",
        "file_writes",
    }
