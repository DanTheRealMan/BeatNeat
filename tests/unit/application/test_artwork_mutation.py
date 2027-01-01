"""Backup-first atomic artwork mutation transaction tests."""

from __future__ import annotations

import hashlib
import os
import shutil
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.id3 import APIC, ID3, TIT2
from sqlalchemy import select
from tests.retry_clock import clock_with_sleep

from beatneat.application import artwork_mutation as module
from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkMutationError,
    ArtworkMutationExecutor,
    ArtworkProvenance,
)
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.audio.media import media_audio_payload_digest, read_media_embedded_front_cover
from beatneat.db.artwork_execution_repository import ArtworkExecutionSnapshotRepository
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import ReviewDecisionModel

_PNG = b"\x89PNG\r\n\x1a\n" + b"verified-artwork"


def test_artwork_promotion_retries_one_transient_windows_sharing_violation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "song.mp3"
    staged = tmp_path / ".song.stage.mp3"
    source.write_bytes(b"before")
    staged.write_bytes(b"after")
    before = module._identity(source)
    after = module._identity(staged)
    real_replace = module.exact_files.replace
    calls = 0
    delays: list[float] = []

    def transient_replace(source_path: Path | str, target_path: Path | str, **proof) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise PermissionError("synthetic sharing violation")
        real_replace(source_path, target_path, **proof)

    monkeypatch.setattr(module.exact_files, "replace", transient_replace)
    real_sleep = time.sleep
    monkeypatch.setattr(module, "time", clock_with_sleep(delays.append))
    # Other threads must still wait, even while this test records retry delays.
    assert time.sleep is real_sleep

    module._replace_current_path_with_retry(
        staged=staged,
        source=source,
        expected_source=before,
        expected_staged=after,
    )

    assert calls == 2
    assert delays == [0.05]
    assert source.read_bytes() == b"after"
    assert not staged.exists()


def test_provider_provenance_is_validated_and_persisted_in_events_and_journal(
    tmp_path: Path,
) -> None:
    provenance = ArtworkProvenance(
        provider_key="itunes",
        provider_name="Apple iTunes",
        candidate_id="1440783617",
        context_id="review-candidate-1",
        selection_reason="manual",
        release_id="release-1",
        expected_url="https://is1-ssl.mzstatic.com/image/thumb/Music/a.jpg",
        final_url="https://is2-ssl.mzstatic.com/image/thumb/Music/a.jpg",
        payload_sha256=hashlib.sha256(_PNG).hexdigest(),
        provider_url="https://music.apple.com/us/album/example/1440783617",
    )
    with pytest.raises(ValueError, match="cannot be empty"):
        ArtworkProvenance(
            provider_key="",
            provider_name="Apple iTunes",
            candidate_id="1",
            context_id="context",
            expected_url=provenance.expected_url,
            final_url=provenance.final_url,
            payload_sha256=provenance.payload_sha256,
        )
    with pytest.raises(ValueError, match="HTTPS"):
        ArtworkProvenance(
            provider_key="itunes",
            provider_name="Apple iTunes",
            candidate_id="1",
            context_id="context",
            expected_url="http://example.invalid/a.jpg",
            final_url=provenance.final_url,
            payload_sha256=provenance.payload_sha256,
        )
    with pytest.raises(ValueError, match="provider URL policy"):
        ArtworkProvenance(
            provider_key="itunes",
            provider_name="Apple iTunes",
            candidate_id="1",
            context_id="context",
            expected_url=provenance.expected_url,
            final_url="https://attacker.invalid/unpaired.png",
            payload_sha256=provenance.payload_sha256,
        )
    local_url = "file:///C:/Music/Album/cover.jpg"
    local = ArtworkProvenance(
        provider_key="local",
        provider_name="Local folder",
        candidate_id="2",
        context_id="context",
        expected_url=local_url,
        final_url=local_url,
        payload_sha256=provenance.payload_sha256,
    )
    assert local.expected_url == local_url

    source = _source_mp3(tmp_path / "music" / "song.mp3")
    store = ArtworkTransactionEventStore(
        create_session_factory(create_database(tmp_path / "events.sqlite3"))
    )
    executor, provenance, authorization, _ = _authorized_executor(
        tmp_path, source, store=store, provenance=provenance
    )
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )

    events = store.list_events(receipt.operation_id)
    assert all(event.payload["artwork_provenance"] == asdict(provenance) for event in events)
    assert not (receipt.backup_path.parent / "journal.json").exists()


