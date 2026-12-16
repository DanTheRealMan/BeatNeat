"""Crash recovery at every step of the Full Auto single tag-and-cover rewrite (0.7.17)."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.id3 import APIC, ID3, TIT2, TPE1
from sqlalchemy import select

from beatneat.application import file_recovery as recovery_module
from beatneat.application import metadata_mutation as mutation_module
from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.metadata_mutation import MetadataMutationExecutor, receipt_from_event
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    ManifestArtwork,
    MutationAuthorization,
    SourceIdentity,
    build_mutation_manifest,
)
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository

_PNG = b"\x89PNG\r\n\x1a\n" + b"single-rewrite-cover" * 64
_CANDIDATE = "candidate-1"


@pytest.fixture(autouse=True)
def _portable_verified_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use native recovery where supported. Only simulate removal on other platforms."""
    from beatneat.application.filesystem_safety import removes_verified_files

    if removes_verified_files():
        return

    def remove_after_descriptor_verification(path: Path, verifier: Callable[[int], bool]) -> bool:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            if not verifier(descriptor):
                return False
            path.unlink()
            return True
        finally:
            os.close(descriptor)

    monkeypatch.setattr(
        recovery_module, "remove_verified_file_by_handle", remove_after_descriptor_verification
    )


# (moved, crash point, stored outcome, latest event before recovery)
_CRASH_MATRIX = [
    (False, "before_backup", "RECOVERED_NOT_PROMOTED", "INTENT_RECORDED"),
    (False, "after_staging", "RECOVERY_REQUIRED", "INTENT_RECORDED"),
    (False, "before_promotion", "RECOVERED_NOT_PROMOTED", "PROMOTION_INTENT"),
    (False, "after_promotion", "FILESYSTEM_COMMITTED", "PROMOTION_INTENT"),
    (False, "before_commit_record", "FILESYSTEM_COMMITTED", "PROMOTION_INTENT"),
    (True, "before_backup", "RECOVERED_NOT_PROMOTED", "INTENT_RECORDED"),
    (True, "after_staging", "RECOVERY_REQUIRED", "INTENT_RECORDED"),
    (True, "before_promotion", "RECOVERED_NOT_PROMOTED", "PROMOTION_INTENT"),
    (True, "before_target_record", "RECOVERED_NOT_PROMOTED", "PROMOTION_INTENT"),
    (True, "before_removal_intent", "RECOVERED_NOT_PROMOTED", "TARGET_PROMOTED"),
    (True, "before_commit_record", "FILESYSTEM_COMMITTED", "SOURCE_REMOVAL_INTENT"),
]


@pytest.mark.parametrize(("moved", "crash", "outcome", "interrupted_at"), _CRASH_MATRIX)
def test_single_rewrite_crash_is_classified_exactly_and_never_guesses(
    tmp_path: Path,
    moved: bool,
    crash: str,
    outcome: str,
    interrupted_at: str,
) -> None:
    source = _source_mp3(tmp_path / "library" / "incoming" / "song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source, moved=moved)
    authorization = _authorize(store, manifest)
    with pytest.MonkeyPatch.context() as crash_patch:
        _inject_crash(crash_patch, store, manifest, crash, original)
        with pytest.raises(SystemExit, match="simulated crash"):
            MetadataMutationExecutor(event_store=store).apply(
                manifest=manifest, authorization=authorization, artwork=_artwork()
            )
    interrupted = store.list_incomplete()
    assert [event.event_type for event in interrupted] == [interrupted_at]
    operation_id = interrupted[0].operation_id

    summary = recover_file_transactions(store)

    assert summary.examined == 1
    assert store.load_transaction(operation_id)[-1].event_type == outcome
    target = manifest.target_path
    if outcome == "RECOVERED_NOT_PROMOTED":
        # Nothing reached the library: the original is intact, no stage or target remains,
        # and the same exact manifest can be applied again from the retained verified backup.
        assert source.read_bytes() == original
        assert not manifest.staging_path.exists()
        assert not moved or not target.exists()
        receipt = MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest, authorization=authorization, artwork=_artwork()
        )
        assert _covers(receipt.target_path) == [_PNG]
    elif outcome == "RECOVERY_REQUIRED":
        # Intent with an unexplained stage is ambiguous: bytes are preserved, never guessed.
        assert source.read_bytes() == original
        assert manifest.staging_path.exists()
    else:
        assert _covers(target) == [_PNG]
        assert not moved or not source.exists()
        _complete_projection(store, operation_id)
        receipt = receipt_from_event(store.load_transaction(operation_id)[-1])
        MetadataMutationExecutor(event_store=store).undo(receipt)
        assert source.read_bytes() == original
        assert not moved or not target.exists()
    assert recover_file_transactions(store).examined == 0


def test_single_rewrite_undo_interrupted_before_commit_record_recovers_the_original(
    tmp_path: Path,
) -> None:
    source = _source_mp3(tmp_path / "library" / "incoming" / "song.mp3")
    original = source.read_bytes()
    store = _store(tmp_path)
    manifest = _manifest(tmp_path, source, moved=True)
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest, authorization=_authorize(store, manifest), artwork=_artwork()
    )
    _complete_projection(store, receipt.operation_id)
    real_append = store.append

    def crash_before_undo_commit(**kwargs: Any) -> object:
        if kwargs["transaction_kind"] == "file_undo" and kwargs["event_type"] == (
            "FILESYSTEM_COMMITTED"
        ):
            raise SystemExit("simulated crash before Undo commit")
        return real_append(**kwargs)

    with pytest.MonkeyPatch.context() as crash_patch:
        crash_patch.setattr(store, "append", crash_before_undo_commit)
        with pytest.raises(SystemExit, match="simulated crash"):
            executor.undo(receipt)

    summary = recover_file_transactions(store)

    assert summary.recovered_committed == 1
    assert source.read_bytes() == original
    assert not manifest.target_path.exists()
    assert _covers(source) == [b"old-cover"]


