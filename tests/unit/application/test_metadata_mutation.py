"""Transactional managed-ID3 and standardized-path mutation tests."""

import os
import shutil
import subprocess
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TPE2, TRCK, TXXX
from tests.retry_clock import clock_with_sleep

import beatneat.application.metadata_mutation as mutation_module
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    build_collision_safe_mutation_manifest,
)
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    MutationAuthorization,
    SourceIdentity,
    build_mutation_manifest,
)
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.media import inspect_media, media_audio_payload_digest
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.domain.musical_tag_values import MusicalTagValues


def test_capture_source_identity_explains_stale_review_path(tmp_path: Path) -> None:
    with pytest.raises(MetadataMutationError, match=r"no longer available.*Rescan the Library"):
        mutation_module.capture_source_identity(tmp_path / "moved-after-review.mp3")


def test_capture_source_identity_rejects_non_file_with_precise_reason(tmp_path: Path) -> None:
    with pytest.raises(MetadataMutationError, match="not a regular file"):
        mutation_module.capture_source_identity(tmp_path)


def test_apply_rejects_mislabeled_aac_and_closes_transaction_without_promotion(
    tmp_path: Path,
) -> None:
    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "mislabeled.mp3"
    source.write_bytes(b"\xff\xf1\x50\x80\x00\x1f\xfc" + b"synthetic-aac" * 64)
    original = source.read_bytes()
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("decision-mislabeled-aac"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("mislabeled.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, manifest)

    with pytest.raises(MetadataMutationError, match="not a verified MPEG Layer III stream"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest,
            authorization=MutationAuthorization(
                manifest.manifest_id,
                True,
                False,
                "candidate-1",
            ),
        )

    assert source.read_bytes() == original
    assert not manifest.staging_path.exists()
    assert manifest.backup_path.read_bytes() == original
    operation_id = store.list_recent(limit=1)[0].operation_id
    assert [event.event_type for event in store.load_transaction(operation_id)] == [
        "INTENT_RECORDED",
        "RECOVERY_INTENT",
        "RECOVERED_NOT_PROMOTED",
    ]


def test_keep_current_promotion_retries_one_transient_windows_sharing_violation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "song.mp3"
    staged = tmp_path / ".song.stage.mp3"
    source.write_bytes(b"before")
    staged.write_bytes(b"after")
    before = mutation_module._identity(source)
    after = mutation_module._identity(staged)
    real_replace = mutation_module.exact_files.replace
    calls = 0
    delays: list[float] = []

    def transient_replace(source_path: Path | str, target_path: Path | str, **proof) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise PermissionError("synthetic sharing violation")
        real_replace(source_path, target_path, **proof)

    monkeypatch.setattr(mutation_module.exact_files, "replace", transient_replace)
    monkeypatch.setattr(mutation_module, "time", clock_with_sleep(delays.append))

    mutation_module._replace_current_path_with_retry(
        staged=staged,
        target=source,
        expected_source=before,
        expected_staged=after,
    )

    assert calls == 2
    assert delays == [0.05]
    assert source.read_bytes() == b"after"
    assert not staged.exists()


def test_keep_current_apply_and_restart_safe_undo_preserve_unmanaged_frames(
    tmp_path: Path,
) -> None:
    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    original = source.read_bytes()
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("decision-1"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, manifest)

    receipt = MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )
    _complete_projection(store, receipt.operation_id)

    assert receipt.source_path == source.resolve()
    assert receipt.target_path == source.resolve()
    assert source.read_bytes() != original
    tags = ID3(source)
    assert str(tags["TIT2"]) == "New Title"
    assert str(tags["TPE1"]) == "New Artist"
    assert str(tags["TXXX:KEEP-ME"]) == "preserved"
    assert len(tags.getall("APIC")) == 1
    assert [event.event_type for event in store.load_transaction(receipt.operation_id)] == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
        "COMMITTED",
    ]

    restarted = MetadataMutationExecutor(event_store=store)
    recovered_receipt = restarted.latest_undoable_receipt()
    assert recovered_receipt == receipt
    undo_receipt = restarted.undo(recovered_receipt)
    _complete_projection(store, undo_receipt.operation_id)
    assert source.read_bytes() == original
    assert restarted.latest_undoable_receipt() is None


