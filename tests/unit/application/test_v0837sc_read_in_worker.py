"""0.8.37 (part SC, U-01): a whole read in a worker process of the shared pool.

``worker_reads.read_in_worker`` runs a module-level read of a session factory in a worker on its
own read-only factory of the same database file, so the desktop's heavy background reads stop
taking turns with the window on the window's interpreter lock. The result is the one the read
gives in the caller's process; it runs there when no worker may read the database (in memory),
with one worker process, or after the pool was shut down.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import parallel_work, worker_reads
from beatneat.application.worker_reads import read_in_worker, worker_session_factory


def _titles(factory: sessionmaker[Session], prefix: str, *, upper: bool = False) -> Any:
    """A read: the titles starting with ``prefix`` and the process that read them."""

    with factory() as session:
        rows = [
            str(title).upper() if upper else str(title)
            for (title,) in session.execute(
                text("SELECT title FROM songs WHERE title LIKE :prefix ORDER BY id"),
                {"prefix": f"{prefix}%"},
            )
        ]
    return rows, os.getpid()


def _write(factory: sessionmaker[Session]) -> None:
    with factory.begin() as session:
        session.execute(text("INSERT INTO songs (title) VALUES ('written')"))


def _occupy_worker(ready: Path, release: Path) -> None:
    ready.touch()
    deadline = time.monotonic() + 120
    while not release.is_file():
        if time.monotonic() >= deadline:
            raise TimeoutError("The test did not release this worker")
        time.sleep(0.05)


@pytest.fixture
def factory(tmp_path: Path) -> sessionmaker[Session]:
    engine = create_engine(f"sqlite:///{tmp_path / 'library.sqlite3'}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE songs (id INTEGER PRIMARY KEY, title TEXT)"))
        for index in range(50):
            connection.execute(
                text("INSERT INTO songs (title) VALUES (:title)"), {"title": f"Song {index}"}
            )
    return sessionmaker(bind=engine)


@pytest.fixture(autouse=True)
def _no_worker_left_behind() -> Iterator[None]:
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    yield
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)


def test_the_read_runs_in_a_worker_and_gives_the_same_result(
    factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker_reads, "configured_worker_processes", lambda: 2)
    here = _titles(factory, "Song 1", upper=True)
    there = read_in_worker(_titles, factory, ("Song 1",), {"upper": True})
    assert there[0] == here[0] and len(here[0]) == 11
    assert there[1] != os.getpid()  # read by a worker process
    # The worker's factory is read-only: a read that writes is refused there.
    with pytest.raises(Exception, match=r"readonly|read-only|query_only|attempt to write"):
        read_in_worker(_write, factory)


def test_the_read_stays_here_when_no_worker_may_run_it(
    factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker_reads, "configured_worker_processes", lambda: 1)
    assert read_in_worker(_titles, factory, ("Song 4",))[1] == os.getpid()
    monkeypatch.setattr(worker_reads, "configured_worker_processes", lambda: 2)
    # A small read stays here (a worker costs more than it saves).
    assert read_in_worker(_titles, factory, ("Song 4",), rows=50)[1] == os.getpid()
    assert read_in_worker(_titles, factory, ("Song 4",), rows=10**6)[1] != os.getpid()
    monkeypatch.setattr(worker_reads, "configured_worker_processes", lambda: 2)
    memory = sessionmaker(bind=create_engine("sqlite://"))
    with memory.begin() as session:
        session.execute(text("CREATE TABLE songs (id INTEGER PRIMARY KEY, title TEXT)"))
        session.execute(text("INSERT INTO songs (title) VALUES ('Song in memory')"))
    assert read_in_worker(_titles, memory, ("Song",)) == (["Song in memory"], os.getpid())
    # A pool shut down meanwhile (the window closed): the read finishes here.
    monkeypatch.setattr(parallel_work.READ_POOL, "acquire", lambda _processes: None)
    assert read_in_worker(_titles, factory, ("Song 2",))[1] == os.getpid()


def test_a_whole_read_never_waits_behind_the_shared_pool(
    factory: sessionmaker[Session], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole reads have a pool of their own: a computation holding every worker of the
    shared pool does not delay them."""

    monkeypatch.setattr(worker_reads, "configured_worker_processes", lambda: 2)
    busy = parallel_work.SHARED_POOL.acquire(2)
    assert busy is not None
    release = tmp_path / "release"
    ready = [tmp_path / f"worker-{index}" for index in range(2)]
    blockers = [busy.submit(_occupy_worker, marker, release) for marker in ready]
    with ThreadPoolExecutor(max_workers=1) as caller:
        try:
            deadline = time.monotonic() + 60
            while not all(marker.is_file() for marker in ready):
                assert time.monotonic() < deadline, "Both shared workers must start"
                time.sleep(0.05)
            rows, pid = caller.submit(read_in_worker, _titles, factory, ("Song 3",)).result(
                timeout=45
            )
            assert all(not blocker.done() for blocker in blockers)
            assert pid != os.getpid() and len(rows) == 11
        finally:
            release.touch()
            parallel_work.SHARED_POOL.release(busy)


