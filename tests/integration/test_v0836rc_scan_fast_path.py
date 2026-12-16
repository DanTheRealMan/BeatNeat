"""0.8.36 (part RC): a scan of an unchanged library asks the share nothing per file, commits
only its progress, and still records exactly what the per-file scan records
(``application/scan_service``, ``filesystem/discovery``).

* On Windows a folder listing carries each file's size and modification time; an unchanged file
  (not written in the last minute) is not asked again (``LISTING_HAS_STATS``).
* The stored sizes and dates come from one query per block of files, not one per file.
* While only unchanged files pass, the job's progress is committed every couple of seconds, not
  every batch.
* Folder listings are read ahead in lanes, in the walk's own order.
* The reconcile at the end reads four columns of each row, not each whole row.

Each path is compared with the reference: per-file stats (no listing stats), one file at a
time, on the first scan and on a rescan after files changed, went away, were hidden or added.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1
from tests.integration.test_v0835d_parallel_scan import _rows, _table

from beatneat.application import parallel_work, scan_service
from beatneat.application.scan_service import ScanService, _listing_trusted
from beatneat.audio.media import inspect_media
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import ScanJobRepository
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.filesystem import discovery
from beatneat.filesystem.discovery import discover_media_entries

_OLD = time.time() - 3 * 3600


def _mp3(path: Path, index: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[f"Song {index}"]))
    tags.add(TPE1(encoding=3, text=[f"Artist {index % 5}"]))
    tags.add(TALB(encoding=3, text=[f"Album {index % 3}"]))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(b"\xff\xfb\x90\x64" + b"RC-SYNTHETIC-AUDIO" * (16 + index))
    os.utime(path, (_OLD, _OLD))  # written hours ago: a listing's stat is trusted


def _library(root: Path) -> list[Path]:
    paths = []
    for index in range(60):
        path = root / f"Artist {index % 5}" / f"Album {index % 3}" / f"{index:02d} Song.mp3"
        _mp3(path, index)
        paths.append(path)
    (root / "Odd").mkdir()
    (root / "Odd" / "garbage.mp3").write_bytes(b"\x00garbage" * 200)
    (root / "Odd" / "voice.amr").write_bytes(b"#!AMR\n" + b"\x00" * 100)
    for path in (root / "Odd").iterdir():
        os.utime(path, (_OLD, _OLD))
    return paths


def _scan(database: Path, root: Path, *, processes: int = 1, lanes: int = 1) -> Any:
    factory = create_session_factory(create_database(database))
    service = ScanService(
        factory,
        inspector=inspect_media,
        batch_size=8,
        cover_facts_at_scan=True,
        processes=processes,
        read_lanes=lanes,
    )
    return service.scan(OperationScope(roots=(ScanRoot(path=root, recursive=True),)))


@pytest.fixture(autouse=True)
def _no_worker_left_behind() -> Iterator[None]:
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    yield
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)


def _same(databases: list[Path]) -> None:
    rows = [_rows(database, InventoryRecordModel, "normalized_path") for database in databases]
    assert all(found == rows[0] for found in rows[1:])
    for table in ("cover_facts", "unsupported_media_files", "scan_roots"):
        tables = [_table(database, table) for database in databases]
        assert all(found == tables[0] for found in tables[1:]), table


def test_every_scan_path_records_what_the_per_file_scan_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "library"
    paths = _library(root)
    reference, listed, parallel = (tmp_path / f"{name}.sqlite3" for name in "abc")

    def scan_all() -> list[Any]:
        with monkeypatch.context() as patch:
            patch.setattr(discovery, "LISTING_HAS_STATS", False)
            results = [_scan(reference, root)]
        results.append(_scan(listed, root))
        results.append(_scan(parallel, root, processes=2, lanes=2))
        return results

    first = scan_all()
    assert {result.files_seen for result in first} == {61}
    assert len({(result.errors, result.unsupported_audio) for result in first}) == 1
    _same([reference, listed, parallel])

    # Files change (other bytes, same size and an old date, a new date), go, hide, arrive.
    _mp3(paths[3], 103)
    paths[7].write_bytes(paths[7].read_bytes()[:-1] + b"!")
    os.utime(paths[7], (_OLD, _OLD))
    same_size = paths[9].read_bytes()
    paths[9].write_bytes(same_size)  # same bytes, a new date (within the last minute)
    paths[11].unlink()
    paths[12].rename(paths[12].with_name(".hidden.mp3"))
    _mp3(root / "New" / "Album" / "01 New.mp3", 500)
    second = scan_all()
    assert {result.files_seen for result in second} == {60}
    assert {result.reconciled_unavailable for result in second} == {2}
    _same([reference, listed, parallel])
    with create_session_factory(create_database(listed))() as session:
        job = ScanJobRepository(session).get(second[1].job_id)
    assert job is not None and (job.files_seen, job.files_completed) == (60, 60)


@pytest.mark.skipif(not discovery.LISTING_HAS_STATS, reason="folder listings carry no stat here")
def test_an_unchanged_library_is_not_asked_about_each_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "library"
    paths = _library(root)
    database = tmp_path / "inventory.sqlite3"
    _scan(database, root)
    asked: list[Path] = []
    real = scan_service._stat_outcome

    def counted(path: Path) -> os.stat_result | OSError:
        asked.append(path)
        return real(path)

    monkeypatch.setattr(scan_service, "_stat_outcome", counted)
    _scan(database, root, lanes=2)
    assert asked == []

    # A file written in the last minute is asked again, even with the same size and date.
    os.utime(paths[0])
    asked.clear()
    _scan(database, root)
    assert paths[0] in asked


def test_a_listing_is_trusted_only_for_files_not_written_in_the_last_minute() -> None:
    now = time.time_ns()

    def listed(modified_ns: int) -> os.stat_result:
        return cast(os.stat_result, SimpleNamespace(st_mtime_ns=modified_ns, st_size=10))

    assert _listing_trusted(listed(now - 61 * 10**9), now)
    assert not _listing_trusted(listed(now - 5 * 10**9), now)
    assert not _listing_trusted(listed(now + 30 * 10**9), now)
    assert not _listing_trusted(None, now)


def test_an_unchanged_rescan_commits_its_progress_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "library"
    _library(root)
    database = tmp_path / "inventory.sqlite3"
    factory = create_session_factory(create_database(database))
    service = ScanService(factory, inspector=inspect_media, batch_size=4, progress_every=2)
    scope = OperationScope(roots=(ScanRoot(path=root, recursive=True),))
    service.scan(scope, progress_callback=lambda _progress: None)
    commits: list[int] = []
    real = ScanService._commit_batch

    def counted(session: Any) -> None:
        commits.append(1)
        real(session)

    monkeypatch.setattr(ScanService, "_commit_batch", staticmethod(counted))
    progress: list[int] = []
    result = service.scan(scope, progress_callback=lambda found: progress.append(found.files_seen))
    # Only the garbage file (an error row, read again) is written: before 0.8.36 every batch
    # of 4 files and every progress report of 2 committed (about 30 commits here).
    assert len(commits) <= 3
    assert progress[-1] == result.files_seen == 61
    with factory() as session:
        job = ScanJobRepository(session).get(result.job_id)
    assert job is not None and (job.status, job.files_seen, job.files_completed) == (
        "completed",
        61,
        61,
    )


def _tree(root: Path) -> None:
    for artist in range(9):
        for album in range(4):
            folder = root / f"A{artist}" / f"B{album}"
            folder.mkdir(parents=True)
            for track in range(3 + (artist + album) % 4):
                (folder / f"{track:02d}.mp3").write_bytes(b"x")
            if album == 1:
                (folder / "sample.caf").write_bytes(b"caff")
                (folder / "Deeper" / "Deepest").mkdir(parents=True)
                (folder / "Deeper" / "Deepest" / "z.flac").write_bytes(b"x")
        (root / f"A{artist}" / ".hidden").mkdir()
        (root / f"A{artist}" / ".hidden" / "no.mp3").write_bytes(b"x")


@pytest.mark.parametrize(("ahead", "entries"), [(256, 4096), (2, 3)])
def test_listings_read_ahead_keep_the_walks_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ahead: int, entries: int
) -> None:
    root = tmp_path / "library"
    _tree(root)
    scope = OperationScope(roots=(ScanRoot(path=root, recursive=True),))
    monkeypatch.setattr(discovery, "LISTING_AHEAD", ahead)
    monkeypatch.setattr(discovery, "LISTING_ENTRIES_AHEAD", entries)
    walks = []
    for lanes in (1, 4):
        unsupported: list[Path] = []
        files = list(
            discover_media_entries(scope, on_unsupported=unsupported.append, listing_lanes=lanes)
        )
        walks.append(([path for path, _ in files], unsupported))
    assert walks[0] == walks[1]
    assert len(walks[0][0]) == 9 * 4 * 3 + sum((a + b) % 4 for a in range(9) for b in range(4)) + 9
    assert len(walks[0][1]) == 9
    names = {thread.name for thread in threading.enumerate()}
    assert not any(name.startswith("scan-listing-") for name in names)


def test_a_cancelled_walk_stops_its_listing_threads(tmp_path: Path) -> None:
    root = tmp_path / "library"
    _tree(root)
    stop = threading.Event()

    class Cancel:
        def is_cancelled(self) -> bool:
            return stop.is_set()

    walk = discover_media_entries(
        OperationScope(roots=(ScanRoot(path=root, recursive=True),)),
        cancellation_token=Cancel(),
        listing_lanes=4,
    )
    found = [next(walk) for _ in range(20)]
    stop.set()
    found.extend(walk)
    assert 20 <= len(found) < 100
    names = {thread.name for thread in threading.enumerate()}
    assert not any(name.startswith("scan-listing-") for name in names)
