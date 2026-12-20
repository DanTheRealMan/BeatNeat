"""How long a Genres over time read holds the interpreter lock from another thread.

Usage: ``uv run python scripts/measure_genres_lock.py <inventory.sqlite3> [--store DIR]
[--worker]`` (``--worker``: each read in a worker process, ``reads.in_worker``).

A ticker thread stands in for the window's GUI thread: it asks for the lock every millisecond
and records the longest wait while the main thread runs each read (the shared read itself, the
stored read when ``--store`` names a folder that holds one, then every figure from the
remembered read). Python hands the lock over every 5 ms, so a long wait means one call that does
not let go (a big parse, a sort, a C loop over many objects). Outside the desktop nothing marks
the GUI thread busy, so ``gui_yield.pause_for_gui`` never waits here: this measures the floor.
The database is opened read-only (``mode=ro``); the report holds timings only.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from measure_genres import factory_for

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES


class Ticker:
    def __init__(self) -> None:
        self.longest = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        last = time.perf_counter()
        while not self._stop.is_set():
            time.sleep(0.001)
            now = time.perf_counter()
            self.longest = max(self.longest, now - last)
            last = now

    def __enter__(self) -> Ticker:
        self._thread.start()
        time.sleep(0.01)
        self.longest = 0.0
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join()


def measured(read: Callable[[], Any]) -> dict[str, float]:
    with Ticker() as ticker:
        started = time.perf_counter()
        read()
        seconds = time.perf_counter() - started
    return {"seconds": round(seconds, 3), "longest_wait_ms": round(ticker.longest * 1000, 1)}


def _gc_pauses() -> list[float]:
    import gc

    pauses: list[float] = []
    started: list[float] = []

    def callback(phase: str, info: dict[str, int]) -> None:
        if phase == "start":
            started.append(time.perf_counter())
        elif started:
            pauses.append((time.perf_counter() - started.pop()) * 1000)

    gc.callbacks.append(callback)
    return pauses


def main() -> int:
    pauses = _gc_pauses()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("database", type=Path)
    parser.add_argument("--store", type=Path)
    parser.add_argument("--worker", action="store_true", help="read in a worker process")
    arguments = parser.parse_args()
    factory = factory_for(arguments.database, immutable=False)
    if arguments.store is not None:
        CUBES.configure_store(arguments.store)
    report: dict[str, Any] = {}

    def read(name: str, *args: Any, **keywords: Any) -> Callable[[], Any]:
        if arguments.worker:
            return lambda: reads.in_worker(name, factory, *args, store=arguments.store, **keywords)
        return lambda: getattr(reads, name)(factory, *args, **keywords)

    if arguments.worker:
        # Start the worker pool first (once per app run): not a read's own cost.
        report["worker pool start"] = measured(read("find_artists", "zzzz-none"))
    report["first read"] = measured(read("read_series"))
    CUBES.flush_store()
    figures: dict[str, Callable[[], Any]] = {
        "series by year": read("read_series", grain="year"),
        "albums": read("read_series", measure="albums"),
        "overview": read("read_overview"),
        "flows": read("read_flows"),
        "graph": read("read_graph", scope="album"),
        "taxonomy": read("read_taxonomy"),
        "evolution": read("read_artist_evolution", ["Fleetwood Mac"]),
        "mood grid": read("read_fact_grid"),
        "fingerprints": read("read_fingerprints"),
        "lifecycles": read("read_lifecycles"),
    }
    for name, read in figures.items():
        report[name] = measured(read)
    if arguments.store is not None:
        CUBES.clear()
        report["stored read"] = measured(lambda: reads.read_series(factory))
    report["garbage collection"] = {
        "collections": len(pauses),
        "longest_ms": round(max(pauses, default=0.0), 1),
    }
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
