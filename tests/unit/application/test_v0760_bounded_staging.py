"""v0.7.60: the staged copy of a long file name fits the NAS; failures explain themselves.

Example (``library.artist_names.unify.execute``, Club Style): the staged copy of a
176-character, 190-byte target was named ``.<stem>.<64-hex>.stage.mp3``, 262 UTF-8 bytes. The
NAS (ext4 over SMB, 255 bytes per name) refused it with ``OSError``; removing the refused name in
the cleanup raised a second ``OSError`` that hid the first, skipped the rollback record (the file
transaction stayed at ``RECOVERY_INTENT``) and the bulk journal said only ``error_kind: OSError``.

These tests simulate the NAS's name limit on the local disk (a copy whose name is longer than 255
UTF-8 bytes is refused with ``EINVAL``, as the share refused it) and use a target name of
two-byte characters, valid on NTFS and on the NAS.
"""

from __future__ import annotations

import errno
import hashlib
import json
import re
import shutil
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from tests.retry_clock import clock_with_sleep

import beatneat.audio.id3_writer as id3_writer_module
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationError,
    BulkMetadataMutationExecutor,
    BulkMutationAuthorization,
    BulkMutationMember,
    BulkMutationPlan,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    PathLimitError,
)
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    MutationManifest,
    SourceIdentity,
    _calculate_manifest_id,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.domain.path_limits import legacy_operation_name, utf8_length

# 118 two-byte characters: 118 UTF-16 units (fine for NTFS and a short temporary folder),
# 240 UTF-8 bytes with ".mp3" (fine for the NAS); its pre-0.7.60 staged name is 312 bytes.
LONG_STEM = "\u00e9" * 118
LONG_NAME = f"{LONG_STEM}.mp3"


def _write_source(path: Path, title: str = "Old title") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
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
        sha256_hex=hashlib.sha256(path.read_bytes()).hexdigest(),
    )


def _values(track: int = 1) -> ManagedID3Values:
    return ManagedID3Values(
        title="Reviewed title",
        artist="Reviewed artist",
        album_artist="Reviewed artist",
        album="Reviewed album",
        track_number=track,
        track_total=9,
        disc_number=1,
        disc_total=1,
        date="2026",
        genre="Test",
    )


def _session_factory(tmp_path: Path) -> Any:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _approve(
    session_factory: Any, manifest: MutationManifest, candidate_id: str, record_id: int
) -> MutationAuthorization:
    authorization = MutationAuthorization(
        manifest.manifest_id, True, manifest.requires_source_removal, candidate_id
    )
    with session_factory.begin() as session:
        session.add(
            ReviewDecisionModel(
                id=manifest.decision_id,
                batch_id=str(uuid5(NAMESPACE_URL, f"batch:{manifest.decision_id}")),
                inventory_record_id=record_id,
                candidate_id=candidate_id,
                path=str(manifest.source.path),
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
                decided_at=datetime(2026, 10, 6, tzinfo=UTC),
            )
        )
        session.flush()
        ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
    return authorization


def _manifest(tmp_path: Path, name: str, *, label: str, track: int = 1) -> MutationManifest:
    library = (tmp_path / "library").resolve()
    source = library / name
    if not source.exists():
        _write_source(source)
    return build_mutation_manifest(
        decision_id=str(uuid5(NAMESPACE_URL, f"decision:{tmp_path}:{label}")),
        source=_identity(source),
        managed_values=_values(track),
        library_root=library,
        target_relative_path=PureWindowsPath(name),
        backup_root=(tmp_path / "backups").resolve(),
    )


def _legacy(manifest: MutationManifest) -> MutationManifest:
    """The same manifest as 0.7.59 built it: the unbounded staged name and its identity."""

    legacy_id = _calculate_manifest_id(
        schema_version=manifest.schema_version,
        decision_id=manifest.decision_id,
        source=manifest.source,
        managed_values=manifest.managed_values,
        library_root=manifest.library_root,
        target_relative_path=manifest.target_relative_path,
        backup_root=manifest.backup_path.parent.parent,
    )
    target = manifest.target_path
    return replace(
        manifest,
        manifest_id=legacy_id,
        backup_path=manifest.backup_path.parent.parent / legacy_id / manifest.source.path.name,
        staging_path=target.parent
        / legacy_operation_name(
            stem=target.stem, token=legacy_id, marker="stage", suffix=target.suffix
        ),
    )


