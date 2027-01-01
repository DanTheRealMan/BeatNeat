"""Fields with suggestions answer at once in a library of 300,000 songs."""

import pytest

pytestmark = pytest.mark.performance


def test_suggestion_response_on_300000_indexed_tracks() -> None:
    from threading import Event
    from time import perf_counter

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from beatneat.domain.library import InventoryFilter
    from beatneat.ui.local_suggestions import _labels, _read_index, results

    engine = create_engine("sqlite://")
    factory = sessionmaker(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE inventory_records(id INTEGER PRIMARY KEY,status TEXT,artist TEXT,"
            "album TEXT,title TEXT,path TEXT,genre TEXT,genres TEXT,filename TEXT)"
        )
        connection.exec_driver_sql(
            "WITH RECURSIVE songs(id) AS (VALUES(1) UNION ALL SELECT id+1 FROM songs "
            "WHERE id<300000) INSERT INTO inventory_records SELECT id,'ok','Singer '||(id%5000),"
            "'Disc '||(id%20000),'Sóng '||id,'Collèction/'||id||'.mp3',"
            "CASE WHEN id%2=0 THEN 'Rock' ELSE 'Classic Rock' END,NULL,id||'.mp3' FROM songs"
        )
    for field, query in (("genre", "Rock"), ("search", "300000"), ("path", "300000")):
        start = perf_counter()
        index = _read_index(factory, InventoryFilter(include_unavailable=False), field, Event())
        indexed = perf_counter()
        found = results(index, field, query, "", _labels())
        elapsed = perf_counter() - indexed
        print(f"{field} background {indexed - start:.3f}s, match {elapsed:.4f}s")
        assert found and ("150000" if field == "genre" else query) in found[0].label
        assert elapsed < 0.25
        del index
    engine.dispose()


def test_a_key_press_among_300000_titles_does_not_hold_the_window_up() -> None:
    from time import perf_counter

    from beatneat.ui.local_lookups import LibraryIndex

    index = LibraryIndex()
    songs = 300_000
    index.counts(
        "title", {f"Song of the river {n * 7919 % songs:06}": 1 + n % 5 for n in range(songs)}
    )
    for typed in ("s", "song", "river", "0", "song of the river 299999", "nothing like it"):
        waits = []
        for _round in range(5):
            began = perf_counter()
            found = index.matches("title", typed)
            waits.append(perf_counter() - began)
        assert min(waits) < 0.05, (typed, waits)
        assert len(found) == {"nothing like it": 0, "song of the river 299999": 1}.get(typed, 80)
