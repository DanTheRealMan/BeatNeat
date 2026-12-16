"""Red probe of the 0.8.67 review: the look-alikes check after one changed song.

Library check-up counts only the ranges a change touched. It must read only those: the shared
query now groups the whole library's fingerprints first, whatever the range (300,000 songs: 15 ms
before, 440 ms now). Invented rows only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import event

from beatneat.application.library_checkup import run_checkup
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository


def test_one_changed_song_does_not_read_every_fingerprint_again(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "checkup.sqlite3")
    factory = create_session_factory(engine)
    now = datetime(2026, 12, 13, tzinfo=UTC)
    with factory.begin() as session:
        for index in range(300):
            row = InventoryRepository(session).upsert_discovered_file(
                path=tmp_path / f"invented-{index}.mp3",
                size_bytes=100,
                modified_time_ns=index + 1,
                status="ok",
            )
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=row.id,
                fingerprint_payload="shared" if index < 3 else f"unique-{index}",
                duration_seconds=180.0,
                generated_at=now,
                algorithm_version="2",
            )
    with engine.begin() as connection:
        connection.exec_driver_sql("ANALYZE")
    assert run_checkup(factory, checks=["look_alikes"])["items"][0]["found"] == 1
    with factory.begin() as session:
        song = session.get(InventoryRecordModel, 200)
        assert song is not None
        song.status = "unavailable"

    plans: list[str] = []

    def explain(
        _conn: Any, cursor: Any, statement: str, parameters: Any, _context: Any, _many: bool
    ) -> None:
        if "fingerprints" in statement and statement.lstrip().startswith("SELECT"):
            plan = cursor.connection.execute("EXPLAIN QUERY PLAN " + statement, parameters)
            plans.extend(str(row[3]) for row in plan)

    event.listen(engine, "before_cursor_execute", explain)
    try:
        run_checkup(factory, checks=["look_alikes"])
    finally:
        event.remove(engine, "before_cursor_execute", explain)
    engine.dispose()
    assert plans
    # SQLite calls a walk over every song with a fingerprint a SEARCH with one open bound.
    whole = [
        step
        for step in plans
        if step.startswith("SCAN inventory_records") or "(current_fingerprint_id>?)" in step
    ]
    assert not whole, whole