@pytest.fixture
def nas_name_limit(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Refuse, as the QNAP share did, a staged copy whose name exceeds 255 UTF-8 bytes."""

    refused: list[str] = []
    real_copy = shutil.copy2

    def copy2(source: Any, destination: Any, **kwargs: Any) -> Any:
        name = Path(destination).name
        if utf8_length(name) > 255:
            refused.append(name)
            raise OSError(errno.EINVAL, "Invalid argument", str(destination))
        return real_copy(source, destination, **kwargs)

    monkeypatch.setattr(id3_writer_module.shutil, "copy2", copy2)
    return refused


def _events(store: FileTransactionEventStore, operation_id: str) -> list[str]:
    return [event.event_type for event in store.load_transaction(operation_id)]


def test_the_staged_name_of_a_long_target_is_bounded_and_bound_into_the_identity(
    tmp_path: Path,
) -> None:
    manifest = _manifest(tmp_path, LONG_NAME, label="long")
    legacy = _legacy(manifest)

    assert utf8_length(legacy.staging_path.name) == 312
    assert utf8_length(manifest.staging_path.name) <= 255
    assert manifest.staging_path.name.endswith(f".{manifest.manifest_id}.stage.mp3")
    assert manifest.staging_path.parent == manifest.target_path.parent
    # The shortened name is part of the identity: a decision that failed before with the
    # over-long name gets a new manifest (snapshot, backup slot) instead of a conflict.
    assert manifest.manifest_id != legacy.manifest_id
    assert deserialize_mutation_manifest(serialize_mutation_manifest(manifest)) == manifest


def test_a_short_target_keeps_exactly_the_pre_0760_name_and_identity(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path, "Artist - Title.mp3", label="short")

    assert manifest.staging_path.name == (f".Artist - Title.{manifest.manifest_id}.stage.mp3")
    assert _legacy(manifest) == manifest


def test_a_journaled_pre_0760_manifest_with_the_over_long_name_still_reads(
    tmp_path: Path,
) -> None:
    legacy = _legacy(_manifest(tmp_path, LONG_NAME, label="journaled"))

    document = serialize_mutation_manifest(legacy)
    assert deserialize_mutation_manifest(document) == legacy


@pytest.mark.parametrize("swap", ["bounded_name_legacy_id", "legacy_name_bounded_id", "other"])
def test_a_staged_name_that_matches_neither_rule_and_identity_is_refused(
    tmp_path: Path, swap: str
) -> None:
    manifest = _manifest(tmp_path, LONG_NAME, label=f"tamper-{swap}")
    legacy = _legacy(manifest)
    document = json.loads(serialize_mutation_manifest(manifest))
    if swap == "bounded_name_legacy_id":
        document = json.loads(serialize_mutation_manifest(legacy))
        document["staging_path"] = str(
            legacy.staging_path.parent
            / manifest.staging_path.name.replace(manifest.manifest_id, legacy.manifest_id)
        )
    elif swap == "legacy_name_bounded_id":
        document["staging_path"] = str(
            manifest.staging_path.parent
            / legacy.staging_path.name.replace(legacy.manifest_id, manifest.manifest_id)
        )
    else:
        document["staging_path"] = str(manifest.staging_path.parent / ".other.stage.mp3")
    text = json.dumps(document, ensure_ascii=False, separators=(",", ":"), sort_keys=True)

    with pytest.raises(ValueError):
        deserialize_mutation_manifest(text)


def test_a_long_name_is_written_where_the_nas_refused_its_staged_copy(
    tmp_path: Path, nas_name_limit: list[str]
) -> None:
    session_factory = _session_factory(tmp_path)
    store = FileTransactionEventStore(session_factory)
    manifest = _manifest(tmp_path, LONG_NAME, label="write")
    authorization = _approve(session_factory, manifest, "candidate-long", 1)

    receipt = MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest, authorization=authorization
    )

    assert nas_name_limit == []
    assert ID3(receipt.target_path).getall("TIT2")[0].text == ["Reviewed title"]
    assert _events(store, receipt.operation_id)[-1] == "FILESYSTEM_COMMITTED"
    assert not manifest.staging_path.exists()


def test_a_pre_0760_over_long_manifest_is_refused_before_any_intent(tmp_path: Path) -> None:
    session_factory = _session_factory(tmp_path)
    store = FileTransactionEventStore(session_factory)
    legacy = _legacy(_manifest(tmp_path, LONG_NAME, label="legacy-apply"))
    authorization = _approve(session_factory, legacy, "candidate-legacy", 1)
    before = legacy.source.path.read_bytes()

    with pytest.raises(PathLimitError) as raised:
        MetadataMutationExecutor(event_store=store).apply(
            manifest=legacy, authorization=authorization
        )

    assert store.list_recent(limit=5) == ()
    assert legacy.source.path.read_bytes() == before
    (violation,) = (item for item in raised.value.violations if item.role == "staged_copy")
    assert (violation.limit, violation.actual) == ("name_utf8_bytes", 312)
    assert raised.value.detail is not None
    assert raised.value.detail["error_kind"] == "PathLimitError"
    assert "staged copy" in str(raised.value)


def test_an_os_error_is_recorded_with_its_errno_message_and_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = _session_factory(tmp_path)
    store = FileTransactionEventStore(session_factory)
    manifest = _manifest(tmp_path, "Song.mp3", label="errno")
    authorization = _approve(session_factory, manifest, "candidate-errno", 1)
    original = manifest.source.path.read_bytes()

    def full(_source: Any, destination: Any, **_kwargs: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device", str(destination))

    monkeypatch.setattr(id3_writer_module.shutil, "copy2", full)

    with pytest.raises(MetadataMutationError) as raised:
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest, authorization=authorization
        )

    (recent,) = store.list_recent(limit=1)
    events = store.load_transaction(recent.operation_id)
    assert [event.event_type for event in events] == [
        "INTENT_RECORDED",
        "RECOVERY_INTENT",
        "RECOVERED_NOT_PROMOTED",
    ]
    for event in events[1:]:
        failure = event.payload["failure"]
        assert failure["step"] == "write_staged_copy"
        os_error = failure["os_error"]
        assert (os_error["errno"], os_error["errno_name"]) == (errno.ENOSPC, "ENOSPC")
        assert os_error["strerror"] == "No space left on device"
        assert os_error["path_role"] == "staged_copy"
        assert os_error["path"] == str(manifest.staging_path)
        assert os_error["name_utf8_bytes"] == utf8_length(manifest.staging_path.name)
    detail = raised.value.detail
    assert detail is not None and detail["os_error"]["path_role"] == "staged_copy"
    # The journal keeps what the system said. The person reads which drive is full.
    said = str(raised.value)
    assert re.match(r"(Drive [A-Z]:|The drive for the destination folder) is full\. ", said), said
    assert said.endswith(" Nothing changed.")
    assert manifest.source.path.read_bytes() == original


def test_a_cleanup_that_fails_again_never_hides_the_cause_or_skips_the_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Example: unlinking the refused name raised WinError 123 from the cleanup."""

    session_factory = _session_factory(tmp_path)
    store = FileTransactionEventStore(session_factory)
    manifest = _manifest(tmp_path, "Song.mp3", label="cleanup")
    authorization = _approve(session_factory, manifest, "candidate-cleanup", 1)
    original = manifest.source.path.read_bytes()

    def refused(_source: Any, destination: Any, **_kwargs: Any) -> None:
        raise OSError(errno.EINVAL, "Invalid argument", str(destination))

    real_unlink = Path.unlink

    def invalid_name(path: Path, missing_ok: bool = False) -> None:
        if path.name.endswith(".stage.mp3"):
            error = OSError(errno.EINVAL, "The filename syntax is incorrect", str(path))
            raise error
        real_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(id3_writer_module.shutil, "copy2", refused)
    monkeypatch.setattr(Path, "unlink", invalid_name)
    monkeypatch.setattr("beatneat.application.metadata_mutation.time", clock_with_sleep())

    with pytest.raises(MetadataMutationError) as raised:
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest, authorization=authorization
        )

    (recent,) = store.list_recent(limit=1)
    assert _events(store, recent.operation_id)[-1] == "RECOVERED_NOT_PROMOTED"
    os_error = recent.payload["failure"]["os_error"]
    assert (os_error["errno"], os_error["strerror"]) == (errno.EINVAL, "Invalid argument")
    assert raised.value.detail is not None
    assert manifest.source.path.read_bytes() == original


