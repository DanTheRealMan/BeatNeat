"""0.9.13: an index of very many names leaves Python's garbage collection nothing to walk through.

The collection runs in the window's own thread. An index of 300,000 songs, which a worker had just
finished, was 650,000 new objects for it: up to a third of a second in which no typed letter
showed. Not measured in seconds here: how many objects and references the collection would meet."""

from __future__ import annotations

import gc
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import Event
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from beatneat.domain.library import InventoryFilter
from beatneat.ui import local_suggestions
from beatneat.ui.local_choices import CountedNames, Names, best_rows, folded
from beatneat.ui.local_lookups import LibraryIndex, read_index

SONGS = 30_000
# A piece that is sorted at once may be new objects for a moment. All names together may not.
AT_ONCE = 20_000


@pytest.fixture(scope="module")
def library() -> Iterator[Any]:
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE inventory_records(id INTEGER PRIMARY KEY,status TEXT,artist TEXT,"
            "album TEXT,title TEXT,path TEXT,genre TEXT,genres TEXT,filename TEXT,"
            "normalized_path TEXT)"
        )
        connection.exec_driver_sql(
            "WITH RECURSIVE songs(id) AS (VALUES(1) UNION ALL SELECT id+1 FROM songs "
            f"WHERE id<{SONGS}) INSERT INTO inventory_records SELECT id,'ok','Singer '||(id%500),"
            "'Disc '||(id%2000),'Sóng '||id,'Collèction/'||id||'.mp3','Genre '||id,NULL,"
            "id||'.mp3','collèction/'||id||'.mp3' FROM songs"
        )
    yield sessionmaker(engine)
    engine.dispose()


def _walked(root: object) -> int:
    """The objects of ``root`` that a collection walks, with every reference that they hold."""

    seen: set[int] = set()
    waiting, found = [root], 0
    while waiting:
        thing = waiting.pop()
        if id(thing) in seen or isinstance(thing, type) or not gc.is_tracked(thing):
            continue
        seen.add(id(thing))
        held = gc.get_referents(thing)
        found += 1 + len(held)
        waiting.extend(held)
    return found


@contextmanager
def _collections() -> Iterator[list[int]]:
    """Each time that more than ``AT_ONCE`` new objects waited for the collection."""

    found: list[int] = []

    def note(phase: str, info: dict[str, int]) -> None:
        if phase == "start":
            found.append(info["generation"])

    before, on = gc.get_threshold(), gc.isenabled()
    gc.collect()
    gc.enable()
    gc.set_threshold(AT_ONCE, 1_000, 1_000)
    gc.callbacks.append(note)
    try:
        yield found
    finally:
        gc.callbacks.remove(note)
        gc.set_threshold(*before)
        if not on:
            gc.disable()


def _searched(field: str) -> Callable[[Any], object]:
    filters = InventoryFilter(include_unavailable=False)
    return lambda factory: local_suggestions._read_index(factory, filters, field, Event()).groups


def _counted(factory: Any) -> object:
    index = LibraryIndex()
    index.counts("title", {f"Sóng {number}": 1 + number % 7 for number in range(SONGS)})
    return index.fields


BUILDS: dict[str, Callable[[Any], object]] = {
    "search": _searched("search"),
    "genre": _searched("genre"),
    "title": _counted,
}


@pytest.mark.parametrize("name", BUILDS)
def test_a_finished_index_is_a_few_large_objects(library: Any, name: str) -> None:
    built = BUILDS[name](library)
    gc.collect()
    assert _walked(built) < 1_000


@pytest.mark.parametrize("name", BUILDS)
def test_building_an_index_never_leaves_many_new_objects(library: Any, name: str) -> None:
    with _collections() as found:
        built = BUILDS[name](library)
    assert not found
    del built


def test_the_titles_of_a_rule_are_read_a_few_at_a_time(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("beatneat.db.inventory_scope.library_files", lambda _session: ())
    monkeypatch.setattr("beatneat.ui.local_lookups.library_files", lambda _session: ())
    with _collections() as found:
        index = read_index(library, "rule:title", "")
    assert not found
    assert _walked(index.fields) < 1_000
    assert [match.value for match in index.matches("title", "sóng 29999")] == ["Sóng 29999"]
    # A list that only counts names knows nothing about the field beside it.
    assert index.matches("title", "sóng", "singer 1") == []


def test_counted_names_answer_like_plain_rows() -> None:
    words = [
        "Sea",
        "sea",
        "Écho",
        "ECHO",
        "a\0b",
        "",
        "海",
        "Ω mega",
        "🎵 tune",
        "Sea of sand",
        "\n",
    ]
    rows = [(folded(word), word, 9 - number) for number, word in enumerate(words)]
    counted, plain = CountedNames(iter(rows)), Names(rows)
    assert len(counted) == len(plain) == len(rows)
    assert [counted.row(number) for number in range(len(rows))] == rows
    assert counted.text == plain.text and counted.starts == plain.starts
    for typed in ("", "s", "sea", "Sea", "echo", "b", "海", "🎵", "x", "\n"):
        for limit in (1, 4, 50):
            assert best_rows(counted, typed, limit, lambda row: row[1]) == best_rows(
                plain, typed, limit, lambda row: row[1]
            )
    assert not counted.let_go(3)
    assert len(counted) == 0 and list(counted.having("")) == list(counted.having("s")) == []
    assert best_rows(CountedNames(()), "a", 5, lambda row: row[1]) == []
