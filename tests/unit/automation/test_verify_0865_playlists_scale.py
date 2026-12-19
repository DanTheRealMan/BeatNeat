"""Verification measurement (0.8.65): the Review selection's snapshot beside a busy writer."""

# ruff: noqa: E501

from __future__ import annotations

import os
import statistics
import threading
import time
from pathlib import Path

import pytest
from sqlalchemy import text
from tests.unit.automation import test_plex_playlist_recipes as _playlist_tests

from beatneat.application.playlist_review_scope import playlist_review_inputs
from beatneat.application.plex_integration import PlexTrack
from beatneat.application.plex_playlist_selection import (
    select_playlist_tracks,
    selected_review_playlist_basis,
)
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.db.inventory_scope import normalize_path

playlist_fixture = _playlist_tests.playlist_fixture
ROWS = int(os.environ.get("VERIFY_ROWS", "0"))


def _clone(
    session, table: str, key: str, count: int, replaced: dict[str, str], source: str
) -> None:
    columns = [
        row[1] for row in session.execute(text(f"PRAGMA table_xinfo({table})")) if row[6] == 0
    ]
    values = ", ".join(replaced.get(name, f"src.{name}") for name in columns)
    session.execute(
        text(
            f"WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < :count) "
            f"INSERT INTO {table} ({', '.join(columns)}) SELECT {values} FROM n, "
            f"(SELECT * FROM {table} WHERE {key} = {source}) src"
        ),
        {"count": count},
    )


@pytest.mark.skipif(not ROWS, reason="a measurement: set VERIFY_ROWS")
def test_review_selection_beside_a_writer(playlist_fixture) -> None:
    service, plex, _, ids, root = playlist_fixture
    folder = str(root) + os.sep
    with service.session_factory.begin() as session:
        _clone(
            session,
            "inventory_records",
            "id",
            ROWS,
            {
                "id": "100000 + n.i",
                "path": f"'{folder}' || 'clone ' || printf('%06d', n.i) || '.mp3'",
                "normalized_path": f"'{normalize_path(folder + 'clone')} ' || "
                "printf('%06d', n.i) || '.mp3'",
                "filename": "'clone ' || printf('%06d', n.i) || '.mp3'",
                "current_identification_run_id": "NULL",
                "review_state": "'required'",
                "status": "'ok'",
            },
            str(ids[0]),
        )
        _clone(
            session,
            "identification_candidates",
            "inventory_record_id",
            ROWS,
            {
                "id": "printf('%08x-0000-4000-8000-%012x', n.i, n.i)",
                "inventory_record_id": "100000 + n.i",
                "identification_run_id": "NULL",
                "rank": "1",
                "status": "'proposed'",
                "title": "CASE WHEN n.i % (:count / 500) = 0 THEN 'Evening ' ELSE 'Morning ' END || n.i",
            },
            str(ids[0]),
        )
    mapper = service._configured_plex()[2]
    for index in range(1, ROWS + 1):
        if index % (ROWS // 500) == 0:
            path = mapper.to_plex(root / f"clone {index:06d}.mp3")
            plex.by_path[path] = PlexTrack(str(10_000 + index), path, "t", "a", None, None, False)
    ops = PlexPlaylistRecipes(service)
    recipe_id = ops.save(
        {
            "name": "Evening",
            "rule": {
                "source_filter": {"source": "review", "state": "decide", "terms": ["evening"]},
                "order": "key_and_energy",
            },
        }
    )["recipe_id"]
    started = time.perf_counter()
    preview = ops.preview(recipe_id)
    print(
        f"\n{ROWS:,} pending rows; preview {time.perf_counter() - started:.1f} s,",
        preview["status"],
        preview.get("reason"),
        len(preview.get("after", ())),
    )

    recipe = ops.recipes.get(recipe_id)
    with service.session_factory() as session:
        selection = select_playlist_tracks(session, recipe.data, root, include_low_confidence=True)
        times = []
        for _ in range(5):
            begun = time.perf_counter()
            playlist_review_inputs(session)
            basis = selected_review_playlist_basis(
                session, recipe.data, selection, include_low_confidence=True
            )
            times.append((time.perf_counter() - begun) * 1000)
    print(f"recheck of {len(basis)} rows under the lock: median {statistics.median(times):.1f} ms")

    wal = Path(str(service.engine.url.database) + "-wal")
    stop, commits, sizes = threading.Event(), [], []

    def write() -> None:
        turn = 0
        while not stop.is_set():
            turn += 1
            begun = time.perf_counter()
            with service.session_factory.begin() as session:
                session.execute(
                    text(
                        "UPDATE inventory_records SET error_message = :m WHERE id BETWEEN :a AND :a + 19"
                    ),
                    {"m": f"turn {turn}", "a": 100_001 + (turn * 20) % (ROWS - 40)},
                )
            commits.append((time.perf_counter() - begun) * 1000)
            sizes.append(wal.stat().st_size if wal.exists() else 0)
            stop.wait(0.02)

    def phase(name: str, work) -> None:
        with service.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as raw:
            raw.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
        stop.clear()
        commits.clear()
        sizes.clear()
        thread = threading.Thread(target=write)
        thread.start()
        begun = time.perf_counter()
        try:
            result = work()
        finally:
            took = time.perf_counter() - begun
            stop.set()
            thread.join()
        ordered = sorted(commits)
        print(
            f"{name}: {took:.1f} s, {result}; {len(commits)} commits, median "
            f"{statistics.median(ordered):.1f} ms, worst {ordered[-1]:.0f} ms; "
            f"WAL start {sizes[0] / 1e6:.1f} MB, most {max(sizes) / 1e6:.1f} MB, end {sizes[-1] / 1e6:.1f} MB"
        )

    def alone() -> str:
        time.sleep(10)
        return "nothing else"

    phase("writer alone", alone)
    phase(
        "writer beside Execute",
        lambda: ops.execute(recipe_id, preview["confirmation_id"])["status"],
    )
    phase("writer after", alone)
    assert [row.rating_key for row in plex.list_playlist_items("7")] == [
        row["rating_key"] for row in preview["after"]
    ]