def test_apply_rejects_artwork_bytes_that_do_not_match_provenance_before_artifacts(
    tmp_path: Path,
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3")
    backup_root = tmp_path / "backups"
    provenance = ArtworkProvenance(
        provider_key="itunes",
        provider_name="Apple iTunes",
        candidate_id="7",
        context_id="review-1",
        expected_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        final_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        payload_sha256="0" * 64,
    )

    executor, provenance, authorization, _ = _authorized_executor(
        tmp_path, source, provenance=provenance
    )
    with pytest.raises(ArtworkMutationError, match="provenance digest"):
        executor.apply(
            source=source,
            artwork=EmbeddedArtwork(_PNG, "image/png"),
            backup_directory=backup_root,
            provenance=provenance,
            authorization=authorization,
        )

    assert not backup_root.exists()


def test_apply_preserves_approved_mapped_drive_spelling_when_resolve_expands_to_unc(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Mapped-drive approvals remain exact even when Path.resolve would return a UNC alias."""

    source = _source_mp3(tmp_path / "music" / "mapped-song.mp3")
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source)
    real_resolve = Path.resolve
    expanded_alias = tmp_path / "unc-alias" / source.name

    def mapped_resolve(path: Path, *args: object, **kwargs: object) -> Path:
        if path == source:
            return expanded_alias
        return real_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", mapped_resolve)

    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )

    assert receipt.source_path == source
    assert receipt.source_path != expanded_alias


def test_executor_requires_event_store_before_artifacts(tmp_path: Path) -> None:
    _source_mp3(tmp_path / "music" / "song.mp3")
    backup_root = tmp_path / "backups"

    with pytest.raises(TypeError, match="event_store"):
        ArtworkMutationExecutor()  # type: ignore[call-arg]

    assert not backup_root.exists()


def test_apply_rejects_fabricated_caller_authorization_before_intent_or_artifacts(
    tmp_path: Path,
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3").resolve()
    backup_root = tmp_path / "backups"
    store = ArtworkTransactionEventStore(
        create_session_factory(create_database(tmp_path / "events.sqlite3"))
    )
    provenance = ArtworkProvenance(
        provider_key="itunes",
        provider_name="Apple iTunes",
        candidate_id="artwork-1",
        context_id="fabricated-candidate",
        expected_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        final_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        payload_sha256=hashlib.sha256(_PNG).hexdigest(),
    )

    with pytest.raises(ArtworkMutationError, match="durable artwork-only authorization"):
        ArtworkMutationExecutor(event_store=store).apply(
            source=source,
            artwork=EmbeddedArtwork(_PNG, "image/png"),
            backup_directory=backup_root,
            provenance=provenance,
            authorization=ArtworkMutationAuthorization(
                "33333333-3333-4333-8333-333333333333",
                "fabricated-candidate",
                True,
            ),
        )

    assert store.list_recent() == ()
    assert not backup_root.exists()


def test_apply_creates_verified_backup_journal_and_atomic_artwork_commit(
    tmp_path: Path,
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3")
    before = source.read_bytes()
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source)

    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )

    # The historical form has no optional choice fields. Undo must reproduce it exactly.
    assert provenance.document() == {
        key: value
        for key, value in asdict(provenance).items()
        if key not in {"selection_reason", "release_id"}
    }
    assert receipt.backup_path.read_bytes() == before
    assert receipt.before.sha256 != receipt.after.sha256
    assert receipt.source_path == source.resolve()
    assert ID3(source).getall("TIT2")[0].text == ["Preserved title"]
    artwork = ID3(source).getall("APIC")
    assert len(artwork) == 1
    assert artwork[0].data == _PNG
    assert not (receipt.backup_path.parent / "journal.json").exists()
    assert not tuple(source.parent.glob("*.stage"))


def test_hybrid_wavpack_artwork_and_undo_preserve_the_correction_file(tmp_path: Path) -> None:
    fixture_dir = Path(__file__).parents[1] / "audio" / "fixtures"
    source = tmp_path / "tone.wv"
    correction = source.with_suffix(".wvc")
    shutil.copyfile(fixture_dir / "tone-hybrid.wv", source)
    shutil.copyfile(fixture_dir / "tone-hybrid.wvc", correction)
    original = source.read_bytes()
    original_correction = correction.read_bytes(), correction.stat().st_mtime_ns
    digest = media_audio_payload_digest(source)
    executor, provenance, authorization, store = _authorized_executor(tmp_path, source)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    _finalize_projection(store, receipt.operation_id)
    cover = read_media_embedded_front_cover(source)
    assert cover is not None and cover.data == _PNG
    assert media_audio_payload_digest(source) == digest
    assert receipt.backup_path.read_bytes() == original
    assert (correction.read_bytes(), correction.stat().st_mtime_ns) == original_correction

    executor.undo(receipt.operation_id)
    assert source.read_bytes() == original
    assert (correction.read_bytes(), correction.stat().st_mtime_ns) == original_correction


def test_apply_uses_one_source_handle_for_backup_and_staging(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3")
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source)
    descriptors: list[int] = []
    real_copy = module._copy_from_open_handle

    def capture_copy(source_path: Path, descriptor: int, destination: Path) -> None:
        descriptors.append(descriptor)
        real_copy(source_path, descriptor, destination)

    monkeypatch.setattr(module, "_copy_from_open_handle", capture_copy)

    executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )

    assert len(descriptors) == 2
    assert descriptors[0] == descriptors[1]


@pytest.mark.parametrize("keep_version", [False, True])
def test_apply_refuses_promotion_when_source_changes_after_staging(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, keep_version: bool
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3")
    real_replace_artwork = module.replace_artwork_in_staged_copy

    def stage_then_drift(
        staged_path: Path,
        artwork: EmbeddedArtwork,
        *,
        expected_media_suffix: str | None = None,
        keep_artist_list_version: bool = False,
    ) -> Path:
        assert keep_artist_list_version is keep_version
        result = real_replace_artwork(
            staged_path,
            artwork,
            expected_media_suffix=expected_media_suffix,
            keep_artist_list_version=keep_artist_list_version,
        )
        source.write_bytes(source.read_bytes() + b"external-change")
        return result

    monkeypatch.setattr(module, "replace_artwork_in_staged_copy", stage_then_drift)
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source)

    with pytest.raises(ArtworkMutationError, match="source changed"):
        executor.apply(
            source=source,
            artwork=EmbeddedArtwork(_PNG, "image/png"),
            backup_directory=tmp_path / "backups",
            provenance=provenance,
            authorization=authorization,
            keep_artist_list_version=keep_version,
        )

    assert source.read_bytes().endswith(b"external-change")
    backups = tuple((tmp_path / "backups").glob("*/*.mp3"))
    assert len(backups) == 1
    assert not tuple(source.parent.glob("*.stage"))


def test_failed_post_promotion_rollback_never_overwrites_unknown_current_bytes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3").resolve()
    store = ArtworkTransactionEventStore(
        create_session_factory(create_database(tmp_path / "events.sqlite3"))
    )
    real_fsync = module._fsync_file
    concurrent = b"concurrent external replacement"
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source, store=store)

    def replace_then_external_edit(path: Path) -> None:
        if path == source:
            source.write_bytes(concurrent)
            raise ArtworkMutationError("simulated verification failure")
        real_fsync(path)

    monkeypatch.setattr(module, "_fsync_file", replace_then_external_edit)

    with pytest.raises(ArtworkMutationError, match=r"preserve|recovery"):
        executor.apply(
            source=source,
            artwork=EmbeddedArtwork(_PNG, "image/png"),
            backup_directory=tmp_path / "backups",
            provenance=provenance,
            authorization=authorization,
        )

    assert source.read_bytes() == concurrent
    assert store.list_recent(limit=1)[0].event_type == "RECOVERY_REQUIRED"


def test_apply_commit_event_failure_restores_exact_original_and_records_rollback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3").resolve()
    original = source.read_bytes()
    store = ArtworkTransactionEventStore(
        create_session_factory(create_database(tmp_path / "events.sqlite3"))
    )
    real_append = store.append
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source, store=store)

    def fail_commit_event(**kwargs):  # type: ignore[no-untyped-def]
        if kwargs.get("event_type") == "FILESYSTEM_COMMITTED":
            raise ValueError("injected durable commit failure")
        return real_append(**kwargs)

    monkeypatch.setattr(store, "append", fail_commit_event)

    with pytest.raises(ArtworkMutationError, match="before commit"):
        executor.apply(
            source=source,
            artwork=EmbeddedArtwork(_PNG, "image/png"),
            backup_directory=tmp_path / "backups",
            provenance=provenance,
            authorization=authorization,
        )

    assert source.read_bytes() == original
    assert store.list_recent(limit=1)[0].event_type == "ROLLED_BACK"


def test_apply_promotion_failure_records_abort_without_changing_source(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3").resolve()
    original = source.read_bytes()
    store = ArtworkTransactionEventStore(
        create_session_factory(create_database(tmp_path / "events.sqlite3"))
    )
    real_replace = module.exact_files.replace

    def fail_promotion(source_path: Path | str, destination: Path | str, **proof) -> None:
        if Path(destination).resolve() == source:
            raise OSError("injected promotion failure")
        real_replace(source_path, destination, **proof)

    monkeypatch.setattr(module.exact_files, "replace", fail_promotion)
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source, store=store)

    with pytest.raises(ArtworkMutationError, match="before commit"):
        executor.apply(
            source=source,
            artwork=EmbeddedArtwork(_PNG, "image/png"),
            backup_directory=tmp_path / "backups",
            provenance=provenance,
            authorization=authorization,
        )

    assert source.read_bytes() == original
    assert store.list_recent(limit=1)[0].event_type == "ABORTED"


def test_apply_and_undo_emit_durable_ordered_events_with_source_file_identity(
    tmp_path: Path,
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3")
    store = ArtworkTransactionEventStore(
        create_session_factory(create_database(tmp_path / "events.sqlite3"))
    )
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source, store=store)

    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )

    apply_events = store.list_events(receipt.operation_id)
    assert [event.event_type for event in apply_events] == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
    ]
    assert receipt.before.file_id > 0
    assert receipt.before.device_id >= 0
    assert apply_events[0].payload["after"] is None
    assert apply_events[2].payload["before"] == {
        "device_id": receipt.before.device_id,
        "file_id": receipt.before.file_id,
        "modified_time_ns": receipt.before.modified_time_ns,
        "sha256": receipt.before.sha256,
        "size_bytes": receipt.before.size_bytes,
    }

    _finalize_projection(store, receipt.operation_id)
    undo_operation_id = executor.undo(receipt.operation_id)

    undo_events = store.list_events(undo_operation_id)
    assert [event.event_type for event in undo_events] == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
    ]
    assert all(event.parent_operation_id == receipt.operation_id for event in undo_events)


def test_apply_records_intent_before_creating_operation_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3")
    backup_root = tmp_path / "backups"
    store = ArtworkTransactionEventStore(
        create_session_factory(create_database(tmp_path / "events.sqlite3"))
    )
    real_mkdir = Path.mkdir
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source, store=store)

    def refuse_operation_directory(path: Path, *args: object, **kwargs: object) -> None:
        if path.parent == backup_root and len(path.name) == 32:
            raise OSError("injected first filesystem effect failure")
        real_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", refuse_operation_directory)
    with pytest.raises(ArtworkMutationError, match="failed before commit"):
        executor.apply(
            source=source,
            artwork=EmbeddedArtwork(_PNG, "image/png"),
            backup_directory=backup_root,
            provenance=provenance,
            authorization=authorization,
        )

    events = tuple(reversed(store.list_recent()))
    assert [event.event_type for event in events] == [
        "INTENT_RECORDED",
        "CLEANUP_INTENT",
        "ABORTED",
    ]
    assert not backup_root.exists()


def test_apply_rejects_symbolic_link_source_without_following_it(tmp_path: Path) -> None:
    real_source = _source_mp3(tmp_path / "music" / "real.mp3")
    linked_source = tmp_path / "music" / "linked.mp3"
    try:
        linked_source.symlink_to(real_source)
    except OSError as exc:  # pragma: no cover - Windows privilege-dependent
        pytest.skip(f"Symbolic links are unavailable: {exc}")
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, linked_source)

    with pytest.raises(ArtworkMutationError, match=r"reparse|symbolic"):
        executor.apply(
            source=linked_source,
            artwork=EmbeddedArtwork(_PNG, "image/png"),
            backup_directory=tmp_path / "backups",
            provenance=provenance,
            authorization=authorization,
        )

    assert ID3(real_source).getall("APIC")[0].data == b"old-art"


def test_undo_restores_exact_verified_original(tmp_path: Path) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3")
    original = source.read_bytes()
    executor, provenance, authorization, store = _authorized_executor(tmp_path, source)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    _finalize_projection(store, receipt.operation_id)

    executor.undo(receipt.operation_id)

    assert source.read_bytes() == original


def test_undo_retries_one_transient_windows_sharing_violation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3")
    original = source.read_bytes()
    executor, provenance, authorization, store = _authorized_executor(tmp_path, source)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    _finalize_projection(store, receipt.operation_id)
    real_replace = module.exact_files.replace
    calls = 0
    delays: list[float] = []

    def transient_replace(source_path: Path | str, target_path: Path | str, **proof) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise PermissionError("synthetic sharing violation")
        real_replace(source_path, target_path, **proof)

    monkeypatch.setattr(module.exact_files, "replace", transient_replace)
    monkeypatch.setattr(module, "time", clock_with_sleep(delays.append))

    executor.undo(receipt.operation_id)

    assert calls == 2
    assert delays == [0.05]
    assert source.read_bytes() == original


def test_undo_accepts_timestamp_only_normalization(tmp_path: Path) -> None:
    """Hash-identical replacement metadata must not block exact artwork recovery."""

    source = _source_mp3(tmp_path / "music" / "song.mp3")
    original = source.read_bytes()
    executor, provenance, authorization, store = _authorized_executor(tmp_path, source)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    _finalize_projection(store, receipt.operation_id)
    current = source.stat()
    os.utime(source, ns=(current.st_atime_ns, current.st_mtime_ns + 1_000_000_000))

    executor.undo(receipt.operation_id)

    assert source.read_bytes() == original


def test_undo_fails_closed_after_any_post_commit_source_drift(tmp_path: Path) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3")
    executor, provenance, authorization, store = _authorized_executor(tmp_path, source)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    _finalize_projection(store, receipt.operation_id)
    source.write_bytes(source.read_bytes() + b"later-edit")

    with pytest.raises(ArtworkMutationError, match="no longer matches"):
        executor.undo(receipt.operation_id)


def test_undo_commit_event_failure_restores_committed_bytes_and_records_rollback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "music" / "song.mp3")
    store = ArtworkTransactionEventStore(
        create_session_factory(create_database(tmp_path / "events.sqlite3"))
    )
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source, store=store)
    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    _finalize_projection(store, receipt.operation_id)
    committed = source.read_bytes()
    real_append = store.append

    def fail_undo_commit_event(**kwargs):  # type: ignore[no-untyped-def]
        if (
            kwargs.get("transaction_kind") == "artwork_undo"
            and kwargs.get("event_type") == "FILESYSTEM_COMMITTED"
        ):
            raise ValueError("injected durable Undo commit failure")
        return real_append(**kwargs)

    monkeypatch.setattr(store, "append", fail_undo_commit_event)

    with pytest.raises(ArtworkMutationError, match="undo transaction failed"):
        executor.undo(receipt.operation_id)

    assert source.read_bytes() == committed
    assert store.list_recent(limit=1)[0].event_type == "ROLLED_BACK"
    assert store.latest_undoable_apply() is not None


def _source_mp3(path: Path) -> Path:
    path.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Preserved title"]))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="old", data=b"old-art"))
    tags.save(path, v2_version=3)
    path.write_bytes(path.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    return path


def _finalize_projection(store: ArtworkTransactionEventStore, operation_id: str) -> None:
    latest = store.list_events(operation_id)[-1]
    for event_type in ("PROJECTION_INTENT", "PROJECTION_UPDATED", "COMMITTED"):
        latest = store.append(
            operation_id=operation_id,
            parent_operation_id=latest.parent_operation_id,
            transaction_kind=latest.transaction_kind,
            event_type=event_type,
            payload=latest.payload,
            occurred_at=datetime.now(UTC),
        )


def _authorized_executor(
    tmp_path: Path,
    source: Path,
    *,
    store: ArtworkTransactionEventStore | None = None,
    provenance: ArtworkProvenance | None = None,
) -> tuple[
    ArtworkMutationExecutor,
    ArtworkProvenance,
    ArtworkMutationAuthorization,
    ArtworkTransactionEventStore,
]:
    resolved = Path(os.path.abspath(source))
    context_id = provenance.context_id if provenance is not None else "review-candidate-1"
    if provenance is None:
        provenance = ArtworkProvenance(
            provider_key="itunes",
            provider_name="Apple iTunes",
            candidate_id="artwork-1",
            context_id=context_id,
            expected_url="https://is1-ssl.mzstatic.com/image/a.jpg",
            final_url="https://is1-ssl.mzstatic.com/image/a.jpg",
            payload_sha256=hashlib.sha256(_PNG).hexdigest(),
        )
    event_store = store or ArtworkTransactionEventStore(
        create_session_factory(create_database(tmp_path / "events.sqlite3"))
    )
    decision_id = str(uuid5(NAMESPACE_URL, f"review:{resolved}:{context_id}"))
    with event_store._session_factory.begin() as session:
        existing = session.scalar(
            select(ReviewDecisionModel).where(ReviewDecisionModel.id == decision_id)
        )
        if existing is None:
            session.add(
                ReviewDecisionModel(
                    id=decision_id,
                    batch_id=str(uuid5(NAMESPACE_URL, f"batch:{resolved}:{context_id}")),
                    inventory_record_id=1,
                    candidate_id=context_id,
                    path=str(resolved),
                    decision="approved",
                    reason=None,
                    provider="test",
                    provider_recording_id="recording-1",
                    provider_release_id="release-1",
                    proposed_title="Preserved title",
                    proposed_artist="Test Artist",
                    proposed_album="Test Album",
                    confidence_score=1.0,
                    decided_at=datetime.now(UTC),
                )
            )
    authorization = ArtworkMutationAuthorization(decision_id, context_id, True)
    with event_store._session_factory.begin() as session:
        ArtworkExecutionSnapshotRepository(session).bind(
            source=resolved,
            provenance=provenance,
            authorization=authorization,
        )
    return ArtworkMutationExecutor(event_store=event_store), provenance, authorization, event_store
