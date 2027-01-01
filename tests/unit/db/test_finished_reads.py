"""A partially read SQLite statement must not cross a pool checkout."""

from __future__ import annotations

import gc
import logging
import sqlite3
import subprocess
import sys
import threading
import weakref
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from sqlalchemy import Engine, select, text, union, union_all
from sqlalchemy.exc import ProgrammingError, ResourceClosedError
from sqlalchemy.orm import Session

from beatneat.application import deep_check_facts
from beatneat.application.worker_reads import worker_session_factory
from beatneat.automation.browser_review.reads import read_session_factory, timed_call
from beatneat.db import navidrome_moves, newer_playlist_changes, rename_batches, sqlite_library
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_selection import InventorySelection
from beatneat.db.models import AppSettingModel, InventoryRecordModel
from beatneat.db.rehearsal import rehearse

_READ = "SELECT n FROM sample"
_PLAN = "EXPLAIN QUERY PLAN SELECT * FROM sample a, sample b, sample c, sample d"
_COLUMNS = "PRAGMA table_info(app_settings)"
# Another thread ends the session, or closes the whole library, while a read is inside SQLite.
# The query calls a Python function for each row, as the library's own SQL does.
_ENDED_ELSEWHERE = """
import sqlite3, sys, threading
from sqlalchemy import text
from beatneat.application.worker_reads import worker_session_factory
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database, create_session_factory

path, driver, ending = sys.argv[1:]
if driver == "python":
    sqlite_library.dbapi = lambda: sqlite3
library = create_database(path)
sessions = create_session_factory(library)
readers = worker_session_factory(path) if ending == "worker" else sessions
query = text(
    "WITH RECURSIVE s(n) AS (VALUES (1) UNION ALL SELECT n + 1 FROM s WHERE n < 20000) "
    "SELECT note(n) FROM s"
)
for _ in range(5):
    opened, seen, inside = [], [], threading.Event()

    def note(number):
        inside.set()
        return number

    def read():
        session = readers()
        opened.append(session)
        session.connection().connection.driver_connection.create_function("note", 1, note)
        seen.extend(session.scalars(query))
        session.close()

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    assert inside.wait(30)
    if ending == "exit":
        break
    library.dispose() if ending == "dispose" else opened[0].close()
    reader.join()
    assert seen == list(range(1, 20001))
    with sessions.begin() as session:
        session.execute(text("INSERT INTO sample SELECT max(n) + 1 FROM sample"))
print("done", flush=True)
"""


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Engine]:
    engine = create_database(tmp_path / "library.sqlite")
    try:
        with engine.begin() as link:
            link.exec_driver_sql("CREATE TABLE sample(n INTEGER PRIMARY KEY)")
            link.exec_driver_sql("INSERT INTO sample VALUES (1), (2), (3), (4)")
        yield engine
    finally:
        engine.dispose()


def _retired(rows: Any) -> None:
    with pytest.raises(
        (ProgrammingError, ResourceClosedError, *sqlite_library.error_types()), match=r"(?i)closed"
    ):
        rows.fetchone()


@pytest.mark.parametrize(
    "route", ["select", "plan", "columns", "error", "cursor", "execute", "raw_pool"]
)
def test_next_borrower_reads_and_writes_the_latest_commit(library: Engine, route: str) -> None:
    sessions = create_session_factory(library)
    # Keep the writer checked out so the only available connection is the old reader.
    with library.connect() as writer:
        if route == "raw_pool":
            raw = library.raw_connection()
            try:
                rows = raw.execute(_READ)
                rows.fetchone()
            finally:
                raw.close()
        else:
            try:
                with sessions() as session:
                    driver = session.connection().connection.driver_connection
                    if route == "cursor":
                        rows = driver.cursor().execute(_READ)
                    elif route == "execute":
                        rows = driver.execute(_READ)
                    else:
                        query = {"plan": _PLAN, "columns": _COLUMNS}.get(route, _READ)
                        rows = session.execute(text(query))
                    rows.fetchone()
                    if route == "error":
                        raise ValueError("stopped while reading")
            except ValueError as exc:
                assert route == "error" and str(exc) == "stopped while reading"
        writer.exec_driver_sql("INSERT INTO sample VALUES (5)")
        writer.commit()
        with sessions.begin() as session:
            count = session.scalar(text("SELECT count(*) FROM sample"))
            session.execute(text("INSERT INTO sample VALUES (6)"))
        assert count == 5
        assert writer.scalar(text("SELECT count(*) FROM sample")) == 6
        _retired(rows)


def test_browser_read_pool_moves_between_threads(library: Engine) -> None:
    reads = read_session_factory(Path(str(library.url.database)), None)

    def abandon() -> Any:
        with reads() as session:
            assert session.scalar(text("PRAGMA query_only")) == 1
            rows = session.execute(text(_READ))
            rows.fetchone()
            return rows

    def latest() -> int:
        with reads() as session:
            return session.scalar(text("SELECT count(*) FROM sample"))

    try:
        with ThreadPoolExecutor(1) as first, ThreadPoolExecutor(1) as second:
            rows = first.submit(timed_call, abandon).result()[0]
            with library.begin() as writer:
                writer.exec_driver_sql("INSERT INTO sample VALUES (5)")
            assert second.submit(timed_call, latest).result()[0] == 5
            _retired(rows)
    finally:
        reads.kw["bind"].dispose()


