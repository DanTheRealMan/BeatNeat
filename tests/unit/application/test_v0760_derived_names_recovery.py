"""v0.7.60: every derived copy of a long name is bounded, and recovery still finds old names.

The Undo's staged copy (``.<stem>.<operation>.undo-stage<suffix>``), the hidden rollback copy
(``.<name>.rollback``), the cover Undo's staged copy and the temporary copies are bounded like the
Apply's staged copy; journal validation and startup recovery accept both the bounded name and the
name a release before 0.7.60 used, so a copy an earlier release left is still found.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest
from tests.unit.application.test_v0760_bounded_staging import (
    _approve,
    _manifest,
    _session_factory,
)

from beatneat.application.file_recovery import (
    dispose_rollback_copy,
    rollback_copy_path,
    rollback_copy_paths,
)
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.mutation_plan import (
    SourceIdentity,
    undo_staging_path,
    undo_staging_paths,
)
from beatneat.db.artwork_transaction_repository import (
    artwork_undo_staging_path,
    artwork_undo_staging_paths,
    validate_artwork_undo_parent,
)
from beatneat.db.file_transaction_repository import (
    FileTransactionEventStore,
    validate_file_undo_parent,
)
from beatneat.domain.path_limits import utf8_length

OPERATION = "0123456789abcdef0123456789abcdef"
# 122 two-byte characters: a 248-byte name; ".<name>.rollback" is 258 bytes.
ROLLBACK_NAME = "\u00e9" * 122 + ".mp3"
UNDO_NAME = "\u00e9" * 118 + ".mp3"
# A release before 0.7.60 left these copies on NTFS (255 UTF-16 units a name); a POSIX file
# system's 255-byte name limit cannot hold them, so the tests cannot create them there.
NTFS_LEGACY_NAMES = pytest.mark.skipif(
    os.name != "nt", reason="The pre-0.7.60 name fits NTFS but not a 255-byte POSIX name limit."
)


def test_an_undo_staged_copy_of_a_long_name_is_bounded(tmp_path: Path) -> None:
    source = tmp_path / UNDO_NAME
    staged = undo_staging_path(source, OPERATION, ".mp3")
    legacy = source.parent / f".{source.stem}.{OPERATION}.undo-stage.mp3"

    assert utf8_length(legacy.name) > 255 >= utf8_length(staged.name)
    assert staged.name.endswith(f".{OPERATION}.undo-stage.mp3")
    assert undo_staging_paths(source, OPERATION, ".mp3") == (staged, legacy)
    short = tmp_path / "Song.mp3"
    assert undo_staging_paths(short, OPERATION, ".mp3") == (
        tmp_path / f".Song.{OPERATION}.undo-stage.mp3",
    )


def test_the_undo_journal_accepts_the_bounded_and_the_pre_0760_staged_name(
    tmp_path: Path,
) -> None:
    session_factory = _session_factory(tmp_path)
    store = FileTransactionEventStore(session_factory)
    manifest = _manifest(tmp_path, UNDO_NAME, label="undo-names")
    authorization = _approve(session_factory, manifest, "candidate-undo", 1)
    receipt = MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest, authorization=authorization
    )
    parent = store.load_transaction(receipt.operation_id)[-1].payload
    source = manifest.source.path

    def intent(staged: Path) -> str:
        payload = {
            key: parent[key]
            for key in (
                "manifest_document",
                "review_candidate_id",
                "apply_authorized",
                "source_removal_authorized",
                "source",
                "target",
                "backup",
            )
        }
        payload.update(
            staged=str(staged),
            before=parent["after"],
            undo_safety=str(manifest.backup_path.parent / f"{OPERATION}.undo-safety.mp3"),
        )
        return json.dumps(payload, sort_keys=True)

    parent_document = json.dumps(parent, sort_keys=True)
    for staged in undo_staging_paths(source, OPERATION, ".mp3"):
        validate_file_undo_parent(OPERATION, intent(staged), parent_document)
        alternate = json.loads(intent(staged))
        spare = manifest.backup_path.parent / f"{OPERATION}.undo-spare.mp3"
        alternate["undo_safety"] = str(spare)
        validate_file_undo_parent(OPERATION, json.dumps(alternate), parent_document)
        for wrong in (
            source.parent / spare.name,
            spare.with_name(f"{'d' * 32}.undo-spare.mp3"),
            spare.with_suffix(".flac"),
        ):
            alternate["undo_safety"] = str(wrong)
            with pytest.raises(ValueError, match="durable Apply parent"):
                validate_file_undo_parent(OPERATION, json.dumps(alternate), parent_document)
    try:
        validate_file_undo_parent(
            OPERATION, intent(source.parent / f".other.{OPERATION}.mp3"), parent_document
        )
    except ValueError:
        pass
    else:  # pragma: no cover - the assertion below explains the failure
        raise AssertionError("A staged name outside the operation boundary was accepted.")


def test_an_undo_of_a_long_name_writes_through_bounded_copies(tmp_path: Path) -> None:
    session_factory = _session_factory(tmp_path)
    store = FileTransactionEventStore(session_factory)
    manifest = _manifest(tmp_path, UNDO_NAME, label="undo-run")
    authorization = _approve(session_factory, manifest, "candidate-undo-run", 1)
    original = manifest.source.path.read_bytes()
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(manifest=manifest, authorization=authorization)
    latest = store.load_transaction(receipt.operation_id)[-1]
    for event_type in ("PROJECTION_INTENT", "PROJECTION_UPDATED", "COMMITTED"):
        latest = store.append(
            operation_id=receipt.operation_id,
            transaction_kind="file_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=latest.payload,
        )

    undo = executor.undo(receipt)

    staged = Path(str(store.load_transaction(undo.operation_id)[0].payload["staged"]))
    assert utf8_length(staged.name) <= 255
    assert manifest.source.path.read_bytes() == original
    assert sorted(path.name for path in manifest.source.path.parent.iterdir()) == [UNDO_NAME]


@NTFS_LEGACY_NAMES
def test_a_rollback_copy_of_either_name_is_removed_only_with_the_original_bytes(
    tmp_path: Path,
) -> None:
    source = tmp_path / ROLLBACK_NAME
    source.write_bytes(b"original bytes")
    identity = SourceIdentity(
        path=source,
        size_bytes=source.stat().st_size,
        modified_time_ns=source.stat().st_mtime_ns,
        sha256_hex=hashlib.sha256(b"original bytes").hexdigest(),
    )
    bounded, legacy = rollback_copy_paths(source)
    assert bounded == rollback_copy_path(source)
    assert utf8_length(legacy.name) == 258 and utf8_length(bounded.name) <= 255

    legacy.write_bytes(b"original bytes")  # left by a 0.7.59 rollback (NTFS allows the name)
    assert dispose_rollback_copy(source, identity) == "removed"
    assert not legacy.exists()

    bounded.write_bytes(b"other bytes")
    assert dispose_rollback_copy(source, identity) == "kept"
    assert bounded.read_bytes() == b"other bytes"
    bounded.unlink()
    assert dispose_rollback_copy(source, identity) == "absent"


def test_a_cover_undo_staged_copy_is_bounded_and_both_names_validate(tmp_path: Path) -> None:
    source = tmp_path / UNDO_NAME
    staged = artwork_undo_staging_path(source, OPERATION)
    legacy = source.parent / f".{source.name}.{OPERATION}.undo.stage"
    assert utf8_length(staged.name) <= 255 < utf8_length(legacy.name)
    assert artwork_undo_staging_paths(source, OPERATION) == (staged, legacy)
    parent = {
        "source_path": str(source),
        "review_decision_id": "decision",
        "review_candidate_id": "candidate",
        "apply_authorized": True,
        "artwork_provenance": {"provider_key": "test"},
        "after": {"size_bytes": 1},
        "backup_path": str(tmp_path / "backups" / "apply-operation" / source.name),
    }
    for candidate in (staged, legacy):
        payload = {
            **{key: parent[key] for key in parent if key not in {"after", "backup_path"}},
            "before": parent["after"],
            "backup_path": str(
                tmp_path / "backups" / "apply-operation" / f"undo-{OPERATION}" / source.name
            ),
            "staged_path": str(candidate),
        }
        validate_artwork_undo_parent(OPERATION, json.dumps(payload), json.dumps(parent))


@NTFS_LEGACY_NAMES
def test_recovery_still_classifies_a_staged_copy_with_its_pre_0760_name(tmp_path: Path) -> None:
    """The production head: INTENT_RECORDED, RECOVERY_INTENT, the over-long legacy name."""

    from tests.unit.application.test_v0760_bounded_staging import _legacy

    from beatneat.application.file_recovery import recover_file_transactions
    from beatneat.application.interrupted_stage import INTERRUPTED_STAGE_FOLDER
    from beatneat.application.metadata_mutation import _intent_payload

    session_factory = _session_factory(tmp_path)
    store = FileTransactionEventStore(session_factory)
    legacy = _legacy(_manifest(tmp_path, UNDO_NAME, label="legacy-recovery"))
    authorization = _approve(session_factory, legacy, "candidate-legacy-recovery", 1)
    payload = _intent_payload(
        manifest=legacy,
        authorization=authorization,
        source=legacy.source.path,
        target=legacy.target_path,
        backup=legacy.backup_path,
        staged=legacy.staging_path,
        before=legacy.source,
    )
    for event_type in ("INTENT_RECORDED", "RECOVERY_INTENT"):
        store.append(
            operation_id=OPERATION,
            transaction_kind="file_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=payload,
        )
    # Local NTFS accepts the legacy name (it is 194 UTF-16 units); the NAS refused it.
    original = legacy.source.path.read_bytes()
    legacy.staging_path.write_bytes(original[:10])

    summary = recover_file_transactions(store)

    assert summary.recovered_not_promoted == 1
    assert store.load_transaction(OPERATION)[-1].event_type == "RECOVERED_NOT_PROMOTED"
    assert not legacy.staging_path.exists()
    set_aside = tmp_path / "backups" / INTERRUPTED_STAGE_FOLDER / OPERATION
    assert (set_aside / legacy.staging_path.name.lstrip(".")).read_bytes() == original[:10]
    assert legacy.source.path.read_bytes() == original
