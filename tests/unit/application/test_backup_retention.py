from __future__ import annotations

import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from beatneat.application.backup_retention import (
    BackupRetentionError,
    BackupRetentionService,
    BackupTransactionState,
    build_backup_retention_plan,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.filesystem import path_identity

NOW = datetime(2026, 8, 2, 12, tzinfo=UTC)


def _state(
    operation_id: str,
    *,
    event_type: str = "COMMITTED",
    transaction_kind: str = "file_apply",
    age_days: int = 60,
    parent_operation_id: str | None = None,
) -> BackupTransactionState:
    return BackupTransactionState(
        operation_id=operation_id,
        parent_operation_id=parent_operation_id,
        transaction_kind=transaction_kind,
        event_type=event_type,
        occurred_at=NOW - timedelta(days=age_days),
    )


def test_plan_protects_undoable_recovery_and_recent_backups(tmp_path: Path) -> None:
    undoable = "1" * 32
    recovery = "2" * 32
    recent_aborted = "3" * 32
    old_aborted = "4" * 32
    for operation_id in (undoable, recovery, recent_aborted, old_aborted):
        directory = tmp_path / operation_id
        directory.mkdir()
        (directory / "song.mp3").write_bytes(operation_id.encode())

    plan = build_backup_retention_plan(
        backup_root=tmp_path,
        retention_days=30,
        states=(
            _state(undoable),
            _state(recovery, event_type="RECOVERY_REQUIRED"),
            _state(recent_aborted, event_type="ABORTED", age_days=3),
            _state(old_aborted, event_type="ABORTED"),
        ),
        now=NOW,
    )

    assert [entry.operation_id for entry in plan.entries] == [old_aborted]
    assert plan.file_count == 1
    assert plan.total_bytes == 32
    assert plan.protected_operation_count == 3


def test_successful_undo_makes_parent_eligible_after_child_retention_age(
    tmp_path: Path,
) -> None:
    parent = "a" * 32
    child = "b" * 32
    directory = tmp_path / parent
    directory.mkdir()
    (directory / "song.mp3").write_bytes(b"before")

    too_recent = build_backup_retention_plan(
        backup_root=tmp_path,
        retention_days=30,
        states=(
            _state(parent, age_days=90),
            _state(
                child,
                transaction_kind="file_undo",
                parent_operation_id=parent,
                age_days=2,
            ),
        ),
        now=NOW,
    )
    assert too_recent.entries == ()

    old_enough = build_backup_retention_plan(
        backup_root=tmp_path,
        retention_days=30,
        states=(
            _state(parent, age_days=90),
            _state(
                child,
                transaction_kind="file_undo",
                parent_operation_id=parent,
                age_days=60,
            ),
        ),
        now=NOW,
    )
    assert [entry.operation_id for entry in old_enough.entries] == [parent]


@pytest.mark.parametrize("child_state", ["ABORTED", "ROLLED_BACK", "RECOVERY_REQUIRED"])
def test_failed_or_unresolved_undo_keeps_parent_protected(tmp_path: Path, child_state: str) -> None:
    parent = "c" * 32
    child = "d" * 32
    directory = tmp_path / parent
    directory.mkdir()
    (directory / "song.mp3").write_bytes(b"before")

    plan = build_backup_retention_plan(
        backup_root=tmp_path,
        retention_days=30,
        states=(
            _state(parent, age_days=90),
            _state(
                child,
                transaction_kind="artwork_undo",
                parent_operation_id=parent,
                event_type=child_state,
                age_days=60,
            ),
        ),
        now=NOW,
    )

    assert plan.entries == ()
    assert plan.protected_operation_count == 1


def test_unknown_directories_and_files_outside_owned_operation_are_never_planned(
    tmp_path: Path,
) -> None:
    unknown = tmp_path / ("e" * 32)
    unknown.mkdir()
    (unknown / "unknown.mp3").write_bytes(b"unknown")
    outside = tmp_path / "notes.txt"
    outside.write_text("keep", encoding="utf-8")

    plan = build_backup_retention_plan(
        backup_root=tmp_path,
        retention_days=30,
        states=(),
        now=NOW,
    )

    assert plan.entries == ()
    assert outside.exists()
    assert unknown.exists()


def test_execute_revalidates_every_file_before_removing_anything(tmp_path: Path) -> None:
    first_id = "5" * 32
    second_id = "6" * 32
    for operation_id in (first_id, second_id):
        directory = tmp_path / operation_id
        directory.mkdir()
        (directory / "song.mp3").write_bytes(operation_id.encode())
    plan = build_backup_retention_plan(
        backup_root=tmp_path,
        retention_days=30,
        states=(_state(first_id, event_type="ABORTED"), _state(second_id, event_type="ABORTED")),
        now=NOW,
    )
    (tmp_path / second_id / "song.mp3").write_bytes(b"changed")

    with pytest.raises(BackupRetentionError, match="changed since the dry run"):
        BackupRetentionService.execute(plan)

    assert (tmp_path / first_id / "song.mp3").exists()
    assert (tmp_path / second_id / "song.mp3").exists()


def test_execute_removes_only_exact_planned_files_and_empty_operation_directories(
    tmp_path: Path,
) -> None:
    operation_id = "7" * 32
    operation = tmp_path / operation_id
    nested = operation / "undo"
    nested.mkdir(parents=True)
    (operation / "song.mp3").write_bytes(b"before")
    (nested / "journal.json").write_text("{}", encoding="utf-8")
    outside = tmp_path / "keep.txt"
    outside.write_text("keep", encoding="utf-8")
    plan = build_backup_retention_plan(
        backup_root=tmp_path,
        retention_days=30,
        states=(_state(operation_id, event_type="ABORTED"),),
        now=NOW,
    )

    result = BackupRetentionService.execute(plan)

    assert result.operation_count == 1
    assert result.file_count == 2
    assert result.total_bytes == 8
    assert not operation.exists()
    assert outside.read_text(encoding="utf-8") == "keep"


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="symlinks unavailable")
def test_plan_rejects_reparse_or_symlink_content(tmp_path: Path) -> None:
    operation_id = "8" * 32
    operation = tmp_path / operation_id
    operation.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    link = operation / "linked.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("host does not permit symlink creation")

    with pytest.raises(BackupRetentionError, match="link or reparse point"):
        build_backup_retention_plan(
            backup_root=tmp_path,
            retention_days=30,
            states=(_state(operation_id, event_type="ABORTED"),),
            now=NOW,
        )

    assert outside.read_text(encoding="utf-8") == "keep"


