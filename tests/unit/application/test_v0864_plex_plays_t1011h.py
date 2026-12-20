"""0.8.64 (review T1011h): the damaged-cache set-aside, made safe around it.

* **The cache prune never deletes live data kept in the cache folder** (H3). The prune (Save
  after a shorter Cache retention, ``maintenance.cache.prune``) removes cache files by their age;
  it now leaves alone, and the cache statistics no longer count:
  - the Plex plays cache, its journal and the damaged copies set aside beside it;
  - the Plex facts for Duplicates review (a live SQLite file and its journal);
  - the saved duplicate comparison, a paused comparison's checkpoint and its run markers;
  - the checkpoints of paused CSV exports of a saved view.
* **Only a cache still damaged is set aside** (H2): the file is read again, read-only, just
  before it is moved; a healthy cache (another program set the damaged one aside and built a new
  one meanwhile), a hot journal only a writer can roll back, or a lock confirms nothing.
* **A cache that can't be moved keeps its journal beside it** (H1): the journal moved first goes
  back (best effort).

Synthetic files and a synthetic Library only.
"""

from __future__ import annotations

import os
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0864_plex_plays_confirmed import _two_plays
from tests.unit.application.test_v0864_plex_plays_library import _read
from tests.unit.db.test_library_plex_facet import _library, _publish

from beatneat.application.cache_maintenance import CacheMaintenanceService
from beatneat.application.plex_plays import CACHE_SET_ASIDE, CACHE_UNREADABLE
from beatneat.db import plex_plays as plays_db
from beatneat.db.plex_plays import STORE_NAME, PlexPlaysItem, PlexPlaysStore

CORRUPT = b"synthetic bytes that are not a database" * 32
NOW = datetime(2027, 1, 10, 12, tzinfo=UTC)
OLD = (NOW - timedelta(days=60)).timestamp()


def _parked(store: PlexPlaysStore) -> list[Path]:
    return sorted(store.path.parent.glob(f"{STORE_NAME}.damaged-*"))


def _old(*paths: Path) -> None:
    for path in paths:
        os.utime(path, (OLD, OLD))


