"""Read-only counts and timings of Use the album's main cover (0.8.17).

On an inventory database opened strictly read-only through ``scripts/measure_library.py`` (its
``install_guard``: no file off drive C: but the database, no program, no network; its
``read_only_factory``: ``mode=ro&immutable=1``, ``PRAGMA query_only``; an older copy gets
``scripts/measure_albums.py``'s TEMP stand-ins), with the application's own code, it reports:

* **Mixed covers** before and after the compilation rule: the albums whose tracks carry more than
  one picture with ``mixed_covers_compilations`` ``include`` (every album, as 0.8.14 to 0.8.16
  counted them) and ``leave`` (the default: a compilation, album artist Various Artists, is left
  out), as ``library.albums.list``'s ``mixed_covers`` filter counts them;
* **the plan** of every Mixed covers album (``application/mixed_covers.plan_mixed_covers``, the
  database alone): albums offered and with how many tracks (offered, checked, protected by kind,
  by reason), albums skipped by reason, and the albums with tracks in more than one folder and
  with one odd track;
* **timings**: the plan of one album and of 500 albums (cold: its first run; warm: the median of
  the others), and the plan of every Mixed covers album;
* **ties** (0.8.19): the albums whose most common pictures tie, under
  ``mixed_covers_ties`` ``leave`` (left out as ``tie``, as 0.8.17 did) and ``ask`` (the default:
  ``needs_choice`` with their candidates), how many are two-way and how many three-way or more,
  the tied albums left out because none of their pictures can be written (and why), and the plan
  of every Mixed covers album under ``leave`` timed beside the default's.

The preview's compilation-flag check reads each file's tag, so it cannot run here (the guard
refuses the library's files); the report says so. Nothing but numbers is printed: no title,
artist or path.

Usage: ``uv run python scripts/measure_mixed_covers.py <inventory.sqlite3> [--repeat 3]
[--json counts.json]``.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

if __package__ in {None, ""}:  # run as a script: the measure scripts sit beside it
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import measure_albums as albums_script  # type: ignore[import-not-found,no-redef]
    import measure_library as library  # type: ignore[import-not-found,no-redef]
else:  # imported by the tests as scripts.measure_mixed_covers
    from scripts import measure_albums as albums_script
    from scripts import measure_library as library

BATCH: Final = 500


def _timed(run: Callable[[], Any], repeat: int) -> tuple[float, float, Any]:
    """(first seconds, warm median seconds, the last result)."""

    times: list[float] = []
    result: Any = None
    for _ in range(max(1, repeat)):
        started = time.perf_counter()
        result = run()
        times.append(time.perf_counter() - started)
    warm = statistics.median(times[1:]) if len(times) > 1 else times[0]
    return round(times[0], 3), round(warm, 3), result


def measure(database: str, *, repeat: int = 3) -> dict[str, Any]:
    """The counts and timings (see the module); numbers only."""

    from beatneat.application import album_index
    from beatneat.application.album_index import AlbumRules, AlbumSelection
    from beatneat.application.mixed_covers import (
        MixedCoverRules,
        folder_of,
        plan_mixed_covers,
    )

    statements, made = albums_script.schema_shims(database)
    factory = library.read_only_factory(database, shims=statements)
    album_index.clear_album_caches()
    report: dict[str, Any] = {"stand_ins": made}
    started = time.perf_counter()
    index = album_index.read_album_index(factory)
    facts = album_index.read_album_facts(factory, index)
    report["read_seconds"] = round(time.perf_counter() - started, 3)
    report["albums"] = len(index.albums)
    report["tracks"] = index.tracks
    report["tracks_with_cover_facts"] = facts.coverage.tracks_with_facts
    counts = {}
    for choice in ("include", "leave"):
        selection = AlbumSelection(index, facts, AlbumRules(mixed_covers_compilations=choice))
        counts[choice] = selection.counts()["mixed_covers"]
    report["mixed_covers_before_compilation_rule"] = counts["include"]
    report["mixed_covers_after_compilation_rule"] = counts["leave"]
    report["compilations_left_out"] = counts["include"] - counts["leave"]

    rules = MixedCoverRules()
    first, warm, plan = _timed(lambda: plan_mixed_covers(factory, rules, None, index=index), repeat)
    report["plan_every_mixed_album_seconds"] = {"first": first, "warm": warm}
    offered = plan.offered
    totals = plan.totals()
    protections: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    for album in offered:
        for track in album.odd:
            reasons[track.reason] += 1
            if track.protection is not None:
                protections[track.protection] += 1
    report["plan"] = {
        **totals,
        "odd_tracks_by_reason": dict(reasons),
        "odd_tracks_protected_by_kind": dict(protections),
        "offered_albums_with_one_odd_track": sum(1 for album in offered if len(album.odd) == 1),
        "offered_albums_with_tracks_in_several_folders": sum(
            1
            for album in offered
            if len(
                {folder_of(track.path).casefold() for track in album.odd}
                | {folder.casefold() for folder in (album.main.folders if album.main else ())}
            )
            > 1
        ),
        "offered_tracks_per_album_max": max((len(album.odd) for album in offered), default=0),
    }
    keys = [album.key for album in plan.albums]
    if keys:
        one = keys[:1]
        first, warm, _result = _timed(
            lambda: plan_mixed_covers(factory, rules, one, index=index), repeat
        )
        report["plan_one_album_seconds"] = {"first": first, "warm": warm}
        batch = keys[:BATCH]
        first, warm, _result = _timed(
            lambda: plan_mixed_covers(factory, rules, batch, index=index), repeat
        )
        report["plan_500_albums_seconds"] = {"first": first, "warm": warm, "albums": len(batch)}
    leave = MixedCoverRules(ties="leave")
    first, warm, left = _timed(lambda: plan_mixed_covers(factory, leave, None, index=index), repeat)
    report["ties"] = ties_report(plan, left)
    report["ties"]["plan_every_mixed_album_seconds_leave"] = {"first": first, "warm": warm}
    folder_rules = MixedCoverRules(main_cover="album_folder")
    folder_plan = plan_mixed_covers(factory, folder_rules, None, index=index)
    report["plan_album_folder_rule"] = folder_plan.totals()
    report["ties_album_folder_rule"] = ties_report(
        folder_plan,
        plan_mixed_covers(
            factory, MixedCoverRules(main_cover="album_folder", ties="leave"), None, index=index
        ),
    )
    report["compilation_flag_check"] = (
        "not measured: the preview reads each track's tag, which the guard refuses here"
    )
    return report


def ties_report(asked: Any, left: Any) -> dict[str, Any]:
    """0.8.19: the ties of one plan under ``ask`` (``asked``) and ``leave`` (``left``)."""

    tied = [album for album in asked.albums if album.candidates]
    ways: Counter[str] = Counter()
    for album in tied:
        count = len(album.candidates)
        ways["2" if count == 2 else "3" if count == 3 else "4_or_more"] += 1
    unwritable: Counter[str] = Counter(
        str(album.skipped) for album in tied if album.skipped is not None
    )
    candidates = [candidate for album in tied for candidate in album.candidates]
    return {
        "albums_tied_under_leave": sum(1 for album in left.albums if album.skipped == "tie"),
        "albums_tied": len(tied),
        "albums_needing_choice": sum(1 for album in asked.albums if album.needs_choice),
        "ways": {key: ways[key] for key in ("2", "3", "4_or_more")},
        "candidates_most": max((len(album.candidates) for album in tied), default=0),
        "tied_albums_left_out_by_reason": dict(unwritable),
        "candidates": len(candidates),
        "candidates_not_writable_by_reason": dict(
            Counter(str(item.skipped) for item in candidates if item.skipped is not None)
        ),
        "tracks_offered_per_candidate_max": max(
            (len(candidate.odd) for candidate in candidates), default=0
        ),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("database", help="the inventory.sqlite3 to read (read-only)")
    parser.add_argument("--repeat", type=int, default=3, help="runs per timing (default 3)")
    parser.add_argument("--json", type=Path, help="also write the report to this file (on C:)")
    arguments = parser.parse_args(argv)
    database = os.path.abspath(arguments.database)
    guard = library.install_guard(database)
    started = time.perf_counter()
    report = measure(database, repeat=max(1, arguments.repeat))
    report["files_refused_by_kind"] = dict(guard.refused)
    report["total_seconds"] = round(time.perf_counter() - started, 2)
    print(json.dumps(report, indent=2))
    if arguments.json is not None:
        arguments.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
