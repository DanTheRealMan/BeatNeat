"""0.8.64 review, fourth round: the start-up window's hint beside the database follows the
committed setting: an older commit never replaces a newer commit's hint, a reader holding the
file only delays the write, and a save that is rolled back (a savepoint, a rehearsal) writes
nothing.

Synthetic databases in a temporary folder; no Qt.
"""

from __future__ import annotations

import sys
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.application.startup_timings import load_screen_hint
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


def test_an_older_commit_never_replaces_a_newer_commits_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    _commit(paths.database_path, "slow")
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
        _commit(paths.database_path, "never")  # a newer commit, whose hint is written first
        assert _hint(paths.data_dir) == "never"
    finally:
        release.set()
        older.join(30)
    assert (_saved(paths.database_path), _hint(paths.data_dir)) == ("never", "never")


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


def test_the_hint_carries_the_commit_stamp(tmp_path: Path) -> None:
    from beatneat.application.startup_timings import read_screen_hint

    paths = _paths(tmp_path)
    _commit(paths.database_path, "always")
    first = read_screen_hint(paths.data_dir)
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
    choices = (committed.startup_screen, committed.theme, committed.font_size)
    assert choices == ("never", UserSettings().theme, UserSettings().font_size)
    assert second.choices == dict(
        zip(("startup_screen", "theme", "font_size"), choices, strict=True)
    )
