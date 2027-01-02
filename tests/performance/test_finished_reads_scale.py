"""Check the cost of returning a streamed Library-sized read to the SQLite pool."""

import gc
import sys
from math import inf
from pathlib import Path
from time import perf_counter

import pytest
from sqlalchemy import Engine, create_engine

from beatneat.db import sqlite_library
from beatneat.db.engine import create_database

pytestmark = pytest.mark.performance

_ROWS = 300_000
_BATCH = 1_000
_RUNS = 5


def _stream(engine: Engine) -> float:
    start = perf_counter()
    seen = 0
    with (
        engine.connect() as link,
        link.execution_options(stream_results=True)
        .exec_driver_sql("SELECT n, title FROM sample ORDER BY n")
        .yield_per(_BATCH) as result,
    ):
        for part in result.partitions():
            assert len(part) == _BATCH
            assert part[0][0] == seen + 1
            seen += len(part)
            assert part[-1] == (seen, f"Song {seen}")
    assert seen == _ROWS
    return perf_counter() - start


def _calls(engine: Engine) -> int:
    count = 0

    def note(_frame: object, event: str, _value: object) -> None:
        nonlocal count
        count += event in {"call", "c_call"}

    # Python's own clean-up would run the ends of older objects in between and count them too.
    collecting, before = gc.isenabled(), sys.getprofile()
    gc.collect()
    gc.disable()
    sys.setprofile(note)
    try:
        _stream(engine)
    finally:
        sys.setprofile(before)
        if collecting:
            gc.enable()
    return count


def test_streaming_a_large_library(tmp_path: Path) -> None:
    library = create_database(tmp_path / "library.sqlite")
    plain = create_engine(library.url, module=sqlite_library.dbapi())
    try:
        with library.begin() as link:
            link.exec_driver_sql("CREATE TABLE sample (n INTEGER PRIMARY KEY, title TEXT)")
            link.exec_driver_sql(
                "WITH RECURSIVE songs(n) AS (VALUES (1) UNION ALL "
                "SELECT n + 1 FROM songs WHERE n < ?) "
                "INSERT INTO sample SELECT n, 'Song ' || n FROM songs",
                (_ROWS,),
            )

        # The count decides: it is the same on every machine. The cleanup may take a few calls for
        # the statement, and none for a row or a batch of rows.
        for engine in (plain, library):
            _stream(engine)
        assert _calls(library) - _calls(plain) < _ROWS // _BATCH

        # The clock only guards against an accident that no call shows, such as a slow callback
        # inside SQLite. On a busy computer two identical engines differed by 13 %, so a close
        # limit would fail by chance. Other work can slow some runs, but not the best of all
        # repeats to three times the best of the other side, as the two take turns.
        best = dict.fromkeys((plain, library), inf)
        for run in range(_RUNS):
            for engine in reversed(best) if run % 2 else best:
                best[engine] = min(best[engine], _stream(engine))
        print(f"300k rows, best of {_RUNS}: plain {best[plain]}, pooled cleanup {best[library]}")
        assert best[library] <= 3 * best[plain]
    finally:
        plain.dispose()
        library.dispose()
