"""Genres over time: what the figures remember is never another database's, another snapshot's
or an older plays copy's (the review of the Genre explorer, findings 2, 3, 5 and 8)."""

from __future__ import annotations

import os
import shutil
import sqlite3
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text, update
from sqlalchemy.orm import Session, sessionmaker
from tests.unit.application.genre_history_support import TRACKS, Track, build_library

from beatneat.application import parallel_work, worker_reads
from beatneat.application.genre_history import cube as cube_module
from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBE_GENERATIONS, CUBES, CubeRules
from beatneat.application.genre_history.plays import HistoryCopyPlays, PlexPlays, SourcePlays
from beatneat.db.data_generations import read_generations
from beatneat.db.engine import create_session_factory
from beatneat.db.models import InventoryRecordModel, TrackMoodObservationModel
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES
from beatneat.domain.genre_values import genres_document

RELEASE = CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "split", basis="release")
type Factory = sessionmaker[Session]


@pytest.fixture(autouse=True)
def _forget() -> Iterator[None]:
    CUBES.clear()
    CUBES.configure_store(None)
    yield
    CUBES.flush_store()
    CUBES.configure_store(None)
    CUBES.clear()
    worker_reads._WORKER_FACTORIES.clear()


def _families(series: Any) -> dict[tuple[str, str], int]:
    return {(cell.period, cell.key): cell.tracks for cell in series.cells}


def _close(factory: Factory) -> None:
    engine = factory.kw["bind"]
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
    engine.dispose()
    # A rollback journal: a read-only connection then opens the copy with no -shm beside it.
    path = engine.url.database
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA journal_mode=DELETE")
    connection.close()


def _settle(path: Path) -> None:
    for suffix in ("-wal", "-shm"):
        path.with_name(path.name + suffix).unlink(missing_ok=True)