def test_musical_tags_apply_and_restart_undo_use_the_exact_execution_snapshot(
    tmp_path: Path,
) -> None:
    library = tmp_path / "library"
    library.mkdir()
    source = library / "clip.mp3"
    _write_source(source)
    original = source.read_bytes()
    original_tags = ID3(source)
    original_audio = media_audio_payload_digest(source)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    store = FileTransactionEventStore(session_factory)
    values = ManagedID3Values(
        title="Synthetic journal title",
        artist="Synthetic journal artist",
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
        musical_tags=MusicalTagValues(bpm=128, initial_key="F#m"),
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("synthetic-musical-tags"),
        source=_identity(source),
        managed_values=values,
        library_root=library,
        target_relative_path=PureWindowsPath(source.name),
        backup_root=tmp_path / "recovery",
    )
    _approve_manifest(store, manifest, bind_snapshot=False)
    authority = MutationAuthorization(manifest.manifest_id, True, False, "candidate-1")
    executor = MetadataMutationExecutor(event_store=store)

    with pytest.raises(MetadataMutationError, match="immutable Review execution snapshot"):
        executor.apply(manifest=manifest, authorization=authority)
    assert source.read_bytes() == original
    assert not manifest.staging_path.exists()

    with session_factory.begin() as session:
        ReviewExecutionSnapshotRepository(session).bind(manifest, authority)
    receipt = executor.apply(manifest=manifest, authorization=authority)
    _complete_projection(store, receipt.operation_id)
    written = ID3(source)
    assert str(written["TBPM"]) == "128"
    assert str(written["TKEY"]) == "F#m"
    assert {name: frame for name, frame in written.items() if name not in {"TBPM", "TKEY"}} == dict(
        original_tags
    )
    assert media_audio_payload_digest(source) == original_audio
    assert receipt.backup_path.read_bytes() == original

    restarted = MetadataMutationExecutor(event_store=store)
    recovered = restarted.latest_undoable_receipt()
    assert recovered == receipt
    undone = restarted.undo(receipt)
    _complete_projection(store, undone.operation_id)
    assert source.read_bytes() == original


def test_apply_keeps_shared_images_only_in_the_saved_intake_folders(tmp_path: Path) -> None:
    library = tmp_path / "Library"
    intake = library / "Incoming"
    source = intake / "Album" / "Old Title.mp3"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"synthetic source")
    cover = source.with_name("Folder.jpg")
    cover.write_bytes(b"synthetic cover")

    def preview(roots: tuple[str, ...]):
        return build_collision_safe_mutation_manifest(
            decision_id=_decision_id("manual-lane-companions"),
            source=_identity(source),
            managed_values=_managed_values(),
            library_root=library,
            target_relative_path=PureWindowsPath("Sorted/New Title.mp3"),
            backup_root=tmp_path / "backups",
            carry_companions=True,
            allow_folder_companions=True,
            intake_folders=roots,
        ).manifest

    protected = preview((str(intake),))
    assert protected.target_path == source
    assert not protected.requires_source_removal
    assert not protected.companions
    # Another saved folder, or none (no folder name holds anything back).
    assert preview((str(library / "Other"),)).companions[0].source.path == cover
    assert preview(()).companions[0].source.path == cover
    assert cover.read_bytes() == b"synthetic cover"


