"""The Review spelling check remembers exactly which inventory and indexes it verified."""

import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import pytest
from sqlalchemy.engine import Connection, Engine
from tests.integration import test_rv6_verify_queue_documents as rv6

from beatneat.application import review_index_maintenance
from beatneat.application.review_index_maintenance import (
    REVIEW_CHECK_NAME,
    ReviewIndexMaintenance,
    verify_review_spelling_indexes,
)
from beatneat.automation import activity
from beatneat.db import review_spelling_index
from beatneat.db.engine import create_database, create_session_factory


def test_current_spelling_check_is_reused_until_inventory_changes_or_week_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "inventory.sqlite3"
    certificate = tmp_path / "spelling-check.json"
    engine = create_database(database)
    factory = create_session_factory(engine)
    original = review_spelling_index._grouping_matches
    visited: list[str] = []

    def matches(connection: Connection, index: review_spelling_index.SpellingIndex) -> bool:
        visited.append(index.name)
        return original(connection, index)

    monkeypatch.setattr(review_spelling_index, "_grouping_matches", matches)
    now = 2_000_000_000.0

    def check(time: float) -> None:
        verify_review_spelling_indexes(
            factory, database=database, certificate=certificate, now=time
        )

    try:
        check(now)
        assert visited == [index.name for index in review_spelling_index.SPELLING_INDEXES]
        assert certificate.is_file()
        visited.clear()
        check(now + 1)
        assert visited == []

        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE data_generations SET generation = generation + 1 WHERE name='inventory'"
            )
        check(now + 2)
        assert len(visited) == len(review_spelling_index.SPELLING_INDEXES)
        visited.clear()
        check(now + 2 + 7 * 24 * 60 * 60)
        assert len(visited) == len(review_spelling_index.SPELLING_INDEXES)
        visited.clear()

        # A restore can have the same definitions and counters. Its file has a new identity.
        engine.dispose()
        backup = database.with_name("backup.sqlite3")
        database.rename(backup)
        shutil.copyfile(backup, database)
        check(now + 3 + 7 * 24 * 60 * 60)
        assert len(visited) == len(review_spelling_index.SPELLING_INDEXES)
    finally:
        engine.dispose()


def test_closing_interrupts_projection_maintenance_after_the_server_becomes_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    ready = Event()
    entered = Event()
    reports: list[tuple[tuple[str, ...], str | None]] = []

    def long_check(connection: Connection, index: review_spelling_index.SpellingIndex) -> bool:
        entered.set()
        connection.exec_driver_sql(
            """
            WITH RECURSIVE work(n) AS (
                SELECT 1 UNION ALL SELECT n + 1 FROM work WHERE n < 100000000
            ) SELECT sum(n) FROM work
            """
        ).scalar_one()
        return True

    monkeypatch.setattr(review_spelling_index, "_grouping_matches", long_check)
    job = ReviewIndexMaintenance(
        create_session_factory(engine),
        database,
        tmp_path,
        ready=ready.is_set,
        may_write=lambda: True,
        report=lambda indexes, error: reports.append((indexes, error)),
    )
    job.start()
    try:
        assert not entered.wait(0.2)
        ready.set()
        assert entered.wait(10)
        job.stop()
        assert not job._thread.is_alive()
        assert not (tmp_path / REVIEW_CHECK_NAME).exists()
        assert reports == []
        with engine.connect() as connection:
            assert connection.exec_driver_sql("SELECT 1").scalar_one() == 1
    finally:
        job.stop()
        engine.dispose()


def test_foreground_review_read_defers_the_index_check_and_interrupts_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    busy = Event()
    visited: list[str] = []
    reports: list[tuple[tuple[str, ...], str | None]] = []
    job = ReviewIndexMaintenance(
        create_session_factory(engine),
        database,
        tmp_path,
        ready=lambda: True,
        may_write=lambda: True,
        report=lambda indexes, error: reports.append((indexes, error)),
        foreground_quiet=lambda _seconds: not busy.is_set(),
    )
    compare = review_spelling_index._grouping_matches

    def compares_while_a_read_arrives(
        connection: Connection, index: review_spelling_index.SpellingIndex
    ) -> bool:
        visited.append(index.name)
        busy.set()
        connection.exec_driver_sql(
            """
            WITH RECURSIVE work(n) AS (
                SELECT 1 UNION ALL SELECT n + 1 FROM work WHERE n < 4096
            ) SELECT sum(n) FROM work
            """
        ).scalar_one()
        return compare(connection, index)

    try:
        monkeypatch.setattr(
            review_spelling_index, "_grouping_matches", compares_while_a_read_arrives
        )
        busy.set()
        job._check()
        assert visited == []
        busy.clear()
        job._check()
        assert visited == [review_spelling_index.SPELLING_INDEXES[0].name]
        assert not (tmp_path / REVIEW_CHECK_NAME).exists()
        assert reports == []

        monkeypatch.setattr(review_spelling_index, "_grouping_matches", compare)
        busy.clear()
        job._check()
        assert (tmp_path / REVIEW_CHECK_NAME).is_file()
        assert reports == []
    finally:
        engine.dispose()


