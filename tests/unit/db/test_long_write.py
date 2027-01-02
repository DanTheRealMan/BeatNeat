"""0.9.13: one long change to the library database, and what every other write hears meanwhile."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from beatneat.application.database_maintenance import DatabaseMaintenanceService
from beatneat.db.engine import (
    create_database,
    create_session_factory,
    database_path_of,
    resolved_database_path,
)
from beatneat.db.writer_lease import (
    LongWriteError,
    WriterLease,
    WriterLeaseUnavailableError,
    live_holder,
)

_WHAT = "BeatNeat is moving everything."
_WRITE = "INSERT INTO app_settings (key,value,updated_at) VALUES (:key,'1','2026-05-04')"


@pytest.fixture
def writer(tmp_path: Path) -> Iterator[tuple[Engine, WriterLease]]:
    engine = create_database(tmp_path / "library.sqlite3")
    lease = WriterLease(engine, kind="desktop app", heartbeat_seconds=0.05)
    assert lease.start()
    try:
        yield engine, lease
    finally:
        lease.stop()
        engine.dispose()


def _elsewhere(work: Any) -> tuple[threading.Thread, dict[str, Any]]:
    """What another thread hears, and how long it took to hear it."""

    heard: dict[str, Any] = {}

    def run() -> None:
        began = time.monotonic()
        try:
            heard["answer"] = work()
        except Exception as error:
            heard["error"] = error
        heard["seconds"] = time.monotonic() - began

    thread = threading.Thread(target=run)
    thread.start()
    return thread, heard


def _write(engine: Engine, key: str) -> None:
    with engine.begin() as connection:
        connection.execute(text(_WRITE), {"key": key})


def _lock(engine: Engine) -> None:
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def test_another_write_is_told_at_once(writer: tuple[Engine, WriterLease]) -> None:
    engine, lease = writer
    with lease.long_write(_WHAT, lambda: 41.2) as change, engine.begin() as connection:
        connection.execute(text(_WRITE), {"key": "long"})
        change.begun()
        thread, heard = _elsewhere(lambda: _write(engine, "other"))
        thread.join(5)
        error = heard["error"]
        assert isinstance(error, LongWriteError)
        assert (error.code, error.retry_after_seconds) == ("writer_busy", 42)
        assert str(error).startswith(_WHAT) and "about 42 more seconds" in str(error)
        assert heard["seconds"] < 1
        # So is one that asks for the write lock first.
        thread, heard = _elsewhere(lambda: _lock(engine))
        thread.join(5)
        assert isinstance(heard["error"], LongWriteError) and heard["seconds"] < 1
        thread, heard = _elsewhere(lambda: lease.writes_admitted())
        thread.join(5)
        assert heard["answer"] is False
        connection.execute(text(_WRITE), {"key": "long too"})
    _write(engine, "after")
    assert lease.writes_admitted()


def test_the_window_never_stands_still(writer: tuple[Engine, WriterLease]) -> None:
    """The window's thread is this one: it writes before and after the long change began."""

    engine, lease = writer
    ready, go, end = threading.Event(), threading.Event(), threading.Event()

    def long_change() -> None:
        with lease.long_write(_WHAT, lambda: 5) as change, engine.begin() as connection:
            connection.execute(text(_WRITE), {"key": "long"})
            ready.set()
            go.wait(5)
            change.begun()
            ready.set()
            end.wait(5)

    thread, heard = _elsewhere(long_change)
    try:
        assert ready.wait(5)
        ready.clear()
        for step in range(2):
            began = time.monotonic()
            with pytest.raises(LongWriteError):
                _write(engine, "window")
            assert time.monotonic() - began < 0.25
            if not step:
                go.set()
                assert ready.wait(5)
        # Nothing that the window asks its writer waits for the database either.
        time.sleep(0.2)  # some heartbeats
        began = time.monotonic()
        assert lease.acquisition_identity() is not None and lease.observe() is not None
        assert time.monotonic() - began < 0.25
    finally:
        go.set()
        end.set()
        thread.join(5)
    assert "error" not in heard