def test_hybrid_wavpack_apply_keeps_the_correction_pair_through_undo(tmp_path: Path) -> None:
    library = tmp_path / "library"
    library.mkdir()
    fixture_dir = Path(__file__).parents[1] / "audio" / "fixtures"
    source = library / "tone.wv"
    correction = source.with_suffix(".wvc")
    shutil.copyfile(fixture_dir / "tone-hybrid.wv", source)
    shutil.copyfile(fixture_dir / "tone-hybrid.wvc", correction)
    lyrics = source.with_suffix(".lrc")
    lyrics.write_text("[00:00.00] Synthetic lyrics", encoding="utf-8")
    original = source.read_bytes()
    original_correction = correction.read_bytes(), correction.stat().st_mtime_ns
    digest = media_audio_payload_digest(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    planned = build_collision_safe_mutation_manifest(
        decision_id=_decision_id("hybrid-wavpack"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library,
        target_relative_path=PureWindowsPath("New Title.wv"),
        backup_root=tmp_path / "backups",
        carry_companions=True,
        intake_folders=(),
    )
    manifest = planned.manifest
    assert manifest.target_path == source
    assert planned.path_change_hold is not None and "correction file" in planned.path_change_hold
    _approve_manifest(store, manifest)
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )
    _complete_projection(store, receipt.operation_id)
    assert inspect_media(source).metadata.title == "New Title"
    assert media_audio_payload_digest(source) == digest
    assert receipt.backup_path.read_bytes() == original
    assert (correction.read_bytes(), correction.stat().st_mtime_ns) == original_correction
    assert set(library.iterdir()) == {source, correction, lyrics}

    undo = executor.undo(receipt)
    _complete_projection(store, undo.operation_id)
    assert source.read_bytes() == original
    assert (correction.read_bytes(), correction.stat().st_mtime_ns) == original_correction
    assert set(library.iterdir()) == {source, correction, lyrics}


def test_wavpack_move_refuses_correction_file_created_during_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is needed to encode the synthetic WavPack signal")
    library = tmp_path / "library"
    library.mkdir()
    source = library / "tone.wv"
    subprocess.run(
        [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.1", str(source)],
        check=True,
        capture_output=True,
        timeout=20,
    )
    original = source.read_bytes()
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("late-correction"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library,
        target_relative_path=PureWindowsPath("New Title.wv"),
        backup_root=tmp_path / "backups",
    )
    _approve_manifest(store, manifest)
    correction = manifest.target_path.with_suffix(".wvc")
    correction_data = b"Concurrent correction file"
    original_stage = mutation_module.stage_id3_copy

    def stage_with_new_correction(*args, **kwargs):  # type: ignore[no-untyped-def]
        result = original_stage(*args, **kwargs)
        correction.write_bytes(correction_data)
        return result

    monkeypatch.setattr(mutation_module, "stage_id3_copy", stage_with_new_correction)
    with pytest.raises(MetadataMutationError, match="correction file"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest,
            authorization=MutationAuthorization(manifest.manifest_id, True, True, "candidate-1"),
        )
    assert source.read_bytes() == original
    assert correction.read_bytes() == correction_data
    assert not manifest.target_path.exists()
    assert not manifest.staging_path.exists()


def test_apply_reuses_only_an_exact_verified_backup_from_a_prior_safe_failure(
    tmp_path: Path,
) -> None:
    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("retry-with-verified-backup"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    _approve_manifest(store, manifest)
    manifest.backup_path.parent.mkdir(parents=True)
    manifest.backup_path.write_bytes(source.read_bytes())

    receipt = MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )

    assert receipt.backup_path == manifest.backup_path
    assert mutation_module._same_content(
        mutation_module._identity(receipt.backup_path), manifest.source
    )
    assert str(ID3(source)["TIT2"]) == "New Title"


def test_apply_refuses_ambiguous_existing_backup_contents(tmp_path: Path) -> None:
    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("retry-with-ambiguous-backup"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    _approve_manifest(store, manifest)
    manifest.backup_path.parent.mkdir(parents=True)
    (manifest.backup_path.parent / "unexpected.bin").write_bytes(b"ambiguous")

    with pytest.raises(MetadataMutationError, match="existing backup slot contains unexpected"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest,
            authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
        )


def test_apply_preserves_actionable_staged_id3_failure_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("actionable-id3-failure"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    _approve_manifest(store, manifest)

    def fail_staging(*_args: object, **_kwargs: object) -> None:
        raise ID3WriteError("Unknown legacy ID3 frames cannot be converted without data loss.")

    monkeypatch.setattr(mutation_module, "stage_id3_copy", fail_staging)

    with pytest.raises(
        MetadataMutationError,
        match="Unknown legacy ID3 frames cannot be converted without data loss",
    ):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest,
            authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
        )


def test_apply_can_retry_after_compensated_staging_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("retry-after-staging-failure"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    _approve_manifest(store, manifest)
    authorization = MutationAuthorization(manifest.manifest_id, True, False, "candidate-1")
    real_stage = mutation_module.stage_id3_copy

    def fail_once(*_args: object, **_kwargs: object) -> None:
        raise ID3WriteError("synthetic first-attempt staging failure")

    monkeypatch.setattr(mutation_module, "stage_id3_copy", fail_once)
    executor = MetadataMutationExecutor(event_store=store)
    with pytest.raises(MetadataMutationError, match="first-attempt staging failure"):
        executor.apply(manifest=manifest, authorization=authorization)

    assert store.list_recent(limit=1)[0].event_type == "RECOVERED_NOT_PROMOTED"
    assert manifest.backup_path.is_file()

    monkeypatch.setattr(mutation_module, "stage_id3_copy", real_stage)
    receipt = executor.apply(manifest=manifest, authorization=authorization)

    assert receipt.target_path.is_file()
    assert str(ID3(receipt.target_path)["TIT2"]) == "New Title"


def test_apply_reuses_committed_write_and_allows_projection_to_resume(tmp_path: Path) -> None:
    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    store = FileTransactionEventStore(session_factory)
    manifest = build_mutation_manifest(
        decision_id=_decision_id("resume-committed-write"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    _approve_manifest(store, manifest)
    authorization = MutationAuthorization(manifest.manifest_id, True, False, "candidate-1")
    executor = MetadataMutationExecutor(event_store=store)

    first = executor.apply(manifest=manifest, authorization=authorization)
    resumed = executor.apply(manifest=manifest, authorization=authorization)

    assert resumed.operation_id == first.operation_id
    assert store.load_transaction(first.operation_id)[-1].event_type == "FILESYSTEM_COMMITTED"
    _complete_projection(store, first.operation_id)
    reused = executor.apply(manifest=manifest, authorization=authorization)
    assert reused.operation_id == first.operation_id


def test_apply_requires_fresh_approval_when_consumed_decision_changes_values(
    tmp_path: Path,
) -> None:
    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("consumed-different-values"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    _approve_manifest(store, manifest)
    executor = MetadataMutationExecutor(event_store=store)
    executor.apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )
    changed = build_mutation_manifest(
        decision_id=manifest.decision_id,
        source=_identity(source),
        managed_values=replace(_managed_values(), title="A different title"),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )

    with pytest.raises(MetadataMutationError, match="different committed Apply"):
        executor.apply(
            manifest=changed,
            authorization=MutationAuthorization(changed.manifest_id, True, False, "candidate-1"),
        )


def test_latest_undo_shortcut_ignores_commit_superseded_by_later_file_change(
    tmp_path: Path,
) -> None:
    """A stale convenience Undo must not block a later independent Apply workflow."""

    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("superseded-undo"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, manifest)
    receipt = MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )
    _complete_projection(store, receipt.operation_id)

    source.write_bytes(source.read_bytes() + b"later-independent-transaction")

    assert MetadataMutationExecutor(event_store=store).latest_undoable_receipt() is None


def test_restart_safe_receipt_accepts_timestamp_only_normalization(tmp_path: Path) -> None:
    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("timestamp-normalized-undo"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    _approve_manifest(store, manifest)
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )
    _complete_projection(store, receipt.operation_id)

    current = source.stat()
    os.utime(source, ns=(current.st_atime_ns, current.st_mtime_ns + 1_000_000_000))

    assert executor.latest_undoable_receipt() is not None


def test_undo_accepts_timestamp_only_normalization(tmp_path: Path) -> None:
    """A hash-identical SMB timestamp change must not strand an exact backup."""

    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    original = source.read_bytes()
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("timestamp-normalized-exact-undo"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    _approve_manifest(store, manifest)
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )
    _complete_projection(store, receipt.operation_id)
    current = source.stat()
    os.utime(source, ns=(current.st_atime_ns, current.st_mtime_ns + 1_000_000_000))

    executor.undo(receipt)

    assert source.read_bytes() == original


def test_one_approval_can_bind_multiple_immutable_pre_execution_snapshots(
    tmp_path: Path,
) -> None:
    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    first = build_mutation_manifest(
        decision_id=_decision_id("retryable-snapshot"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    second = build_mutation_manifest(
        decision_id=first.decision_id,
        source=first.source,
        managed_values=first.managed_values,
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("renamed.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    first_authorization = MutationAuthorization(first.manifest_id, True, False, "candidate-1")
    second_authorization = MutationAuthorization(second.manifest_id, True, True, "candidate-1")
    _approve_manifest(store, first)

    with store._session_factory.begin() as session:
        repository = ReviewExecutionSnapshotRepository(session)
        repository.bind(second, second_authorization)
        repository.require_exact(first, first_authorization)
        repository.require_exact(second, second_authorization)


def test_undo_rejects_receipt_that_differs_from_durable_parent_evidence(
    tmp_path: Path,
) -> None:
    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("decision-forged-receipt"),
        source=mutation_module.capture_source_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "backups").resolve(),
    )
    _approve_manifest(store, manifest)
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest,
        authorization=MutationAuthorization(
            manifest_id=manifest.manifest_id,
            apply_authorized=True,
            source_removal_authorized=False,
            review_candidate_id="candidate-1",
        ),
    )
    _complete_projection(store, receipt.operation_id)
    forged = replace(
        receipt,
        before=replace(receipt.before, sha256_hex="0" * 64),
    )

    with pytest.raises(MetadataMutationError, match="durable committed Apply evidence"):
        executor.undo(forged)

    assert store.list_recent(limit=1)[0].event_type == "COMMITTED"


def test_standardized_move_requires_authorization_refuses_collision_and_is_undoable(
    tmp_path: Path,
) -> None:
    library_root = tmp_path / "library"
    source = library_root / "incoming" / "source.mp3"
    source.parent.mkdir(parents=True)
    _write_source(source)
    original = source.read_bytes()
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )

    unauthorized = build_mutation_manifest(
        decision_id=_decision_id("decision-2"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("New Artist/New Album/01-02 - New Title.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    with pytest.raises(MetadataMutationError, match="source-removal authorization"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=unauthorized,
            authorization=MutationAuthorization(
                unauthorized.manifest_id, True, False, "candidate-1"
            ),
        )

    authorized = build_mutation_manifest(
        decision_id=_decision_id("decision-3"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("New Artist/New Album/01-02 - New Title.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, authorized)
    target = library_root / "New Artist" / "New Album" / "01-02 - New Title.mp3"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"collision")
    with pytest.raises(MetadataMutationError, match="already exists"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=authorized,
            authorization=MutationAuthorization(authorized.manifest_id, True, True, "candidate-1"),
        )
    target.unlink()

    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=authorized,
        authorization=MutationAuthorization(authorized.manifest_id, True, True, "candidate-1"),
    )
    _complete_projection(store, receipt.operation_id)

    assert not source.exists()
    assert target.is_file()
    assert str(ID3(target)["TIT2"]) == "New Title"
    assert [event.event_type for event in store.load_transaction(receipt.operation_id)] == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "TARGET_PROMOTED",
        "SOURCE_REMOVAL_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
        "COMMITTED",
    ]
    undo_receipt = executor.undo(receipt)
    _complete_projection(store, undo_receipt.operation_id)
    assert source.read_bytes() == original
    assert not target.exists()


def test_renamed_apply_accepts_destination_timestamp_normalization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SMB servers may normalize mtime after publishing byte-identical staged content."""

    library_root = tmp_path / "library"
    source = library_root / "source.mp3"
    library_root.mkdir()
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("rename-normalized-mtime"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("renamed.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, manifest)
    real_promote = mutation_module._promote_without_replace

    def promote_with_normalized_timestamp(staged, target: Path) -> None:
        real_promote(staged, target)
        current = target.stat().st_mtime_ns
        os.utime(target, ns=(target.stat().st_atime_ns, current + 1_000_000_000))

    monkeypatch.setattr(
        mutation_module, "_promote_without_replace", promote_with_normalized_timestamp
    )
    receipt = MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, True, "candidate-1"),
    )

    assert receipt.target_path.name == "renamed.mp3"
    assert receipt.target_path.is_file()
    assert not source.exists()
    assert receipt.after.sha256_hex == _identity(receipt.target_path).sha256_hex


def test_undo_commit_failure_restores_exact_pre_undo_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    library_root = tmp_path / "library"
    source = library_root / "source.mp3"
    source.parent.mkdir(parents=True)
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("decision-undo-compensation"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, manifest)
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )
    _complete_projection(store, receipt.operation_id)
    applied = source.read_bytes()
    real_append = store.append

    def fail_undo_commit(**kwargs):  # type: ignore[no-untyped-def]
        if (
            kwargs["transaction_kind"] == "file_undo"
            and kwargs["event_type"] == "FILESYSTEM_COMMITTED"
        ):
            raise RuntimeError("injected Undo commit failure")
        return real_append(**kwargs)

    monkeypatch.setattr(store, "append", fail_undo_commit)
    with pytest.raises(MetadataMutationError, match="Undo failed safely"):
        executor.undo(receipt)

    assert source.read_bytes() == applied
    assert executor.latest_undoable_receipt() == receipt
    latest = store.list_recent(limit=1)[0]
    assert latest.transaction_kind == "file_undo"
    assert latest.event_type == "RECOVERED_NOT_PROMOTED"
    assert [event.event_type for event in store.load_transaction(latest.operation_id)][-2:] == [
        "RECOVERY_INTENT",
        "RECOVERED_NOT_PROMOTED",
    ]


def test_move_apply_commit_failure_restores_removed_source_and_removes_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    library_root = tmp_path / "library"
    source = library_root / "incoming" / "source.mp3"
    source.parent.mkdir(parents=True)
    _write_source(source)
    original = source.read_bytes()
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("decision-apply-compensation"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("Artist/Album/01 - Title.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, manifest)
    real_append = store.append

    def fail_apply_commit(**kwargs):  # type: ignore[no-untyped-def]
        if (
            kwargs["transaction_kind"] == "file_apply"
            and kwargs["event_type"] == "FILESYSTEM_COMMITTED"
        ):
            raise RuntimeError("injected Apply commit failure")
        return real_append(**kwargs)

    monkeypatch.setattr(store, "append", fail_apply_commit)

    with pytest.raises(MetadataMutationError, match="Apply failed safely"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest,
            authorization=MutationAuthorization(manifest.manifest_id, True, True, "candidate-1"),
        )

    assert source.read_bytes() == original
    assert not manifest.target_path.exists()
    assert store.list_recent(limit=1)[0].event_type == "RECOVERED_NOT_PROMOTED"


def test_atomic_move_promotion_never_overwrites_a_racing_destination(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    library_root = tmp_path / "library"
    source = library_root / "incoming" / "source.mp3"
    source.parent.mkdir(parents=True)
    _write_source(source)
    original = source.read_bytes()
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("decision-atomic-race"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("Artist/Album/01 - Title.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, manifest)
    concurrent_bytes = b"concurrent destination"
    real_link = mutation_module.os.link

    def race_link(staged: Path, target: Path) -> None:
        target.write_bytes(concurrent_bytes)
        real_link(staged, target)

    monkeypatch.setattr(mutation_module.os, "link", race_link)
    with pytest.raises(MetadataMutationError, match="appeared before atomic promotion"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest,
            authorization=MutationAuthorization(manifest.manifest_id, True, True, "candidate-1"),
        )

    assert source.read_bytes() == original
    assert manifest.target_path.read_bytes() == concurrent_bytes
    assert store.list_recent(limit=1)[0].event_type == "RECOVERED_NOT_PROMOTED"


def test_promotion_keeps_published_target_when_staging_link_cleanup_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    staged = tmp_path / "staged.mp3"
    target = tmp_path / "target.mp3"
    staged.write_bytes(b"approved staged bytes")
    real_unlink = Path.unlink

    def fail_staging_unlink(path: Path, *args: object, **kwargs: object) -> None:
        if path == staged:
            raise PermissionError("synthetic staging-link cleanup failure")
        real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_staging_unlink)

    def refuse_disposition(_fd: int) -> None:
        raise PermissionError("synthetic staging-link cleanup failure")

    monkeypatch.setattr(
        mutation_module.exact_files.safety, "_mark_descriptor_for_deletion", refuse_disposition
    )
    with mutation_module.exact_files.hold(staged, move=True) as checked:
        mutation_module._promote_without_replace(checked, target)

    assert target.read_bytes() == b"approved staged bytes"
    assert staged.read_bytes() == b"approved staged bytes"


def test_apply_rejects_approved_decision_without_exact_execution_snapshot(
    tmp_path: Path,
) -> None:
    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    backup_root = (tmp_path / "backups").resolve()
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("decision-without-snapshot"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=backup_root,
    )
    _approve_manifest(store, manifest, bind_snapshot=False)

    with pytest.raises(MetadataMutationError, match="execution snapshot"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest,
            authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
        )

    assert store.list_recent() == ()
    assert not backup_root.exists()


@pytest.mark.skipif(os.name != "nt", reason="Open-handle replacement semantics are Windows-only.")
def test_apply_keeps_one_source_handle_across_authority_backup_and_staging(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    library_root = tmp_path / "library"
    source = library_root / "source.mp3"
    _write_source(source)
    original = source.read_bytes()
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("decision-stable-source-handle"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, manifest)
    real_require = store.require_apply_authority
    concurrent = b"unrelated concurrent source replacement"

    def replace_after_authority(payload: dict[str, object]) -> None:
        replacement = source.with_suffix(".replacement")
        replacement.write_bytes(concurrent)
        real_require(payload)
        replacement.replace(source)

    monkeypatch.setattr(store, "require_apply_authority", replace_after_authority)

    with pytest.raises(MetadataMutationError):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest,
            authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
        )

    assert source.read_bytes() == original
    assert source.with_suffix(".replacement").read_bytes() == concurrent
    assert not manifest.backup_path.exists()
    assert store.list_recent() == ()


def test_apply_backup_verification_failure_uses_durable_intent_payload(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    library_root = tmp_path / "library"
    source = library_root / "source.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("decision-backup-verification"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, manifest)
    real_same_content = mutation_module._same_content

    def fail_backup_verification(observed: SourceIdentity, expected: SourceIdentity) -> bool:
        if observed.path == manifest.backup_path:
            return False
        return real_same_content(observed, expected)

    monkeypatch.setattr(mutation_module, "_same_content", fail_backup_verification)

    with pytest.raises(MetadataMutationError, match="backup failed verification"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest,
            authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
        )

    assert [event.event_type for event in store.list_recent(limit=3)] == [
        "RECOVERED_NOT_PROMOTED",
        "RECOVERY_INTENT",
        "INTENT_RECORDED",
    ]


@pytest.mark.parametrize("appearance", ["before_execution", "remove_source"])
def test_apply_with_a_frozen_manifest_preserves_late_companions(
    tmp_path: Path, appearance: str
) -> None:
    root = tmp_path / "library"
    root.mkdir()
    source = root / "source.mp3"
    _write_source(source)
    original = source.read_bytes()
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("decision-late-companion"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=root,
        target_relative_path=PureWindowsPath("moved", "changed.mp3"),
        backup_root=tmp_path / "backup",
    )
    _approve_manifest(store, manifest)
    companion = source.with_suffix(".lrc")
    if appearance == "before_execution":
        companion.write_bytes(b"late companion")

    def add_companion(step: str) -> None:
        if step == appearance:
            companion.write_bytes(b"late companion")

    with pytest.raises(MetadataMutationError, match="has companion files: use Rename"):
        MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest,
            authorization=MutationAuthorization(manifest.manifest_id, True, True, "candidate-1"),
            on_step=add_companion,
        )
    assert source.read_bytes() == original
    assert companion.read_bytes() == b"late companion"
    assert not manifest.target_path.exists()


def test_apply_reports_its_steps_and_a_failing_listener_changes_nothing(
    tmp_path: Path,
) -> None:
    """0.8.20: ``on_step`` hears each step of the verified write as it starts (Review's
    progress line shows them); an error the listener raises never reaches the transaction."""

    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "source.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("decision-steps"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("source.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, manifest)
    steps: list[str] = []

    def listener(step: str) -> None:
        steps.append(step)
        raise RuntimeError("a progress line that broke")

    receipt = MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
        on_step=listener,
    )

    assert steps == [
        "record_intent",
        "create_verified_backup",
        "create_target_folder",
        "write_staged_copy",
        "verify_staged_copy",
        "record_prepared",
        "promote_staged_copy",
        "verify_promoted_copy",
        "record_completion",
    ]
    assert str(ID3(source)["TIT2"]) == "New Title"
    assert receipt.backup_path.is_file()
    assert store.load_transaction(receipt.operation_id)[-1].event_type == "FILESYSTEM_COMMITTED"


def _managed_values() -> ManagedID3Values:
    return ManagedID3Values(
        title="New Title",
        artist="New Artist",
        album_artist="New Artist",
        album="New Album",
        track_number=2,
        track_total=10,
        disc_number=1,
        disc_total=1,
        date="2026",
        genre="Rock",
    )


def _decision_id(label: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"mp3-cleaner-test:{label}"))


def _approve_manifest(
    store: FileTransactionEventStore,
    manifest,  # type: ignore[no-untyped-def]
    *,
    bind_snapshot: bool = True,
) -> None:
    with store._session_factory.begin() as session:
        session.add(
            ReviewDecisionModel(
                id=manifest.decision_id,
                batch_id=_decision_id(f"batch:{manifest.decision_id}"),
                inventory_record_id=1,
                candidate_id="candidate-1",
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
                decided_at=datetime(2026, 7, 31, tzinfo=UTC),
            )
        )
        session.flush()
        if bind_snapshot:
            ReviewExecutionSnapshotRepository(session).bind(
                manifest,
                MutationAuthorization(
                    manifest.manifest_id,
                    True,
                    manifest.requires_source_removal,
                    "candidate-1",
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


def _identity(path: Path) -> SourceIdentity:
    stat = path.stat()
    import hashlib

    return SourceIdentity(
        path=path.resolve(),
        size_bytes=stat.st_size,
        modified_time_ns=stat.st_mtime_ns,
        sha256_hex=hashlib.sha256(path.read_bytes()).hexdigest(),
    )


def _write_source(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfb\x90\x64" + b"audio-payload")
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old Title"]))
    tags.add(TPE1(encoding=3, text=["Old Artist"]))
    tags.add(TPE2(encoding=3, text=["Old Artist"]))
    tags.add(TALB(encoding=3, text=["Old Album"]))
    tags.add(TRCK(encoding=3, text=["1/10"]))
    tags.add(TXXX(encoding=3, desc="KEEP-ME", text=["preserved"]))
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="cover", data=b"art"))
    tags.save(path)


@pytest.mark.skipif(
    os.name != "nt",
    reason="A case-only rename is the same file only where paths compare without case (Windows).",
)
def test_case_only_standardized_name_commits_then_renames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.7.13: the case-only rename runs after FILESYSTEM_COMMITTED and never changes the payload.

    An SMB share keeps the existing entry's letter case when a file is replaced (local NTFS takes
    the new name's case), which is what reached the case-only rename in production.
    """

    original_replace = mutation_module._replace_current_path_with_retry

    def replace_keeping_old_case(**kwargs: object) -> None:
        target = kwargs["target"]
        assert isinstance(target, Path)
        before = [
            entry
            for entry in os.listdir(target.parent)
            if entry.casefold() == target.name.casefold()
        ]
        original_replace(**kwargs)  # type: ignore[arg-type]
        if before and before[0] != target.name:
            os.rename(target, target.parent / (before[0] + ".tmp"))
            os.rename(target.parent / (before[0] + ".tmp"), target.parent / before[0])

    monkeypatch.setattr(
        mutation_module, "_replace_current_path_with_retry", replace_keeping_old_case
    )
    library_root = tmp_path / "library"
    library_root.mkdir()
    source = library_root / "Song - In Da Club.mp3"
    _write_source(source)
    store = FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    manifest = build_mutation_manifest(
        decision_id=_decision_id("decision-case"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("Song - In da Club.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, manifest)

    receipt = MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, False, "candidate-1"),
    )
    _complete_projection(store, receipt.operation_id)

    assert os.listdir(library_root) == ["Song - In da Club.mp3"]
    assert [event.event_type for event in store.load_transaction(receipt.operation_id)][:4] == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
    ]