@pytest.mark.parametrize("retention_days", [True, 0, 3651])
def test_plan_validates_retention_bounds(tmp_path: Path, retention_days: int) -> None:
    with pytest.raises(ValueError, match="between 1 and 3650"):
        build_backup_retention_plan(
            backup_root=tmp_path,
            retention_days=retention_days,
            states=(),
            now=NOW,
        )


def test_plan_requires_available_regular_root(tmp_path: Path) -> None:
    with pytest.raises(BackupRetentionError, match="unavailable"):
        build_backup_retention_plan(
            backup_root=tmp_path / "missing",
            retention_days=30,
            states=(),
            now=NOW,
        )


@pytest.mark.parametrize("invalid_id", ["short", "G" * 32])
def test_plan_rejects_invalid_operation_and_parent_identifiers(
    tmp_path: Path, invalid_id: str
) -> None:
    with pytest.raises(BackupRetentionError, match="identity is invalid"):
        build_backup_retention_plan(
            backup_root=tmp_path,
            retention_days=30,
            states=(_state(invalid_id, event_type="ABORTED"),),
            now=NOW,
        )
    with pytest.raises(BackupRetentionError, match="identity is invalid"):
        build_backup_retention_plan(
            backup_root=tmp_path,
            retention_days=30,
            states=(_state("9" * 32, parent_operation_id=invalid_id),),
            now=NOW,
        )


def test_plan_rejects_operation_identity_reused_across_kinds(tmp_path: Path) -> None:
    operation_id = "a" * 32
    with pytest.raises(BackupRetentionError, match="reused across backup kinds"):
        build_backup_retention_plan(
            backup_root=tmp_path,
            retention_days=30,
            states=(
                _state(operation_id, transaction_kind="file_apply"),
                _state(operation_id, transaction_kind="artwork_apply"),
            ),
            now=NOW,
        )


def test_plan_protects_mismatched_owned_directory_and_ignores_missing_backup(
    tmp_path: Path,
) -> None:
    mismatched = "b" * 32
    missing = "c" * 32
    (tmp_path / mismatched).mkdir()
    (tmp_path / mismatched / "song.mp3").write_bytes(b"before")
    state = replace(
        _state(mismatched, event_type="ABORTED"),
        backup_operation_directory=tmp_path / "different",
    )
    plan = build_backup_retention_plan(
        backup_root=tmp_path,
        retention_days=30,
        states=(state, _state(missing, event_type="ABORTED")),
        now=NOW,
    )
    assert plan.entries == ()
    assert plan.protected_operation_count == 1


