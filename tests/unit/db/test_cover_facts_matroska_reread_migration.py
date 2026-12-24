"""Only Matroska and WebM facts with an unreadable tag are read again, once."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

from beatneat.db import sqlite_library

_BEFORE = "0198_research_summary_kind"
_REVISION = "0199_cover_facts_matroska_reread"
_AT = "2026-12-01T00:00:00.000000+00:00"
_EARLIER = "2026-11-01T00:00:00.000000+00:00"
# (record id, file name, stored status, stale before the upgrade)
_ROWS = (
    (1, "Song.mka", "tag_unreadable", None),
    (2, "Clip.WEBM", "tag_unreadable", None),
    (3, "Film.mkv", "tag_unreadable", None),
    (4, "Song.mka", "picture_unreadable", None),
    (5, "Song.flac", "tag_unreadable", None),
    (6, "Song.mp3", "no_picture", None),
    (7, "Old.mka", "tag_unreadable", _EARLIER),
)


def _seed(connection: sqlite3.Connection) -> None:
    for record_id, name, status, stale in _ROWS:
        path = f"C:/m/{record_id}/{name}"
        connection.execute(
            "INSERT INTO inventory_records (id, path, normalized_path, filename, size_bytes, "
            "modified_time_ns, status, discovered_at, fingerprint_state, artwork_count) "
            "VALUES (?, ?, ?, ?, 10, 1, 'ok', ?, 'not_started', 0)",
            (record_id, path, path.lower(), name, _AT),
        )
        connection.execute(
            "INSERT INTO cover_facts (inventory_record_id, size_bytes, modified_time_ns, "
            "facts_version, status, source, read_at, stale_at) "
            "VALUES (?, 10, 1, 1, ?, 'read', ?, ?)",
            (record_id, status, _AT, stale),
        )
    connection.commit()


def _stale(path: Path) -> dict[int, str | None]:
    with closing(sqlite_library.connect(path)) as db:
        return dict(db.execute("SELECT inventory_record_id, stale_at FROM cover_facts"))


@pytest.mark.real_migrations
@pytest.mark.migration_round_trip
def test_only_old_matroska_unreadable_tags_become_stale(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    config = _config(path)
    command.upgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as db, db:
        _seed(db)
    command.upgrade(config, _REVISION)
    marked = _stale(path)
    assert {key for key, value in marked.items() if value is not None} == {1, 2, 3, 7}
    assert marked[7] == _EARLIER  # An earlier stale time stays.
    assert marked[1] is not None and marked[1].endswith("+00:00") and len(marked[1]) == len(_AT)
    with closing(sqlite_library.connect(path)) as db:
        versions = {row[0] for row in db.execute("SELECT facts_version FROM cover_facts")}
        assert versions == {1}
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    command.downgrade(config, _BEFORE)
    assert _stale(path) == marked
    command.upgrade(config, _REVISION)
    assert _stale(path) == marked
    assert migration_scripts().get_revision(_REVISION).down_revision == _BEFORE
