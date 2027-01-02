"""Search a long history after the background read has filled its disposable table."""

from pathlib import Path
from time import perf_counter

import pytest

from beatneat.application.activity_feed import read_activity
from beatneat.db.activity_search import song_index
from beatneat.db.engine import create_database, create_session_factory

pytestmark = pytest.mark.performance


def _load_the_readers(folder: Path) -> None:
    """Load the code of every kind of entry, so that the search below measures only the search.

    The first read of a process loads about 150 modules. That took four fifths of the measured
    time. A database of its own keeps the long history below unread until it is measured.
    """
    engine = create_database(folder / "empty.sqlite3")
    try:
        assert not read_activity(create_session_factory(engine), query="", offset=0).entries
    finally:
        engine.dispose()


def test_oldest_of_three_hundred_thousand_events(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "activity.sqlite3")
    factory = create_session_factory(engine)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("""
                WITH RECURSIVE numbers(n) AS (
                    VALUES(1) UNION ALL SELECT n+1 FROM numbers WHERE n<150000
                ), steps(i,phase) AS (VALUES (1,'STARTED'),(2,'COMPLETED'))
                INSERT INTO duplicate_recovery_events(operation_id,event_index,
                    transaction_kind,event_type,payload_document,occurred_at)
                SELECT printf('%032x',n),i,'duplicate_remove',phase,
                    json_object('source_path',printf('Music/Folder%06d/Song.mp3',n),
                        'message','Moved a copy','details',json_object(
                            'batch_operation_id',printf('%032x',n),
                            'destination','managed_recovery')),
                    datetime('2014-01-01',printf('+%d minutes',n))
                FROM numbers CROSS JOIN steps
            """)
        song_index(factory).update(factory)
        _load_the_readers(tmp_path)
        start = perf_counter()
        (oldest,) = read_activity(factory, query="folder000001", offset=0).entries
        elapsed = perf_counter() - start
        print(f"Activity search across 300,000 events: {elapsed:.3f}s")
        assert oldest.operation_ids == (f"{1:032x}",)
        assert elapsed < 1
    finally:
        engine.dispose()