def _inject_crash(
    monkeypatch: pytest.MonkeyPatch,
    store: FileTransactionEventStore,
    manifest: Any,
    crash: str,
    original: bytes,
) -> None:
    source = manifest.source.path
    real_append = store.append
    real_fsync = mutation_module._fsync_file
    record_crash = {
        "before_commit_record": "FILESYSTEM_COMMITTED",
        "before_target_record": "TARGET_PROMOTED",
        "before_removal_intent": "SOURCE_REMOVAL_INTENT",
    }

    if crash == "before_backup":

        def crash_before_backup(*_args: object) -> None:
            raise SystemExit("simulated crash before backup")

        monkeypatch.setattr(mutation_module, "_copy_from_open_handle", crash_before_backup)
    elif crash == "after_staging":

        def crash_after_staging(path: Path) -> None:
            if path == manifest.staging_path:
                raise SystemExit("simulated crash after staging")
            real_fsync(path)

        monkeypatch.setattr(mutation_module, "_fsync_file", crash_after_staging)
    elif crash == "before_promotion":

        def crash_before_promotion(*_args: object, **_kwargs: object) -> None:
            raise SystemExit("simulated crash before promotion")

        name = (
            "_promote_without_replace"
            if manifest.requires_source_removal
            else "_replace_current_path_with_retry"
        )
        monkeypatch.setattr(mutation_module, name, crash_before_promotion)
    elif crash == "after_promotion":

        def crash_after_promotion(path: Path) -> None:
            if path == source and source.read_bytes() != original:
                raise SystemExit("simulated crash after promotion")
            real_fsync(path)

        monkeypatch.setattr(mutation_module, "_fsync_file", crash_after_promotion)
    else:
        event_type = record_crash[crash]

        def crash_before_record(**kwargs: Any) -> object:
            if kwargs["event_type"] == event_type:
                raise SystemExit(f"simulated crash before {event_type}")
            return real_append(**kwargs)

        monkeypatch.setattr(store, "append", crash_before_record)


def _artwork() -> EmbeddedArtwork:
    return EmbeddedArtwork(data=_PNG, mime_type="image/png")


def _manifest(tmp_path: Path, source: Path, *, moved: bool) -> Any:
    url = "https://is1-ssl.mzstatic.com/image/thumb/Music/front.png"
    library_root = (tmp_path / "library").resolve()
    return build_mutation_manifest(
        decision_id=str(uuid5(NAMESPACE_URL, f"single-rewrite-recovery:{moved}")),
        source=_identity(source),
        managed_values=ManagedID3Values(
            title="Recovered Title",
            artist="Recovered Artist",
            album_artist=None,
            album="Recovered Album",
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
        ),
        library_root=library_root,
        target_relative_path=PureWindowsPath(
            "Recovered Artist/Recovered Title.mp3" if moved else "incoming/song.mp3"
        ),
        backup_root=(tmp_path / "backups").resolve(),
        artwork=ManifestArtwork.bind(
            _artwork(),
            ArtworkProvenance(
                provider_key="itunes",
                provider_name="Apple iTunes",
                candidate_id="1440783617",
                context_id=_CANDIDATE,
                expected_url=url,
                final_url=url,
                payload_sha256=hashlib.sha256(_PNG).hexdigest(),
            ),
        ),
    )


def _authorize(store: FileTransactionEventStore, manifest: Any) -> MutationAuthorization:
    authorization = MutationAuthorization(
        manifest.manifest_id, True, manifest.requires_source_removal, _CANDIDATE
    )
    with store._session_factory.begin() as session:
        existing = session.scalar(
            select(ReviewDecisionModel).where(ReviewDecisionModel.id == manifest.decision_id)
        )
        if existing is None:
            session.add(
                ReviewDecisionModel(
                    id=manifest.decision_id,
                    batch_id=str(uuid5(NAMESPACE_URL, f"batch:{manifest.decision_id}")),
                    inventory_record_id=1,
                    candidate_id=_CANDIDATE,
                    path=str(manifest.source.path),
                    decision="approved",
                    reason=None,
                    provider="synthetic",
                    provider_recording_id=None,
                    provider_release_id=None,
                    proposed_title=manifest.managed_values.title,
                    proposed_artist=manifest.managed_values.artist,
                    proposed_album=manifest.managed_values.album,
                    confidence_score=0.99,
                    decided_at=datetime(2026, 9, 27, tzinfo=UTC),
                )
            )
            session.flush()
        ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
    return authorization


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


def _store(tmp_path: Path) -> FileTransactionEventStore:
    return FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "transactions.sqlite3"))
    )


def _identity(path: Path) -> SourceIdentity:
    stat = path.stat()
    return SourceIdentity(
        path=path.resolve(),
        size_bytes=stat.st_size,
        modified_time_ns=stat.st_mtime_ns,
        sha256_hex=hashlib.sha256(path.read_bytes()).hexdigest(),
    )


def _covers(path: Path) -> list[bytes]:
    return [frame.data for frame in ID3(path).getall("APIC")]


def _source_mp3(path: Path) -> Path:
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfb\x90\x64" + b"audio-payload" * 128)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old Title"]))
    tags.add(TPE1(encoding=3, text=["Old Artist"]))
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="old", data=b"old-cover"))
    tags.save(path)
    return path