def test_completed_reads_restart_the_foreground_quiet_period(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100.0
    monkeypatch.setattr(activity.time, "monotonic", lambda: now)
    registry = activity.ActivityRegistry()
    assert registry.idle_for(1.0)

    with registry.track("review.queue", transport="http"):
        assert not registry.idle_for(1.0)
        now += 0.1
    assert not registry.idle_for(1.0)
    now += 1.0
    assert registry.idle_for(1.0)


# 0.8.65: a check beside the owner's own saves. Before, its comparison was one statement that could
# write, so it needed the write lock even with nothing to repair: a save that held the database for
# more than 0.2 s, or that committed while the check read, failed it with "database is locked", and
# the desktop said that Review's evidence could not be checked.

_BROKEN = review_spelling_index.ARTIST_INDEX.name
type _Reports = list[tuple[tuple[str, ...], str | None]]


def _job(
    engine: Engine,
    folder: Path,
    reports: _Reports,
    quiet: Callable[[float], bool] = lambda _seconds: True,
) -> ReviewIndexMaintenance:
    return ReviewIndexMaintenance(
        create_session_factory(engine),
        folder / "inventory.sqlite3",
        folder,
        ready=lambda: True,
        may_write=lambda: True,
        report=lambda indexes, error: reports.append((indexes, error)),
        foreground_quiet=quiet,
    )


def _small_library(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Engine:
    """Three tracks with their proposals: the check has release projections to compare."""

    monkeypatch.setattr(rv6, "_TRACKS", 3)
    return rv6._library(folder)


def _save(engine: Engine) -> None:
    """The owner's save, which fails at once when anything else holds the database."""

    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA busy_timeout = 0")
        try:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            connection.exec_driver_sql(
                "UPDATE data_generations SET generation = generation + 1 WHERE name = 'inventory'"
            )
            connection.commit()
        finally:
            connection.exec_driver_sql("PRAGMA busy_timeout = 30000")


@contextmanager
def _long_save(engine: Engine) -> Iterator[None]:
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        yield
        connection.rollback()


def _break_an_index(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.exec_driver_sql(f"DROP INDEX {_BROKEN}")


def _index_exists(engine: Engine) -> bool:
    with engine.connect() as connection:
        found: object = connection.exec_driver_sql(
            "SELECT count(*) FROM sqlite_schema WHERE name = ?", (_BROKEN,)
        ).scalar_one()
    return found == 1


def test_a_check_with_nothing_to_repair_ends_beside_a_long_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _small_library(tmp_path, monkeypatch)
    reports: _Reports = []
    job = _job(engine, tmp_path, reports)
    try:
        with _long_save(engine):
            assert job._check() == review_index_maintenance._CHECK_INTERVAL
        assert reports == []
        assert (tmp_path / REVIEW_CHECK_NAME).is_file()
    finally:
        engine.dispose()


@pytest.mark.parametrize("broken", [False, True], ids=["nothing differs", "an index is missing"])
def test_a_save_while_the_check_compares_neither_waits_nor_fails_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: bool
) -> None:
    engine = _small_library(tmp_path, monkeypatch)
    reports: _Reports = []
    saved: list[bool] = []
    compare = review_index_maintenance.release_projection_differences

    def compares_beside_a_save(
        connection: Connection, *, after: int = 0
    ) -> tuple[tuple[str, ...], int]:
        result = compare(connection, after=after)
        _save(engine)
        saved.append(True)
        return result

    monkeypatch.setattr(
        review_index_maintenance, "release_projection_differences", compares_beside_a_save
    )
    try:
        if broken:
            _break_an_index(engine)
        job = _job(engine, tmp_path, reports)
        assert job._check() == review_index_maintenance._CHECK_INTERVAL
        assert saved == [True]
        assert reports == ([((_BROKEN,), None)] if broken else [])
        assert _index_exists(engine)
    finally:
        engine.dispose()


def test_a_repair_waits_quietly_for_a_held_database_and_tells_the_owner_only_when_it_stays_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert review_index_maintenance.LOCKED_TRIES_REPORTED == 30
    monkeypatch.setattr(review_index_maintenance, "LOCKED_TRIES_REPORTED", 3)
    engine = _small_library(tmp_path, monkeypatch)
    reports: _Reports = []
    job = _job(engine, tmp_path, reports)
    later = review_index_maintenance._RETRY_INTERVAL
    try:
        _break_an_index(engine)
        with _long_save(engine):
            assert [job._check(), job._check()] == [later, later]
            assert reports == []
        assert job._check() == review_index_maintenance._CHECK_INTERVAL
        assert reports == [((_BROKEN,), None)]
        assert _index_exists(engine)

        # The tries are counted anew after a check that ended, and the owner is told once.
        reports.clear()
        _break_an_index(engine)
        (tmp_path / REVIEW_CHECK_NAME).unlink(missing_ok=True)
        with _long_save(engine):
            assert [job._check() for _ in range(4)] == [later] * 4
        assert reports == [((), "OperationalError")]
    finally:
        engine.dispose()


def test_a_busy_trigger_repair_retries_in_a_minute(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import event

    from beatneat.db.trigger_health import inspect_startup_triggers, release_projections_trusted

    engine = _small_library(tmp_path, monkeypatch)
    reports: _Reports = []
    job = _job(engine, tmp_path, reports)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP TRIGGER trg_review_release_projection_update")

        @event.listens_for(engine, "checkout")
        def short_wait(driver, *_args):
            driver.execute("PRAGMA busy_timeout=1")

        with _long_save(engine):
            inspect_startup_triggers(engine)
            assert not release_projections_trusted(engine)
            assert job._check() == review_index_maintenance._RETRY_INTERVAL == 60
            assert not reports
        assert job._check() == review_index_maintenance._CHECK_INTERVAL
        assert release_projections_trusted(engine)
        assert reports == [
            (("trg_review_release_projection_update", "review_release_projections"), None)
        ]
    finally:
        engine.dispose()


def test_a_failure_of_another_kind_is_reported_at_once_and_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _small_library(tmp_path, monkeypatch)
    reports: _Reports = []
    job = _job(engine, tmp_path, reports)

    def fails(_connection: Connection) -> tuple[str, ...]:
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(review_index_maintenance, "mismatched_spelling_indexes", fails)
    try:
        for _ in range(2):
            assert job._check() == review_index_maintenance._RETRY_INTERVAL
        assert reports == [((), "RuntimeError")]
    finally:
        engine.dispose()


def test_the_user_takes_the_database_back_from_a_running_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _small_library(tmp_path, monkeypatch)
    reports: _Reports = []
    asked = Event()
    job = _job(engine, tmp_path, reports, quiet=lambda _seconds: not asked.is_set())
    rebuild = review_index_maintenance.rebuild_spelling_indexes

    def the_user_asks_meanwhile(connection: Connection, names: tuple[str, ...]) -> tuple[str, ...]:
        rebuilt = rebuild(connection, names)
        asked.set()
        connection.exec_driver_sql(
            """
            WITH RECURSIVE work(n) AS (
                SELECT 1 UNION ALL SELECT n + 1 FROM work WHERE n < 100000000
            ) SELECT sum(n) FROM work
            """
        ).scalar_one()
        return rebuilt

    try:
        _break_an_index(engine)
        with monkeypatch.context() as patch:
            patch.setattr(
                review_index_maintenance, "rebuild_spelling_indexes", the_user_asks_meanwhile
            )
            assert job._check() == review_index_maintenance._ADMISSION_POLL
        _save(engine)
        assert reports == []
        assert not _index_exists(engine)

        asked.clear()
        assert job._check() == review_index_maintenance._CHECK_INTERVAL
        assert reports == [((_BROKEN,), None)]
        assert _index_exists(engine)
    finally:
        engine.dispose()
