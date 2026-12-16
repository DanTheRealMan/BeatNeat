"""0.8.9 Activity and Tools: the read-only Activity measurement (scripts/measure_activity.py).

The script opens an inventory database ``mode=ro&immutable=1`` with ``PRAGMA query_only`` and
times the Activity reads. A synthetic sandbox database only; the test checks that the database
is byte-for-byte unchanged and that no ``-wal`` or ``-shm`` file appears beside it.
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest
from scripts import measure_activity as measure

from beatneat.application.activity_feed import ACTIVITY_FILTERS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def database(tmp_path: Path) -> Path:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-measure-activity")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"backup_directory": str(seeded.backup_directory)})
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
    finally:
        service.close()
    path = seeded.app_paths.database_path
    wal = path.with_name(path.name + "-wal")
    # Closed: the write-ahead log is checkpointed, so the main file holds every row.
    assert not wal.exists() or wal.stat().st_size == 0
    return path


def test_the_measurement_times_every_read_and_leaves_the_database_untouched(
    database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = _sha(database)
    files_before = sorted(path.name for path in database.parent.iterdir())

    assert measure.main(["--database", str(database), "--details", "2"]) == 0
    report = capsys.readouterr().out
    result = measure.measure(database, query="synthetic", details=2, repeat=2)

    # The default page, the desktop's page, then every filter and one search at 200 and 1,000.
    names = [row["read"] for row in result["reads"]]
    assert len(names) == 2 + 2 * (len(ACTIVITY_FILTERS) + 1)
    assert names[0].startswith("default page")
    assert [name for name in names if name.startswith("filter ")] == [
        f"filter {label} (limit {page})" for page in (200, 1000) for _key, label in ACTIVITY_FILTERS
    ]
    assert [name for name in names if name.startswith("search")] == [
        "search 'synthetic' (limit 200)",
        "search 'synthetic' (limit 1000)",
    ]
    for row in result["reads"]:
        if row["filter"] == "file_changes" or row["query"]:
            assert row["rows"] == 1
    assert all(len(row["seconds_all"]) == 2 for row in result["reads"])
    # What the default read read: journal heads, decisions and the write's facts.
    assert result["counts"]["journal_heads"] >= 1
    assert result["counts"]["recent_decisions"] >= 1
    assert {"journal_heads", "recent_decisions", "decision_applies", "undo_targets", "rows"} <= set(
        result["phases"]
    )
    # history.activity.detail for the newest rows: the Apply's verified steps.
    write = next(row for row in result["details"] if row["title"] == "Wrote 1 track")
    assert write["found"] is True
    assert write["steps"] >= 7
    assert write["tracks"] == 1
    assert result["wal_ignored"] is False

    for label in ("journal heads", "recent decisions", "history.activity.detail", "Wrote 1 track"):
        assert label in report
    assert "filter File changes" in report

    # Nothing changed: the same bytes, and no -wal, -shm or journal file appeared.
    assert _sha(database) == before
    assert sorted(path.name for path in database.parent.iterdir()) == files_before


def test_the_connection_refuses_writes(database: Path) -> None:
    connection = measure.connect_read_only(database)
    try:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("CREATE TABLE measurement_probe (value INTEGER)")
    finally:
        connection.close()


def test_a_missing_database_is_refused(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        measure.measure(tmp_path / "missing.sqlite3")