def _bulk(
    tmp_path: Path, names: list[str], *, legacy_index: int | None = None
) -> tuple[Any, BulkMutationPlan]:
    session_factory = _session_factory(tmp_path)
    members: list[BulkMutationMember] = []
    for index, name in enumerate(names):
        manifest = _manifest(tmp_path, name, label=f"bulk-{index}", track=index + 1)
        if index == legacy_index:
            manifest = _legacy(manifest)
        _approve(session_factory, manifest, f"candidate-{index}", index + 1)
        members.append(BulkMutationMember(manifest, f"candidate-{index}"))
    return session_factory, BulkMutationPlan.build(members)


def _authorize(plan: BulkMutationPlan) -> BulkMutationAuthorization:
    return BulkMutationAuthorization(
        plan_id=plan.plan_id,
        apply_authorized=True,
        manifest_ids=tuple(member.manifest.manifest_id for member in plan.members),
        source_removal_manifest_ids=(),
    )


def _project(store: FileTransactionEventStore) -> Any:
    def project(operation_id: str) -> None:
        latest = store.load_transaction(operation_id)[-1]
        for event_type in ("PROJECTION_INTENT", "PROJECTION_UPDATED", "COMMITTED"):
            latest = store.append(
                operation_id=operation_id,
                parent_operation_id=latest.parent_operation_id,
                transaction_kind=latest.transaction_kind,
                event_type=event_type,  # type: ignore[arg-type]
                payload=latest.payload,
            )

    return project