def test_a_worker_keeps_one_factory_per_database(tmp_path: Path) -> None:
    database = str(tmp_path / "other.sqlite3")
    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE songs (id INTEGER PRIMARY KEY, title TEXT)"))
    first = worker_session_factory(database)
    assert worker_session_factory(database) is first
    with first() as session:
        assert session.execute(text("SELECT count(*) FROM songs")).scalar() == 0


def test_the_album_index_read_in_a_worker_is_the_index_read_here(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.albums_fixtures import seed_tracks

    from beatneat.application import album_index
    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seed_tracks(factory, tmp_path / "Music")
    here = album_index._read_index(factory, "")
    monkeypatch.setattr(worker_reads, "configured_worker_processes", lambda: 2)
    monkeypatch.setattr(album_index, "inventory_rows_estimate", lambda _factory: 10**6)
    started = parallel_work.READ_POOL.started
    album_index.clear_album_caches()
    there = album_index.read_album_index(factory)
    assert parallel_work.READ_POOL.started == started + 1  # read by a worker
    assert there.albums == here.albums and len(here.albums) > 3
    assert (there.tracks, there.tracks_without_album) == (here.tracks, here.tracks_without_album)
    assert there.by_key == here.by_key
    # A small library reads it here.
    monkeypatch.setattr(album_index, "inventory_rows_estimate", lambda _factory: 10)
    album_index.clear_album_caches()
    assert album_index.read_album_index(factory).albums == here.albums
    assert parallel_work.READ_POOL.started == started + 1


def test_the_album_facts_read_in_a_worker_are_the_facts_read_here(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.albums_fixtures import seed_tracks

    from beatneat.application import album_index
    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seed_tracks(factory, tmp_path / "Music")
    index = album_index._read_index(factory, "")
    records, pictures = album_index._read_record_facts(factory)
    here = album_index.album_facts_from(factory, index, records, pictures)
    monkeypatch.setattr(worker_reads, "configured_worker_processes", lambda: 2)
    monkeypatch.setattr(album_index, "inventory_rows_estimate", lambda _factory: 10**6)
    album_index.clear_album_caches()
    started = parallel_work.READ_POOL.started
    there = album_index.read_album_facts(factory, index)
    assert parallel_work.READ_POOL.started == started + 1  # read by a worker
    for name in ("check", "approved", "summaries", "coverage", "in_review", "not_identified"):
        assert getattr(there, name) == getattr(here, name), name
    # The per-record facts came back and are remembered: another index's facts need no read.
    assert album_index.ALBUM_CACHE.record_facts(factory).in_review == records.in_review
    assert album_index.read_album_facts(factory, index) is there


def test_the_long_paths_check_in_a_worker_is_the_check_here(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.albums_fixtures import SAMPLE_TRACKS, seed_tracks

    from beatneat.application import over_long_paths
    from beatneat.config import UserSettings
    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    music = tmp_path / "Music"
    long_folder = music / ("Long Folder Name " * 8).strip() / ("Long Album Title " * 8).strip()
    files = [long_folder / f"{index:03d} - A Long Song Title Here.mp3" for index in range(6)]
    seed_tracks(factory, music, SAMPLE_TRACKS[:6], files=files)
    settings = UserSettings()
    here = over_long_paths.unwritable_paths(
        factory, settings, limit=over_long_paths.MAX_SHORTEN, reasons=("path_too_long",)
    )
    monkeypatch.setattr(worker_reads, "configured_worker_processes", lambda: 2)
    monkeypatch.setattr(over_long_paths, "inventory_rows_estimate", lambda _factory: 10**6)
    over_long_paths._HEALTH_CACHE.clear()
    started = parallel_work.READ_POOL.started
    found = over_long_paths.health_paths(factory, settings)
    assert parallel_work.READ_POOL.started == started + 1  # checked by a worker
    assert found.too_long == int(here["too_long"]) > 0
    assert found.paths == tuple(str(item["path"]) for item in here["files"])


def test_the_library_spellings_read_in_a_worker_are_the_spellings_read_here(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.albums_fixtures import seed_tracks

    from beatneat.application import album_spelling, credit_spelling
    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seed_tracks(factory, tmp_path / "Music")
    artists = credit_spelling.LibraryArtistSpellings.read(factory)
    albums = album_spelling.LibraryAlbumSpellings.read(factory)
    assert artists.artists and albums.by_key
    monkeypatch.setattr(worker_reads, "configured_worker_processes", lambda: 2)
    for module in (credit_spelling, album_spelling):
        monkeypatch.setattr(module, "inventory_rows_estimate", lambda _factory: 10**6)
    started = parallel_work.READ_POOL.started
    there = credit_spelling.LibrarySpellingCache(factory, background=False).get()
    assert parallel_work.READ_POOL.started == started + 1  # read by a worker
    assert (there.artists, there.album_artists, there.loose) == (
        artists.artists,
        artists.album_artists,
        artists.loose,
    )
    assert album_spelling.LibraryAlbumSpellingCache(factory, background=False).get().by_key == (
        albums.by_key
    )
