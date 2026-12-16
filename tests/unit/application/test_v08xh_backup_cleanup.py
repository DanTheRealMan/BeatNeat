"""Recovery cleanup at library scale (0.8.x unreleased, part H).

A retention or Clear all plan is one page, oldest first: at most ``limit`` transactions (10,000,
the default and the maximum), with ``remaining`` counting the eligible ones left. The safe scope
keeps every proof (terminal only, not Undo-eligible); the ``undo_copies`` scope adds the Undo
copies of committed changes older than the cutoff. Refusals are structured (a reason and next
steps). Synthetic transaction states and temporary folders only.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from beatneat.application import backup_retention
from beatneat.application.backup_retention import (
    MAX_PLAN_OPERATIONS,
    BackupRetentionError,
    BackupRetentionService,
    BackupTransactionState,
    build_backup_retention_plan,
    network_recycle_bin,
    resolve_destination,
)
from beatneat.db.engine import create_database, create_session_factory

NOW = datetime(2026, 8, 2, 12, tzinfo=UTC)


def _id(index: int) -> str:
    return f"{index:032x}"


def _state(
    operation_id: str,
    *,
    event_type: str = "ABORTED",
    transaction_kind: str = "file_apply",
    age_days: float = 60,
    parent_operation_id: str | None = None,
    directory: Path | None = None,
) -> BackupTransactionState:
    return BackupTransactionState(
        operation_id=operation_id,
        parent_operation_id=parent_operation_id,
        transaction_kind=transaction_kind,
        event_type=event_type,
        occurred_at=NOW - timedelta(days=age_days),
        backup_operation_directory=directory,
    )


def _backup(root: Path, operation_id: str, payload: bytes = b"before") -> Path:
    directory = root / operation_id
    directory.mkdir()
    (directory / "song.mp3").write_bytes(payload)
    return directory


def test_a_retention_plan_above_the_bound_is_paged_oldest_first(tmp_path: Path) -> None:
    """10,005 eligible transactions: the first page holds the oldest 10,000 and five remain."""

    count = MAX_PLAN_OPERATIONS + 5
    for index in range(count):
        (tmp_path / _id(index)).mkdir()
    # Index 0 is the newest (60 days), the last index the oldest.
    states = tuple(_state(_id(index), age_days=60 + index / 1_000) for index in range(count))

    plan = build_backup_retention_plan(
        backup_root=tmp_path, retention_days=30, states=states, now=NOW
    )

    assert plan.operation_count == MAX_PLAN_OPERATIONS
    assert plan.remaining == 5
    assert plan.limit == MAX_PLAN_OPERATIONS
    ages = [entry.last_event_at for entry in plan.entries]
    assert ages == sorted(ages)
    assert plan.entries[0].operation_id == _id(count - 1)
    # The five newest wait for the next page.
    assert {_id(index) for index in range(5)}.isdisjoint(
        entry.operation_id for entry in plan.entries
    )


def test_limit_pages_and_repeated_prunes_work_through_the_backlog(tmp_path: Path) -> None:
    for index in range(7):
        _backup(tmp_path, _id(index))
    states = tuple(_state(_id(index), age_days=40 + index) for index in range(7))

    first = build_backup_retention_plan(
        backup_root=tmp_path, retention_days=30, states=states, now=NOW, limit=3
    )
    assert [entry.operation_id for entry in first.entries] == [_id(6), _id(5), _id(4)]
    assert first.remaining == 4
    assert first.file_count == 3
    BackupRetentionService.execute(first)

    second = build_backup_retention_plan(
        backup_root=tmp_path, retention_days=30, states=states, now=NOW, limit=3
    )
    assert [entry.operation_id for entry in second.entries] == [_id(3), _id(2), _id(1)]
    assert second.remaining == 1
    BackupRetentionService.execute(second)

    last = build_backup_retention_plan(
        backup_root=tmp_path, retention_days=30, states=states, now=NOW, limit=3
    )
    assert [entry.operation_id for entry in last.entries] == [_id(0)]
    assert last.remaining == 0


def test_the_safe_scope_keeps_old_undo_copies_and_counts_them(tmp_path: Path) -> None:
    committed_old = _id(1)
    committed_recent = _id(2)
    aborted_old = _id(3)
    undone_old = _id(4)
    undo_child = _id(5)
    recovery_old = _id(6)
    for operation_id in (committed_old, committed_recent, aborted_old, undone_old, recovery_old):
        _backup(tmp_path, operation_id)
    states = (
        _state(committed_old, event_type="COMMITTED", age_days=90),
        _state(committed_recent, event_type="COMMITTED", age_days=3),
        _state(aborted_old, age_days=90),
        _state(undone_old, event_type="COMMITTED", age_days=120),
        _state(
            undo_child,
            event_type="COMMITTED",
            transaction_kind="file_undo",
            parent_operation_id=undone_old,
            age_days=100,
        ),
        _state(recovery_old, event_type="RECOVERY_REQUIRED", age_days=90),
    )

    plan = build_backup_retention_plan(
        backup_root=tmp_path, retention_days=30, states=states, now=NOW
    )

    assert plan.scope == "no_longer_needed"
    # Oldest first: the undone write (its Undo 100 days ago) before the aborted one (90 days).
    assert [entry.operation_id for entry in plan.entries] == [undone_old, aborted_old]
    assert plan.kept_for_undo == 1
    assert plan.protected_operation_count == 3
    assert plan.remaining == 0


def test_the_undo_copies_scope_adds_old_committed_changes_but_never_recovery(
    tmp_path: Path,
) -> None:
    committed_old = _id(1)
    committed_recent = _id(2)
    recovery_old = _id(3)
    undone_old = _id(4)
    undo_child = _id(5)
    running_old = _id(6)
    directories = {
        operation_id: _backup(tmp_path, operation_id)
        for operation_id in (committed_old, committed_recent, recovery_old, undone_old, running_old)
    }
    unknown = tmp_path / ("e" * 32)
    unknown.mkdir()
    states = (
        _state(
            committed_old, event_type="COMMITTED", age_days=90, directory=directories[committed_old]
        ),
        _state(
            committed_recent,
            event_type="COMMITTED",
            age_days=3,
            directory=directories[committed_recent],
        ),
        _state(
            recovery_old,
            event_type="RECOVERY_REQUIRED",
            age_days=90,
            directory=directories[recovery_old],
        ),
        _state(undone_old, event_type="COMMITTED", age_days=200, directory=directories[undone_old]),
        # The Undo names the write's backup folder too: one group, dated by its newest event.
        _state(
            undo_child,
            event_type="COMMITTED",
            transaction_kind="file_undo",
            parent_operation_id=undone_old,
            age_days=10,
            directory=directories[undone_old],
        ),
        _state(running_old, event_type="PREPARED", age_days=90, directory=directories[running_old]),
    )

    plan = build_backup_retention_plan(
        backup_root=tmp_path,
        retention_days=30,
        states=states,
        now=NOW,
        scope="undo_copies",
    )

    assert plan.scope == "undo_copies"
    assert [entry.operation_id for entry in plan.entries] == [committed_old]
    # Recent (the write's own, and the undone group's Undo), recovery, running and unknown.
    assert plan.protected_operation_count == 5
    assert plan.kept_for_undo == 0


def test_clear_all_is_paged_oldest_first(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    service = BackupRetentionService(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    states = tuple(
        replace(
            _state(_id(index), event_type="COMMITTED", age_days=10 + index),
            backup_operation_directory=_backup(root, _id(index)),
        )
        for index in range(5)
    )
    service._load_states = lambda: states  # type: ignore[method-assign]

    plan = service.preview_clear(backup_root=root, limit=2)

    assert [entry.operation_id for entry in plan.entries] == [_id(4), _id(3)]
    assert plan.remaining == 3
    assert plan.limit == 2
    result = service.execute_clear(plan, destination="permanent")
    assert result.operation_count == 2
    assert service.preview_clear(backup_root=root).operation_count == 3


@pytest.mark.parametrize("limit", [0, MAX_PLAN_OPERATIONS + 1, True, "10"])
def test_a_limit_outside_the_bound_is_a_structured_refusal(tmp_path: Path, limit: object) -> None:
    with pytest.raises(BackupRetentionError) as caught:
        build_backup_retention_plan(
            backup_root=tmp_path,
            retention_days=30,
            states=(),
            now=NOW,
            limit=limit,  # type: ignore[arg-type]
        )
    assert caught.value.reason == "invalid_arguments"
    assert caught.value.document()["next_steps"]


def test_refusals_carry_a_reason_and_next_steps(tmp_path: Path) -> None:
    with pytest.raises(BackupRetentionError) as missing:
        build_backup_retention_plan(
            backup_root=tmp_path / "missing", retention_days=30, states=(), now=NOW
        )
    document = missing.value.document()
    assert document["error"] == "backup_plan_refused"
    assert document["reason"] == "backup_folder_unavailable"
    assert document["message"] == "The configured backup directory is unavailable."
    assert document["next_steps"] and all(step.endswith(".") for step in document["next_steps"])
    # A refusal is a refusal everywhere: a ValueError, and still the RuntimeError it was.
    assert isinstance(missing.value, ValueError)
    assert isinstance(missing.value, RuntimeError)

    operation_id = _id(9)
    _backup(tmp_path, operation_id)
    plan = build_backup_retention_plan(
        backup_root=tmp_path, retention_days=30, states=(_state(operation_id),), now=NOW
    )
    (tmp_path / operation_id / "song.mp3").write_bytes(b"changed")
    with pytest.raises(BackupRetentionError, match="changed since the dry run") as stale:
        BackupRetentionService.execute(plan)
    assert stale.value.reason == "plan_changed"
    assert (tmp_path / operation_id / "song.mp3").exists()


def test_execute_to_the_recycle_bin_moves_the_exact_plan_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recycled: list[list[str]] = []

    def fake_send2trash(path: str) -> None:
        recycled.append(sorted(child.name for child in Path(path).iterdir()))
        for child in Path(path).iterdir():
            (child / "song.mp3").unlink()
            child.rmdir()
        Path(path).rmdir()

    monkeypatch.setattr(backup_retention, "send2trash", fake_send2trash)
    monkeypatch.setattr(backup_retention, "is_network_path", lambda _path: False)
    first, second, kept = _id(1), _id(2), _id(3)
    for operation_id in (first, second, kept):
        _backup(tmp_path, operation_id)
    plan = build_backup_retention_plan(
        backup_root=tmp_path,
        retention_days=30,
        states=(_state(first), _state(second), _state(kept, age_days=2)),
        now=NOW,
    )

    result = BackupRetentionService.execute(plan, destination="recycle_bin")

    assert result.destination == "recycle_bin"
    assert result.operation_count == 2
    assert recycled == [sorted([first, second])]
    assert not (tmp_path / first).exists() and not (tmp_path / second).exists()
    assert (tmp_path / kept / "song.mp3").exists()


def test_a_failed_recycle_puts_every_folder_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing_send2trash(_path: str) -> None:
        raise OSError("Recycle Bin unavailable")

    monkeypatch.setattr(backup_retention, "send2trash", failing_send2trash)
    monkeypatch.setattr(backup_retention, "is_network_path", lambda _path: False)
    operation_id = _id(1)
    _backup(tmp_path, operation_id)
    plan = build_backup_retention_plan(
        backup_root=tmp_path, retention_days=30, states=(_state(operation_id),), now=NOW
    )

    with pytest.raises(BackupRetentionError) as caught:
        BackupRetentionService.execute(plan, destination="recycle_bin")

    assert caught.value.reason == "recycle_failed"
    assert (tmp_path / operation_id / "song.mp3").read_bytes() == b"before"
    assert sorted(path.name for path in tmp_path.iterdir()) == [operation_id]


def test_destinations_follow_the_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backup_retention, "is_network_path", lambda _path: False)
    assert resolve_destination(tmp_path, "automatic") == "recycle_bin"
    assert resolve_destination(tmp_path, "permanent") == "permanent"
    assert network_recycle_bin(tmp_path) is None

    monkeypatch.setattr(backup_retention, "is_network_path", lambda _path: True)
    assert resolve_destination(tmp_path, "automatic") == "permanent"
    with pytest.raises(BackupRetentionError) as caught:
        resolve_destination(tmp_path, "recycle_bin")
    assert caught.value.reason == "recycle_bin_unavailable"

    share = tmp_path / "share"
    share.mkdir()
    monkeypatch.setattr(backup_retention, "_share_root", lambda _path: share)
    assert network_recycle_bin(share / "MP3 Cleaner Recovery") is False
    (share / "@Recycle").mkdir()
    assert network_recycle_bin(share / "MP3 Cleaner Recovery") is True


def test_an_empty_plan_sends_nothing_to_the_recycle_bin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(backup_retention, "send2trash", calls.append)
    monkeypatch.setattr(backup_retention, "is_network_path", lambda _path: False)
    plan = build_backup_retention_plan(backup_root=tmp_path, retention_days=30, states=(), now=NOW)

    result = BackupRetentionService.execute(plan, destination="recycle_bin")

    assert result.operation_count == 0 and result.destination == "recycle_bin"
    assert calls == []
    assert list(tmp_path.iterdir()) == []
