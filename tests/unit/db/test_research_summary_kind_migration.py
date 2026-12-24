"""A legacy research summary survives both directions without guessing its kind."""

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0796b_cleared_fields_regroup_migration import _seed_short_clip
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library

_BEFORE = "0197_decode_generation"
_REVISION = "0198_research_summary_kind"


@pytest.mark.real_migrations
@pytest.mark.migration_round_trip
def test_research_kind_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "research.sqlite"
    config = _config(path)
    command.upgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        _seed_short_clip(db, duration=6, record_id=1)
        db.execute(
            "INSERT INTO identification_runs (id, inventory_record_id, fingerprint_id, "
            "source_size_bytes, source_modified_time_ns, resolver_version, scoring_policy_version, "
            "status, final_disposition, summary, created_at) VALUES "
            "('old', 1, 1, 10, 1, 'previous', 'previous', 'completed', 'unresolved', "
            "'Deferred provider jobs remain queued', '2026-12-01 00:00:00.000000')"
        )
    for revision in (_REVISION, _BEFORE, _REVISION):
        if revision == _REVISION:
            command.upgrade(config, revision)
        else:
            command.downgrade(config, revision)
        with closing(sqlite_library.connect(path)) as db, db:
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            assert db.execute("SELECT summary FROM identification_runs").fetchall() == [
                ("Deferred provider jobs remain queued",)
            ]
            columns = {row[1] for row in db.execute("PRAGMA table_info(identification_runs)")}
            assert ("summary_kind" in columns) == (revision == _REVISION)
            if revision == _REVISION:
                assert db.execute("SELECT summary_kind FROM identification_runs").fetchone() == (
                    None,
                )
                for invalid in ("", "unknown", "answer ", b"answer", 1):
                    with pytest.raises(_errors()):
                        db.execute("UPDATE identification_runs SET summary_kind=?", (invalid,))
                db.execute("UPDATE identification_runs SET summary_kind='answer'")
    assert migration_scripts().get_revision(_REVISION).down_revision == _BEFORE