def test_a_batch_refuses_every_over_long_member_before_it_starts(tmp_path: Path) -> None:
    session_factory, plan = _bulk(tmp_path, ["a.mp3", LONG_NAME, "c.mp3"], legacy_index=1)
    file_store = FileTransactionEventStore(session_factory)
    bulk_store = BulkFileTransactionEventStore(session_factory)
    before = {
        member.manifest.source.path: member.manifest.source.sha256_hex for member in plan.members
    }

    # 0.8.62: the plain sentence names the refused file of how many, and how long its path is.
    with pytest.raises(
        BulkMetadataMutationError, match="Nothing was written: Bulk Apply refused file 2 of 3"
    ) as raised:
        BulkMetadataMutationExecutor(
            event_store=bulk_store, file_event_store=file_store, project=_project(file_store)
        ).apply(plan=plan, authorization=_authorize(plan))

    error = raised.value
    assert (error.failed_member_index, error.refused_member_indexes) == (1, (1,))
    assert (error.compensated, error.completed_members) == (None, 0)
    assert isinstance(error.__cause__, PathLimitError)
    assert "too long for the file system" in str(error) and error.refusal_kind == "path_too_long"
    assert file_store.list_recent(limit=5) == () == tuple(bulk_store.list_recent(limit=5))
    assert all(
        hashlib.sha256(path.read_bytes()).hexdigest() == digest for path, digest in before.items()
    )


def test_a_failed_member_records_its_detail_in_the_bulk_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, plan = _bulk(tmp_path, ["a.mp3", "b.mp3", "c.mp3"])
    file_store = FileTransactionEventStore(session_factory)
    bulk_store = BulkFileTransactionEventStore(session_factory)
    real_copy = shutil.copy2

    def refuse_b(source: Any, destination: Any, **kwargs: Any) -> Any:
        if Path(destination).name.startswith(".b."):
            raise OSError(errno.EINVAL, "Invalid argument", str(destination))
        return real_copy(source, destination, **kwargs)

    monkeypatch.setattr(id3_writer_module.shutil, "copy2", refuse_b)

    with pytest.raises(BulkMetadataMutationError) as raised:
        BulkMetadataMutationExecutor(
            event_store=bulk_store, file_event_store=file_store, project=_project(file_store)
        ).apply(plan=plan, authorization=_authorize(plan))

    error = raised.value
    assert (error.failed_member_index, error.compensated) == (1, True)
    assert error.detail is not None and error.detail["os_error"]["path_role"] == "staged_copy"
    events = bulk_store.load_transaction(str(error.operation_id))
    compensation = next(event for event in events if event.event_type == "COMPENSATION_INTENT")
    assert compensation.payload["error_kind"] == "MetadataMutationError"
    assert compensation.payload["failed_member_index"] == 1
    assert compensation.payload["error_detail"]["os_error"]["errno"] == errno.EINVAL
    assert events[-1].event_type == "ROLLED_BACK"
    assert events[-1].payload["error_detail"] == compensation.payload["error_detail"]
