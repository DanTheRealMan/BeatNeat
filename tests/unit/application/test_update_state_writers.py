"""Shared application and SQLite update records follow publication order, even on one tick."""

from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from beatneat import file_locations
from beatneat.application import sqlite_updates, update_schedule
from beatneat.application.sqlite_updates import SqliteUpdateStateStore
from beatneat.application.update_schedule import UpdateCheckStateStore

NOW = datetime(2026, 10, 2, tzinfo=UTC)


@pytest.mark.parametrize("hours", [0, -1], ids=["same-tick", "backwards"])
def test_a_stage_from_another_process_survives_the_next_check(tmp_path: Path, hours: int) -> None:
    path = tmp_path / sqlite_updates.STATE_FILE_NAME
    desktop = SqliteUpdateStateStore(path)
    server = SqliteUpdateStateStore(path)
    desktop.record_failure("first failure", at=NOW)
    server.record_failure("another check", at=NOW + timedelta(hours=hours))
    server.record_stage("0.6.2", "staged", at=NOW + timedelta(hours=hours))

    observed = desktop.load()
    desktop.record_failure("third failure", at=NOW + timedelta(hours=hours))
    saved = SqliteUpdateStateStore(path).load()
    assert saved.stage is not None and saved.stage["outcome"] == "staged"
    assert saved.failures == 3 and observed.stage == saved.stage


def test_another_channels_save_cannot_undo_a_check_after_the_clock_moved_back(
    tmp_path: Path,
) -> None:
    path = tmp_path / update_schedule.STATE_FILE_NAME
    desktop = UpdateCheckStateStore(path)
    desktop.record_failure("final", "first failure", at=NOW)
    server = UpdateCheckStateStore(path)
    # Both of these saves postdate the desktop's cached copy.
    server.record_failure("final", "second failure", at=NOW)
    assert desktop.load().record("final").failures == 2
    server.record_failure("final", "third failure", at=NOW - timedelta(hours=1))
    observed = desktop.load().record("final")
    desktop.record_failure("prerelease", "separate channel", at=NOW)
    saved = UpdateCheckStateStore(path).load()
    assert saved.record("final").failures == 3
    assert saved.record("final") == observed
    assert saved.record("prerelease").failures == 1


def _store(path: Path, sqlite: bool) -> SqliteUpdateStateStore | UpdateCheckStateStore:
    return SqliteUpdateStateStore(path) if sqlite else UpdateCheckStateStore(path)


def _failures(store: SqliteUpdateStateStore | UpdateCheckStateStore) -> int:
    if isinstance(store, SqliteUpdateStateStore):
        return store.load().failures
    return store.load().record("final").failures


def _record_failure(store: SqliteUpdateStateStore | UpdateCheckStateStore) -> None:
    if isinstance(store, SqliteUpdateStateStore):
        store.record_failure("network", at=NOW)
    else:
        store.record_failure("final", "network", at=NOW)


@pytest.mark.parametrize("sqlite", [False, True], ids=["app", "sqlite"])
def test_two_writers_cannot_lose_a_failure_between_read_and_replace(
    tmp_path: Path, sqlite: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "state.json"
    first, second = _store(path, sqlite), _store(path, sqlite)
    replacing, contended, released = threading.Event(), threading.Event(), threading.Event()
    replace_file = os.replace
    claim = file_locations._lock_handle

    def replace(temporary: Path, target: Path) -> None:
        if target == path and not replacing.is_set():
            replacing.set()
            assert contended.wait(15)
        replace_file(temporary, target)

    def lock(fd: int, *, exclusive: bool) -> None:
        try:
            claim(fd, exclusive=exclusive)
        except OSError:
            # Hold the second writer at contention until the first has published.
            contended.set()
            assert released.wait(15)
            raise

    def record_first() -> None:
        try:
            _record_failure(first)
        finally:
            released.set()

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(file_locations, "_lock_handle", lock)
    with ThreadPoolExecutor(max_workers=1) as worker:
        pending = worker.submit(record_first)
        assert replacing.wait(15)
        try:
            _record_failure(second)
        finally:
            contended.set()
        pending.result()
    assert first.last_write_error is second.last_write_error is None
    assert _failures(_store(path, sqlite)) == 2


@pytest.mark.parametrize("sqlite", [False, True], ids=["app", "sqlite"])
def test_a_transient_read_failure_cannot_replace_the_shared_file(
    tmp_path: Path, sqlite: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "state.json"
    server = _store(path, sqlite)
    _record_failure(server)
    _record_failure(server)
    desktop = _store(path, sqlite)
    before = path.read_bytes()
    real_open = Path.open

    def denied(target: Path, *args: Any, **kwargs: Any) -> Any:
        if target == path:
            raise PermissionError("held by a reader")
        return real_open(target, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", denied)
        _record_failure(desktop)
        assert _failures(desktop) == 1  # the local backoff still works
    assert path.read_bytes() == before
    assert desktop.last_write_error is not None
    _record_failure(desktop)
    assert desktop.last_write_error is None
    assert _failures(_store(path, sqlite)) == 3


@pytest.mark.parametrize("sqlite", [False, True], ids=["app", "sqlite"])
def test_a_busy_writer_keeps_local_backoff_on_top_of_a_readable_snapshot(
    tmp_path: Path, sqlite: bool
) -> None:
    path = tmp_path / "state.json"
    server = _store(path, sqlite)
    _record_failure(server)
    desktop = _store(path, sqlite)
    with file_locations.location_lock(path.with_suffix(".lock"), exclusive=True):
        _record_failure(desktop)
        assert desktop.last_write_error is not None
        assert _failures(server) == 1
        assert _failures(desktop) == 2
    _record_failure(desktop)
    assert desktop.last_write_error is None
    assert _failures(server) == 3


@pytest.mark.parametrize("sqlite", [False, True], ids=["app", "sqlite"])
def test_a_failed_replace_preserves_local_backoff_until_the_disk_changes(
    tmp_path: Path, sqlite: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "state.json"
    desktop = _store(path, sqlite)
    _record_failure(desktop)

    def denied(*_args: Any) -> None:
        raise PermissionError("held by a reader")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", denied)
        _record_failure(desktop)
        _record_failure(desktop)
    assert desktop.last_write_error is not None
    assert _failures(desktop) == 3 and _failures(_store(path, sqlite)) == 1
    _record_failure(_store(path, sqlite))
    assert _failures(desktop) == 2
    _record_failure(desktop)
    assert _failures(_store(path, sqlite)) == 3
