"""Keep pending changes and proofs even for connections that are turned off."""

import json
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

from beatneat.db import sqlite_library

pytestmark = [pytest.mark.migration_round_trip, pytest.mark.real_migrations]
_BEFORE = "0195_rename_move_receipts"
_REVISION = "0196_navidrome_album_moves"


def test_album_scan_positions_round_trip_without_advancing_older_work(tmp_path: Path) -> None:
    path = tmp_path / "scans.sqlite"
    config = _config(path)
    command.upgrade(config, _BEFORE)
    start = {"filename_rename_events": 3}
    proof = {"filename_rename_events": 7}
    with closing(sqlite_library.connect(path)) as db, db:
        db.executemany(
            "INSERT INTO navidrome_scan_state "
            "(server_scope, starting_positions, covered_positions, proven_at, proof_kind) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                ("a" * 64, json.dumps(start), None, None, None),
                (
                    "b" * 64,
                    json.dumps(start | {"album_move_events": 8}),
                    json.dumps(proof | {"album_move_events": 9}),
                    15,
                    "quick",
                ),
            ],
        )

    def check(extra: dict[str, int]) -> None:
        with closing(sqlite_library.connect(path)) as db:
            rows = db.execute(
                "SELECT starting_positions, covered_positions, proven_at, proof_kind "
                "FROM navidrome_scan_state ORDER BY server_scope"
            ).fetchall()
            assert len(rows) == 2
            assert all(json.loads(row[0]) == start | extra for row in rows)
            assert rows[0][1:] == (None, None, None)
            assert json.loads(rows[1][1]) == proof | extra
            assert rows[1][2:] == (15, "quick")

    assert migration_scripts().get_revision(_REVISION).down_revision == _BEFORE
    command.upgrade(config, _REVISION)
    check({"album_move_events": 0})
    command.downgrade(config, _BEFORE)
    check({})
    command.upgrade(config, _REVISION)
    check({"album_move_events": 0})