def test_another_checkout_and_rehearsal_sessions_leave_live_streams_alone(library: Engine) -> None:
    sessions = create_session_factory(library)
    with sessions() as reader:
        rows = reader.execute(text(_READ)).yield_per(1)
        assert rows.fetchone() == (1,)
        with sessions() as other:
            abandoned = other.execute(text(_READ))
            abandoned.fetchone()
        _retired(abandoned)
        assert rows.all() == [(2,), (3,), (4,)]
    with rehearse(library), sessions() as reader:
        rows = reader.execute(text(_READ))
        assert rows.fetchone() == (1,)
        with sessions() as other:
            assert other.scalar(text("SELECT count(*) FROM sample")) == 4
        assert rows.all() == [(2,), (3,), (4,)]


def test_python_driver_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sqlite_library, "dbapi", lambda: sqlite3)
    engine = create_database(tmp_path / "fallback.sqlite")
    try:
        with engine.connect() as connection:
            rows = connection.exec_driver_sql("SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3")
            rows.fetchone()
        _retired(rows)
    finally:
        engine.dispose()


def test_move_match_releases_the_generator(monkeypatch: pytest.MonkeyPatch) -> None:
    paths = (name for name in ("one", "two"))
    monkeypatch.setattr(navidrome_moves, "moved_paths_since", lambda *_: paths)
    assert navidrome_moves.moved_since(Mock(), Mock(), lambda name: name == "one")
    assert next(paths, None) is None


def test_playlist_match_releases_the_generator(monkeypatch: pytest.MonkeyPatch) -> None:
    edit = SimpleNamespace(path=Path("list.m3u"), shared_base=None)
    changes = (item for item in (1, 2))
    monkeypatch.setattr(newer_playlist_changes, "newer_order", lambda *_: False)
    monkeypatch.setattr(newer_playlist_changes, "_others_changes", lambda *_: changes)
    monkeypatch.setattr(newer_playlist_changes, "_edits", lambda *_: ({},))
    monkeypatch.setattr(newer_playlist_changes.PlaylistEdit, "from_document", lambda _: edit)
    assert newer_playlist_changes._changed_by_another(Mock(), edit, datetime.now(UTC), "abc")
    assert next(changes, None) is None


def test_selection_end_releases_the_result_before_the_session(library: Engine) -> None:
    with Session(library) as session:
        rows = session.execute(text("SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3"))
        source = Mock(execute=Mock(return_value=rows))
        with closing(
            InventorySelection(None).rows(source, select(InventoryRecordModel.id))
        ) as items:
            assert next(items) == (1,)
        assert rows.closed


def test_rename_estimate_releases_the_result_on_return(library: Engine) -> None:
    with Session(library) as session:
        rows = session.execute(
            text("SELECT :sample UNION ALL SELECT '{}'"),
            {"sample": '{"storage":"local","bytes_per_second":42}'},
        )
        provider = Mock()
        provider.return_value.connection.return_value.exec_driver_sql.return_value = rows
        with_provider = Mock(return_value=closing(provider()))
        assert rename_batches.last_speed(with_provider, "local") == 42
        assert rows.closed


def test_check_estimate_releases_the_result_on_error(library: Engine) -> None:
    with Session(library) as session:
        rows = session.execute(text("SELECT 'bad', NULL UNION ALL SELECT '{}', NULL"))
        source = Mock(execute=Mock(return_value=rows))
        with pytest.raises(ValueError, match="interrupted"), pytest.MonkeyPatch.context() as patch:
            patch.setattr(
                deep_check_facts, "_document", Mock(side_effect=ValueError("interrupted"))
            )
            deep_check_facts.reading_seconds(source, 10)
        assert rows.closed


def test_orm_result_cannot_leak_a_prefetched_partial_page(library: Engine) -> None:
    # ORM rows in the current batch can still be buffered above the SQLite cursor.
    sessions = create_session_factory(library)
    with sessions() as session:
        rows = session.execute(
            select(InventoryRecordModel.id)
            .from_statement(text("SELECT n AS id FROM sample"))
            .execution_options(yield_per=3)
        )
        assert rows.fetchone() == (1,)
    _retired(rows)


@pytest.mark.parametrize("combine", [union, union_all])
def test_several_selects_in_one_read(library: Engine, combine: Any) -> None:
    # SQLAlchemy returns another kind of result for a union: one without weak references.
    sessions = create_session_factory(library)
    with sessions.begin() as session:
        moment = datetime.now(UTC)
        for name in ("one", "two", "three"):
            session.add(AppSettingModel(key=f"sample {name}", value="1", updated_at=moment))
    names = select(AppSettingModel.key).where(AppSettingModel.key.startswith("sample "))
    query = combine(
        names.where(AppSettingModel.key != "sample two"),
        names.where(AppSettingModel.key == "sample two"),
    )
    with library.connect() as writer:
        with sessions() as session:
            assert sorted(session.scalars(query)) == ["sample one", "sample three", "sample two"]
            rows = session.execute(query)
            assert rows.fetchone() is not None
        _retired(rows)
        writer.exec_driver_sql("INSERT INTO sample VALUES (5)")
        writer.commit()
        with sessions.begin() as session:
            assert session.scalar(text("SELECT count(*) FROM sample")) == 5
            session.execute(text("INSERT INTO sample VALUES (6)"))


