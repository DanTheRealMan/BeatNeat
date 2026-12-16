"""Credits Index: totals across batches, Pause and Continue, and the table's limits.

Synthetic, invented credits only (10,000 tracks). The frames go through the SDK with a fake host
whose store is a dictionary held to the app's limits (1 MiB in all, 256 KiB a value); no library
or network is touched. The CSV the app writes is checked by the repository's integration test.
"""

from __future__ import annotations

import importlib
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "src"
if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))

import credits_index  # noqa: E402

STORE_TOTAL = 1024 * 1024
STORE_VALUE = 256 * 1024


class FakeHost:
    """The app's side of ``host(frame)``: a store held to the app's limits."""

    def __init__(self, store: dict[str, Any] | None = None) -> None:
        self.store: dict[str, Any] = store if store is not None else {}
        self.logs: list[str] = []

    def __call__(self, frame: str) -> str:
        request = json.loads(frame)
        kind = request["type"]
        if kind == "store_get":
            return json.dumps({"type": "value", "value": self.store.get(request["key"])})
        if kind == "store_set":
            value = request["value"]
            if value is None:
                self.store.pop(request["key"], None)
                return '{"type":"ok"}'
            size = len(json.dumps(value, separators=(",", ":")).encode())
            others = sum(
                len(json.dumps(item, separators=(",", ":")).encode()) + len(key)
                for key, item in self.store.items()
                if key != request["key"]
            )
            if size > STORE_VALUE or others + size + len(request["key"]) > STORE_TOTAL:
                return '{"type":"refused","reason":"The plugin\'s store is full."}'
            self.store[request["key"]] = value
            return '{"type":"ok"}'
        if kind == "log":
            self.logs.append(request["message"])
        return '{"type":"ok"}'


def synthetic_tracks(count: int = 10_000) -> list[dict[str, Any]]:
    """Invented tracks: 1,000 albums of ten, 400 artists, 300 composers, 60 producers and 25
    labels; every tenth track names no one."""

    tracks = []
    for number in range(count):
        album = number // 10
        artist = f"Invented Artist {album % 400:03d}"
        named = number % 10 != 9
        tracks.append(
            {
                "title": f"Invented Song {number:05d}",
                "artist": artist,
                "album_artist": artist,
                "album": f"Invented Album {album:04d}",
                "date": f"{1960 + album % 60}-01-01",
                "composer": (
                    f"Composer {number % 300:03d}; Composer {(number + 7) % 300:03d}"
                    if named
                    else None
                ),
                "producer": f"Producer {album % 60:02d}" if named else "",
                "publisher": f"Label {album % 25:02d}" if named else None,
            }
        )
    return tracks


def _batches(tracks: list[dict[str, Any]], size: int = 50) -> Iterator[list[dict[str, Any]]]:
    for start in range(0, len(tracks), size):
        yield tracks[start : start + size]


def _fresh_plugin() -> Any:
    """A new plugin instance, as a fresh plugin host would start one (no memory).

    Imported afresh by name rather than reloaded: another test in the same process may have
    dropped the module and its folder from the import state (``tests/plugin_native.py`` does).
    """

    if str(SOURCE) not in sys.path:
        sys.path.insert(0, str(SOURCE))
    for name in [
        key for key in sys.modules if key.split(".")[0] in {"credits_index", "beatneat_plugin"}
    ]:
        del sys.modules[name]
    module = importlib.import_module("credits_index")
    return module.PLUGIN


def _initialize(plugin: Any, host: FakeHost) -> None:
    plugin.bind(host)
    assert json.loads(plugin.handle('{"type":"initialize","api":"1.0"}'))["type"] == "ready"


def _run_batch(plugin: Any, run: str, index: int, count: int, chunk: list[dict[str, Any]]) -> None:
    frame = {
        "type": "run_batch",
        "contribution": credits_index.CONTRIBUTION,
        "run": run,
        "batch": {"index": index, "count": count},
        "options": {},
        "tracks": [{"ref": f"t{position}", **track} for position, track in enumerate(chunk, 1)],
    }
    results = json.loads(plugin.handle(json.dumps(frame)))
    assert results == {"type": "results", "proposals": [], "findings": [], "evidence": []}


def _report(plugin: Any, run: str, **options: Any) -> tuple[list[list[Any]], list[str], int]:
    rows: list[list[Any]] = []
    summary: list[str] = []
    pages = 0
    while True:
        pages += 1
        frame = {
            "type": "finish",
            "contribution": credits_index.CONTRIBUTION,
            "run": run,
            "options": options,
            "page": pages,
        }
        report = json.loads(plugin.handle(json.dumps(frame)))["report"]
        assert report["columns"] == credits_index.COLUMNS
        rows += report["rows"]
        summary = report["summary"]
        if not report["more"]:
            return rows, summary, pages


def _whole_run(tracks: list[dict[str, Any]], run: str = "run-1") -> tuple[Any, FakeHost]:
    host = FakeHost()
    plugin = _fresh_plugin()
    _initialize(plugin, host)
    chunks = list(_batches(tracks))
    for index, chunk in enumerate(chunks, 1):
        _run_batch(plugin, run, index, len(chunks), chunk)
    return plugin, host


@pytest.fixture(scope="module")
def tracks() -> list[dict[str, Any]]:
    return synthetic_tracks()


@pytest.fixture(scope="module")
def indexed(tracks: list[dict[str, Any]]) -> Any:
    plugin, _host = _whole_run(tracks)
    return plugin


