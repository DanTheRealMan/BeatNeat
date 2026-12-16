"""0.8.61: recovery entries past their intent that later writes superseded are closed.

Two production entries (read-only facts, 2026-09-06) stayed "Recovery required" in Activity with
only Open in Review, showing "Transaction recovery needs attention" and no way to fix it:

* a tag Apply that renamed "066 - Easybeats - Friday On My Mind.mp3" to "The Easybeats - Friday on
  My Mind.mp3" stopped after PROMOTION_INTENT. The new name never appeared; a later committed tag
  write of the original name started from exactly the Apply's before bytes, and later work wrote
  the file under that name;
* a cover Apply of "09 The Night Will Only Know.mp3" stopped after ROLLBACK_INTENT. Its journal
  spells the file by its UNC path, the later committed tag write by the mapped drive's path.

The rules of 0.7.51 and 0.7.55 close only an Apply that never got past its intent, so neither was
provable. Synthetic fixtures only; another spelling of the sandbox folder (``\\\\.\\C:\\...`` on
Windows, ``//...`` elsewhere) reaches the same file, as the UNC path reaches production's.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import pytest
from tests.integration.test_v0751_interrupted_apply_recovery import (
    _apply,
    _close_as_recovery_required,
    _complete_projection,
    _events,
    _manifest,
    _source_mp3,
    _store,
)

import beatneat.application.superseded_after_promotion as later_module
from beatneat.application import file_recovery as recovery_module
from beatneat.application import recovery_memo as memo_module
from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkProvenance,
    FileIdentity,
    _event_payload,
    _identity,
)
from beatneat.application.artwork_recovery import recover_artwork_transactions
from beatneat.application.file_recovery import (
    file_apply_write_is_complete,
    intent_stage_not_promoted,
    recover_file_transactions,
)
from beatneat.application.interrupted_stage import INTERRUPTED_STAGE_FOLDER
from beatneat.application.recovery_attention import RecoveryAttentionService
from beatneat.application.recovery_memo import RecoveryMemo
from beatneat.application.superseded_after_promotion import (
    find_write_superseding_cover_apply,
    find_write_superseding_file_apply,
)
from beatneat.application.superseded_apply import find_superseding_write
from beatneat.db.artwork_execution_repository import ArtworkExecutionSnapshotRepository
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.filesystem import path_identity

_PNG = b"\x89PNG\r\n\x1a\n" + b"in-pieces-cover"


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
    monkeypatch.setattr(later_module, "remove_verified_file_by_handle", remove)


# --- the rename stopped at its promotion ---------------------------------------------------------


def test_a_rename_stopped_at_promotion_is_superseded_by_later_writes_of_its_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _stopped_rename(tmp_path, monkeypatch, keep_stage=False)
    events = case.store.load_transaction(case.operation_id)
    # The earlier rules prove nothing: it got past its intent, and its new name never appeared.
    assert find_superseding_write(case.store, events) is None
    assert intent_stage_not_promoted(events) is None
    assert not file_apply_write_is_complete(events)
    assert find_write_superseding_file_apply(case.store, events) is None
    first, second = _later_writes(case)

    evidence = find_write_superseding_file_apply(
        case.store, case.store.load_transaction(case.operation_id)
    )
    assert evidence is not None
    assert (evidence.superseded_by, evidence.superseded_by_kind) == (first, "metadata")
    assert evidence.checkpoint == "PROMOTION_INTENT"
    item = _item(case.store, case.operation_id)
    assert item.stage == "Superseded by a later write"
    assert item.resolution_options == ("reconcile_inventory", "open_in_review")
    assert item.superseded_by_operation_id == first
    assert first not in item.detail and "tag write" in item.detail
    library_bytes = case.source.read_bytes()

    summary = recover_file_transactions(case.store)

    assert summary.superseded == 1
    latest = case.store.load_transaction(case.operation_id)[-1]
    assert latest.event_type == "RECOVERY_REQUIRED"
    assert latest.payload["recovery_resolution"] == "superseded"
    assert latest.payload["superseded_by_file_operation_id"] == first
    assert latest.payload["superseded_by_kind"] == "metadata"
    assert _events(case.store, case.operation_id)[-2:] == ["RECOVERY_INTENT", "RECOVERY_REQUIRED"]
    assert not any(
        entry.operation_id == case.operation_id for entry in _attention(case.store).inspect().items
    )
    # No media write: the library file, the free new name and the backup are as they were.
    assert case.source.read_bytes() == library_bytes
    assert not case.manifest.target_path.exists()
    assert case.manifest.backup_path.read_bytes() == case.original
    assert second != first


def test_reconcile_inventory_closes_the_stopped_rename_and_sets_its_staged_copy_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _stopped_rename(tmp_path, monkeypatch, keep_stage=True)
    staged = case.manifest.staging_path
    staged_bytes = staged.read_bytes()
    first, _second = _later_writes(case)

    result = _attention(case.store).reconcile_inventory(
        [case.operation_id],
        project_file=lambda _operation: pytest.fail("nothing to project"),
        project_artwork=lambda _operation: None,
    )

    assert (result.reconciled, result.resolutions) == (1, {"superseded": 1})
    reconciled = result.items[0]
    assert reconciled.superseded_by_operation_id == first
    assert first not in reconciled.detail
    assert "moved into the recovery folder" in reconciled.detail
    assert not staged.exists()
    folder = case.manifest.backup_path.parent.parent / INTERRUPTED_STAGE_FOLDER / case.operation_id
    assert (folder / staged.name.lstrip(".")).read_bytes() == staged_bytes
    record = case.store.load_transaction(case.operation_id)[-1].payload["interrupted_stage"]
    assert isinstance(record, dict) and record["reason"] == "superseded_after_promotion"


@pytest.mark.parametrize("obstacle", ["new_name_taken", "unjournaled_change", "foreign_stage"])
def test_a_stopped_rename_stays_when_the_evidence_does_not_prove_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, obstacle: str
) -> None:
    case = _stopped_rename(tmp_path, monkeypatch, keep_stage=obstacle == "foreign_stage")
    if obstacle == "unjournaled_change":
        # Changed outside BeatNeat first: no later write starts from the Apply's bytes.
        from tests.integration.test_v0751_interrupted_apply_recovery import _retitle

        _retitle(case.source, "Edited Outside BeatNeat")
    _later_writes(case)
    if obstacle == "new_name_taken":
        case.manifest.target_path.write_bytes(b"something else under the new name")
    if obstacle == "foreign_stage":
        case.manifest.staging_path.write_bytes(b"not this Apply's verified copy")
    events = case.store.load_transaction(case.operation_id)

    assert find_write_superseding_file_apply(case.store, events) is None
    recover_file_transactions(case.store)
    assert case.store.load_transaction(case.operation_id) == events


def test_a_write_that_began_before_recovery_saw_the_apply_does_not_supersede_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the Apply's process may still run, a write of its file proves nothing."""

    case = _stopped_rename(tmp_path, monkeypatch, keep_stage=False, close=False)
    renewed = _manifest(case.tmp_path, case.source, label="early")
    early = _apply(case.store, renewed, moved=False)
    _complete_projection(case.store, early.operation_id)
    _close_as_recovery_required(case.store, case.operation_id)

    assert (
        find_write_superseding_file_apply(
            case.store, case.store.load_transaction(case.operation_id)
        )
        is None
    )