def test_service_preview_loads_empty_durable_transaction_history(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    plan = BackupRetentionService(session_factory).preview(
        backup_root=root,
        retention_days=30,
        now=NOW,
    )
    assert plan.entries == ()


def test_retention_operation_bound_counts_unique_transactions_not_event_rows(
    tmp_path: Path,
) -> None:
    operation_id = "f" * 32
    operation = tmp_path / operation_id
    operation.mkdir()
    (operation / "song.mp3").write_bytes(b"before")
    repeated_events = tuple(
        replace(
            _state(operation_id, event_type="ABORTED"),
            occurred_at=NOW - timedelta(days=60, seconds=index),
        )
        for index in range(10_001)
    )

    plan = build_backup_retention_plan(
        backup_root=tmp_path,
        retention_days=30,
        states=repeated_events,
        now=NOW,
    )

    assert plan.operation_count == 1
    assert plan.file_count == 1


def test_clear_preview_includes_terminal_backups_and_protects_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    terminal_id = "1" * 32
    recovery_id = "2" * 32
    for operation_id in (terminal_id, recovery_id):
        operation = root / operation_id
        operation.mkdir()
        (operation / "song.mp3").write_bytes(b"before")
    service = BackupRetentionService(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    monkeypatch.setattr(
        service,
        "_load_states",
        lambda: (
            replace(
                _state(terminal_id),
                backup_operation_directory=root / terminal_id,
            ),
            replace(
                _state(recovery_id, event_type="RECOVERY_REQUIRED"),
                backup_operation_directory=root / recovery_id,
            ),
        ),
    )

    plan = service.preview_clear(backup_root=root)

    assert [entry.operation_id for entry in plan.entries] == [terminal_id]
    assert plan.file_count == 1
    assert plan.total_bytes == 6
    assert plan.protected_operation_count == 1


def test_clear_preview_and_execute_support_legacy_manifest_digest_directory(
    tmp_path: Path,
) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    operation_id = "3" * 32
    legacy_directory = root / ("a" * 64)
    legacy_directory.mkdir()
    (legacy_directory / "song.mp3").write_bytes(b"before")
    service = BackupRetentionService(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    service._load_states = lambda: (  # type: ignore[method-assign]
        replace(
            _state(operation_id),
            backup_operation_directory=legacy_directory,
        ),
    )

    plan = service.preview_clear(backup_root=root)

    assert plan.operation_count == 1
    assert plan.entries[0].path == legacy_directory
    result = service.execute_clear(plan, destination="permanent")
    assert result.file_count == 1
    assert not legacy_directory.exists()


@pytest.mark.skipif(os.name != "nt", reason="a second spelling for a local Windows folder")
def test_clear_groups_legacy_aliases_with_current_journal_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "backups"
    mixed = root / ("a" * 64)
    eligible = root / ("b" * 64)
    stray = root / ("c" * 64)
    for directory in (mixed, eligible, stray):
        directory.mkdir(parents=True)
        (directory / "track.mp3").write_bytes(b"synthetic copy")
    legacy = Path("\\\\?\\" + str(root))
    prefix = "\\\\?\\" + root.anchor
    monkeypatch.setattr(
        path_identity, "mapped_drive_roots", lambda: ((prefix.casefold(), root.anchor),)
    )
    service = BackupRetentionService(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    monkeypatch.setattr(
        service,
        "_load_states",
        lambda: (
            replace(_state("1" * 32), backup_operation_directory=mixed),
            replace(
                _state("2" * 32, event_type="RECOVERY_REQUIRED"),
                backup_operation_directory=legacy / mixed.name,
            ),
            replace(_state("3" * 32), backup_operation_directory=legacy / eligible.name),
            replace(
                _state("4" * 32),
                backup_operation_directory=legacy.parent / "elsewhere" / stray.name,
            ),
        ),
    )

    plan = service.preview_clear(backup_root=root)

    assert [entry.path for entry in plan.entries] == [eligible]
    # The mixed journal and the unowned directory both stay protected.
    assert plan.protected_operation_count == 2
    assert all(directory.is_dir() for directory in (mixed, eligible, stray))


@pytest.mark.skipif(os.name != "nt", reason="a second spelling for a local Windows folder")
@pytest.mark.parametrize("other_event", [None, "ABORTED", "COMMITTED", "RECOVERY_REQUIRED"])
def test_retention_recognizes_an_aborted_backup_under_a_legacy_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, other_event: str | None
) -> None:
    root = tmp_path / "backups"
    directory = root / ("b" * 64)
    directory.mkdir(parents=True)
    (directory / "track.mp3").write_bytes(b"synthetic copy")
    prefix = "\\\\?\\" + root.anchor
    monkeypatch.setattr(
        path_identity, "mapped_drive_roots", lambda: ((prefix.casefold(), root.anchor),)
    )
    legacy = replace(
        _state("1" * 32, event_type="ABORTED"),
        backup_operation_directory=Path("\\\\?\\" + str(directory)),
    )

    states = (legacy,)
    if other_event is not None:
        states += (
            replace(
                _state("2" * 32, event_type=other_event),
                backup_operation_directory=directory,
            ),
        )
    plan = build_backup_retention_plan(backup_root=root, retention_days=30, states=states, now=NOW)

    expected = [directory] if other_event in {None, "ABORTED"} else []
    assert [entry.path for entry in plan.entries] == expected


def test_clear_preview_groups_multiple_terminal_transactions_sharing_legacy_directory(
    tmp_path: Path,
) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    legacy_directory = root / ("b" * 64)
    legacy_directory.mkdir()
    (legacy_directory / "song.mp3").write_bytes(b"before")
    service = BackupRetentionService(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    service._load_states = lambda: (  # type: ignore[method-assign]
        replace(_state("4" * 32), backup_operation_directory=legacy_directory),
        replace(_state("5" * 32), backup_operation_directory=legacy_directory),
    )

    plan = service.preview_clear(backup_root=root)

    assert plan.operation_count == 1
    assert plan.file_count == 1
    assert plan.protected_operation_count == 0


def test_clear_preview_counts_unique_transactions_not_event_rows(
    tmp_path: Path,
) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    operation_id = "6" * 32
    operation = root / operation_id
    operation.mkdir()
    (operation / "song.mp3").write_bytes(b"before")
    service = BackupRetentionService(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    service._load_states = lambda: tuple(  # type: ignore[method-assign]
        replace(
            _state(operation_id),
            occurred_at=NOW - timedelta(seconds=index),
            backup_operation_directory=operation,
        )
        for index in range(10_001)
    )

    plan = service.preview_clear(backup_root=root)

    assert plan.operation_count == 1
    assert plan.file_count == 1


def test_clear_preview_ignores_large_cleared_historical_operation_set(
    tmp_path: Path,
) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    current_id = "7" * 32
    current = root / current_id
    current.mkdir()
    (current / "song.mp3").write_bytes(b"before")
    service = BackupRetentionService(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    historical = tuple(
        replace(
            _state(f"{index:032x}"),
            backup_operation_directory=root / f"{index:032x}",
        )
        for index in range(10_001)
    )
    service._load_states = lambda: (  # type: ignore[method-assign]
        *historical,
        replace(
            _state(current_id),
            backup_operation_directory=current,
        ),
    )

    plan = service.preview_clear(backup_root=root)

    assert plan.operation_count == 1
    assert plan.file_count == 1
    assert plan.protected_operation_count == 0


def test_clear_execute_permanently_removes_only_exact_preview(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    operation_id = "3" * 32
    operation = root / operation_id
    operation.mkdir()
    (operation / "song.mp3").write_bytes(b"before")
    service = BackupRetentionService(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    service._load_states = lambda: (  # type: ignore[method-assign]
        replace(
            _state(operation_id),
            backup_operation_directory=operation,
        ),
    )
    plan = service.preview_clear(backup_root=root)
    progress: list[tuple[int, int, str]] = []

    result = service.execute_clear(
        plan,
        destination="permanent",
        progress_callback=lambda completed, total, path: progress.append((completed, total, path)),
    )

    assert result.destination == "permanent"
    assert result.file_count == 1
    assert not operation.exists()
    assert progress == [(1, 1, str(operation))]


def test_execute_rejects_plan_entry_outside_configured_root(tmp_path: Path) -> None:
    operation_id = "d" * 32
    operation = tmp_path / operation_id
    operation.mkdir()
    (operation / "song.mp3").write_bytes(b"before")
    plan = build_backup_retention_plan(
        backup_root=tmp_path,
        retention_days=30,
        states=(_state(operation_id, event_type="ABORTED"),),
        now=NOW,
    )
    tampered = replace(
        plan,
        entries=(replace(plan.entries[0], path=tmp_path.parent / operation_id),),
    )
    with pytest.raises(BackupRetentionError, match="escaped"):
        BackupRetentionService.execute(tampered)


def test_naive_event_times_are_interpreted_as_utc(tmp_path: Path) -> None:
    operation_id = "e" * 32
    operation = tmp_path / operation_id
    operation.mkdir()
    (operation / "song.mp3").write_bytes(b"before")
    state = replace(
        _state(operation_id, event_type="ABORTED"),
        occurred_at=(NOW - timedelta(days=60)).replace(tzinfo=None),
    )
    plan = build_backup_retention_plan(
        backup_root=tmp_path,
        retention_days=30,
        states=(state,),
        now=NOW,
    )
    assert plan.entries[0].last_event_at.tzinfo is UTC
