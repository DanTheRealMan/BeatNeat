"""Read-only timings and output hashes of the Albums view and ``library.albums.list`` (0.8.15).

Times, on an inventory database opened strictly read-only through ``scripts/measure_library.py``
(its ``install_guard``: no file off drive C: but the database, no program, no network; its
``read_only_factory``: ``mode=ro&immutable=1``, ``PRAGMA query_only``), the reads the Albums view
and its operation make, with the application's own code:

* the album index (``album_index.read_album_index``) on this thread and on a worker thread (the
  desktop reads it on one, where Python's garbage collector stays on), and the journals' and
  cover facts' part (``read_album_facts``);
* the desktop's first grid (the index read, every album classified, Needs attention selected and
  every chip counted, as the view does before it paints), on a worker thread and on this thread;
* Home's albums line (the index read and its three counts);
* ``library.albums.list`` (``application/library_albums.list_albums``, what ``POST
  /v1/library/albums/list`` runs): the first call of the process, then every filter, the counts,
  the next page, every sort in both directions, the one-track choices and one text search, cold
  (each one's first call) and warm.

Every timing reports its first run and the median of the others (``--repeat``, default 3). The
scratch copies sit on a spinning disk: the first run of the process reads from the disk, the
others from the file cache.

**Identical results.** ``--hashes`` (default on; ``--no-hashes`` skips it) hashes each output in
full: every filter's albums (every page of ``list_albums``, every field, the counts and the cover
facts' coverage), every sort in both directions, the one-track choices, the text search, and the
desktop's own selections (each filter's albums in order, the counts) before and after the cover
journals are read. ``--outputs before.json`` writes the hashes; ``--compare before.json`` compares
them with an earlier run's (another version of the code, the same copy) and fails when one
differs. Nothing but numbers and hashes is printed: no title, artist or path.

**Schemas.** An older copy lacks a table the code reads (``cover_facts`` before migration 0083;
``data_generations`` and ``cover_facts.stale_at`` before 0084). The connection then gets an empty
TEMP stand-in (``read_only_factory(..., shims=...)``: TEMP objects in memory only, made before
``query_only``; the database file is never written), so every version of the code reads the copy
as it would a migrated database with nothing in those tables. The report says which stand-ins
were made.

Usage: ``uv run python scripts/measure_albums.py <inventory.sqlite3> [--repeat 3] [--search love]
[--json timings.json] [--outputs hashes.json] [--compare before.json] [--no-hashes]``.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Final

if __package__ in {None, ""}:  # run as a script: measure_library sits beside it
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import measure_library as library  # type: ignore[import-not-found,no-redef]
else:  # imported by the tests as scripts.measure_albums
    from scripts import measure_library as library

from sqlalchemy.orm import Session, sessionmaker

# The brief's targets, in seconds: a filter change or list call under 1 s warm, the first
# desktop grid in 1.5 s warm; Home's albums line no slower than before (the grid's target).
TARGET_LIST: Final = 1.0
TARGET_GRID: Final = 1.5
TARGET_FACTS: Final = 2.0
PAGE: Final = 50
# Every album in one call while hashing (the operation's own limit is 500 a page).
ALL_ALBUMS: Final = 10_000_000

# Stand-ins for the tables an older copy lacks (TEMP, in memory; see the module).
_COVER_FACTS_COLUMNS: Final = (
    "inventory_record_id INTEGER NOT NULL PRIMARY KEY, size_bytes INTEGER NOT NULL, "
    "modified_time_ns INTEGER NOT NULL, facts_version INTEGER NOT NULL, status TEXT NOT NULL, "
    "width INTEGER, height INTEGER, byte_count INTEGER, mime_type TEXT, sha256 TEXT, "
    "fingerprint TEXT, source TEXT NOT NULL, read_at TEXT NOT NULL, stale_at TEXT"
)
GENERATION_NAMES: Final = (
    "inventory",
    "identification",
    "cover_journal",
    "cover_facts",
    "audio_quality",
)


def schema_shims(database: str) -> tuple[list[str], list[str]]:
    """The TEMP stand-ins this copy needs, and their names (see the module)."""

    import sqlite3

    uri = Path(os.path.abspath(database)).as_uri() + "?mode=ro&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    try:
        tables = {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        facts_columns = (
            {str(row[1]) for row in connection.execute("PRAGMA table_info(cover_facts)")}
            if "cover_facts" in tables
            else set()
        )
    finally:
        connection.close()
    statements: list[str] = ["PRAGMA temp_store = MEMORY"]
    made: list[str] = []
    if "cover_facts" not in tables:
        statements.append(f"CREATE TEMP TABLE cover_facts ({_COVER_FACTS_COLUMNS})")
        made.append("cover_facts (empty)")
    elif "stale_at" not in facts_columns:
        statements.append(
            "CREATE TEMP VIEW cover_facts AS SELECT f.*, NULL AS stale_at "
            "FROM main.cover_facts AS f"
        )
        made.append("cover_facts.stale_at (none stale)")
    if "data_generations" not in tables:
        statements.append(
            "CREATE TEMP TABLE data_generations (name TEXT NOT NULL PRIMARY KEY, "
            "generation INTEGER NOT NULL DEFAULT 0)"
        )
        statements.extend(
            f"INSERT INTO temp.data_generations (name, generation) VALUES ('{name}', 0)"  # nosec B608
            for name in GENERATION_NAMES
        )
        made.append("data_generations (unchanging)")
    return (statements if made else []), made


def _short_hash(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def on_worker(work: Callable[[], str]) -> Callable[[], str]:
    """``work`` run on a new thread (as the desktop reads), its detail returned here."""

    def run() -> str:
        box: dict[str, Any] = {}

        def target() -> None:
            try:
                box["detail"] = work()
            except BaseException as error:  # re-raised on the caller's thread
                box["error"] = error

        thread = threading.Thread(target=target, name="measure-albums-worker")
        thread.start()
        thread.join()
        if "error" in box:
            raise box["error"]
        return str(box["detail"])

    return run


@contextmanager
def every_album_in_one_page() -> Any:
    """``list_albums`` returns every album in one call while the outputs are hashed."""

    from beatneat.application import library_albums

    saved = library_albums.MAXIMUM_ALBUM_LIMIT
    library_albums.MAXIMUM_ALBUM_LIMIT = ALL_ALBUMS  # type: ignore[misc]
    try:
        yield
    finally:
        library_albums.MAXIMUM_ALBUM_LIMIT = saved  # type: ignore[misc]


def _clear_caches() -> None:
    """Forget what this process remembered of the albums (a version without caches: nothing)."""

    from beatneat.application import album_index

    clear = getattr(album_index, "clear_album_caches", None)
    if callable(clear):
        clear()


def measure(
    database: str,
    *,
    repeat: int,
    search: str,
    hashes: bool = True,
    factory: sessionmaker[Session] | None = None,
    timings_wanted: bool = True,
) -> tuple[list[library.Timing], dict[str, Any]]:
    """The timings and the facts (counts and hashes only); see the module."""

    from beatneat.application import album_index
    from beatneat.application.library_albums import list_albums

    shims, made = schema_shims(database)
    if factory is None:
        factory = library.read_only_factory(database, shims=shims)
    user_settings = library.saved_settings(factory)
    rules = album_index.AlbumRules.from_settings(user_settings)
    timings: list[library.Timing] = []
    held: dict[str, Any] = {}

    def index_read() -> str:
        index = album_index.read_album_index(factory)
        held["index"] = index
        return f"{len(index.albums):,} albums from {index.tracks:,} tracks"

    def facts_read() -> str:
        facts = album_index.read_album_facts(factory, held["index"])
        held["facts"] = facts
        return (
            f"{len(facts.check):,} Check cover, {len(facts.approved):,} Approved, cover facts "
            f"for {facts.coverage.tracks_with_facts:,} of {facts.coverage.tracks_in_scope:,}"
        )

    def first_grid() -> str:
        index = album_index.read_album_index(factory)
        selection = album_index.AlbumSelection(index, album_index.EMPTY_FACTS, rules)
        shown = selection.select(album_filter="needs_attention")
        selection.counts()
        return f"{len(shown):,} albums need attention (before the journals)"

    def home_line() -> str:
        index = album_index.read_album_index(factory)
        no_cover = sum(1 for entry in index.albums if entry.with_cover == 0)
        some = sum(1 for entry in index.albums if 0 < entry.with_cover < entry.tracks)
        return f"{no_cover:,} without a cover, {some:,} with some missing, {len(index.albums):,}"

    def timed(label: str, target: float, work: Callable[[], str], runs: int = repeat) -> None:
        if timings_wanted or label in {
            "albums: index read (this thread)",
            "albums: journals and cover facts",
        }:
            timings.append(library.timed(label, target, runs if timings_wanted else 1, work))

    # The desktop's reads (each first run reads what earlier runs left in the file cache only).
    _clear_caches()
    timed("albums: index read (worker thread)", TARGET_GRID, on_worker(index_read))
    _clear_caches()
    timed("albums: index read (this thread)", TARGET_GRID, index_read)
    _clear_caches()
    timed("albums: journals and cover facts", TARGET_FACTS, facts_read)
    _clear_caches()
    timed("albums: first grid (worker thread)", TARGET_GRID, on_worker(first_grid))
    _clear_caches()
    timed("albums: first grid (this thread)", TARGET_GRID, first_grid)
    _clear_caches()
    timed("home: albums line (worker thread)", TARGET_GRID, on_worker(home_line))

    # The operation: a fresh process's first call, then each request cold (its first) and warm.
    _clear_caches()
    gc.collect()

    def call(**arguments: Any) -> Callable[[], str]:
        def work() -> str:
            result = list_albums(factory, rules=rules, limit=PAGE, **arguments)
            return f"{result['count']:,} of {result['total']:,} albums"

        return work

    timed("api: first list call of the process", TARGET_LIST, call(), runs=1)
    for album_filter in album_index.FILTERS:
        timed(f"api: filter {album_filter}", TARGET_LIST, call(album_filter=album_filter))
    timed("api: next page (filter all)", TARGET_LIST, call(offset=PAGE))
    for sort in album_index.SORTS:
        for descending in (False, True):
            direction = "descending" if descending else "ascending"
            timed(
                f"api: sort {sort} {direction}",
                TARGET_LIST,
                call(sort=sort, descending=descending),
            )
    for one_track in ("hide", "singles"):
        timed(f"api: one-track albums {one_track}", TARGET_LIST, call(one_track=one_track))
    timed("api: text search", TARGET_LIST, call(text=search))

    index = held["index"]
    facts = held["facts"]
    selection = album_index.AlbumSelection(index, facts, rules)
    counts = selection.counts()
    document: dict[str, Any] = {
        "albums": len(index.albums),
        "tracks": index.tracks,
        "tracks_without_album": index.tracks_without_album,
        "counts": counts,
        "cover_facts_coverage": [
            facts.coverage.tracks_with_facts,
            facts.coverage.tracks_in_scope,
        ],
        "stand_ins": made,
    }
    if hashes:
        document["outputs"] = output_hashes(factory, rules, search)
    return timings, document


def output_hashes(
    factory: sessionmaker[Session], rules: Any, search: str
) -> dict[str, dict[str, Any]]:
    """Every output in full, as a short hash and its count (see the module)."""

    from beatneat.application import album_index
    from beatneat.application.library_albums import list_albums

    outputs: dict[str, dict[str, Any]] = {}

    def remember(name: str, result: Mapping[str, Any]) -> None:
        # ``sha_albums``: the same output without its cover facts' coverage line, which 0.8.15
        # counts without the records whose inspection failed (the albums, counts and badges
        # are compared on their own).
        albums_only = {key: value for key, value in result.items() if key != "cover_facts"}
        outputs[name] = {
            "total": int(result["total"]),
            "sha": _short_hash(result),
            "sha_albums": _short_hash(albums_only),
        }

    with every_album_in_one_page():
        for album_filter in album_index.FILTERS:
            remember(
                f"filter {album_filter}",
                list_albums(factory, rules=rules, limit=ALL_ALBUMS, album_filter=album_filter),
            )
        for sort in album_index.SORTS:
            for descending in (False, True):
                direction = "descending" if descending else "ascending"
                remember(
                    f"sort {sort} {direction}",
                    list_albums(
                        factory, rules=rules, limit=ALL_ALBUMS, sort=sort, descending=descending
                    ),
                )
        for one_track in ("hide", "singles"):
            remember(
                f"one-track {one_track}",
                list_albums(factory, rules=rules, limit=ALL_ALBUMS, one_track=one_track),
            )
        remember("text search", list_albums(factory, rules=rules, limit=ALL_ALBUMS, text=search))
        remember(
            "covers missing",
            list_albums(factory, rules=rules, limit=ALL_ALBUMS, covers="missing"),
        )
        remember(
            "covers partial",
            list_albums(factory, rules=rules, limit=ALL_ALBUMS, covers="partial"),
        )
        remember(
            "paths, first page",
            list_albums(factory, rules=rules, limit=PAGE, include_paths=True),
        )
    # The desktop's own selections, before and after the journals are read.
    index = album_index.read_album_index(factory)
    facts = album_index.read_album_facts(factory, index)
    for label, chosen in (("before journals", album_index.EMPTY_FACTS), ("with journals", facts)):
        selection = album_index.AlbumSelection(index, chosen, rules)
        for album_filter in album_index.FILTERS:
            shown = selection.select(album_filter=album_filter)
            outputs[f"desktop {label}: {album_filter}"] = {
                "total": len(shown),
                "sha": _short_hash(
                    [
                        [entry.key, entry.tracks, entry.with_cover, list(entry.record_ids)]
                        for entry in shown
                    ]
                ),
            }
        outputs[f"desktop {label}: counts"] = {
            "total": len(index.albums),
            "sha": _short_hash(selection.counts()),
        }
        outputs[f"desktop {label}: states"] = {
            "total": len(selection.states),
            "sha": _short_hash(
                sorted(
                    (key, repr(state))
                    for key, state in selection.states.items()  # every field
                )
            ),
        }
    return outputs


def compare(
    before: Mapping[str, Mapping[str, Any]], after: Mapping[str, Mapping[str, Any]]
) -> list[str]:
    """The outputs whose hash or count differs (or that one run lacks)."""

    differences: list[str] = []
    for name in sorted(set(before) | set(after)):
        old, new = before.get(name), after.get(name)
        if old == new:
            continue
        if (
            old is not None
            and new is not None
            and old.get("total") == new.get("total")
            and old.get("sha_albums") is not None
            and old.get("sha_albums") == new.get("sha_albums")
        ):
            differences.append(f"{name}: only the cover facts' coverage line differs")
            continue
        differences.append(f"{name}: before {old}, after {new}")
    return differences


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("database", help="the inventory.sqlite3 to read (read-only)")
    parser.add_argument("--repeat", type=int, default=3, help="runs per timing (default 3)")
    parser.add_argument("--search", default="love", help="the text search's word")
    parser.add_argument("--json", type=Path, help="also write the timings to this file (on C:)")
    parser.add_argument("--outputs", type=Path, help="write the output hashes to this file")
    parser.add_argument("--compare", type=Path, help="compare the hashes with this earlier file")
    parser.add_argument("--no-hashes", action="store_true", help="time only")
    parser.add_argument("--hashes-only", action="store_true", help="hash only, no timings")
    arguments = parser.parse_args(argv)
    database = os.path.abspath(arguments.database)
    guard = library.install_guard(database)
    started = time.perf_counter()
    timings, facts = measure(
        database,
        repeat=max(1, arguments.repeat),
        search=arguments.search,
        hashes=not arguments.no_hashes,
        timings_wanted=not arguments.hashes_only,
    )
    facts["files_refused_by_kind"] = dict(guard.refused)
    facts["total_seconds"] = round(time.perf_counter() - started, 2)
    width = max(len(timing.label) for timing in timings)
    print(f"{'read'.ljust(width)}  first s  warm s  target  verdict  detail")
    for timing in timings:
        print(
            f"{timing.label.ljust(width)}  {timing.first:7.3f}  {timing.warm:6.3f}  "
            f"{timing.target:6.1f}  {timing.verdict:7}  {timing.detail}"
        )
    print(json.dumps(facts, indent=2))
    if arguments.json is not None:
        arguments.json.write_text(
            json.dumps(
                {"facts": facts, "timings": [timing.document() for timing in timings]}, indent=2
            )
            + "\n",
            encoding="utf-8",
        )
    outputs = facts.get("outputs") or {}
    if arguments.outputs is not None and outputs:
        arguments.outputs.write_text(json.dumps(outputs, indent=2) + "\n", encoding="utf-8")
    if arguments.compare is not None and outputs:
        differences = compare(json.loads(arguments.compare.read_text(encoding="utf-8")), outputs)
        if differences:
            print(f"{len(differences)} output(s) differ:")
            for line in differences:
                print(f"  {line}")
            return 1
        print(f"All {len(outputs)} outputs hash the same as {arguments.compare.name}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