def _library(folder: Path, tracks: Sequence[Track]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    factory, _ids = build_library(folder, tracks)
    _close(factory)
    path = folder / "inventory.sqlite3"
    _settle(path)
    return path


# ---- finding 2: another database at the same path ---------------------------------------------
def _jazz_first() -> tuple[Track, ...]:
    return (replace(TRACKS[0], genres=("Jazz",)), *TRACKS[1:])


def test_a_replaced_database_with_the_same_counters_is_read_again(tmp_path: Path) -> None:
    rock = _library(tmp_path / "a", TRACKS)
    jazz = _library(tmp_path / "b", _jazz_first())
    path = tmp_path / "live" / "inventory.sqlite3"
    path.parent.mkdir()
    shutil.copyfile(rock, path)
    store = tmp_path / "store"
    CUBES.configure_store(store)
    factory = worker_reads.worker_session_factory(str(path))
    first = reads.read_series(factory, basis="release", rules=RELEASE)
    CUBES.flush_store()
    assert _families(first)[("1970", "rock")] == 3
    other = create_session_factory(create_engine(f"sqlite:///{jazz.as_posix()}"))
    assert read_generations(other, CUBE_GENERATIONS) == read_generations(factory, CUBE_GENERATIONS)
    other.kw["bind"].dispose()

    # The file is replaced (a restore): the worker's factory and the remembered read are its.
    _settle(path)
    os.replace(jazz, path)
    factory = worker_reads.worker_session_factory(str(path))
    replaced = reads.read_series(factory, basis="release", rules=RELEASE)
    assert _families(replaced)[("1970", "rock")] == 2
    assert _families(replaced)[("1970", "jazz")] == 1
    # After a restart, the stored read of the first database is not loaded either.
    CUBES.flush_store()
    CUBES.clear()
    restarted = reads.read_series(factory, basis="release", rules=RELEASE)
    assert _families(restarted)[("1970", "jazz")] == 1


def test_a_database_copied_over_the_file_in_place_is_read_again(tmp_path: Path) -> None:
    rock = _library(tmp_path / "a", TRACKS)
    jazz = _library(tmp_path / "b", _jazz_first())
    # Another database of its own (made apart, not a copy of the first).
    with sqlite3.connect(jazz) as connection:
        connection.execute(
            'UPDATE app_settings SET value = \'{"version": 1, "id": "another"}\' '
            "WHERE key = 'database-identity-v1'"
        )
    path = tmp_path / "live" / "inventory.sqlite3"
    path.parent.mkdir()
    shutil.copyfile(rock, path)
    CUBES.configure_store(tmp_path / "store")
    factory = worker_reads.worker_session_factory(str(path))
    assert (
        _families(reads.read_series(factory, basis="release", rules=RELEASE))[("1970", "rock")] == 3
    )
    CUBES.flush_store()
    _settle(path)
    shutil.copyfile(jazz, path)  # the same file, overwritten: its file identity is unchanged
    found = reads.read_series(factory, basis="release", rules=RELEASE)
    assert _families(found)[("1970", "jazz")] == 1
    CUBES.flush_store()
    CUBES.clear()
    assert (
        _families(reads.read_series(factory, basis="release", rules=RELEASE))[("1970", "jazz")] == 1
    )


# ---- finding 3: one snapshot per figure -------------------------------------------------------
def _grid(grid: Any) -> list[tuple[Any, ...]]:
    return [(cell.row, cell.column, cell.tracks, cell.families) for cell in grid.cells]


def test_a_write_between_the_tracks_and_their_facts_never_mixes_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, ids = build_library(tmp_path)
    before = reads.read_fact_grid(factory, rows_by="key", columns_by="tempo", rules=RELEASE)
    real = cube_module._read
    written: list[bool] = []

    def read_then_write(*args: Any, **keywords: Any) -> Any:
        found = real(*args, **keywords)
        if not written:
            written.append(True)
            # Big Love (Pop, 85 BPM) becomes a fast Jazz track in one write.
            with factory.begin() as session:
                session.execute(
                    update(InventoryRecordModel)
                    .where(InventoryRecordModel.id == ids[2])
                    .values(genre="Jazz", genres=genres_document(("Jazz",)), playlist_bpm=180)
                )
        return found

    CUBES.clear()
    monkeypatch.setattr(cube_module, "_read", read_then_write)
    found = reads.read_fact_grid(factory, rows_by="key", columns_by="tempo", rules=RELEASE)
    monkeypatch.setattr(cube_module, "_read", real)
    CUBES.clear()
    after = reads.read_fact_grid(factory, rows_by="key", columns_by="tempo", rules=RELEASE)
    assert written and _grid(before) != _grid(after)
    assert _grid(found) in (_grid(before), _grid(after))
    # The figure names the snapshot its counts come from (a view can drop an older answer).
    assert found.version.generations == after.version.generations
    assert after.version.generations == read_generations(factory, CUBE_GENERATIONS)


def test_a_new_mood_measurement_shows_without_a_library_change(tmp_path: Path) -> None:
    factory, ids = build_library(tmp_path)
    first = reads.read_fact_grid(factory, rows_by="mood", columns_by="tempo", rules=RELEASE)
    assert not any(cell.row == "tense" for cell in first.cells)
    with factory.begin() as session:
        record = session.get(InventoryRecordModel, ids[0])
        assert record is not None
        session.add(
            TrackMoodObservationModel(
                track_id=record.id,
                size_bytes=record.size_bytes,
                modified_time_ns=record.modified_time_ns,
                sha256="1" * 64,
                review_id="1" * 32,
                profile="profile",
                mood="Tense",
                mood_confidence=0.9,
            )
        )
    again = reads.read_fact_grid(factory, rows_by="mood", columns_by="tempo", rules=RELEASE)
    assert any(cell.row == "tense" for cell in again.cells)


# ---- finding 5: plays copies ------------------------------------------------------------------
class _Source:
    """A plays source whose copy can change, or fail to be read."""

    def __init__(self, record: int) -> None:
        self.source, self.label = "plex", "Plex"
        self.record = record
        self.plays = 3
        self.snapshot = "one"
        self.failing = False

    def version(self, _factory: Any) -> object:
        return self.snapshot

    def read(self, _factory: Any, _ids: Sequence[int]) -> SourcePlays:
        if self.failing:
            raise OSError("the copy cannot be read")
        return SourcePlays({self.record: self.plays}, datetime(2026, 11, 1, tzinfo=UTC))


def _plays(factory: Factory, source: _Source) -> float:
    series = reads.read_series(
        factory, basis="release", measure="plays", plays_sources=[source], rules=RELEASE
    )
    return sum(cell.value for cell in series.cells)


def test_a_new_plays_copy_shows_without_a_library_change(tmp_path: Path) -> None:
    factory, ids = build_library(tmp_path)
    source = _Source(ids[0])
    assert _plays(factory, source) == 3
    source.plays, source.snapshot = 12, "two"
    assert _plays(factory, source) == 12


def test_a_plays_copy_that_could_not_be_read_is_read_again(tmp_path: Path) -> None:
    factory, ids = build_library(tmp_path)
    source = _Source(ids[0])
    source.failing = True
    assert _plays(factory, source) == 0
    source.failing = False
    assert _plays(factory, source) == 3


def test_the_plex_copy_is_named_by_its_configuration_account_and_read(tmp_path: Path) -> None:
    # 0.8.64: Plex's plays come from the Plex plays cache (db/plex_plays), not the Duplicates
    # snapshot; a new read, another configuration or another account is another copy.
    from beatneat.db.plex_plays import PlexPlaysStore

    factory, _ids = build_library(tmp_path)
    cache = tmp_path / "cache"
    store = PlexPlaysStore(cache)
    assert PlexPlays(cache, "a").version(factory) == ("a", "", None)
    read = store.open_read("a", "server", "7")
    store.publish(read, tracks=0, outside=0, accounts={}, history_read=True, now=1_800_000_000)
    first = PlexPlays(cache, "a").version(factory)
    assert first != PlexPlays(cache, "b").version(factory)
    assert first != PlexPlays(cache, "a", "Listener B").version(factory)
    again = store.open_read("a", "server", "7")
    store.publish(again, tracks=0, outside=0, accounts={}, history_read=True, now=1_800_000_100)
    assert PlexPlays(cache, "a").version(factory) != first


def _history_tables(factory: Factory) -> dict[int, str]:
    with factory.begin() as session:
        for statement in (
            # 0.8.63 composed migration 0150's copy tables below the head: plain ones replace
            # them here, so the test's copies need none of 0150's checks.
            "DROP TABLE IF EXISTS media_server_history_entries",
            "DROP TABLE IF EXISTS media_server_history_copies",
            "CREATE TABLE media_server_history_copies (copy_id TEXT PRIMARY KEY, server TEXT, "
            "server_scope TEXT, status TEXT, started_at TEXT, finished_at TEXT, "
            "entry_count INTEGER)",
            "CREATE TABLE media_server_history_entries (copy_id TEXT, path_key TEXT, "
            "local_path TEXT, server_path TEXT, entry_key TEXT, rating REAL, plays INTEGER, "
            "last_played INTEGER, PRIMARY KEY (copy_id, path_key))",
        ):
            session.execute(text(statement))
        return {
            int(row[0]): str(row[1])
            for row in session.execute(text("SELECT id, normalized_path FROM inventory_records"))
        }


def _history_copy(factory: Factory, copy: str, day: str, path: str, plays: int) -> None:
    with factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO media_server_history_copies VALUES "
                "(:c, 'jriver', :s, 'completed', :t, :t, 1)"
            ),
            {"c": copy, "s": "a" * 64, "t": f"{day} 03:00:00.000000"},
        )
        session.execute(
            text(
                "INSERT INTO media_server_history_entries VALUES "
                "(:c, :k, :k, :k, 'e', NULL, :p, NULL)"
            ),
            {"c": copy, "k": path, "p": plays},
        )


