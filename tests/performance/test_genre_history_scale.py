"""Genres over time at scale: every figure of a 60,000-track library reads fast, cold and warm.

The library has production's shape where Genres over time reads it: about 880 genre spellings
(the production copy's count) from a pool of real names and invented ones, 5 % of the tracks
with several genres, 5 % junk-tagged or untagged, years 1950-2025 with 3 % unknown, 4,000
artists with name variants, 7,500 albums including Various Artists compilations.

Measured on Windows (32 cores, idle): the shared read about 0.5 s; every figure from a
remembered read well under 0.3 s; a mark's Library count well under a second. The production
copy (150,484 tracks) and a 300,000-track sandbox are measured by ``scripts/measure_genres.py``.
The bounds leave room for a loaded machine. CI's Linux
runners share their CPUs between eight test lanes and get twice the bound, as in
``tests/ui/test_v0833a_responsive_review.py``: on 2026-11-30 every cold figure of a run there
took 1.4 to 4.0 s (one of eleven 0.5 % over the desktop's bound) and every warm one under 1.5 s.
"""

from __future__ import annotations

import json
import os
import random
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import insert

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel

pytestmark = pytest.mark.performance

TRACKS = 60_000
_SHARED_RUNNER_FACTOR = 2.0 if os.environ.get("GITHUB_ACTIONS") == "true" else 1.0
COLD_BOUND_SECONDS = 4.0 * _SHARED_RUNNER_FACTOR
WARM_BOUND_SECONDS = 2.0 * _SHARED_RUNNER_FACTOR
REAL = (
    "Rock",
    "Pop Rock",
    "Pop",
    "Country",
    "Blues",
    "Alternative",
    "Hip-Hop/Rap",
    "Hard Rock",
    "Alternative Rock",
    "Classic Rock",
    "Soundtrack",
    "R&B",
    "Comedy",
    "Rock & Roll",
    "Jazz",
    "Heavy Metal",
    "Electronic",
    "Progressive Rock",
    "Live Performance",
    "Christmas",
    "Metal",
    "Classical",
    "Blues Rock",
    "Easy Listening",
    "New Age",
    "Vocal",
    "New Wave",
    "Soul",
    "Soft Rock",
    "Dance",
    "Funk",
    "Folk",
    "Reggae",
    "Grunge",
    "Disco",
    "Bluegrass",
    "Latin",
    "Celtic",
    "Techno",
    "Thrash Metal",
)


def _genres(generator: random.Random) -> tuple[str | None, str | None]:
    roll = generator.random()
    if roll < 0.03:
        return None, None
    if roll < 0.05:
        return "BadMusic", json.dumps(["BadMusic"])
    pool = REAL if generator.random() < 0.9 else [f"Style {n} Rock" for n in range(840)]
    first = generator.choice(pool)
    if generator.random() < 0.05:
        second = generator.choice(REAL)
        return first, json.dumps([first, second])
    return first, json.dumps([first])


def _library(tmp_path: Path) -> Any:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    generator = random.Random(862)
    rows: list[dict[str, Any]] = []
    for index in range(TRACKS):
        artist_number = index % 4_000
        artist = f"The Band {artist_number}" if artist_number % 7 else f"band {artist_number}"
        album = index // 8
        compilation = album % 25 == 0
        genre, genres = _genres(generator)
        year = None if generator.random() < 0.03 else 1950 + (artist_number * 13 + album) % 76
        path = tmp_path / "Music" / f"{index:06d}.mp3"
        rows.append(
            {
                "path": str(path),
                "normalized_path": normalize_path(path),
                "filename": path.name,
                "size_bytes": 4_000_000,
                "modified_time_ns": index,
                "status": "ok",
                "discovered_at": datetime(2026, 1 + index % 12, 1, tzinfo=UTC),
                "title": f"Song {index}",
                "artist": artist,
                "album_artist": "Various Artists" if compilation else None,
                "album": f"Album {album}",
                "track_number": index % 8 + 1,
                "year": year,
                "genre": genre,
                "genres": genres,
                "artwork_count": index % 3,
                "playlist_bpm": 60 + index % 120 if index % 4 == 0 else None,
            }
        )
    with factory.begin() as session:
        for start in range(0, len(rows), 10_000):
            session.execute(insert(InventoryRecordModel), rows[start : start + 10_000])
    return factory