def test_startup_judges_again_an_entry_an_older_build_left_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server logged "skipped 2 ... already judged": the new rule must not be skipped."""

    case = _stopped_rename(tmp_path, monkeypatch, keep_stage=False)
    _later_writes(case)
    memo_path = tmp_path / "cache" / "recovery-judgments-v1.json"
    memo_path.parent.mkdir()
    events = case.store.load_transaction(case.operation_id)
    older = RecoveryMemo(memo_path, rules="rules-of-0.8.60")
    older.remember("file", case.operation_id, older.fingerprint(events))
    older.save()
    # The same rules would skip it, its journal and files unchanged.
    same = RecoveryMemo(memo_path, rules="rules-of-0.8.60")
    assert same.unchanged("file", case.operation_id, same.fingerprint(events))
    # The new rule is one of the rules the memo is bound to, so a start judges again.
    assert "beatneat.application.superseded_after_promotion" in memo_module._RULE_MODULES
    assert memo_module.RULES_VERSION >= 2

    summary = recover_file_transactions(case.store, memo=RecoveryMemo(memo_path))

    assert summary.superseded == 1
    assert case.store.load_transaction(case.operation_id)[-1].payload["recovery_resolution"] == (
        "superseded"
    )


# --- the cover Apply stopped while putting the original back, journaled by its UNC path -----


def test_a_cover_apply_stopped_in_its_rollback_is_superseded_through_the_mapped_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _stopped_cover(tmp_path)
    store = case["artwork_store"]
    operation_id = case["operation_id"]
    events = store.list_events(operation_id)
    assert [event.event_type for event in events] == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "ROLLBACK_INTENT",
        "RECOVERY_REQUIRED",
    ]
    # Ten weeks later a tag write of the mapped drive's spelling starts from its before bytes.
    later = _apply(
        case["file_store"], _manifest(tmp_path, case["source"], label="later"), moved=False
    )
    _complete_projection(case["file_store"], later.operation_id)
    # Without the equivalence of the two spellings it is another file and nothing is proved.
    monkeypatch.setattr(path_identity, "mapped_drive_roots", lambda: ())
    assert find_write_superseding_cover_apply(store, store.list_events(operation_id)) is None
    monkeypatch.setattr(path_identity, "mapped_drive_roots", lambda: case["roots"])

    evidence = find_write_superseding_cover_apply(store, store.list_events(operation_id))
    assert evidence is not None
    assert (evidence.superseded_by, evidence.superseded_by_kind) == (later.operation_id, "metadata")
    assert evidence.checkpoint == "ROLLBACK_INTENT"
    item = _item(case["file_store"], operation_id)
    assert item.stage == "Superseded by a later write"
    assert "reconcile_inventory" in item.resolution_options
    assert "putting the original back" in item.detail and later.operation_id not in item.detail
    library_bytes = case["source"].read_bytes()

    summary = recover_artwork_transactions(store)

    assert summary.superseded == 1
    latest = store.list_events(operation_id)[-1]
    assert latest.event_type == "RECOVERY_REQUIRED"
    assert latest.payload["recovery_resolution"] == "superseded"
    assert latest.payload["superseded_by_operation_id"] == later.operation_id
    assert latest.payload["superseded_by_kind"] == "metadata"
    assert store.list_attention() == ()
    assert case["source"].read_bytes() == library_bytes


def test_reconcile_inventory_closes_the_cover_apply_journaled_by_its_unc_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _stopped_cover(tmp_path)
    store = case["artwork_store"]
    later = _apply(
        case["file_store"], _manifest(tmp_path, case["source"], label="later"), moved=False
    )
    _complete_projection(case["file_store"], later.operation_id)
    monkeypatch.setattr(path_identity, "mapped_drive_roots", lambda: case["roots"])

    result = _attention(case["file_store"]).reconcile_inventory(
        [case["operation_id"]],
        project_file=lambda _operation: None,
        project_artwork=lambda _operation: pytest.fail("nothing to project"),
    )

    assert (result.reconciled, result.resolutions) == (1, {"superseded": 1})
    assert result.items[0].category == "artwork"
    assert result.items[0].superseded_by_operation_id == later.operation_id
    assert store.list_events(case["operation_id"])[-2].event_type == "RECOVERY_CLEANUP_INTENT"


def test_a_cover_write_that_landed_is_left_for_a_manual_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A later write from the cover's after bytes means its write stood: not provable here."""

    case = _stopped_cover(tmp_path, file_holds_after=True)
    store = case["artwork_store"]
    later = _apply(
        case["file_store"], _manifest(tmp_path, case["source"], label="later"), moved=False
    )
    _complete_projection(case["file_store"], later.operation_id)
    monkeypatch.setattr(path_identity, "mapped_drive_roots", lambda: case["roots"])

    assert (
        find_write_superseding_cover_apply(store, store.list_events(case["operation_id"])) is None
    )


