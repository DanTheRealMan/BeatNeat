"""One-use browser Apply admission on the real SQLite and Alembic chain."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from tests.migration_head import HEAD_REVISION
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

from beatneat.db.browser_apply_repository import BrowserApplyConsentRepository, BrowserApplyScope
from beatneat.db.engine import create_database
from beatneat.db.operation_run_repository import OperationRunRepository

_REVISION = "0136_browser_apply_consent"
_BASE = "0135_video_track_checks"
_FIRST = "1" * 32
_SECOND = "2" * 32
_THIRD = "3" * 32
_SCOPE = BrowserApplyScope(
    origin="http://127.0.0.1:34567",
    identity="5" * 24,
    revision=2,
    settings_sha256="a" * 64,
    plan_sha256="b" * 64,
    records=(8, 4),
)
_ARGUMENTS = {
    "selections": [
        {"path": "C:/Music/First.mp3", "candidate_id": "first"},
        {"path": "C:/Music/Second.mp3", "candidate_id": "second"},
    ],
    "confirmation_id": "exact",
}
pytestmark = pytest.mark.migration_round_trip


def test_empty_consent_migration_round_trips(tmp_path: Path) -> None:
    config = _config(tmp_path / "inventory.sqlite3")
    command.upgrade(config, _BASE)
    command.upgrade(config, _REVISION)
    command.downgrade(config, _BASE)
    command.upgrade(config, _REVISION)


def _run(
    repository: OperationRunRepository, run_id: str, *, transport: str = "browser_review"
) -> None:
    repository.insert(
        run_id=run_id,
        operation="review.apply.bulk_execute",
        lane="write",
        status="running",
        transport=transport,
        arguments=_ARGUMENTS,
        items=["C:/Music/First.mp3", "C:/Music/Second.mp3"],
        owner=run_id,
        owner_process_id=2,
    )


def test_consent_dispatch_and_continue_are_mutually_exclusive(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        with engine.begin() as connection:
            runs = OperationRunRepository(connection)
            _run(runs, _FIRST)
            consents = BrowserApplyConsentRepository(connection)
            consents.record(_FIRST, _SCOPE)
            recorded = consents.get(_FIRST)
            assert recorded is not None and recorded.scope == _SCOPE
            assert not consents.can_continue(_FIRST)

        with engine.begin() as connection:
            runs = OperationRunRepository(connection)
            runs.mark_interrupted(keep_owner=None)
            consents = BrowserApplyConsentRepository(connection)
            assert consents.can_continue(_FIRST)
            _run(runs, _SECOND)
            consents.record(_SECOND, _SCOPE)
            consents.consume_for_continue(_FIRST, _SECOND)
            consents.fence_dispatch(_SECOND)
            assert not consents.can_continue(_FIRST)
        with engine.begin() as connection:
            consents = BrowserApplyConsentRepository(connection)
            prior, continued = consents.get(_FIRST), consents.get(_SECOND)
            assert prior is not None and prior.continued_by == _SECOND
            assert continued is not None and continued.dispatched
            with pytest.raises(ValueError, match="already"):
                consents.fence_dispatch(_SECOND)
            with pytest.raises(ValueError, match="changed"):
                consents.consume_for_continue(_FIRST, _THIRD)
    finally:
        engine.dispose()


def test_sql_cannot_rewrite_or_copy_the_scope(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        with engine.begin() as connection:
            runs = OperationRunRepository(connection)
            consents = BrowserApplyConsentRepository(connection)
            _run(runs, _FIRST)
            _run(runs, _THIRD, transport="http")
            consents.record(_FIRST, _SCOPE)
            with pytest.raises(IntegrityError, match="browser Apply run"):
                consents.record(_THIRD, _SCOPE)
            with pytest.raises(IntegrityError, match="immutable"):
                connection.execute(
                    text("UPDATE browser_apply_consents SET authorization_revision = 7")
                )
            with pytest.raises(IntegrityError, match="authorization"):
                connection.execute(text("DELETE FROM browser_apply_consents"))
            with pytest.raises(IntegrityError, match="continuation"):
                connection.execute(
                    text("UPDATE browser_apply_consents SET continued_by = :run"),
                    {"run": _THIRD},
                )
    finally:
        engine.dispose()


def _revision_and_tables(path: Path) -> tuple[str, set[str], set[str]]:
    connection = sqlite3.connect(path)
    try:
        (revision,) = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        tables = {
            name
            for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        indexes = {
            name
            for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type='index'")
        }
    finally:
        connection.close()
    return revision, tables, indexes


def test_a_refused_downgrade_refuses_before_any_step_runs(tmp_path: Path) -> None:
    """T0998 finding 4: with one browser Apply consent kept and no plugin data, a downgrade
    from 0140 to 0135 was refused by 0136's own check only after 0140 and 0137 had been
    downgraded (SQLite runs their DDL outside a transaction), so the database stayed at 0136.
    The guards of every step are checked first: the database stays at its head, whole."""

    path = tmp_path / "inventory.sqlite3"
    engine = create_database(path)
    try:
        with engine.begin() as connection:
            _run(OperationRunRepository(connection), _FIRST)
            BrowserApplyConsentRepository(connection).record(_FIRST, _SCOPE)
    finally:
        engine.dispose()
    before = _revision_and_tables(path)
    # 0.8.63: the head is above 0140 now (0150, 0160); every step down to 0135 is checked.
    assert before[0] == HEAD_REVISION and "plugin_journal" in before[1]

    with pytest.raises(ValueError, match="Keep browser Apply authorization"):
        command.downgrade(_config(path), _BASE)

    assert _revision_and_tables(path) == before
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("SELECT count(*) FROM browser_apply_consents").fetchone() == (1,)
    finally:
        connection.close()
