"""Health and Tools distinguish the evidence behind each count, run and completion."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import func
from tests.unit.application.library_analytics_support import seed_rows
from tests.unit.application.library_statistics_support import add_fingerprint, add_root

from beatneat.application import tool_states
from beatneat.application.library_analytics import compute_metrics
from beatneat.application.tool_states import read_tool_states
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore
from beatneat.db.models import InventoryRecordModel
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.domain.analytics import AnalyticsFilters


def test_tool_counts_avoid_rechecking_every_root_for_every_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Count scope evaluations, independent of machine speed or a particular query plan."""
    engine = create_database(tmp_path / "library.sqlite3")
    root = tmp_path / "Music"
    add_root(engine, root)
    rows = [{"relative": f"Track {i}.mp3", "artwork_count": 1} for i in range(21)]
    rows.extend(
        [{"relative": "Missing.mp3"}, {"relative": "Unknown.mp3", "metadata_state": "pending"}]
    )
    seed_rows(engine, root, rows)
    calls: list[int] = []

    def in_scope(record_id: int) -> int:
        calls.append(record_id)
        return 1

    with create_session_factory(engine)() as session:
        db = session.connection().connection.driver_connection
        db.create_function("test_scope", 1, in_scope)
        monkeypatch.setattr(
            tool_states, "library_scope", lambda _: [func.test_scope(InventoryRecordModel.id)]
        )
        *_, coverage, covers = tool_states._inventory_states(session, datetime.now(UTC))
    assert coverage.tracks_in_scope == len(rows)
    assert (covers.missing_covers, covers.unknown_covers) == (1, 1)
    # One full count, then only tracks that need a cover or whose tags are unread.
    assert len(calls) <= len(rows) + 2


def test_cover_sizes_explains_why_the_music_in_view_has_no_bars(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "library.sqlite3")
    root = tmp_path / "Music"
    add_root(engine, root)
    factory = create_session_factory(engine)

    def note(filters: AnalyticsFilters | None = None) -> str:
        return compute_metrics(factory, ["cover_sizes"], filters).metrics[0].note

    assert "No tracks yet" in note()
    seed_rows(
        engine,
        root,
        [{"relative": f"Album/{index:02} Song.mp3", "genre": "Folk"} for index in range(44)],
    )
    assert note() == "None of the tracks in this view has an embedded cover."
    assert "No tracks match" in note(AnalyticsFilters(genres=("Blues",)))
    seed_rows(
        engine, root, [{"relative": "Other/01 Song.mp3", "genre": "Blues", "artwork_count": 1}]
    )
    assert "Read cover facts" in note()
    assert "embedded cover" in note(AnalyticsFilters(genres=("Folk",)))


def test_duplicate_kpis_name_their_evidence_and_keep_the_filter(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "library.sqlite3")
    root = tmp_path / "Music"
    add_root(engine, root)
    seed_rows(
        engine,
        root,
        [
            {"relative": f"{genre}/{i}.mp3", "genre": genre, "current_fingerprint_id": fingerprint}
            for genre, fingerprint in (
                ("Jazz", add_fingerprint(engine, "a" * 64)),
                ("Rock", add_fingerprint(engine, "b" * 64, algorithm="manual")),
                ("Folk", None),
            )
            for i in range(2)
        ],
    )
    factory = create_session_factory(engine)
    for genre, count in (("Jazz", 1), ("Folk", 0), ("Rock", 0)):
        filters = AnalyticsFilters(genres=(genre,))
        result = compute_metrics(factory, ["duplicate_kpis"], filters).metrics[0]
        row = result.rows[0]
        assert row.values == (count,)
        assert row.label == "Groups with the same fingerprint"
        assert "this view" in result.subtitle and "Duplicates" in result.subtitle
        assert result.drill_label == "Open Duplicates"


_NOW = datetime(2026, 9, 23, 15, 0, tzinfo=UTC)


def _run(
    factory: SessionFactory,
    minutes: int,
    status: str,
    operation: str = "library.convert_formats.execute",
    **arguments: object,
) -> None:
    done = _NOW - timedelta(minutes=minutes)
    key = f"{minutes:032x}"
    with factory.begin() as session:
        runs = OperationRunRepository(session.connection())
        runs.insert(
            run_id=key,
            operation=operation,
            lane="write",
            status="running",
            transport="desktop",
            arguments=arguments,
            items=[],
            owner=None,
            owner_process_id=None,
            now=(done - timedelta(seconds=10)).isoformat(),
        )
        runs.update(
            key,
            status=status,
            finished_at=done.isoformat(),
            now=done.isoformat(),
            **({"error": {"message": "Stopped"}} if status == "failed" else {}),
        )


def test_conversion_uses_the_latest_completed_run_or_preset_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    def badge():
        return read_tool_states(factory, now=_NOW)["lossless"]

    assert badge().text == "Never run"
    _run(factory, 25, "failed")
    assert badge().text == "Never run"
    _run(factory, 20, "completed")
    _run(factory, 15, "failed")
    assert badge().text == "Last run · 20 min ago"
    assert badge().state == "applied"
    assert "Operation runs" in badge().tooltip
    preset = SimpleNamespace(updated_at=_NOW - timedelta(minutes=10), state="COMPLETED")
    monkeypatch.setattr(LosslessConversionEventStore, "list_recent", lambda _self, limit: [preset])
    assert badge().text == "Last conversion · 10 min ago"
    assert "FLAC" in badge().tooltip
    _run(factory, 5, "completed")
    assert badge().text == "Last run · 5 min ago"
    # 0.9.11: the tool opens the Sound workshop, so new files that it wrote count too.
    _run(factory, 2, "completed", "library.sound.execute")
    assert badge().text == "Last run · 2 min ago"
    preset.updated_at = _NOW
    preset.state = "UNDONE"
    assert badge().text == "Conversion undone · just now"


def test_cover_tool_accepts_multiple_tracks_and_completed_measurements_have_a_date(
    tmp_path: Path,
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _run(factory, 8, "completed", "library.leveling.measure")
    _run(factory, 4, "completed", "library.tempo_key.batch.measure")
    _run(factory, 3, "completed", "library.mood.batch.measure")
    states = read_tool_states(factory, now=_NOW)
    assert states["audio_leveling"].text == "Last run · 8 min ago"
    assert states["tempo_key"].text == "Last run · 4 min ago"
    assert states["mood"].text == "Last run · 3 min ago"
    assert states["cover_only"].text == "Uses selected tracks"