# --- helpers -------------------------------------------------------------------------------------


class _Rename:
    def __init__(self, **values: Any) -> None:
        self.__dict__.update(values)

    tmp_path: Path
    source: Path
    store: FileTransactionEventStore
    manifest: Any
    operation_id: str
    original: bytes


def _stopped_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, keep_stage: bool, close: bool = True
) -> _Rename:
    """A rename Apply that recorded PROMOTION_INTENT and stopped before it renamed anything."""

    source = _source_mp3(
        tmp_path
        / "library"
        / "Billboard Top 100 of 1967"
        / "066 - Easybeats - Friday On My Mind.mp3"
    )
    original = source.read_bytes()
    store = _store(tmp_path)
    manifest = _manifest(
        tmp_path, source, label="rename", target="The Easybeats - Friday on My Mind.mp3"
    )
    real_append = store.append

    def stop_after_promotion_intent(**kwargs: Any) -> object:
        event = real_append(**kwargs)
        if kwargs["event_type"] == "PROMOTION_INTENT":
            raise SystemExit("simulated stop before the rename")
        return event

    monkeypatch.setattr(store, "append", stop_after_promotion_intent)
    with pytest.raises(SystemExit):
        _apply(store, manifest, moved=True)
    monkeypatch.setattr(store, "append", real_append)
    operation_id = store.list_recent(limit=1)[0].operation_id
    assert _events(store, operation_id) == ["INTENT_RECORDED", "PREPARED", "PROMOTION_INTENT"]
    assert manifest.staging_path.is_file() and not manifest.target_path.exists()
    if not keep_stage:
        manifest.staging_path.unlink()
    if close:
        _close_as_recovery_required(store, operation_id)
    return _Rename(
        tmp_path=tmp_path,
        source=source,
        store=store,
        manifest=manifest,
        operation_id=operation_id,
        original=original,
    )


