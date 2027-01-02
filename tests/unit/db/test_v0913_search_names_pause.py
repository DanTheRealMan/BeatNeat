"""0.9.13: reading the names of every past write for the search leaves the window its turns.

It starts when Activity is opened first, and on a large library it goes on while the next pages
are opened."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from beatneat.db import activity_search
from beatneat.db.activity_search import SongIndex
from beatneat.db.engine import create_database, create_session_factory

PAGE = 4
WRITES = 3 * PAGE + 1


def _removals(path: Path, count: int) -> Engine:
    engine = create_database(path)
    with engine.begin() as connection:
        for number in range(count):
            for index, event in enumerate(("STARTED", "COMPLETED"), start=1):
                connection.exec_driver_sql(
                    "INSERT INTO duplicate_recovery_events(operation_id, event_index,"
                    " transaction_kind, event_type, payload_document, occurred_at) VALUES (?, ?,"
                    " 'duplicate_remove', ?, json_object('source_path', ?, 'message', 'Moved',"
                    " 'details', json_object('destination', 'managed_recovery')),"
                    " datetime('2026-01-01'))",
                    (f"{number:032x}", index, event, f"Music/Folder {number}/Song.mp3"),
                )
    return engine


def test_the_reader_of_the_names_pauses_after_each_page_and_holds_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _removals(tmp_path / "activity.sqlite3", WRITES)
    factory = create_session_factory(engine)
    reading: list[Session] = []

    @contextmanager
    def watched() -> Iterator[Session]:
        with factory() as session:
            reading.append(session)
            yield session
            reading.remove(session)

    names_read = SongIndex()
    pauses: list[tuple[int, bool, int]] = []

    def pause() -> None:
        free = names_read.lock.acquire(blocking=False)
        if free:
            names_read.lock.release()
        names = names_read._table.execute("SELECT count(*) FROM songs").fetchone()[0]
        pauses.append((names, free, len(reading)))

    monkeypatch.setattr(activity_search, "_PAGE", PAGE)
    monkeypatch.setattr(activity_search, "pause_for_gui", pause, raising=False)
    update: Any = names_read.update
    update(watched)
    # One pause between two pages, with the lock free and no read of the library open.
    assert pauses == [(PAGE * page, True, 0) for page in range(1, WRITES // PAGE + 1)]
    matches, older, count = names_read.search("song", (), duplicates=False, limit=50, offset=0)
    assert (matches, len(older), count) == (set(), WRITES, WRITES)

    # Nothing new: one look, and no wait.
    pauses.clear()
    update(watched)
    assert not pauses
    engine.dispose()


def test_a_page_of_names_is_short_enough_for_a_busy_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """400 writes held the interpreter for 33 ms at a time, and the pause after them is 25 ms at
    most: a page that opened meanwhile took up to four times as long."""

    engine = _removals(tmp_path / "activity.sqlite3", 201)
    names_read = SongIndex()
    read = [0]

    def pause() -> None:
        read.append(names_read._table.execute("SELECT count(*) FROM songs").fetchone()[0])

    monkeypatch.setattr(activity_search, "pause_for_gui", pause, raising=False)
    names_read.update(create_session_factory(engine))
    assert len(read) > 1 and max(after - before for before, after in pairwise(read)) <= 50
    engine.dispose()