def test_every_figure_of_sixty_thousand_tracks_is_fast(tmp_path: Path) -> None:
    factory = _library(tmp_path)
    figures = {
        "series": lambda: reads.read_series(factory, grain="year"),
        "albums": lambda: reads.read_series(factory, measure="albums"),
        "genres": lambda: reads.read_series(factory, level="genre", family="rock", grain="year"),
        "overview": lambda: reads.read_overview(factory),
        "flows": lambda: reads.read_flows(factory),
        "graph": lambda: reads.read_graph(factory, scope="album"),
        "taxonomy": lambda: reads.read_taxonomy(factory),
        "evolution": lambda: reads.read_artist_evolution(factory, ["The Band 1"]),
        "grid": lambda: reads.read_fact_grid(factory),
        "fingerprints": lambda: reads.read_fingerprints(factory),
        "lifecycles": lambda: reads.read_lifecycles(factory),
    }
    timings: dict[str, float] = {}
    found: dict[str, Any] = {}
    for name, read in figures.items():
        CUBES.clear()
        started = time.perf_counter()
        found[name] = read()
        timings[f"{name} cold"] = time.perf_counter() - started
    CUBES.clear()
    reads.read_overview(factory)
    for name, read in figures.items():
        started = time.perf_counter()
        read()
        timings[f"{name} switched"] = time.perf_counter() - started
    series = found["series"]
    assert series.version.tracks == TRACKS and series.unknown_tracks > 0
    biggest = max(series.cells, key=lambda cell: cell.tracks)
    started = time.perf_counter()
    assert reads.selection(factory, [biggest.mark]).tracks == biggest.tracks
    timings["selection"] = time.perf_counter() - started
    link = max(found["flows"].links, key=lambda item: item.members)
    started = time.perf_counter()
    assert reads.selection(factory, [link.mark]).tracks == link.tracks
    timings["flow selection"] = time.perf_counter() - started
    # In a worker process of the shared reads pool (the window's way: no interpreter-lock
    # turns with the GUI thread); the same figure comes back. The process starts once per app
    # run, at idle, before the first figure (Analytics warms it when it first opens), so the
    # bound is for the read in a started worker; its start is reported, not bounded (0.8.63
    # integration: 4.4 to 5.9 s with the start on a busy machine, against the 4 s read bound).
    unbounded: dict[str, float] = {}
    executor = reads.GENRE_POOL.acquire(1)
    if executor is not None:
        try:
            started = time.perf_counter()
            executor.submit(exec, "import beatneat.application.genre_history.reads").result()
            unbounded["worker start"] = time.perf_counter() - started
        finally:
            reads.GENRE_POOL.release(executor)
    started = time.perf_counter()
    in_worker = reads.in_worker("read_series", factory, grain="year", store=tmp_path / "store")
    timings["series in a worker process"] = time.perf_counter() - started
    assert {(cell.period, cell.key, cell.tracks) for cell in in_worker.cells} == {
        (cell.period, cell.key, cell.tracks) for cell in series.cells
    }
    for label, seconds in {**timings, **unbounded}.items():
        print(f"{label}: {seconds * 1000:.0f} ms")
    slow = {
        label: seconds
        for label, seconds in timings.items()
        if seconds
        >= (COLD_BOUND_SECONDS if label.endswith(("cold", "process")) else WARM_BOUND_SECONDS)
    }
    assert slow == {}
    CUBES.clear()
