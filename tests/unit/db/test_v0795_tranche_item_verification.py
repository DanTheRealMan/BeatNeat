"""Migration 0076_tranche_item_verification (0.7.95).

0.7.87 records a pilot item whose decision the file already carried out as
``verification = 'already_as_decided'``, but 0071's ``ck_tranche_job_item_shape`` allowed only
``'passed'`` and ``'failed'``: the first such item in production failed the whole tranche job at
``pilot_verify`` with ``CHECK constraint failed``. The 0.7.87 tests had replaced the item update.

These tests write the value through the real migration chain: 0076 rebuilds the table keeping
every row, index, trigger, foreign key and the other checks; the downgrade copies the value as
``passed``; a pilot item that already carries its decision passes end to end; and a static test
holds every value the tranche code writes to a CHECK-constrained column (``verification``,
``unwritten_check``, ``state``, ``decision``) to the constraint of a fully migrated database.
"""

from __future__ import annotations

import ast
import hashlib
import re
import sqlite3
from importlib import resources
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config

from beatneat.db import sqlite_library

PREVIOUS = "0075_portable_guards_indexes"
REVISION = "0076_tranche_item_verification"
ROOT = Path(__file__).resolve().parents[3]
_TRANCHE = "591592ef59064c7680d0193025934177"
_AT = "2026-11-01T12:00:00+00:00"


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _connect(database_path: Path) -> sqlite3.Connection:
    connection = sqlite_library.connect(database_path)
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def _seed(connection: sqlite3.Connection) -> None:
    connection.execute(
        "INSERT INTO tranche_jobs (tranche_id, name, status, step, document_sha256, "
        "settings_document, steps_document, item_count, created_at, updated_at) VALUES "
        "(?, 'pilot', 'running', 'pilot_verify', ?, '{}', '{\"freeze\": {}}', 2, ?, ?)",
        (_TRANCHE, "a" * 64, _AT, _AT),
    )
    for index, verification in ((0, "passed"), (1, None)):
        connection.execute(
            "INSERT INTO tranche_job_items (tranche_id, item_index, path, current_path, "
            "inventory_record_id, decision, pilot, batch, state, outcome, verification, "
            "unwritten_check, frozen_sha256, decision_document, detail_document, updated_at) "
            "VALUES (?, ?, ?, ?, NULL, 'values', 1, 1, 'not_written', "
            "'no_changes_plex_synchronized', ?, NULL, ?, '{\"decision\": \"values\"}', "
            "'{\"note\": 1}', ?)",
            (_TRANCHE, index, f"track-{index}.mp3", f"track-{index}.mp3", verification,
             "b" * 64, _AT),
        )  # fmt: skip
    connection.commit()


def _schema(connection: sqlite3.Connection, kind: str) -> dict[str, str]:
    return {
        str(name): str(sql)
        for name, sql in connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = ? AND tbl_name = 'tranche_job_items' "
            "AND sql IS NOT NULL",
            (kind,),
        )
    }


def _verify(connection: sqlite3.Connection, index: int, value: str) -> None:
    connection.execute(
        "UPDATE tranche_job_items SET verification = ? WHERE tranche_id = ? AND item_index = ?",
        (value, _TRANCHE, index),
    )


