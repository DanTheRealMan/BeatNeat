"""0.8.35 (part QD): a scan with read lanes and worker processes records exactly what the
serial scan records (``application/scan_service``).

The files' stats are read in thread lanes and the changed files are inspected in worker
processes, ahead of the loop; the loop persists each file in the discovery's order exactly as
before. Two scans of the same files, one serial and one with two lanes and two workers, must
leave the same inventory rows, cover facts, unsupported files and job counts (only the times
differ), on the first scan and on a rescan after some files changed.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3, TALB, TCON, TIT2, TPE1, TPE2, TRCK
from PIL import Image
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select, text

from beatneat.application import parallel_work
from beatneat.application.scan_service import ScanService
from beatneat.audio.media import inspect_media
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.scope import OperationScope, ScanRoot

_TIMES = {"discovered_at", "inspected_at", "created_at", "updated_at", "fingerprinted_at"}


def _cover(seed: int) -> bytes:
    rng = random.Random(seed)
    small = Image.new("RGB", (9, 8))
    small.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(72)])
    buffer = BytesIO()
    small.resize((64, 64), Image.Resampling.NEAREST).save(buffer, format="PNG")
    return buffer.getvalue()


def _mp3(path: Path, index: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[f"Song {index}"]))
    tags.add(TPE1(encoding=3, text=[f"Artist {index % 7}"]))
    tags.add(TPE2(encoding=3, text=[f"Artist {index % 7}"]))
    tags.add(TALB(encoding=3, text=[f"Album {index % 5}"]))
    tags.add(TRCK(encoding=3, text=[f"{index % 12 + 1}/12"]))
    tags.add(TCON(encoding=3, text=["Rock" if index % 2 else "Jazz"]))
    if index % 3:
        tags.add(APIC(encoding=3, mime="image/png", type=3, desc="Front", data=_cover(index % 4)))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(b"\xff\xfb\x90\x64" + b"MP3-CLEANER-SYNTHETIC-AUDIO-PAYLOAD" * (32 + index))


def _library(root: Path) -> list[Path]:
    paths: list[Path] = []
    for index in range(70):
        path = root / f"Artist {index % 7}" / f"Album {index % 5}" / f"{index:02d} Song {index}.mp3"
        _mp3(path, index)
        paths.append(path)
    # Unreadable and empty files, and an audio format the scan lists as unsupported.
    (root / "Broken").mkdir()
    (root / "Broken" / "garbage.mp3").write_bytes(b"\x00garbage" * 300)
    (root / "Broken" / "empty.flac").write_bytes(b"")
    (root / "Broken" / "voice.amr").write_bytes(b"#!AMR\n" + b"\x00" * 200)
    return paths


def _rows(database: Path, model: Any, key: str) -> list[dict[str, Any]]:
    factory = create_session_factory(create_database(database))
    columns = [column.key for column in sa_inspect(model).mapper.column_attrs]
    with factory() as session:
        found = []
        for row in session.scalars(select(model)):
            found.append(
                {
                    name: (
                        getattr(row, name) is not None
                        if name == "outside_change_observed_at_ns"
                        else getattr(row, name)
                    )
                    for name in columns
                    if name not in _TIMES and not name.endswith("_at") and name != "id"
                }
            )
    return sorted(found, key=lambda row: str(row[key]))


def _table(database: Path, table: str) -> list[tuple[Any, ...]]:
    """Every row of a table without its times and scan job ids (the two databases number rows
    alike)."""

    factory = create_session_factory(create_database(database))
    with factory() as session:
        result = session.execute(text(f"SELECT * FROM {table}"))
        keep = [
            index
            for index, name in enumerate(result.keys())
            if not name.endswith("_at") and "job" not in name
        ]
        return sorted(tuple(row[index] for index in keep) for row in result)


def _scan(database: Path, root: Path, *, processes: int, lanes: int) -> Any:
    factory = create_session_factory(create_database(database))
    service = ScanService(
        factory,
        inspector=inspect_media,
        batch_size=16,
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


def test_a_parallel_scan_records_what_the_serial_scan_records(tmp_path: Path) -> None:
    root = tmp_path / "library"
    paths = _library(root)
    serial_db = tmp_path / "serial.sqlite3"
    parallel_db = tmp_path / "parallel.sqlite3"

    parallel_work.shutdown_worker_pool()  # an earlier test's pool may still run here
    started = parallel_work.SHARED_POOL.started
    first = [
        _scan(serial_db, root, processes=1, lanes=1),
        _scan(parallel_db, root, processes=2, lanes=2),
    ]
    assert parallel_work.SHARED_POOL.started == started + 1  # the inspections ran in workers
    assert first[0].files_seen == first[1].files_seen == 72
    assert (first[0].errors, first[0].cover_facts_recorded, first[0].unsupported_audio) == (
        first[1].errors,
        first[1].cover_facts_recorded,
        first[1].unsupported_audio,
    )
    assert first[0].cover_facts_recorded > 0
    serial_rows = _rows(serial_db, InventoryRecordModel, "normalized_path")
    assert serial_rows == _rows(parallel_db, InventoryRecordModel, "normalized_path")
    for table in ("cover_facts", "unsupported_media_files", "scan_roots"):
        assert _table(serial_db, table) == _table(parallel_db, table), table

    # Some files change; the rescan reads only those (the rest are unchanged) in both.
    for index in (3, 17, 40):
        _mp3(paths[index], index + 100)
    paths[5].unlink()
    second = [
        _scan(serial_db, root, processes=1, lanes=1),
        _scan(parallel_db, root, processes=2, lanes=2),
    ]
    assert second[0].files_seen == second[1].files_seen == 71
    assert second[0].reconciled_unavailable == second[1].reconciled_unavailable == 1
    assert _rows(serial_db, InventoryRecordModel, "normalized_path") == _rows(
        parallel_db, InventoryRecordModel, "normalized_path"
    )


def test_a_custom_inspector_is_called_in_this_process_in_order(tmp_path: Path) -> None:
    root = tmp_path / "library"
    paths = _library(root)
    calls: list[Path] = []

    def inspector(path: Path) -> object:
        calls.append(path)
        return inspect_media(path)

    factory = create_session_factory(create_database(tmp_path / "custom.sqlite3"))
    ScanService(factory, inspector=inspector, processes=2, read_lanes=2).scan(
        OperationScope(roots=(ScanRoot(path=root, recursive=True),))
    )
    assert set(paths) <= set(calls)
    assert calls == sorted(calls, key=lambda path: calls.index(path))
    assert parallel_work.SHARED_POOL.size == 0  # nothing crossed to a worker


def test_for_settings_takes_the_worker_counts(tmp_path: Path) -> None:
    class Settings:
        worker_processes = 3
        nas_read_lanes = 2

    factory = create_session_factory(create_database(tmp_path / "settings.sqlite3"))
    service = ScanService.for_settings(factory, Settings(), inspector=inspect_media)
    assert (service._processes, service._read_lanes) == (2, 2)
    serial = ScanService(factory, inspector=inspect_media)
    assert (serial._processes, serial._read_lanes) == (1, 1)