def test_a_write_on_its_way_is_not_disturbed(writer: tuple[Engine, WriterLease]) -> None:
    engine, lease = writer
    begun, go = threading.Event(), threading.Event()

    def two_steps() -> None:
        with engine.begin() as connection:
            connection.execute(text(_WRITE), {"key": "first"})
            begun.set()
            go.wait(5)
            connection.execute(text(_WRITE), {"key": "second"})

    thread, heard = _elsewhere(two_steps)
    assert begun.wait(5)
    with lease.long_write(_WHAT, lambda: 5) as change:
        go.set()
        with engine.begin() as connection:
            connection.execute(text(_WRITE), {"key": "long"})
            change.begun()
    thread.join(5)
    assert "error" not in heard
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM app_settings WHERE value='1'")) == 3


def test_a_run_saves_its_own_state_afterwards(writer: tuple[Engine, WriterLease]) -> None:
    engine, lease = writer

    def patient() -> None:
        with lease.patient():
            _write(engine, "run")

    with lease.long_write(_WHAT, lambda: 5) as change, engine.begin() as connection:
        connection.execute(text(_WRITE), {"key": "long"})
        change.begun()
        thread, heard = _elsewhere(patient)
        time.sleep(0.2)
        assert not heard
    thread.join(5)
    assert "error" not in heard


def test_only_one_long_change(writer: tuple[Engine, WriterLease]) -> None:
    _engine, lease = writer
    with lease.long_write(_WHAT, lambda: 5):
        with pytest.raises(LongWriteError), lease.long_write("Another one.", lambda: 5):
            raise AssertionError("two at once")
        assert lease.long_write_refusal() is None  # its own thread goes on


def test_the_lease_stays_fresh(writer: tuple[Engine, WriterLease]) -> None:
    engine, lease = writer
    old = text("UPDATE writer_leases SET heartbeat_at='2020-01-01T00:00:00+00:00'")
    with lease.long_write(_WHAT, lambda: 5), engine.begin() as connection:
        connection.execute(old)
        lease.keep_in(connection)
    with engine.connect() as connection:
        beat = connection.scalar(text("SELECT heartbeat_at FROM writer_leases"))
    assert not str(beat).startswith("2020")


def test_a_second_program_is_told_who_writes(
    writer: tuple[Engine, WriterLease], tmp_path: Path
) -> None:
    """It asked for the write lock first, and so it waited until the change was done."""

    engine, _lease = writer
    second = create_database(tmp_path / "library.sqlite3")
    other = WriterLease(second, kind="automation API server", acquire_in_background=False)
    other.before_acquire = lambda: None
    try:
        with engine.begin() as connection:
            connection.execute(text(_WRITE), {"key": "long"})
            began = time.monotonic()
            assert not other.start()
            with pytest.raises(WriterLeaseUnavailableError, match="desktop app"):
                _write(second, "second")
            other.stop()  # It has nothing to give back.
            assert time.monotonic() - began < 2
    finally:
        other.stop()
        second.dispose()


def test_the_place_of_the_database_is_looked_up_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every request asks for it. Right after a large change each look at the file held up the
    whole program for a tenth of a second."""

    file = tmp_path / "library.sqlite3"
    engine = create_database(file)
    sessions = create_session_factory(engine)
    looked: list[str] = []
    look = os.path.realpath

    def counted(path: Any, **options: Any) -> Any:
        looked.append(os.fspath(path))
        return look(path, **options)

    try:
        assert database_path_of(sessions) == file.resolve()
        monkeypatch.setattr(os.path, "realpath", counted)
        assert database_path_of(sessions) == file.resolve()
        looked.clear()
        for _request in range(3):
            assert database_path_of(sessions) is not None
            DatabaseMaintenanceService(file, tmp_path)
            live_holder(file)
        assert str(file) not in looked
    finally:
        engine.dispose()


def test_a_place_that_depends_on_the_folder_of_now_is_looked_up_each_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        monkeypatch.chdir(tmp_path / name)
        assert resolved_database_path(Path("library.sqlite3")) == (
            tmp_path.resolve() / name / "library.sqlite3"
        )