@pytest.fixture(scope="module")
def uninterrupted(indexed: Any) -> tuple[list[list[Any]], list[str], int]:
    return _report(indexed, "run-1")


def test_ten_thousand_tracks_are_indexed(
    uninterrupted: tuple[list[list[Any]], list[str], int],
) -> None:
    rows, summary, pages = uninterrupted
    by_role: dict[str, list[list[Any]]] = {}
    for row in rows:
        by_role.setdefault(row[0], []).append(row)
    assert len(by_role["Composer"]) == 300
    assert len(by_role["Producer"]) == 60
    assert len(by_role["Label"]) == 25
    assert len(by_role["No credits"]) == 1_000
    assert summary[0] == "10000 tracks: 300 composers, 60 producers, 25 labels."
    assert summary[1] == "1000 tracks name no composer, producer or label."
    # Each name's tracks, albums, artists and years.
    label = next(row for row in by_role["Label"] if row[1] == "Label 00")
    assert label[2:7] == [360, 40, 16, 1960, 2015]
    assert label[7].endswith("and 11 more") and label[7].count(";") == 4
    composer = by_role["Composer"][0]
    assert composer[:3] == ["Composer", "Composer 007", 68]
    # Ordered by tracks, then name; 1,385 rows in two pages of at most 1,000.
    assert pages == 2 and len(rows) == 1_385
    counts = [row[2] for row in by_role["Composer"]]
    assert counts == sorted(counts, reverse=True)


def test_a_paused_and_continued_run_matches_an_uninterrupted_one(
    tracks: list[dict[str, Any]], uninterrupted: tuple[list[list[Any]], list[str], int]
) -> None:
    chunks = list(_batches(tracks))
    store: dict[str, Any] = {}
    first = _fresh_plugin()
    _initialize(first, FakeHost(store))
    for index, chunk in enumerate(chunks[:83], 1):
        _run_batch(first, "run-1", index, len(chunks), chunk)
    # Paused: the plugin host is gone. Continued: a fresh instance with the same store goes on
    # at the next batch; the app hands the last batch again once (a crash before its checkpoint
    # was saved), and it is not counted twice.
    second = _fresh_plugin()
    _initialize(second, FakeHost(store))
    _run_batch(second, "run-1", 83, len(chunks), chunks[82])
    for index, chunk in enumerate(chunks[83:], 84):
        _run_batch(second, "run-1", index, len(chunks), chunk)
    assert _report(second, "run-1") == uninterrupted


def test_a_new_run_starts_from_nothing(tracks: list[dict[str, Any]]) -> None:
    plugin, host = _whole_run(tracks[:500], run="run-1")
    chunks = list(_batches(tracks[:100]))
    for index, chunk in enumerate(chunks, 1):
        _run_batch(plugin, "run-2", index, len(chunks), chunk)
    rows, summary, _pages = _report(plugin, "run-2")
    assert summary[0].startswith("100 tracks:")
    assert all(row[2] <= 100 for row in rows)
    assert host.store["credits:meta"]["run"] == "run-2"


@pytest.mark.parametrize(
    ("options", "names", "with_none"),
    [
        ({}, 385, 1_000),
        ({"max-rows": 100}, 100, 1_000),
        ({"min-tracks": 100}, 85, 1_000),
        ({"include-none": False}, 385, 0),
        ({"max-rows": 10, "include-none": False}, 10, 0),
    ],
)
def test_the_row_limits(indexed: Any, options: dict[str, Any], names: int, with_none: int) -> None:
    rows, summary, _pages = _report(indexed, "run-1", **options)
    assert sum(row[0] != "No credits" for row in rows) == names
    assert sum(row[0] == "No credits" for row in rows) == with_none
    if "max-rows" in options:
        assert any("names with the most tracks are listed" in line for line in summary)


def test_the_columns_stay_within_the_app_s_limits(
    uninterrupted: tuple[list[list[Any]], list[str], int],
) -> None:
    rows, summary, _pages = uninterrupted
    assert len(credits_index.COLUMNS) <= 30
    assert all(len(row) == len(credits_index.COLUMNS) for row in rows)
    assert all(len(str(cell)) <= 500 for row in rows for cell in row)
    assert len(summary) <= 20 and all(len(line) <= 200 for line in summary)


def test_when_the_store_is_full_the_index_stops_growing_and_says_so() -> None:
    plugin = _fresh_plugin()
    host = FakeHost()
    _initialize(plugin, host)
    many = [
        {
            "title": f"Song {n}",
            "artist": f"Artist {n}",
            "album": f"Album {n}",
            "composer": f"Composer number {n:06d} of a long invented name",
        }
        for n in range(6_000)
    ]
    chunks = list(_batches(many))
    for index, chunk in enumerate(chunks, 1):
        _run_batch(plugin, "run-big", index, len(chunks), chunk)
    rows, summary, _pages = _report(plugin, "run-big")
    assert summary[-1] == "The index outgrew the plugin's store, so its counts are partial."
    assert host.logs and "outgrew" in host.logs[0]
    assert rows


def test_names_are_split_and_tidied() -> None:
    assert credits_index._names("composer", "Ann Vale; Bo Reed / Cy  Lune") == [
        "Ann Vale",
        "Bo Reed",
        "Cy Lune",
    ]
    assert credits_index._names("publisher", "Fox & Hound; Records") == ["Fox & Hound; Records"]
    assert credits_index._names("producer", "") == []
    assert credits_index._names("producer", "Ann Vale; Ann Vale") == ["Ann Vale"]