def _write(path: Path, data: bytes = b"synthetic") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _malformed(path: Path) -> None:
    """A real SQLite file whose first page's tree header is damaged ("malformed")."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE t (a TEXT)")
        db.executemany("INSERT INTO t VALUES (?)", [("x" * 200,)] * 200)
        db.commit()
    data = bytearray(path.read_bytes())
    data[100:108] = b"\xff" * 8
    path.write_bytes(bytes(data))


# ---- H3: the cache prune ------------------------------------------------------------------------
def test_the_cache_prune_keeps_the_plays_cache_its_journal_and_damaged_copies(
    tmp_path: Path,
) -> None:
    factory, _paths = _library(tmp_path, ("one.mp3",))
    cache = tmp_path / "cache"
    _publish(cache, [PlexPlaysItem("1", 0, "k", 3)], [])
    store = PlexPlaysStore(cache)
    journal = _write(cache / f"{STORE_NAME}-journal", b"")  # an empty journal is never hot
    damaged = _write(cache / f"{STORE_NAME}.damaged-20261201T030000Z", CORRUPT)
    damaged_journal = _write(cache / f"{STORE_NAME}.damaged-20261201T030000Z-journal")
    ordinary = _write(cache / "plex-path-identities-v1.json", b"{}")
    _old(store.path, journal, damaged, damaged_journal, ordinary)
    before = CacheMaintenanceService(factory, cache).statistics()
    result = CacheMaintenanceService(factory, cache).prune(30, now=NOW)
    assert result.file_count == 1 and result.failed_file_count == 0
    assert not ordinary.exists()
    for kept in (store.path, journal, damaged, damaged_journal):
        assert kept.exists(), kept.name
    assert damaged.read_bytes() == CORRUPT
    assert store.summary("known") is not None
    # Live data isn't a cache file: the statistics don't count it either.
    assert before.cache_file_count == 1


def test_the_cache_prune_keeps_the_other_live_state_of_the_cache_folder(tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path, ("one.mp3",))
    cache = tmp_path / "cache"
    kept = [
        _write(cache / "plex-review-facts-v1.sqlite3"),
        _write(cache / "plex-review-facts-v1.sqlite3-journal"),
        _write(cache / "duplicate-patterns-v1.jsonl"),
        _write(cache / "duplicate-patterns-v1.partial"),
        _write(cache / "duplicate-patterns-v1.checkpoint"),
        _write(cache / "duplicate-patterns-v1.running"),
        _write(cache / "duplicate-patterns-v1.control"),
        _write(cache / "duplicate-patterns-v1.control.lock"),
        _write(cache / "saved-view-exports" / ("a" * 32) / "checkpoint.json"),
        _write(cache / "saved-view-exports" / ("a" * 32) / "rows.csv.part"),
    ]
    pruned = [
        _write(cache / "recovery-judgments-v1.json"),
        _write(cache / "startup-timings.json"),
        _write(cache / "plex-artwork-fingerprints-v1.json"),
        _write(cache / "genre-history" / "cube.gz"),
        _write(cache / "album-thumbnails" / "ab" / "abcdef"),
        _write(cache / "musicbrainz-add-release" / "page.html"),
        # A name that only starts like a protected one, in a subfolder, is a cache file.
        _write(cache / "album-thumbnails" / "plex-plays-v1.sqlite3"),
    ]
    _old(*kept, *pruned)
    result = CacheMaintenanceService(factory, cache).prune(30, now=NOW)
    assert result.file_count == len(pruned) and result.failed_file_count == 0
    for path in kept:
        assert path.exists(), path
    for path in pruned:
        assert not path.exists(), path


def test_the_protected_names_are_the_stores_own() -> None:
    from beatneat.application import cache_maintenance
    from beatneat.automation import duplicate_compare_checkpoint as checkpoint
    from beatneat.automation import saved_views_operations
    from beatneat.automation.duplicate_pattern_snapshot import SNAPSHOT_NAME
    from beatneat.db import plex_facts

    def protected(name: str) -> bool:
        return name.startswith(cache_maintenance.KEPT_FILE_PREFIXES)

    assert protected(STORE_NAME) and protected(f"{STORE_NAME}.damaged-20270110T090000Z")
    assert protected(plex_facts._STORE)
    names = (
        SNAPSHOT_NAME,
        checkpoint.PARTIAL_NAME,
        checkpoint.JOURNAL_NAME,
        checkpoint.RUNNING_NAME,
        checkpoint.CONTROL_NAME,
        checkpoint.CONTROL_LOCK_NAME,
        checkpoint.TORN_NAME,
        checkpoint.DISCARDING_NAME,
        checkpoint.JOURNAL_NAME + ".restore",
    )
    for name in names:
        assert protected(name), name
    # Each kept folder is its store's own: the saved-view exports' and the comparison's kept
    # Cancels (0.8.64 integration, review-pace's intents folder).
    assert checkpoint.INTENTS_NAME in cache_maintenance.KEPT_FOLDERS
    source = Path(saved_views_operations.__file__).read_text(encoding="utf-8")
    for folder in cache_maintenance.KEPT_FOLDERS - {checkpoint.INTENTS_NAME}:
        assert f'"{folder}"' in source


def test_the_prune_of_a_set_aside_cache_keeps_it(tmp_path: Path) -> None:
    # The T1011h probe, with a fixed now.
    factory, _paths = _library(tmp_path, ("one.mp3",))
    cache = tmp_path / "cache"
    store = PlexPlaysStore(cache)
    _write(store.path, CORRUPT)
    _old(store.path)
    parked = store.set_aside()
    assert parked is not None
    CacheMaintenanceService(factory, cache).prune(30, now=NOW)
    assert parked.exists() and parked.read_bytes() == CORRUPT


# ---- H2: only a cache still damaged is set aside ------------------------------------------------
def test_a_healthy_cache_is_never_set_aside(tmp_path: Path) -> None:
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    before = store.path.read_bytes()
    assert store.set_aside() is None
    assert store.path.read_bytes() == before and _parked(store) == []
    assert store.published("config-1") is not None


def test_a_cache_another_program_rebuilt_is_not_set_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The T1011h probe: the other program sets the damaged cache aside and builds a new one
    # before this one's set-aside runs.
    plex = _two_plays()
    cache = tmp_path / "cache"
    store = PlexPlaysStore(cache)
    other = PlexPlaysStore(cache)
    _write(store.path, CORRUPT)
    original = PlexPlaysStore.set_aside

    def late(self: PlexPlaysStore, **keywords: Any) -> Any:
        if self is store:
            assert original(other) is not None
            assert _read(plex, tmp_path, other)["status"] == "read"
        return original(self, **keywords)

    monkeypatch.setattr(PlexPlaysStore, "set_aside", late)
    result = _read(plex, tmp_path, store)
    monkeypatch.setattr(PlexPlaysStore, "set_aside", original)
    # This read says the cache couldn't be read; the new cache stays where it is.
    assert result == {"status": "failed", "message": CACHE_UNREADABLE}
    assert other.published("config-1") is not None
    (parked,) = _parked(store)
    assert parked.read_bytes() == CORRUPT


def test_a_really_malformed_cache_is_set_aside(tmp_path: Path) -> None:
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    _malformed(store.path)
    damaged = store.path.read_bytes()
    result = _read(plex, tmp_path, store)
    (parked,) = _parked(store)
    assert result == {"status": "failed", "message": CACHE_SET_ASIDE, "set_aside": parked.name}
    assert parked.read_bytes() == damaged
    assert plex.requests == []


def test_a_hot_journal_only_a_writer_can_roll_back_confirms_nothing(tmp_path: Path) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    _write(store.path, CORRUPT)
    journal = _write(store.path.with_name(f"{STORE_NAME}-journal"), b"synthetic hot journal")
    assert store.set_aside() is None
    assert store.path.read_bytes() == CORRUPT and journal.exists() and _parked(store) == []
    # A read opens the cache to write: SQLite drops the journal it can't play back, and the
    # cache, still damaged, is set aside.
    result = _read(_two_plays(), tmp_path, store)
    assert result["status"] == "failed" and result["message"] == CACHE_SET_ASIDE
    assert not journal.exists() and [path.read_bytes() for path in _parked(store)] == [CORRUPT]


def test_a_locked_cache_confirms_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plays_db, "_TIMEOUT_SECONDS", 0.2)
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    with closing(sqlite3.connect(store.path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        assert store.set_aside() is None
        other.execute("ROLLBACK")
    assert _parked(store) == [] and store.published("config-1") is not None


# ---- H1: a cache that can't be moved keeps its journal ------------------------------------------
def test_a_cache_that_cannot_be_moved_keeps_its_journal_beside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plays_db, "_RENAME_PAUSE_SECONDS", 0.001)
    store = PlexPlaysStore(tmp_path / "cache")
    _write(store.path, CORRUPT)
    # A journal SQLite doesn't take as hot (it would play a hot one back first).
    journal = _write(store.path.with_name(f"{STORE_NAME}-journal"), b"\x00" * 512)
    rename = Path.rename
    moved: list[str] = []

    def cache_held(self: Path, target: Any) -> Path:
        if self == store.path:
            raise PermissionError("synthetic: another program holds the cache")
        moved.append(self.name)
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", cache_held)
    started = time.monotonic()
    assert store.set_aside() is None
    assert time.monotonic() - started < 5
    # The journal went aside first, then came back beside its cache.
    assert moved[0] == journal.name and len(moved) == 2
    assert store.path.read_bytes() == CORRUPT and journal.read_bytes() == b"\x00" * 512
    assert _parked(store) == []


def test_a_damaged_cache_takes_its_cold_journal_along(tmp_path: Path) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    _write(store.path, CORRUPT)
    journal = _write(store.path.with_name(f"{STORE_NAME}-journal"), b"\x00" * 512)
    parked = store.set_aside(now=NOW.timestamp())
    assert parked is not None and not journal.exists() and not store.path.exists()
    assert parked.with_name(f"{parked.name}-journal").read_bytes() == b"\x00" * 512
