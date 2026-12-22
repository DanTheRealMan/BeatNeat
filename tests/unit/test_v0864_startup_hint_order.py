"""0.8.64 review, fourth round: the start-up window's hint beside the database follows the
committed setting: an older commit never replaces a newer commit's hint, a reader holding the
file only delays the write, and a save that is rolled back (a savepoint, a rehearsal) writes
nothing.

Synthetic databases in a temporary folder; no Qt.
"""

from __future__ import annotations

import multiprocessing
import os
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from beatneat.application import startup_timings
from beatneat.application.startup_timings import (
    load_screen_hint,
    read_screen_hint,
    save_screen_hint,
)
from beatneat.config import AppPaths, UserSettings
from beatneat.db import saved_settings, settings_repository
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.rehearsal import rehearse
from beatneat.db.settings_repository import UserSettingsRepository


def _paths(tmp_path: Path) -> AppPaths:
    paths = AppPaths.from_base(tmp_path / "app")
    paths.data_dir.mkdir(parents=True)
    return paths


def _commit(database: Path, mode: str) -> None:
    engine = create_database(database)
    try:
        with create_session_factory(engine).begin() as session:
            repository = UserSettingsRepository(session)
            repository.save(repository.load().model_copy(update={"startup_screen": mode}))
    finally:
        engine.dispose()


def _saved(database: Path) -> str | None:
    document = saved_settings.read_saved_settings_document(database)
    return None if document is None else str(document["startup_screen"])


def _hint(folder: Path) -> str | None:
    hint = load_screen_hint(folder)
    return None if hint is None else hint["startup_screen"]


