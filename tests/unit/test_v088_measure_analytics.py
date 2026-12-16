"""0.8.8: the read-only Analytics measurement (scripts/measure_analytics.py).

The script opens an inventory database strictly read-only (``mode=ro``, ``PRAGMA query_only``),
without the automation service or migrations, and times every tab, every metric, Home's health
and the filter choices with no filter, one folder and one genre. A seeded database only; the
test checks the database's files are not written and the connection refuses a write.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from scripts import measure_analytics as measure
from tests.unit.application.library_analytics_support import varied_library

from beatneat.application.library_analytics import METRICS, TABS
from beatneat.application.library_statistics import LibraryStatisticsService
from beatneat.db.engine import create_database, create_session_factory


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_measurement_times_every_read_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    varied_library(engine, tmp_path, tracks=120)
    clock = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)
    LibraryStatisticsService(create_session_factory(engine), clock=lambda: clock).take("daily")
    engine.dispose()
    before = _sha(database)
    report_path = tmp_path / "report.json"

    assert measure.main([str(database), "--repeat", "1", "--json", str(report_path)]) == 0

    assert _sha(database) == before
    # SQLite may open the write-ahead log beside a WAL database; nothing is written to it.
    wal = tmp_path / "inventory.sqlite3-wal"
    assert not wal.exists() or wal.stat().st_size == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    reads = {(item["read"], item["filters"].split(" ", 1)[0]) for item in report["timings"]}
    for kind in ("none", "folder", "genre"):
        assert {(f"tab {tab.tab}", kind) for tab in TABS} <= reads
    assert {(f"metric {metric}", "none") for metric in METRICS} <= reads
    assert {("home health", "none"), ("filter choices", "none")} <= reads
    assert report["planner_statistics"] in {True, False}
    printed = capsys.readouterr().out
    assert "tab overview" in printed and "fastest s" in printed


@pytest.mark.parametrize("immutable", [False, True])
def test_the_connection_cannot_write(tmp_path: Path, immutable: bool) -> None:
    database = tmp_path / "inventory.sqlite3"
    create_database(database).dispose()
    before = _sha(database)
    connection = measure.connect_read_only(database, immutable=immutable)
    try:
        with pytest.raises(Exception, match=r"readonly|read-only|query_only"):
            connection.execute("CREATE TABLE written (id INTEGER)")
        assert connection.execute("SELECT count(*) FROM inventory_records").fetchone() == (0,)
    finally:
        connection.close()
    assert _sha(database) == before