def test_a_new_daily_history_copy_shows_with_its_own_time(tmp_path: Path) -> None:
    factory, ids = build_library(tmp_path)
    paths = _history_tables(factory)
    _history_copy(factory, "one", "2026-11-01", paths[ids[0]], 4)
    jriver = HistoryCopyPlays("jriver")

    def plays() -> tuple[float, Any]:
        series = reads.read_series(
            factory, basis="release", measure="plays", plays_sources=[jriver], rules=RELEASE
        )
        info = next(item for item in series.plays_sources if item.source == "jriver")
        return sum(cell.value for cell in series.cells), info.read_at

    total, read_at = plays()
    assert total == 4
    assert read_at == datetime(2026, 11, 1, 3, tzinfo=UTC)
    _history_copy(factory, "two", "2026-11-02", paths[ids[0]], 9)
    total, read_at = plays()
    assert total == 9
    assert read_at == datetime(2026, 11, 2, 3, tzinfo=UTC)


# ---- finding 8: a URI's options on the worker path --------------------------------------------
def test_the_worker_opens_only_what_it_can_open_as_the_caller_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _library(tmp_path, TRACKS[:2])
    monkeypatch.setattr(parallel_work, "configured_worker_processes", lambda: 4)
    monkeypatch.setattr(parallel_work, "in_worker_process", lambda: False)
    monkeypatch.setattr(worker_reads, "inventory_rows_estimate", lambda _factory: 10**6)

    def worker_file(url: str, **connect: Any) -> str | None:
        engine = create_engine(url, connect_args=connect)
        try:
            return reads._database_for_worker(create_session_factory(engine))
        finally:
            engine.dispose()

    plain = path.as_posix()
    # A plain file, and a read-only URI: the worker reads the same file read-only.
    assert Path(str(worker_file(f"sqlite:///{plain}"))) == path.resolve()
    assert worker_file(f"sqlite:///file:{plain}?mode=ro&uri=true", uri=True) == plain
    # Options a read-only worker connection cannot keep: the read stays with the caller's own.
    for options in ("mode=ro&immutable=1", "vfs=win32-none", "mode=ro&nolock=1"):
        assert worker_file(f"sqlite:///file:{plain}?{options}&uri=true", uri=True) is None
