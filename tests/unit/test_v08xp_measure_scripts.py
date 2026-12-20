"""0.8.15: the read-only measurements of the Albums reads and the remembered Duplicates
comparison (scripts/measure_albums.py, scripts/measure_duplicate_copies.py --memory-timings).

Each opens the database through measure_library's read-only factory (``mode=ro&immutable=1``,
``query_only``), with TEMP stand-ins for tables an older copy lacks; the database file is never
written. The process guard is not installed here (it would bind the whole test process). A
synthetic library only.
"""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
from pathlib import Path

from scripts import measure_albums
from scripts import measure_duplicate_copies as measure_duplicates
from tests.unit.automation.cover_facts_support import picture, track

from beatneat.application import album_index
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _library(tmp_path: Path) -> Path:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    try:
        track(music / "A" / "01.mp3", title="One", cover=picture(200, seed=1))
        track(music / "A" / "02.mp3", title="Two", cover=picture(500, seed=2))
        first = track(music / "B" / "01.mp3", title="Solo", album="Other", frames=400)
        shutil.copy2(first, music / "B" / "01-Copy(1).mp3")
        service.add_root(music)
        service.scan(roots=[music])
        return Path(service.paths.database_path)
    finally:
        service.close()


def test_the_albums_measurement_times_hashes_and_never_writes(tmp_path: Path) -> None:
    database = _library(tmp_path)
    before = _sha(database)

    timings, facts = measure_albums.measure(str(database), repeat=2, search="solo")

    labels = [timing.label for timing in timings]
    assert labels[:6] == [
        "albums: index read (worker thread)",
        "albums: index read (this thread)",
        "albums: journals and cover facts",
        "albums: first grid (worker thread)",
        "albums: first grid (this thread)",
        "home: albums line (worker thread)",
    ]
    assert "api: filter mixed_covers" in labels and "api: text search" in labels
    assert facts["albums"] == 2 and facts["stand_ins"] == []
    outputs = facts["outputs"]
    assert outputs["filter all"]["total"] == 2
    assert outputs["filter mixed_covers"]["total"] == 1
    assert {"sha", "sha_albums", "total"} <= set(outputs["filter all"])
    # The same outputs a second time (the remembered reads included): identical hashes.
    album_index.clear_album_caches()
    _timings, again = measure_albums.measure(str(database), repeat=1, search="solo")
    assert measure_albums.compare(outputs, again["outputs"]) == []
    assert _sha(database) == before


def test_an_older_copy_gets_temp_stand_ins_and_stays_unwritten(tmp_path: Path) -> None:
    database = _library(tmp_path)
    older = tmp_path / "older.sqlite3"
    shutil.copy2(database, older)
    connection = sqlite3.connect(older)
    try:
        for trigger in [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                "AND (name LIKE 'trg_generation_%' OR name LIKE 'trg_checkup_%')"
            )
        ]:
            connection.execute(f"DROP TRIGGER {trigger}")
        connection.execute("DROP TABLE library_checkup_ranges")
        connection.execute("DROP TABLE library_checkup_generations")
        connection.execute("DROP TABLE data_generations")
        connection.execute("DROP TRIGGER trg_cover_facts_stale_identity")
        connection.execute("DROP INDEX ix_cover_facts_stale")
        connection.execute("ALTER TABLE cover_facts DROP COLUMN stale_at")
        connection.commit()
    finally:
        connection.close()
    before = _sha(older)

    shims, made = measure_albums.schema_shims(str(older))
    assert made == ["cover_facts.stale_at (none stale)", "data_generations (unchanging)"]
    assert shims and shims[0] == "PRAGMA temp_store = MEMORY"
    _timings, facts = measure_albums.measure(str(older), repeat=1, search="solo", hashes=False)
    assert facts["albums"] == 2 and facts["cover_facts_coverage"][0] >= 3
    assert _sha(older) == before
    # A difference in the albums' own output is reported; one in the coverage line alone is
    # named as such.
    found = {"filter all": {"total": 2, "sha": "a", "sha_albums": "b"}}
    assert measure_albums.compare(
        found, {"filter all": {"total": 2, "sha": "c", "sha_albums": "b"}}
    ) == ["filter all: only the cover facts' coverage line differs"]
    assert (
        len(
            measure_albums.compare(
                found, {"filter all": {"total": 2, "sha": "c", "sha_albums": "d"}}
            )
        )
        == 1
    )


def test_the_duplicates_memory_measurement_compares_cold_warm_restart_and_switch(
    tmp_path: Path,
) -> None:
    database = _library(tmp_path)
    before = _sha(database)

    result = measure_duplicates.measure_memory(database, pages=[0], limit=50, guard=False)

    runs = {run["run"]: run for run in result["runs"]}
    assert set(runs) == {
        "cold",
        "warm",
        "warm again",
        "after restart",
        "after a switch to another database",
    }
    assert runs["cold"]["groups"] >= 1
    assert not runs["cold"]["remembered"] and runs["warm"]["remembered"]
    assert not runs["after restart"]["remembered"]
    assert not runs["after a switch to another database"]["remembered"]
    assert all(run["same_outcome_as_cold"] for run in result["runs"])
    assert _sha(database) == before
