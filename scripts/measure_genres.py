"""Time the Genres over time reads on a database opened strictly read-only.

Usage: ``uv run python scripts/measure_genres.py <inventory.sqlite3> [--immutable]
[--synthetic-plays <folder>] [--artist "Fleetwood Mac"] [--checks 12] [--json report.json]``.

Each read runs twice: ``cold`` is the first read of the database by this process (the shared
read of the Library's tracks included), ``warm`` the same read again (answered from the
remembered read). Then the drill-downs of a sample of marks are counted by the Library's own
count and compared with the figures' numbers. The database is opened with ``mode=ro`` and
``PRAGMA query_only`` (``--immutable`` adds ``immutable=1`` for a copy nothing writes to); its
files are never written. The report holds counts and timings only, no names from the Library.

For a synthetic inventory, pass the folder holding its synthetic play history copy with
configuration ``synthetic-genre-history``. This reads the copy offline and requires matched
plays. The time for the series after Last 12 months excludes the previous view's own read.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES
from beatneat.application.genre_history.models import GenreMark
from beatneat.application.genre_history.plays import PlexPlays
from beatneat.db import sqlite_library
from beatneat.db.engine import register_sqlite_validation_functions
from beatneat.domain.mood_map import MoodBox


def connect_read_only(database: Path, *, immutable: bool) -> Any:
    module = sqlite_library.dbapi()
    query = "mode=ro&immutable=1" if immutable else "mode=ro"
    connection = module.connect(
        f"{database.resolve().as_uri()}?{query}", uri=True, timeout=30, check_same_thread=False
    )
    connection.execute("PRAGMA query_only=ON")
    if int(connection.execute("PRAGMA query_only").fetchone()[0]) != 1:
        connection.close()
        raise RuntimeError("SQLite did not accept PRAGMA query_only.")
    return connection


def factory_for(database: Path, *, immutable: bool) -> sessionmaker[Any]:
    # The URL names the file (worker processes read it on their own read-only connections,
    # ``reads.in_worker``); every connection here comes from the read-only creator.
    engine = create_engine(
        f"sqlite:///{database.resolve().as_posix()}",
        creator=lambda: connect_read_only(database, immutable=immutable),
        poolclass=NullPool,
    )
    event.listen(
        engine,
        "connect",
        lambda connection, _record: register_sqlite_validation_functions(connection),
    )
    return sessionmaker(bind=engine, expire_on_commit=False)


def timed(read: Callable[[], Any]) -> tuple[Any, float]:
    started = time.perf_counter()
    found = read()
    return found, round(time.perf_counter() - started, 3)


def run(arguments: argparse.Namespace) -> dict[str, Any]:
    factory = factory_for(Path(arguments.database), immutable=arguments.immutable)
    report: dict[str, Any] = {"reads": {}, "checks": [], "cube": {}}
    CUBES.clear()
    if arguments.store is not None:
        # The shared read kept on disk between starts: a second run's cold reads load it.
        CUBES.configure_store(arguments.store)
    sources = (
        reads.default_plays_sources(factory, None)
        if arguments.synthetic_plays is None
        else (PlexPlays(arguments.synthetic_plays, "synthetic-genre-history"),)
    )
    figures: dict[str, Callable[[], Any]] = {
        "series_family_decade": lambda: reads.read_series(factory),
        "series_family_year": lambda: reads.read_series(factory, grain="year"),
        "series_family_year_albums": lambda: reads.read_series(
            factory, grain="year", measure="albums"
        ),
        "series_family_decade_artists": lambda: reads.read_series(factory, measure="artists"),
        "series_genre_rock_year": lambda: reads.read_series(
            factory, level="genre", family="rock", grain="year"
        ),
        "series_original_decade": lambda: reads.read_series(factory, basis="original"),
        "series_added_year": lambda: reads.read_series(factory, basis="added", grain="year"),
        "overview": lambda: reads.read_overview(factory),
        "flows_artists": lambda: reads.read_flows(factory),
        "flows_album_artists": lambda: reads.read_flows(factory, unit="album_artists"),
        "graph_track": lambda: reads.read_graph(factory),
        "graph_album": lambda: reads.read_graph(factory, scope="album"),
        "taxonomy": lambda: reads.read_taxonomy(factory),
        "find_artists": lambda: reads.find_artists(factory, arguments.artist[:4]),
        "artist_evolution": lambda: reads.read_artist_evolution(factory, [arguments.artist]),
        "artist_comparison": lambda: reads.read_artist_comparison(
            factory, [arguments.artist], [arguments.other]
        ),
        "series_plays": lambda: reads.read_series(factory, measure="plays", plays_sources=sources),
        "owned_played": lambda: reads.read_owned_played(
            factory, plays_sources=sources, period="all_time"
        ),
        "owned_last_12_months": lambda: reads.read_owned_played(
            factory, plays_sources=sources, period="last_12_months"
        ),
        "played_in": lambda: reads.read_played_by_year(
            factory, plays_sources=sources, period="all_time"
        ),
        "played_in_last_12_months": lambda: reads.read_played_by_year(
            factory, plays_sources=sources, period="last_12_months"
        ),
        "mood_tempo": lambda: reads.read_fact_grid(factory),
        "mood_map_brightness": lambda: reads.read_mood_map(factory, axis="brightness"),
        "mood_map_intensity": lambda: reads.read_mood_map(factory, axis="intensity"),
        "mood_map_box": lambda: reads.read_mood_map(
            factory, axis="brightness", box=MoodBox("brightness", 70, 150, -0.75, 0.75)
        ),
        "key_tempo": lambda: reads.read_fact_grid(factory, rows_by="key"),
        "fingerprints": lambda: reads.read_fingerprints(factory),
        "lifecycles": lambda: reads.read_lifecycles(factory),
    }
    found: dict[str, Any] = {}
    for name, read in figures.items():
        # cold: nothing remembered (the shared read of the tracks included); switched: the
        # figure counted from a remembered read (another view or option first); warm: the same
        # figure again.
        CUBES.clear()
        first, cold = timed(read)
        CUBES.clear()
        reads.read_overview(factory) if name != "overview" else reads.read_series(factory)
        _switched, switched = timed(read)
        _again, warm = timed(read)
        found[name] = first
        report["reads"][name] = {"cold": cold, "switched": switched, "warm": warm}
        print(f"{name}: cold {cold} s, switched {switched} s, warm {warm} s", file=sys.stderr)
    for name in ("owned_played", "owned_last_12_months"):
        board = found[name]
        report["reads"][name].update(plays=board.plays, played_tracks=board.played_tracks)
    if arguments.synthetic_plays is not None and not found["owned_played"].played_tracks:
        raise ValueError("The synthetic copy must have plays that match this inventory.")

    CUBES.clear()
    figures["owned_played"]()
    figures["owned_last_12_months"]()
    _, first_series = timed(figures["series_plays"])
    _, repeat_series = timed(figures["series_plays"])
    report["reads"]["series_after_last_12_months"] = {
        "switched": first_series,
        "warm": repeat_series,
    }
    series = found["series_family_decade"]
    report["cube"] = {
        "tracks": series.version.tracks,
        "seconds": series.version.seconds,
        "reads": CUBES.reads,
        "hits": CUBES.hits,
        "loads": CUBES.loads,
    }
    overview = found["overview"]
    coverage = overview.coverage
    report["coverage"] = {
        "tracks": coverage.tracks,
        "with_genre": coverage.with_genre,
        "in_family": coverage.in_family,
        "only_other": coverage.only_other,
        "without_genre": coverage.without_genre,
        "family_share": round(coverage.family_share, 4),
        "spellings": coverage.spellings,
        "spellings_placed": coverage.spellings_placed,
        "unplaced": coverage.unplaced,
        "genres": len(overview.rows),
        "families": {item.family: item.tracks for item in overview.families},
    }
    marks: list[tuple[str, GenreMark, int]] = []
    cells = sorted(series.cells, key=lambda cell: -cell.tracks)
    marks += [("cell", cell.mark, cell.tracks) for cell in cells[:3]]
    marks += [("unknown", cell.mark, cell.tracks) for cell in series.unknown[:1]]
    album_cells = sorted(found["series_family_year_albums"].cells, key=lambda cell: -cell.tracks)
    marks += [("album cell", cell.mark, cell.tracks) for cell in album_cells[:2]]
    artist_cells = sorted(found["series_family_decade_artists"].cells, key=lambda c: -c.tracks)
    marks += [("artist cell", cell.mark, cell.tracks) for cell in artist_cells[:1]]
    marks += [("family", item.mark, item.tracks) for item in overview.families[:2]]
    marks += [("genre", row.mark, row.tracks) for row in overview.rows[:2]]
    marks += [("spelling", row.mark, row.tracks) for row in overview.names[:2]]
    flows = found["flows_artists"].links
    marks += [
        ("flow", link.mark, link.tracks) for link in sorted(flows, key=lambda x: -x.members)[:2]
    ]
    edges = [edge for edge in found["graph_track"].edges if edge.mark is not None]
    marks += [("pair", edge.mark, edge.tracks) for edge in edges[:2]]
    album_edges = [edge for edge in found["graph_album"].edges if edge.mark is not None]
    marks += [("album pair", edge.mark, edge.tracks) for edge in album_edges[:1]]
    evolution = found["artist_evolution"]
    marks += [("album", album.mark, album.tracks) for album in evolution.albums[:1]]
    marks += [("lane", lane.mark, lane.tracks) for lane in evolution.lanes[:1]]
    grid = sorted(found["mood_tempo"].cells, key=lambda cell: -cell.tracks)
    marks += [("grid", cell.mark, cell.tracks) for cell in grid[:1]]
    lives = found["lifecycles"].lines
    marks += [("lifecycle", line.mark, line.tracks) for line in lives[:1]]
    for kind, mark, expected in marks[: arguments.checks]:
        chosen, seconds = timed(lambda mark=mark: reads.selection(factory, [mark]))
        report["checks"].append(
            {"kind": kind, "expected": expected, "library": chosen.tracks, "seconds": seconds}
        )
        print(f"check {kind}: {expected} vs {chosen.tracks} ({seconds} s)", file=sys.stderr)
    report["checks_agree"] = all(item["expected"] == item["library"] for item in report["checks"])
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("database", type=Path)
    parser.add_argument("--immutable", action="store_true")
    parser.add_argument("--artist", default="Fleetwood Mac")
    parser.add_argument("--other", default="The Beatles")
    parser.add_argument("--checks", type=int, default=40)
    parser.add_argument("--json", type=Path)
    parser.add_argument(
        "--synthetic-plays",
        type=Path,
        help="folder with the matching synthetic-genre-history plays copy",
    )
    parser.add_argument("--store", type=Path, help="keep the shared read on disk in this folder")
    arguments = parser.parse_args(argv)
    report = run(arguments)
    CUBES.flush_store()
    text = json.dumps(report, indent=2, sort_keys=True)
    if arguments.json is not None:
        arguments.json.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["checks_agree"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