def _later_writes(case: _Rename) -> tuple[str, str]:
    """Two later committed tag writes of the original name, in place."""

    first = _apply(case.store, _manifest(case.tmp_path, case.source, label="later-1"), moved=False)
    _complete_projection(case.store, first.operation_id)
    second_manifest = _manifest(case.tmp_path, case.source, label="later-2", title="Later Title")
    second = _apply(case.store, second_manifest, moved=False)
    _complete_projection(case.store, second.operation_id)
    return first.operation_id, second.operation_id


def _other_spelling(path: Path) -> str:
    """Another absolute spelling that reaches the same file (the UNC path's role)."""

    return "\\\\.\\" + str(path) if os.name == "nt" else "/" + str(path)


def _stopped_cover(tmp_path: Path, *, file_holds_after: bool = False) -> dict[str, Any]:
    """A cover Apply journaled by another spelling of its file, stopped in its rollback."""

    file_store = _store(tmp_path)
    session_factory = file_store._session_factory
    artwork_store = ArtworkTransactionEventStore(session_factory)
    library = (tmp_path / "library").resolve()
    source = _source_mp3(library / "Garth Brooks" / "In Pieces" / "09 The Night Will Only Know.mp3")
    spelled = Path(_other_spelling(source))
    assert spelled.is_file()
    sep = "\\" if os.name == "nt" else "/"
    roots = ((_other_spelling(library).casefold() + sep, str(library) + sep),)
    operation_id = uuid5(NAMESPACE_URL, f"cover:{source}").hex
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
    decision_id = str(uuid5(NAMESPACE_URL, f"cover-decision:{source}"))
    with session_factory.begin() as session:
        session.add(
            ReviewDecisionModel(
                id=decision_id,
                batch_id=str(uuid5(NAMESPACE_URL, f"cover-batch:{source}")),
                inventory_record_id=1,
                candidate_id=context_id,
                path=str(spelled),
                decision="approved",
                reason=None,
                provider="test",
                provider_recording_id=None,
                provider_release_id=None,
                proposed_title="The Night Will Only Know",
                proposed_artist="Garth Brooks",
                proposed_album="In Pieces",
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
            )
        )
    authorization = ArtworkMutationAuthorization(decision_id, context_id, True)
    with session_factory.begin() as session:
        ArtworkExecutionSnapshotRepository(session).bind(
            source=spelled, provenance=provenance, authorization=authorization
        )
    before = _identity(source)
    backup = (tmp_path / "backups").resolve() / operation_id / source.name
    backup.parent.mkdir(parents=True)
    backup.write_bytes(source.read_bytes())
    if file_holds_after:
        # The cover write stood (the rollback never ran): the file holds exactly its after
        # bytes, so a later write starts from those, never from the before bytes.
        from tests.integration.test_v0751_interrupted_apply_recovery import _retitle

        _retitle(source, "With The New Cover")
        after = _identity(source)
    else:
        after = replace(before, sha256=hashlib.sha256(b"with the new cover").hexdigest())
    staged = spelled.parent / f".{source.name}.{operation_id}.stage"
    intent = _event_payload(
        source=spelled,
        backup=backup,
        staged=staged,
        before=before,
        after=None,
        provenance=provenance,
        authorization=authorization,
    )
    artwork_store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="INTENT_RECORDED",
        payload=intent,
    )
    stepped = {**intent, "after": _identity_document(after)}
    for event_type in ("PREPARED", "PROMOTION_INTENT", "ROLLBACK_INTENT", "RECOVERY_REQUIRED"):
        artwork_store.append(
            operation_id=operation_id,
            transaction_kind="artwork_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=stepped,
        )
    return {
        "file_store": file_store,
        "artwork_store": artwork_store,
        "source": source,
        "operation_id": operation_id,
        "roots": roots,
    }


def _identity_document(identity: FileIdentity) -> dict[str, object]:
    return json.loads(
        json.dumps(
            {
                "size_bytes": identity.size_bytes,
                "modified_time_ns": identity.modified_time_ns,
                "sha256": identity.sha256,
                "device_id": identity.device_id,
                "file_id": identity.file_id,
            }
        )
    )


def _attention(store: FileTransactionEventStore) -> RecoveryAttentionService:
    session_factory = store._session_factory
    return RecoveryAttentionService(
        file_store=store,
        artwork_store=ArtworkTransactionEventStore(session_factory),
        bulk_store=BulkFileTransactionEventStore(session_factory),
    )


def _item(store: FileTransactionEventStore, operation_id: str) -> Any:
    return next(
        entry for entry in _attention(store).inspect().items if entry.operation_id == operation_id
    )