def test_rename_page_releases_rows_when_stopped(library: Engine) -> None:
    with Session(library) as session:
        rows = session.execute(text("SELECT 0, '{}' UNION ALL SELECT 1, '{}'"))
        source = Mock()
        source.connection.return_value.exec_driver_sql.return_value = rows
        header = {"pages": [[rename_batches.digest("{}")]]}
        with closing(rename_batches.albums(source, "sample", header, 0, 2)) as pages:
            assert next(pages) == (0, {})
        assert rows.closed


def test_a_worker_read_that_ends_early_logs_no_error(
    library: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    # A worker keeps no connection, so SQLite is closed before the session ends its results.
    reads = worker_session_factory(str(library.url.database))
    query = select(InventoryRecordModel.id).from_statement(text("SELECT n AS id FROM sample"))
    with caplog.at_level(logging.WARNING):
        with reads() as session:
            rows = session.execute(query.execution_options(yield_per=2))
            assert rows.fetchone() == (1,)
            unread = session.execute(query)
        _retired(rows)
        _retired(unread)
    assert [record.getMessage() for record in caplog.records] == []


@pytest.mark.parametrize("driver", ["chosen", "python"])
@pytest.mark.parametrize("ending", ["session", "worker", "dispose", "exit"])
def test_a_read_goes_on_when_another_thread_ends_it(
    library: Engine, driver: str, ending: str
) -> None:
    # In a process of its own: closing the cursor here can end or freeze the whole process.
    database = str(library.url.database)
    library.dispose()
    child = subprocess.run(
        [sys.executable, "-c", _ENDED_ELSEWHERE, database, driver, ending],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (child.returncode, child.stdout) == (0, "done\n"), child.stderr[-2000:]


def test_a_connection_left_to_its_reader_is_not_used_again(library: Engine) -> None:
    sessions = create_session_factory(library)
    begun, ended = threading.Event(), threading.Event()
    seen: list[int] = []
    kept: list[Any] = []

    def read() -> None:
        session = sessions()
        session.execute(text("INSERT INTO sample VALUES (5)"))
        rows = session.connection().exec_driver_sql(_READ)
        seen.append(rows.fetchone()[0])
        kept.extend((session, session.connection().connection.driver_connection))
        begun.set()
        assert ended.wait(30)
        seen.extend(row[0] for row in rows)

    reader = threading.Thread(target=read)
    reader.start()
    assert begun.wait(30)
    session, driver = kept
    kept.clear()
    try:
        session.close()
        for use, *values in (("cursor",), ("commit",), ("execute", _READ)):
            with pytest.raises(sqlite_library.error_types(), match="Another thread still reads"):
                getattr(driver, use)(*values)
    finally:
        ended.set()
        reader.join()
    assert seen == [1, 2, 3, 4, 5]
    # The reader has dropped its cursor: SQLite closes the connection without the new row.
    gone = weakref.ref(driver)
    del driver, session
    gc.collect()
    assert gone() is None
    with sessions.begin() as fresh:
        assert fresh.scalar(text("SELECT count(*) FROM sample")) == 4
        fresh.execute(text("INSERT INTO sample VALUES (6)"))


def test_a_read_of_an_ended_thread_is_finished(library: Engine) -> None:
    kept: list[Any] = []

    def read() -> None:
        session = create_session_factory(library)()
        rows = session.connection().exec_driver_sql(_READ)
        rows.fetchone()
        kept.extend((session, rows, session.connection().connection.driver_connection))

    reader = threading.Thread(target=read)
    reader.start()
    reader.join()
    session, rows, driver = kept
    session.close()
    _retired(rows)
    with library.connect() as again:
        assert again.connection.driver_connection is driver


def test_a_read_leaves_no_circle_for_the_collector(tmp_path: Path) -> None:
    """Looking which threads still run gave the frame of that very call, which held itself: every
    read that ended early left its whole chain of calls, and what they used, in memory."""

    engine = create_database(tmp_path / "library.sqlite")
    try:
        with engine.connect() as link:
            link.exec_driver_sql("SELECT 1").all()
        gc.collect()
        gc.disable()
        try:
            for _again in range(3):
                with engine.connect() as link:
                    # One row is left, so the read is still open when the connection goes back.
                    read = link.exec_driver_sql("SELECT 1 UNION ALL SELECT 2")
                    assert read.fetchone() == (1,)
                del read
            kept = gc.collect()
        finally:
            gc.enable()
    finally:
        engine.dispose()
    assert kept == 0
