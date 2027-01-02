"""Saving and reading large batches of playlist additions."""

from pathlib import Path
from time import perf_counter

import pytest
from sqlalchemy import text
from tests import program_journals as made
from tests.unit.application.test_playlist_addition_activity import _rows
from tests.unit.application.test_playlist_addition_activity import library as library

from beatneat.application.activity_feed import clear_fact_cache
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.playlist_additions import Additions

pytestmark = pytest.mark.performance


def test_a_long_playlist_does_not_slow_the_receipt_of_each_song(tmp_path: Path) -> None:
    """The plan of a long playlist has megabytes. Saving 1,000 added songs took 5 to 8 seconds,
    because each song read the whole plan again."""

    history = Additions(create_session_factory(create_database(tmp_path / "library.sqlite")))

    def seconds(operation: str, entries: int) -> float:
        before = [[f"entry-{n}", f"{n:010}"] for n in range(entries)]
        plan = {"request": {"program": "file"}, "name": "Set", "items": ["1"], "before": before}
        history.begin(operation * 32, plan, lambda _session: None)
        songs = [(str(n), f"song-{n}") for n in range(1_000)]
        start = perf_counter()
        history.finish(operation * 32, "Set", "added", songs)
        return perf_counter() - start

    seconds("a", 1)
    short, long = seconds("b", 1), seconds("c", 100_000)
    assert long < 5 * short + 0.5


def test_activity_with_many_additions_opens_as_quickly(library: made.Factory) -> None:
    """300,000 additions in 100,000 clicks."""

    def fill(count: int) -> None:
        with library.begin() as session:
            for statement in (
                "INSERT INTO playlist_additions SELECT printf('%032x', n), NULL, 'plex', "
                "printf('%064x', n), 1700000000 + n, printf('%032x', n / 3), 'Road Songs', 1, 0, "
                "0, x'00' FROM numbers",
                "INSERT INTO playlist_addition_targets SELECT printf('%032x', n), '7', '' "
                "FROM numbers",
                "INSERT INTO playlist_addition_songs SELECT printf('%032x', n), 0, '1', 'e' "
                "FROM numbers",
                "INSERT INTO playlist_addition_results SELECT printf('%032x', n), '7', 'added', "
                "1700000000 + n, NULL FROM numbers",
            ):
                target, select = statement.split(" SELECT ", 1)
                session.execute(
                    text(
                        f"{target} WITH RECURSIVE numbers(n) AS (SELECT 3 UNION ALL SELECT n + 1 "
                        f"FROM numbers WHERE n < {count + 2}) SELECT {select}"
                    )
                )

    fill(300_000)
    clear_fact_cache()
    began = perf_counter()
    rows = _rows(library)
    took = perf_counter() - began
    assert len(rows) > 10 and all(len(row.undo_parts) == 3 for row in rows)
    assert took < 2, took
    with library() as session:
        plan = session.execute(
            text("EXPLAIN QUERY PLAN SELECT * FROM playlist_additions WHERE run_id IN ('a', 'b')")
        ).all()
    assert "playlist_addition_run" in str(plan)
