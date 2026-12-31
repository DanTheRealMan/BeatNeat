"""Read-only media refresh evidence from exact, durable operation IDs."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from typing import Any, cast

import pytest
from sqlalchemy import event
from tests.unit.application.test_artwork_mutation import _PNG, _authorized_executor, _source_mp3
from tests.unit.application.test_bulk_metadata_mutation import _authorize, _setup_plan
from tests.unit.application.test_filename_rename import _seed_track
from tests.unit.application.test_metadata_mutation import (
    _approve_manifest,
    _complete_projection,
    _decision_id,
    _identity,
    _managed_values,
    _write_source,
)

from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
from beatneat.application.filename_rename import FilenameRenameService
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.mutation_plan import MutationAuthorization, build_mutation_manifest
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.audio_leveling_repository import AudioLevelingStore
from beatneat.db.audio_repair_repository import AudioRepairRepository
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEventStore,
    DuplicateRecoveryKind,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore
from beatneat.db.media_repair_journal import AUDIO_REPAIR_SPEC
from beatneat.db.media_server_receipts import (
    active_format_changes,
    media_changes_for_operation,
    media_fields_set_for_operation,
)
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal

ENTRY = "a" * 32
RUN = "b" * 32


def _live_formats(database: SessionFactory) -> set[str]:
    with database() as session:
        cutoff = datetime.now(UTC) - timedelta(days=7)
        return {path for path, _ in active_format_changes(session, cutoff)}


@pytest.fixture
def database(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        yield create_session_factory(engine)
    finally:
        engine.dispose()


@contextmanager
def _indexed_receipt_reads(database: SessionFactory, journal: str, index: str) -> Iterator[None]:
    """Check the actual reads, including the child lookups in a bulk receipt."""
    queries: list[tuple[str, Any]] = []

    def capture(
        _connection: Any, _cursor: Any, sql: str, parameters: Any, _context: Any, _many: bool
    ) -> None:
        if sql.lstrip().upper().startswith("SELECT") and re.search(rf"\b{journal}\b", sql):
            queries.append((sql, parameters))

    engine = database.kw["bind"]
    event.listen(engine, "before_cursor_execute", capture)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    steps: list[str] = []
    with engine.connect() as connection:
        for sql, parameters in queries:
            plan = connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, parameters)
            details = [str(row[3]) for row in plan]
            assert not any(step.startswith("SCAN ") for step in details), (sql, details)
            steps.extend(details)
    assert any("SEARCH " in step and index in step for step in steps), steps


def _conversion(
    database: SessionFactory,
    source: Path,
    target: Path,
    recovery_root: Path,
    *,
    retire_source: bool,
    commit: bool = True,
    operation_id: str = ENTRY,
    write_kind: str | None = None,
) -> RepairJournal:
    journal = RepairJournal(database, FORMAT_CONVERSION_SPEC)
    original = {"size": 16, "sha256": "c" * 64}
    result = {"size": 12, "sha256": "d" * 64}
    journal.append(
        NewJournalEvent(
            operation_id,
            "STARTED",
            RUN,
            str(source),
            "Confirmed conversion",
            {
                "target": str(target),
                "retire_source": retire_source,
                "enter_library": True,
                "recovery_root": str(recovery_root),
                "backup": str(
                    recovery_root
                    / "format-conversion-recovery"
                    / operation_id
                    / f"original{source.suffix}"
                ),
                "source_bytes": original,
                **({"write_kind": write_kind} if write_kind is not None else {}),
            },
        )
    )
    journal.append(
        NewJournalEvent(operation_id, "STAGED", RUN, str(source), "Verified stage", result)
    )
    if commit:
        journal.append(
            NewJournalEvent(operation_id, "COMMITTED", RUN, str(source), "Verified output", result)
        )
    return journal


def test_unknown_and_noncanonical_operation_ids_return_no_paths(database: SessionFactory) -> None:
    for identifier in (ENTRY, ENTRY.upper(), ENTRY[:-1], " " + ENTRY, "' OR 1=1"):
        assert media_changes_for_operation(database, identifier) == ()


@pytest.mark.parametrize("retire_source", [True, False])
def test_format_conversion_reports_only_durable_library_paths_and_inverse(
    database: SessionFactory, tmp_path: Path, retire_source: bool
) -> None:
    source = tmp_path / "Music" / "Track.wav"
    target = source.with_suffix(".flac")
    journal = _conversion(
        database, source, target, tmp_path / "Recovery", retire_source=retire_source
    )

    expected = ((str(source), "deleted"),) if retire_source else ()
    assert media_changes_for_operation(database, ENTRY) == (*expected, (str(target), "created"))

    proof = {"size": 12, "sha256": "d" * 64}
    journal.append(NewJournalEvent(ENTRY, "UNDO_STARTED", RUN, str(source), "Undo started", proof))
    assert media_changes_for_operation(database, ENTRY) == ()
    journal.append(NewJournalEvent(ENTRY, "UNDONE", RUN, str(source), "Original restored", proof))

    inverse = ((str(source), "created"),) if retire_source else ()
    assert media_changes_for_operation(database, ENTRY) == ((str(target), "deleted"), *inverse)


def test_format_conversion_rejects_unfinished_and_conflicting_journals(
    database: SessionFactory, tmp_path: Path
) -> None:
    source = tmp_path / "Music" / "Track.wav"
    target = source.with_suffix(".flac")
    journal = _conversion(
        database, source, target, tmp_path / "Recovery", retire_source=True, commit=False
    )
    assert media_changes_for_operation(database, ENTRY) == ()
    journal.append(
        NewJournalEvent(
            ENTRY,
            "COMMITTED",
            RUN,
            str(source),
            "Output verified",
            {"size": 12, "sha256": "d" * 64},
        )
    )
    repair = RepairJournal(database, AUDIO_REPAIR_SPEC)
    repair.append(NewJournalEvent(ENTRY, "STARTED", RUN, str(source), "Conflicting identity"))
    assert media_changes_for_operation(database, ENTRY) == ()
    assert not _live_formats(database)


def test_format_conversion_rejects_output_in_the_managed_recovery_root(
    database: SessionFactory, tmp_path: Path
) -> None:
    source = tmp_path / "Music" / "Track.wav"
    recovery = tmp_path / "Recovery"
    _conversion(database, source, recovery / "Track.flac", recovery, retire_source=False)

    assert media_changes_for_operation(database, ENTRY) == ()


def test_filename_rename_reads_projected_apply_and_exact_undo_ids(
    database: SessionFactory, tmp_path: Path
) -> None:
    source = _seed_track(database, tmp_path / "Music")
    service = FilenameRenameService(database)
    preview = service.preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "Recovery",
    )
    target = preview.plan.members[0].target_path
    applied = service.execute(preview.plan, confirmation_id=preview.plan.plan_id)

    assert media_changes_for_operation(database, applied.operation_id) == (
        (str(source), "deleted"),
        (str(target), "created"),
    )

    undo = service.undo(applied.operation_id)
    assert media_changes_for_operation(database, applied.operation_id) == ()
    assert media_changes_for_operation(database, undo.operation_id) == (
        (str(target), "deleted"),
        (str(source), "created"),
    )


@pytest.mark.parametrize("moved", [False, True])
def test_review_apply_and_undo_wait_for_inventory_projection(
    database: SessionFactory, tmp_path: Path, moved: bool
) -> None:
    library = tmp_path / "Music"
    library.mkdir()
    source = library / "Track.mp3"
    _write_source(source)
    desired = PureWindowsPath("Album/Track.mp3") if moved else PureWindowsPath(source.name)
    store = FileTransactionEventStore(database)
    manifest = build_mutation_manifest(
        decision_id=_decision_id("reviewed-track"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library,
        target_relative_path=desired,
        backup_root=tmp_path / "Recovery",
    )
    _approve_manifest(store, manifest)
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, moved, "candidate-1"),
    )
    target = receipt.target_path

    assert media_changes_for_operation(database, receipt.operation_id) == ()
    _complete_projection(store, receipt.operation_id)
    assert media_changes_for_operation(database, receipt.operation_id) == (
        ((str(source), "deleted"), (str(target), "created"))
        if moved
        else ((str(source), "modified"),)
    )

    undone = executor.undo(receipt)
    assert media_changes_for_operation(database, receipt.operation_id) == ()
    assert media_changes_for_operation(database, undone.operation_id) == ()
    _complete_projection(store, undone.operation_id)
    assert media_changes_for_operation(database, undone.operation_id) == (
        ((str(target), "deleted"), (str(source), "created"))
        if moved
        else ((str(source), "modified"),)
    )


def test_bulk_receipts_bind_projected_members_and_exact_inverse(
    tmp_path: Path,
) -> None:
    raw_factory, plan = _setup_plan(tmp_path, count=2)
    database = cast(SessionFactory, raw_factory)
    store = FileTransactionEventStore(database)
    executor = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(database),
        file_event_store=store,
        project=lambda identifier: _complete_projection(store, identifier),
    )
    receipt = executor.apply(plan=plan, authorization=_authorize(plan))
    changes = tuple((str(member.source_path), "modified") for member in receipt.member_receipts)

    with _indexed_receipt_reads(database, "file_transaction_events", "ix_file_event_undo_parent"):
        assert media_changes_for_operation(database, receipt.operation_id) == changes
        for member, change in zip(receipt.member_receipts, changes, strict=True):
            assert media_changes_for_operation(database, member.operation_id) == (change,)
    undo = executor.undo(receipt)
    with _indexed_receipt_reads(database, "file_transaction_events", "ix_file_event_undo_parent"):
        assert media_changes_for_operation(database, receipt.operation_id) == ()
        assert media_changes_for_operation(database, undo.operation_id) == changes
        for member in undo.member_receipts:
            assert media_changes_for_operation(database, member.parent_receipt.operation_id) == ()
            assert media_changes_for_operation(database, member.operation_id) == (
                (str(member.parent_receipt.source_path), "modified"),
            )


def _artwork_projected(store: ArtworkTransactionEventStore, identifier: str) -> None:
    for state in ("PROJECTION_INTENT", "PROJECTION_UPDATED", "COMMITTED"):
        last = store.list_events(identifier)[-1]
        store.append(
            operation_id=identifier,
            parent_operation_id=last.parent_operation_id,
            transaction_kind=last.transaction_kind,
            event_type=state,
            payload=last.payload,
        )


def test_artwork_apply_and_undo_expose_only_projected_source(
    database: SessionFactory, tmp_path: Path
) -> None:
    source = _source_mp3(tmp_path / "Music" / "Track.mp3")
    store = ArtworkTransactionEventStore(database)
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source, store=store)
    apply = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "Recovery",
        provenance=provenance,
        authorization=authorization,
    )
    assert media_changes_for_operation(database, apply.operation_id) == ()
    _artwork_projected(store, apply.operation_id)
    with _indexed_receipt_reads(
        database, "artwork_transaction_events", "ix_artwork_event_undo_parent"
    ):
        assert media_changes_for_operation(database, apply.operation_id) == (
            (str(source), "modified"),
        )

    undo_id = executor.undo(apply.operation_id)
    assert media_changes_for_operation(database, apply.operation_id) == ()
    assert media_changes_for_operation(database, undo_id) == ()
    _artwork_projected(store, undo_id)
    with _indexed_receipt_reads(
        database, "artwork_transaction_events", "ix_artwork_event_undo_parent"
    ):
        assert media_changes_for_operation(database, undo_id) == ((str(source), "modified"),)


@pytest.mark.parametrize("retired", [False, True])
def test_lossless_conversion_uses_completed_retirement_evidence(
    database: SessionFactory, tmp_path: Path, retired: bool
) -> None:
    source = tmp_path / "Music" / "Track.wav"
    target = source.with_suffix(".flac")
    recovery = tmp_path / "Recovery"
    journal = LosslessConversionEventStore(database)
    states = [
        ("STARTED", {"target_path": str(target), "recovery_directory": str(recovery)}),
        ("VERIFIED", {}),
        ("PROMOTED", {"flac_sha256": "c" * 64, "flac_size_bytes": 10}),
    ]
    if retired:
        states.extend(
            [
                ("ORIGINAL_RECOVERY_INTENT", {}),
                ("ORIGINAL_RECOVERED", {"recovery_path": str(recovery / source.name)}),
            ]
        )
    states.append(
        (
            "COMPLETED",
            {
                "target_path": str(target),
                "outcome": "converted",
                "original_replaced": retired,
                "original_recovery_path": str(recovery / source.name) if retired else None,
                "registration": {"status": "registered"},
                "flac_sha256": "c" * 64,
                "flac_size_bytes": 10,
            },
        )
    )
    for state, details in states:
        journal.append(
            operation_id=ENTRY,
            event_type=state,
            source_path=source,
            message="Synthetic conversion",
            details=details,
        )
    deleted = ((str(source), "deleted"),) if retired else ()
    assert media_changes_for_operation(database, ENTRY) == (*deleted, (str(target), "created"))

    journal.append(
        operation_id=ENTRY, event_type="UNDO_STARTED", source_path=source, message="Undo"
    )
    assert media_changes_for_operation(database, ENTRY) == ()
    if retired:
        journal.append(
            operation_id=ENTRY,
            event_type="ORIGINAL_RESTORED",
            source_path=source,
            message="Restored",
        )
    journal.append(
        operation_id=ENTRY,
        event_type="FLAC_RECOVERED",
        source_path=source,
        message="Output retired",
    )
    journal.append(operation_id=ENTRY, event_type="UNDONE", source_path=source, message="Restored")
    created = ((str(source), "created"),) if retired else ()
    assert media_changes_for_operation(database, ENTRY) == ((str(target), "deleted"), *created)


def test_repair_requires_projected_forward_proof_and_verified_undo(
    database: SessionFactory, tmp_path: Path
) -> None:
    from beatneat.application.home_files import written_songs

    source = str(_seed_track(database, tmp_path / "Music", "Track.mp3"))
    recovered = str(tmp_path / "Recovery" / "Track.mp3")
    journal = RepairJournal(database, AUDIO_REPAIR_SPEC)
    for state, details in [
        ("STARTED", {"sha256": "c" * 64, "size_bytes": 16}),
        ("STAGED", {"sha256": "d" * 64, "size_bytes": 12}),
        ("ORIGINAL_RECOVERED", {"recovery_path": recovered}),
    ]:
        journal.append(NewJournalEvent(ENTRY, state, RUN, source, "Synthetic repair", details))
    assert media_changes_for_operation(database, ENTRY) == ()

    journal.append(
        NewJournalEvent(
            ENTRY,
            "REPAIRED",
            RUN,
            source,
            "Verified output",
            {
                "sha256": "d" * 64,
                "original_sha256": "c" * 64,
                "size_bytes": 12,
                "recovery_path": recovered,
                "registration": {"inventory": "projected"},
            },
        )
    )
    assert media_changes_for_operation(database, ENTRY) == ((source, "modified"),)
    assert written_songs(database, 7) == 1
    journal.append(
        NewJournalEvent(
            ENTRY,
            "UNDONE",
            RUN,
            source,
            "Original restored",
            {
                "restored_path": source,
                "restored_sha256": "c" * 64,
                "registration": {"inventory": "projected"},
            },
        )
    )
    assert media_changes_for_operation(database, ENTRY) == ((source, "modified"),)
    assert written_songs(database, 7) == 0


def test_truncated_frame_receipt_stays_on_the_projected_media_path(
    database: SessionFactory, tmp_path: Path
) -> None:
    path = tmp_path / "Music" / "Track.mp3"
    with database.begin() as session:
        AudioRepairRepository(session).add(
            operation_id=ENTRY,
            inventory_record_id=None,
            path=path,
            removed_bytes=4,
            before_size=16,
            before_sha256="c" * 64,
            after_size=12,
            after_sha256="d" * 64,
            backup_path=tmp_path / "Recovery" / "Track.mp3",
        )
    assert media_changes_for_operation(database, ENTRY) == ((str(path), "modified"),)
    with database.begin() as session:
        AudioRepairRepository(session).mark_undone(ENTRY)
    assert media_changes_for_operation(database, ENTRY) == ((str(path), "modified"),)


def test_format_conversion_rejects_proof_changed_since_staging(
    database: SessionFactory, tmp_path: Path
) -> None:
    source = tmp_path / "Music" / "Track.wav"
    target = source.with_suffix(".flac")
    journal = _conversion(
        database, source, target, tmp_path / "Recovery", retire_source=True, commit=False
    )
    journal.append(
        NewJournalEvent(
            ENTRY,
            "COMMITTED",
            RUN,
            str(source),
            "Mismatched output",
            {"size": 13, "sha256": "e" * 64},
        )
    )
    assert media_changes_for_operation(database, ENTRY) == ()
    assert not _live_formats(database)


def test_in_place_leveling_validates_identical_song_path_once(
    database: SessionFactory, tmp_path: Path
) -> None:
    from unittest.mock import patch

    from beatneat.db import media_server_receipts as receipts

    path = tmp_path / "Music" / "Long title.mp3"
    recovery = tmp_path / "Recovery"
    _conversion(database, path, path, recovery, retire_source=True, write_kind="audio_leveling")
    with patch.object(receipts, "_media_path", wraps=receipts._media_path) as validate:
        assert _live_formats(database) == {str(path)}
    assert [call.args for call in validate.call_args_list if call.args[0] == str(path)] == [
        (str(path), (str(recovery),))
    ]


def test_receipt_paths_reject_controls_and_staging_folders(tmp_path: Path) -> None:
    from beatneat.db.media_server_receipts import _media_path

    path = tmp_path / "Crème brûlée ①.mp3"
    assert _media_path(str(path)) == str(path)
    for code in range(32):
        with pytest.raises(ValueError, match="invalid media path"):
            _media_path(str(tmp_path / f"One{chr(code)}Two.mp3"))
    for folder in (".CONVERT-" + "A" * 32, "$Recycle.Bin", ".."):
        with pytest.raises(ValueError, match="outside the supported media scope"):
            _media_path(str(tmp_path / folder / "Song.mp3"))


def test_single_audio_leveling_and_undo_report_the_verified_path(
    database: SessionFactory, tmp_path: Path
) -> None:
    path = tmp_path / "Music" / "Track.mp3"
    journal = _conversion(
        database,
        path,
        path,
        tmp_path / "Recovery",
        retire_source=True,
        write_kind="audio_leveling",
    )
    assert media_changes_for_operation(database, ENTRY) == ((str(path), "modified"),)

    proof = {"size": 12, "sha256": "d" * 64}
    journal.append(NewJournalEvent(ENTRY, "UNDO_STARTED", RUN, str(path), "Undo started", proof))
    assert media_changes_for_operation(database, ENTRY) == ()
    assert not _live_formats(database)
    journal.append(NewJournalEvent(ENTRY, "UNDONE", RUN, str(path), "Original restored", proof))

    assert media_changes_for_operation(database, ENTRY) == ((str(path), "modified"),)


def test_audio_leveling_members_wait_for_the_exact_album_to_settle(
    database: SessionFactory, tmp_path: Path
) -> None:
    album = AudioLevelingStore(database)
    second = "e" * 32
    paths = [tmp_path / "Music" / f"{track}.mp3" for track in ("First", "Second")]
    ids = (ENTRY, second)
    for identifier, path in zip(ids, paths, strict=True):
        _conversion(
            database,
            path,
            path,
            tmp_path / "Recovery",
            retire_source=True,
            commit=False,
            operation_id=identifier,
            write_kind="audio_leveling",
        )
    # The album ID is deliberately the first member ID in the real writer.
    album.register_album(ENTRY, RUN, ids)
    journal = RepairJournal(database, FORMAT_CONVERSION_SPEC)
    proof = {"size": 12, "sha256": "d" * 64}
    for identifier, path in zip(ids, paths, strict=True):
        journal.append(NewJournalEvent(identifier, "COMMITTED", RUN, str(path), "Published", proof))
        assert media_changes_for_operation(database, identifier) == ()
        assert not _live_formats(database)

    album.advance_album(ENTRY, prior="pending", state="complete")
    assert _live_formats(database) == set(map(str, paths))

    for identifier, path in zip(ids, paths, strict=True):
        assert media_changes_for_operation(database, identifier) == ((str(path), "modified"),)


def _record_removal(
    database: SessionFactory,
    source: Path,
    *,
    kind: DuplicateRecoveryKind = "library_delete",
    operation_id: str = ENTRY,
    managed: bool = True,
    overrides: dict[str, object] | None = None,
) -> DuplicateRecoveryEventStore:
    store = DuplicateRecoveryEventStore(database)
    store.append(
        operation_id=operation_id,
        transaction_kind=kind,
        event_type="STARTED",
        source_path=source,
        message="Confirmed removal.",
    )
    namespace = "library-delete-recovery" if kind == "library_delete" else "duplicate-recovery"
    archive = source.parent.parent / "Recovery" / namespace / ("c" * 32) / source.name
    store.append(
        operation_id=operation_id,
        transaction_kind=kind,
        event_type="COMPLETED",
        source_path=source,
        message="Moved to recoverable storage.",
        details={
            "path": str(source),
            "size_bytes": 0,
            **({"remaining_group_members": 1} if kind == "duplicate_remove" else {}),
            "destination": "managed_recovery" if managed else "windows_recycle_bin",
            "recovery_path": str(archive) if managed else None,
            "recovery_sha256": "f" * 64 if managed else None,
            **(overrides or {}),
        },
    )
    return store


@pytest.mark.parametrize(
    ("kind", "managed"),
    [
        ("duplicate_remove", True),
        ("duplicate_remove", False),
        ("library_delete", True),
        ("library_delete", False),
    ],
)
def test_confirmed_recovery_removals_emit_only_the_original_path(
    database: SessionFactory, tmp_path: Path, kind: DuplicateRecoveryKind, managed: bool
) -> None:
    source = tmp_path / "Music" / "Track.mp3"
    _record_removal(database, source, kind=kind, managed=managed)

    assert media_changes_for_operation(database, ENTRY) == ((str(source), "deleted"),)


def test_recovery_storage_does_not_supply_a_library_path(
    database: SessionFactory, tmp_path: Path
) -> None:
    source = tmp_path / "Recovery" / "Duplicate-Recovery" / ("c" * 32) / "Track.mp3"
    _record_removal(database, source, kind="library_delete", managed=False)

    assert media_changes_for_operation(database, ENTRY) == ()


@pytest.mark.parametrize("named", [None, {"parent_operation_id": ENTRY}])
def test_managed_restore_requires_exact_parent_and_current_terminal_state(
    database: SessionFactory, tmp_path: Path, named: dict[str, object] | None
) -> None:
    source = tmp_path / "Music" / "Track.mp3"
    restore_id = "d" * 32
    store = _record_removal(database, source)
    assert media_changes_for_operation(database, ENTRY) == ((str(source), "deleted"),)

    store.append(
        operation_id=restore_id,
        transaction_kind="duplicate_restore",
        event_type="STARTED",
        source_path=source,
        message="Restore started.",
        details=named,
    )
    assert media_changes_for_operation(database, ENTRY) == ()
    assert media_changes_for_operation(database, restore_id) == ()

    store.append(
        operation_id=restore_id,
        transaction_kind="duplicate_restore",
        event_type="COMPLETED",
        source_path=source,
        message="Restored original.",
        details={"parent_operation_id": ENTRY},
    )
    assert media_changes_for_operation(database, ENTRY) == ()
    assert media_changes_for_operation(database, restore_id) == ((str(source), "created"),)

    _record_removal(database, source, operation_id="e" * 32)
    assert media_changes_for_operation(database, restore_id) == ()


def test_managed_restore_cannot_reuse_a_previously_restored_removal(
    database: SessionFactory, tmp_path: Path
) -> None:
    source = tmp_path / "Music" / "Track.mp3"
    store = _record_removal(database, source)
    for restore_id in ("d" * 32, "e" * 32):
        store.append(
            operation_id=restore_id,
            transaction_kind="duplicate_restore",
            event_type="STARTED",
            source_path=source,
            message="Restore started.",
        )
        store.append(
            operation_id=restore_id,
            transaction_kind="duplicate_restore",
            event_type="COMPLETED",
            source_path=source,
            message="Claimed restore.",
            details={"parent_operation_id": ENTRY},
        )
    assert media_changes_for_operation(database, "e" * 32) == ()


@pytest.mark.parametrize(
    "overrides",
    [
        {"path": "/different/Track.mp3"},
        {"recovery_sha256": "missing digest"},
        {"remaining_group_members": True},
        {"reconciled": True},
        {"artifact": "folder_art"},
        {"artifact": "companion_file"},
    ],
)
def test_unproven_removal_details_do_not_supply_refresh_paths(
    database: SessionFactory, tmp_path: Path, overrides: dict[str, object]
) -> None:
    source = tmp_path / "Music" / "Track.mp3"
    _record_removal(database, source, kind="duplicate_remove", overrides=overrides)

    assert media_changes_for_operation(database, ENTRY) == ()


@pytest.mark.parametrize(
    ("managed", "same_source", "metadata", "named"),
    [
        (False, True, {}, None),
        (True, False, {}, None),
        (True, True, {"reconciled": True}, None),
        (True, True, {}, {"parent_operation_id": "f" * 32}),
        (True, True, {}, {"parent_operation_id": ENTRY, "reconciled": True}),
    ],
)
def test_refuse_recycle_bin_foreign_path_and_reconciliation_restore_receipts(
    database: SessionFactory,
    tmp_path: Path,
    managed: bool,
    same_source: bool,
    metadata: dict[str, object],
    named: dict[str, object] | None,
) -> None:
    source = tmp_path / "Music" / "Track.mp3"
    recovery_target = source if same_source else source.with_name("Different.mp3")
    restore_id = "d" * 32
    store = _record_removal(database, source, managed=managed)
    store.append(
        operation_id=restore_id,
        transaction_kind="duplicate_restore",
        event_type="STARTED",
        source_path=recovery_target,
        message="Restore started.",
        details=named,
    )
    store.append(
        operation_id=restore_id,
        transaction_kind="duplicate_restore",
        event_type="COMPLETED",
        source_path=recovery_target,
        message="Claimed restore.",
        details={"parent_operation_id": ENTRY, **metadata},
    )
    assert media_changes_for_operation(database, restore_id) == ()


# 0.8.64 (bus 0120, 0121): which tag fields each write set, recorded at commit time in the write's
# own journal and read back per library path. A path without a record is unknown.
CORE_FIELDS = frozenset(
    {"title", "artist", "album_artist", "album", "track", "disc", "date", "genre"}
)


@pytest.mark.parametrize("moved", [False, True])
def test_a_metadata_write_records_the_fields_it_set_and_its_undo_the_same(
    database: SessionFactory, tmp_path: Path, moved: bool
) -> None:
    library = tmp_path / "Music"
    library.mkdir()
    source = library / "Track.mp3"
    _write_source(source)
    desired = PureWindowsPath("Album/Track.mp3") if moved else PureWindowsPath(source.name)
    store = FileTransactionEventStore(database)
    manifest = build_mutation_manifest(
        decision_id=_decision_id("fields-set"),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library,
        target_relative_path=desired,
        backup_root=tmp_path / "Recovery",
    )
    _approve_manifest(store, manifest)
    executor = MetadataMutationExecutor(event_store=store)
    receipt = executor.apply(
        manifest=manifest,
        authorization=MutationAuthorization(manifest.manifest_id, True, moved, "candidate-1"),
    )
    _complete_projection(store, receipt.operation_id)
    committed = store.load_transaction(receipt.operation_id)[-1]
    assert committed.payload["media_fields_set"] == {
        "version": 1,
        "fields": sorted(CORE_FIELDS),
    }
    target = str(receipt.target_path)
    assert media_fields_set_for_operation(database, receipt.operation_id) == {target: CORE_FIELDS}

    undone = executor.undo(receipt)
    _complete_projection(store, undone.operation_id)
    # The Undo puts back exactly the fields the write set, at the file's old name.
    assert media_fields_set_for_operation(database, undone.operation_id) == {
        str(source): CORE_FIELDS
    }


def test_bulk_members_record_their_own_fields(tmp_path: Path) -> None:
    raw_factory, plan = _setup_plan(tmp_path, count=2)
    database = cast(SessionFactory, raw_factory)
    store = FileTransactionEventStore(database)
    executor = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(database),
        file_event_store=store,
        project=lambda identifier: _complete_projection(store, identifier),
    )
    receipt = executor.apply(plan=plan, authorization=_authorize(plan))
    fields = media_fields_set_for_operation(database, receipt.operation_id)
    assert set(fields) == {str(member.source_path) for member in receipt.member_receipts}
    assert all(value >= CORE_FIELDS for value in fields.values())


def test_a_writer_that_records_nothing_is_unknown(database: SessionFactory, tmp_path: Path) -> None:
    source = _source_mp3(tmp_path / "Music" / "Track.mp3")
    store = ArtworkTransactionEventStore(database)
    executor, provenance, authorization, _ = _authorized_executor(tmp_path, source, store=store)
    apply = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "Recovery",
        provenance=provenance,
        authorization=authorization,
    )
    _artwork_projected(store, apply.operation_id)
    assert media_changes_for_operation(database, apply.operation_id)
    assert media_fields_set_for_operation(database, apply.operation_id) == {}
    assert media_fields_set_for_operation(database, "f" * 32) == {}


def test_a_rename_records_that_it_set_no_tag_field(
    database: SessionFactory, tmp_path: Path
) -> None:
    # Bus 0122, 0123: a rename (the content-mismatch extension rename too) moves the file's
    # bytes unchanged, so it sets no tag field; its Undo neither.
    source = _seed_track(database, tmp_path / "Music")
    service = FilenameRenameService(database)
    preview = service.preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "Recovery",
    )
    target = preview.plan.members[0].target_path
    applied = service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
    assert media_fields_set_for_operation(database, applied.operation_id) == {
        str(target): frozenset()
    }
    undo = service.undo(applied.operation_id)
    assert media_fields_set_for_operation(database, undo.operation_id) == {str(source): frozenset()}


def test_a_managed_restore_records_that_it_set_no_tag_field(
    database: SessionFactory, tmp_path: Path
) -> None:
    # Bus 0122, 0123: a managed restore puts the original file back byte for byte.
    source = tmp_path / "Music" / "Track.mp3"
    restore_id = "d" * 32
    store = _record_removal(database, source)
    store.append(
        operation_id=restore_id,
        transaction_kind="duplicate_restore",
        event_type="STARTED",
        source_path=source,
        message="Restore started.",
    )
    store.append(
        operation_id=restore_id,
        transaction_kind="duplicate_restore",
        event_type="COMPLETED",
        source_path=source,
        message="Restored original.",
        details={"parent_operation_id": ENTRY},
        fields_set=(),
    )
    assert media_fields_set_for_operation(database, restore_id) == {str(source): frozenset()}
    # The removal itself names no written file.
    assert media_fields_set_for_operation(database, ENTRY) == {}


def test_a_conversion_s_extension_change_stays_unknown(
    database: SessionFactory, tmp_path: Path
) -> None:
    # Bus 0123: an extension change after a real format change is a conversion, never a
    # rename: it is never reported as setting no field.
    source = tmp_path / "Music" / "Track.wav"
    target = source.with_suffix(".flac")
    _conversion(database, source, target, tmp_path / "Recovery", retire_source=True)
    assert media_changes_for_operation(database, ENTRY) == (
        (str(source), "deleted"),
        (str(target), "created"),
    )
    assert media_fields_set_for_operation(database, ENTRY) == {}
