"""Migration 0187 puts the tempos already measured at the usual speed, once."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database

_REVISION = "0187_usual_tempo"
_BEFORE = "0186_album_cover_groups"
# Track: what was measured, what was kept from before, and what both are afterwards.
_ROWS = {
    1: (62.3, None, 124.6, None),
    2: (120.0, None, 120.0, None),
    3: (180.0, None, 90.0, None),
    4: (None, 58.0, None, 116.0),
    5: (None, None, None, None),
}


@pytest.mark.real_migrations
def test_kept_tempos_are_put_right_once(tmp_path: Path) -> None:
    from beatneat.db import migrations

    engine = create_database(tmp_path / "library.sqlite3")
    assert migration_scripts().get_revision(_REVISION).down_revision == _BEFORE
    config = Config()
    config.set_main_option("script_location", str(Path(migrations.__file__).parent))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, _BEFORE)
    with engine.begin() as connection:
        for track, (bpm, kept, *_after) in _ROWS.items():
            connection.execute(
                text(
                    "INSERT INTO inventory_records (id, path, normalized_path, filename, "
                    "size_bytes, modified_time_ns, status, artwork_count, discovered_at) "
                    "VALUES (:id, :path, :path, :path, 10, 20, 'ok', 0, "
                    "'2026-01-01')"
                ),
                {"id": track, "path": f"song {track}.mp3"},
            )
            connection.execute(
                text(
                    "INSERT INTO track_measurements (track_id, kind, size_bytes, "
                    "modified_time_ns, outcome, bpm, retained_bpm, has_suggestion, measured_at) "
                    "VALUES (:id, 'tempo_key', 10, 20, :outcome, :bpm, :kept, 0, '2026-01-01')"
                ),
                {
                    "id": track,
                    "bpm": bpm,
                    "kept": kept,
                    "outcome": "measured" if bpm else "insufficient_signal",
                },
            )

    def kept() -> dict[int, tuple[float | None, float | None]]:
        with engine.connect() as connection:
            rows = connection.execute(
                text("SELECT track_id, bpm, retained_bpm FROM track_measurements")
            )
            return {row[0]: (row[1], row[2]) for row in rows}

    expected = {track: (bpm, earlier) for track, (_b, _k, bpm, earlier) in _ROWS.items()}
    for _again in range(2):
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        assert kept() == expected
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, _BEFORE)
        assert kept() == expected
    engine.dispose()