@pytest.mark.migration_round_trip
def test_0076_rebuilds_the_items_keeping_rows_indexes_guards_and_checks(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    with _connect(database) as connection:
        _seed(connection)
        with pytest.raises(
            sqlite_library.integrity_error_types(), match="ck_tranche_job_item_shape"
        ):
            _verify(connection, 1, "already_as_decided")  # the production failure
        connection.rollback()
        before_rows = connection.execute(
            "SELECT * FROM tranche_job_items ORDER BY item_index"
        ).fetchall()
        before_indexes = _schema(connection, "index")
        before_triggers = _schema(connection, "trigger")

    command.upgrade(config, REVISION)

    with _connect(database) as connection:
        assert (
            connection.execute("SELECT * FROM tranche_job_items ORDER BY item_index").fetchall()
            == before_rows
        )
        assert _schema(connection, "index") == before_indexes
        assert _schema(connection, "trigger") == before_triggers
        _verify(connection, 1, "already_as_decided")
        connection.commit()
        # Every other rule of the check stands.
        for column, value in (
            ("verification", "bogus"),
            ("unwritten_check", "maybe"),
            ("state", "done"),
            ("decision", "auto"),
            ("pilot", 2),
        ):
            with pytest.raises(sqlite_library.integrity_error_types()):
                connection.execute(
                    f"UPDATE tranche_job_items SET {column} = ? WHERE item_index = 0",
                    (value,),
                )
            connection.rollback()
        # The foreign keys stand: an item of an unknown job is refused.
        with pytest.raises(sqlite_library.integrity_error_types()):
            connection.execute(
                "INSERT INTO tranche_job_items (tranche_id, item_index, path, current_path, "
                "decision, pilot, state, decision_document, detail_document, updated_at) VALUES "
                "(?, 9, 'x.mp3', 'x.mp3', 'values', 0, 'pending', '{}', '{}', ?)",
                ("c" * 32, _AT),
            )
        connection.rollback()
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        # The guards stand: the items of a completed job never change.
        connection.execute(
            "UPDATE tranche_jobs SET status = 'completed', finished_at = ?, "
            "receipt_document = '{}' WHERE tranche_id = ?",
            (_AT, _TRANCHE),
        )
        connection.commit()
        with pytest.raises(sqlite_library.integrity_error_types(), match="completed tranche job"):
            _verify(connection, 0, "failed")
        connection.rollback()

    command.downgrade(config, PREVIOUS)

    with _connect(database) as connection:
        rows = connection.execute(
            "SELECT item_index, verification FROM tranche_job_items ORDER BY item_index"
        ).fetchall()
        assert rows == [(0, "passed"), (1, "passed")]
        assert _schema(connection, "index") == before_indexes
        assert _schema(connection, "trigger") == before_triggers

    command.upgrade(config, REVISION)
    with _connect(database) as connection:
        assert connection.execute("SELECT count(*) FROM tranche_job_items").fetchone() == (2,)


# --- end to end: a pilot item that already carries its decision ---------------------------------


@pytest.mark.real_migrations
def test_a_pilot_item_already_as_decided_passes_through_the_real_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 0.7.87 scenario (Nat King Cole "Mona Lisa": the file already carries the decided
    values and cover) with the item update going to the database the real chain migrated."""

    from tests.unit.automation.test_v0787_tranche_already_as_decided import (
        MONA_LISA_FULL_AUTO,
        VALUES,
        _cover,
        _mona_lisa,
    )

    from beatneat.automation.service import AutomationService
    from beatneat.automation.tranche_operations import TrancheOperations
    from beatneat.config import AppPaths
    from beatneat.db.tranche_repository import TrancheJobRepository

    cover = _cover((180, 40, 40))
    path = _mona_lisa(tmp_path, cover)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        decision = {
            "index": 0,
            "path": str(path),
            "current_path": str(path),
            "decision": "values",
            "pilot": True,
            "values": VALUES,
            "cover": {
                "provider_key": "discogs",
                "image_id": 1092514798,
                "image_url": "https://i.discogs.com/mona-lisa.jpeg",
                "sha256": hashlib.sha256(cover).hexdigest(),
            },
        }
        with service.session_factory() as session:
            repository = TrancheJobRepository(session)
            repository.insert(
                tranche_id=_TRANCHE,
                name="cover-holds-1026",
                document_sha256="d" * 64,
                settings={},
                steps={"pilot_verify": {}},
                items=[decision],
                now=_AT,
            )
            repository.update_item(
                _TRANCHE,
                0,
                state="not_written",
                outcome="no_changes_plex_synchronized",
                batch=1,
                detail={"full_auto": MONA_LISA_FULL_AUTO},
            )
            session.commit()
        operations = TrancheOperations(service)
        monkeypatch.setattr(operations, "_current", lambda _item: path)
        counts = operations._step_pilot_verify(SimpleNamespace(tranche_id=_TRANCHE))
        assert counts == {"already_as_decided": 1}
        (item,) = operations._items(_TRANCHE)
        assert item.verification == "already_as_decided"
        assert item.detail["verification_problems"] == []
    finally:
        service.close()


# --- static: the values the tranche code writes are the ones the schema allows -------------------

_CHECKED_COLUMNS = ("verification", "unwritten_check", "state", "decision")
_SOURCES = (
    ROOT / "src/beatneat/automation/tranche_operations.py",
    ROOT / "src/beatneat/db/tranche_repository.py",
)


def _allowed_values(database: Path) -> dict[str, set[str]]:
    with sqlite_library.connect(database) as connection:
        (sql,) = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'tranche_job_items'"
        ).fetchone()
    allowed: dict[str, set[str]] = {}
    for column in _CHECKED_COLUMNS:
        match = re.search(rf"\b{column} IN \(([^)]*)\)", sql)
        assert match is not None, column
        allowed[column] = set(re.findall(r"'([^']*)'", match.group(1)))
    return allowed


def _literals(node: ast.AST) -> set[str]:
    """The string literals an expression can evaluate to (constants, conditionals)."""

    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return _literals(node.body) | _literals(node.orelse)
    if isinstance(node, ast.BoolOp):
        return set().union(*(_literals(value) for value in node.values))
    return set()


def _written_values() -> dict[str, set[str]]:
    """Every literal the tranche code passes for a checked column: keyword arguments
    (``_update_item(..., verification=...)``), names assigned before such a call
    (``verdict = ...``) and the literals the item insert puts in its SQL."""

    written: dict[str, set[str]] = {column: set() for column in _CHECKED_COLUMNS}
    for source in _SOURCES:
        tree = ast.parse(source.read_text(encoding="utf-8"))
        assigned: dict[str, set[str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                found = _literals(node.value)
                for target in node.targets:
                    if isinstance(target, ast.Name) and found:
                        assigned.setdefault(target.id, set()).update(found)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name not in {"_update_item", "update_item"}:
                continue
            for keyword in node.keywords:
                if keyword.arg not in written:
                    continue
                values = _literals(keyword.value)
                if isinstance(keyword.value, ast.Name):
                    values |= assigned.get(keyword.value.id, set())
                written[keyword.arg] |= values
    repository = (ROOT / "src/beatneat/db/tranche_repository.py").read_text(encoding="utf-8")
    # The insert writes state 'pending' literally.
    if "'pending'" in repository:
        written["state"].add("pending")
    return written


@pytest.mark.real_migrations
def test_every_value_the_tranche_code_writes_is_allowed_by_the_schema(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    command.upgrade(_config(database), "head")
    allowed = _allowed_values(database)
    written = _written_values()
    assert "already_as_decided" in written["verification"]  # the 0.7.87 value is found
    assert written["unwritten_check"] >= {"unchanged"}
    for column in _CHECKED_COLUMNS:
        assert written[column] <= allowed[column], (column, written[column] - allowed[column])
    # The decision kinds the tranche document takes (the pilot's per-kind queues and the
    # writing kinds) are the ones the schema allows.
    tree = ast.parse(_SOURCES[0].read_text(encoding="utf-8"))
    kinds: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Tuple | ast.Set) and node.elts:
            values = {item.value for item in node.elts if isinstance(item, ast.Constant)}
            if {"keep", "hold"} <= values or {"automatic", "candidate", "values"} <= values:
                kinds |= {value for value in values if isinstance(value, str)}
    assert kinds >= {"automatic", "candidate", "values", "keep", "hold"}
    assert kinds <= allowed["decision"], kinds - allowed["decision"]
    assert sorted(allowed["verification"]) == ["already_as_decided", "failed", "passed"]