@pytest.fixture
def commit_clock(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Hold the system clock still until a test moves it explicitly."""
    clock = Mock(wraps=datetime)
    clock.now.return_value = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(settings_repository, "datetime", clock)
    return clock


@pytest.mark.parametrize("seconds", [0, -1, 1], ids=["same-tick", "backwards", "later"])
def test_an_older_commit_never_replaces_a_newer_commits_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, commit_clock: Mock, seconds: int
) -> None:
    paths = _paths(tmp_path)
    _commit(paths.database_path, "slow")
    commit_clock.now.return_value += timedelta(seconds=1)
    real_write = settings_repository.save_screen_hint
    committed = threading.Event()
    release = threading.Event()

    def delayed(*arguments: object, **options: object) -> None:
        # The first save (Always) is held between its commit and its hint write.
        if "always" in arguments and not committed.is_set():
            committed.set()
            release.wait(30)
        real_write(*arguments, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(settings_repository, "save_screen_hint", delayed)
    older = threading.Thread(target=_commit, args=(paths.database_path, "always"))
    older.start()
    try:
        assert committed.wait(30)
        commit_clock.now.return_value += timedelta(seconds=seconds)
        _commit(paths.database_path, "never")  # a newer commit, whose hint is written first
        assert _hint(paths.data_dir) == "never"
    finally:
        release.set()
        older.join(30)
    assert not older.is_alive()
    assert (_saved(paths.database_path), _hint(paths.data_dir)) == ("never", "never")


def test_equal_stamps_never_overwrite_a_hint(tmp_path: Path) -> None:
    stamp = "2026-01-01T00:00:00.000000"
    save_screen_hint(tmp_path, "never", "system", "medium", stamp=stamp)
    save_screen_hint(tmp_path, "always", "light", "large", stamp=stamp)
    assert _hint(tmp_path) == "never"


def test_a_writer_cannot_treat_a_held_hint_as_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_screen_hint(tmp_path, "never", "system", "medium", stamp="2026-02-01")
    real_open = Path.open

    def inaccessible(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path.name == "startup-screen.json":
            raise PermissionError("another process has the file open")
        return real_open(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", inaccessible)
        patch.setattr(startup_timings, "time", SimpleNamespace(sleep=lambda _seconds: None))
        save_screen_hint(tmp_path, "always", "light", "large", stamp="2026-01-01")
    assert _hint(tmp_path) == "never"


def test_legacy_hints_are_read_and_upgrade_on_the_next_save(
    tmp_path: Path, commit_clock: Mock
) -> None:
    paths = _paths(tmp_path)
    save_screen_hint(paths.data_dir, "always", "light", "medium", stamp="2099-01-01")
    assert _hint(paths.data_dir) == "always"
    _commit(paths.database_path, "never")
    assert _hint(paths.data_dir) == "never"
    save_screen_hint(paths.data_dir, "always", "light", "medium", stamp="2099-01-01")
    assert _hint(paths.data_dir) == "never"


def test_a_malformed_counter_is_not_restarted_or_allowed_to_block_settings_saves(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    _commit(paths.database_path, "never")
    engine = create_database(paths.database_path)
    try:
        with create_session_factory(engine).begin() as session:
            row = session.get(AppSettingModel, "startup-screen-sequence-v1")
            assert row is not None
            row.value = "1.5"
        _commit(paths.database_path, "always")
        with create_session_factory(engine)() as session:
            row = session.get(AppSettingModel, "startup-screen-sequence-v1")
            assert row is not None and row.value == "1.5"
    finally:
        engine.dispose()
    assert (_saved(paths.database_path), _hint(paths.data_dir)) == ("always", "never")


def _write_newer_hint(database: Path, start: Any, attempted: Any, released: Any) -> None:
    """Tell the first process when the write has finished or is waiting on its lock."""

    def contended(_seconds: float) -> None:
        attempted.set()
        assert released.wait(30)

    startup_timings.time = SimpleNamespace(sleep=contended)
    settings_repository.datetime = Mock(wraps=datetime)
    settings_repository.datetime.now.return_value = datetime(2026, 1, 1, tzinfo=UTC)
    assert start.wait(30)
    _commit(database, "never")
    attempted.set()


def test_two_processes_cannot_replace_the_hint_between_comparison_and_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, commit_clock: Mock
) -> None:
    paths = _paths(tmp_path)
    context = multiprocessing.get_context("spawn")
    start, attempted, released = context.Event(), context.Event(), context.Event()
    newer = context.Process(
        target=_write_newer_hint, args=(paths.database_path, start, attempted, released)
    )

    def delayed(temporary: Path, path: Path) -> None:
        start.set()
        assert attempted.wait(30)
        os.replace(temporary, path)

    monkeypatch.setattr(startup_timings, "os", SimpleNamespace(replace=delayed))
    newer.start()
    try:
        _commit(paths.database_path, "always")
    finally:
        released.set()
        newer.join(30)
        if newer.is_alive():
            newer.kill()
            newer.join(10)
    assert start.is_set() and attempted.is_set() and newer.exitcode == 0
    assert (_saved(paths.database_path), _hint(paths.data_dir)) == ("never", "never")


def test_a_commit_sequence_orders_saves_even_if_the_clock_never_changes(
    tmp_path: Path, commit_clock: Mock
) -> None:
    paths = _paths(tmp_path)
    _commit(paths.database_path, "always")
    first = read_screen_hint(paths.data_dir)
    _commit(paths.database_path, "never")
    second = read_screen_hint(paths.data_dir)
    assert first is not None and second is not None and first.stamp == second.stamp
    assert first.sequence == 1 and second.sequence == 2
    assert _hint(paths.data_dir) == "never"
    # The first callback is delivered again, now without access to the database.
    save_screen_hint(
        paths.data_dir, "always", "light", "large", stamp=first.stamp, sequence=first.sequence
    )
    assert _hint(paths.data_dir) == "never"
    save_screen_hint(
        paths.data_dir, "slow", "light", "large", stamp=second.stamp, sequence=second.sequence
    )
    assert _hint(paths.data_dir) == "never"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing rules")
def test_a_reader_holding_the_hint_delays_the_write_but_does_not_drop_it(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _commit(paths.database_path, "always")
    engine = create_database(paths.database_path)
    try:
        # Another process reads the hint just then (Python opens it without FILE_SHARE_DELETE,
        # so it cannot be replaced while open); the read ends 80 ms later.
        reader = (paths.data_dir / "startup-screen.json").open("rb")
        timer = threading.Timer(0.08, reader.close)
        timer.start()
        try:
            with create_session_factory(engine).begin() as session:
                repository = UserSettingsRepository(session)
                repository.save(repository.load().model_copy(update={"startup_screen": "never"}))
        finally:
            timer.join()
            reader.close()
    finally:
        engine.dispose()
    assert sorted(item.name for item in paths.data_dir.glob(".startup-screen.json.*")) == []
    assert _hint(paths.data_dir) == "never"


def test_a_rolled_back_savepoint_writes_no_hint(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _commit(paths.database_path, "never")
    engine = create_database(paths.database_path)
    try:
        with create_session_factory(engine)() as session:
            repository = UserSettingsRepository(session)
            savepoint = session.begin_nested()
            repository.save(repository.load().model_copy(update={"startup_screen": "always"}))
            session.flush()
            savepoint.rollback()
            session.commit()
        assert (_saved(paths.database_path), _hint(paths.data_dir)) == ("never", "never")
        # A save inside a savepoint that is kept, in a transaction that commits, does write it.
        with create_session_factory(engine)() as session:
            repository = UserSettingsRepository(session)
            with session.begin_nested():
                repository.save(repository.load().model_copy(update={"startup_screen": "slow"}))
            session.commit()
    finally:
        engine.dispose()
    assert (_saved(paths.database_path), _hint(paths.data_dir)) == ("slow", "slow")
    hint = read_screen_hint(paths.data_dir)
    assert hint is not None and hint.sequence == 2


def test_a_rolled_back_outer_transaction_drops_a_kept_savepoints_hint(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _commit(paths.database_path, "never")
    engine = create_database(paths.database_path)
    try:
        with create_session_factory(engine)() as session:
            # A write first, so the savepoint nests inside a transaction SQLite has begun.
            session.add(
                AppSettingModel(key="probe-unrelated", value="1", updated_at=datetime.now(UTC))
            )
            session.flush()
            repository = UserSettingsRepository(session)
            with session.begin_nested():
                repository.save(repository.load().model_copy(update={"startup_screen": "always"}))
            session.rollback()
            session.commit()  # a later, empty commit of the same session
    finally:
        engine.dispose()
    assert (_saved(paths.database_path), _hint(paths.data_dir)) == ("never", "never")


def test_a_rehearsed_save_writes_no_hint(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _commit(paths.database_path, "never")
    engine = create_database(paths.database_path)
    try:
        factory = create_session_factory(engine)
        with rehearse(engine), factory() as session:
            repository = UserSettingsRepository(session)
            repository.save(repository.load().model_copy(update={"startup_screen": "always"}))
            session.commit()  # the rehearsal's savepoint; the rehearsal itself rolls back
    finally:
        engine.dispose()
    assert (_saved(paths.database_path), _hint(paths.data_dir)) == ("never", "never")


def test_the_hint_carries_the_commit_stamp(tmp_path: Path, commit_clock: Mock) -> None:
    paths = _paths(tmp_path)
    _commit(paths.database_path, "always")
    first = read_screen_hint(paths.data_dir)
    commit_clock.now.return_value += timedelta(seconds=1)
    _commit(paths.database_path, "never")
    second = read_screen_hint(paths.data_dir)
    assert first is not None and second is not None
    assert first.stamp is not None and second.stamp is not None
    assert first.stamp < second.stamp
    engine = create_database(paths.database_path)
    try:
        with create_session_factory(engine)() as session:
            committed = settings_repository.committed_screen_choices(session)
    finally:
        engine.dispose()
    assert committed.stamp == second.stamp
    assert committed.sequence == second.sequence
    choices = (committed.startup_screen, committed.theme, committed.font_size)
    assert choices == ("never", UserSettings().theme, UserSettings().font_size)
    assert second.choices == dict(
        zip(("startup_screen", "theme", "font_size"), choices, strict=True)
    )
