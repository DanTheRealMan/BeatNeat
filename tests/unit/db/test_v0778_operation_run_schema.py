"""The operation run tables (migration 0067, 0.7.78).

The repository's transitions and the SQL update guard agree for every pair of statuses, a
finished run and its items never change (so an interrupted run is never turned into a success),
only a finished run may be deleted and its items go with it, and the shape checks refuse
malformed rows. The migration's round trip is in ``test_v0778_operation_run_migration.py``.
"""

from __future__ import annotations

import itertools
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError

from beatneat.db.engine import create_database
from beatneat.db.operation_run_repository import (
    STATUSES,
    TERMINAL_STATUSES,
    TRANSITIONS,
    ItemUpdate,
    OperationRunRepository,
    retry_when_busy,
)

_AT = "2026-10-19T12:00:00.000000+00:00"


@pytest.fixture
def engine(tmp_path: Path):  # type: ignore[no-untyped-def]
    created = create_database(tmp_path / "inventory.sqlite3")
    yield created
    created.dispose()


def _insert(connection: object, *, status: str = "running", items: tuple[str, ...] = ()) -> str:
    run_id = uuid.uuid4().hex
    OperationRunRepository(connection).insert(  # type: ignore[arg-type]
        run_id=run_id,
        operation="library.deep_research",
        lane="research",
        status=status,
        transport="http",
        arguments={"paths": list(items)},
        items=items,
        owner="host:1:abcd",
        owner_process_id=1,
        now=_AT,
    )
    return run_id


def _fields_for(status: str) -> dict[str, object]:
    """Columns a row in ``status`` needs to pass the shape check (the guard decides alone)."""

    return {
        "finished_at": _AT if status in TERMINAL_STATUSES else None,
        "error_document": '{"type": "ValueError"}' if status == "failed" else None,
        "segment": 2 if status == "queued" else 1,
    }


def test_only_a_completed_scheduled_deep_checkup_can_offer_plex_facts(engine) -> None:  # type: ignore[no-untyped-def]
    def scheduled(repository, *, transport: str, timestamp: str, arguments, status: str):
        run = uuid.uuid4().hex
        repository.insert(
            run_id=run,
            operation="library.checkup.run",
            lane=None,
            status="running",
            transport=transport,
            arguments=arguments,
            items=(),
            owner="synthetic-writer",
            owner_process_id=1,
            now=_AT,
        )
        repository.update(run, status=status, now=timestamp, finished_at=timestamp)
        return run

    with engine.begin() as connection:
        repository = OperationRunRepository(connection)
        assert repository.latest_scheduled_deep_checkup() is None
        earlier = "2026-10-19T13:15:00+00:00"
        correct = {"deep": True, "scheduled_for": _AT}
        valid = scheduled(
            repository,
            transport="schedule",
            timestamp=earlier,
            arguments=correct,
            status="completed",
        )
        later = "2026-10-19T13:25:00+00:00"
        for transport, arguments, status in (
            ("http", correct, "completed"),
            ("desktop", {"deep": True}, "completed"),
            ("desktop", {"deep": 1, "scheduled_for": _AT}, "completed"),
            ("schedule", correct, "cancelled"),
        ):
            scheduled(
                repository, transport=transport, timestamp=later, arguments=arguments, status=status
            )
        assert repository.latest_scheduled_deep_checkup() == (valid, earlier)


def _move(connection: object, run_id: str, status: str) -> None:
    fields = _fields_for(status)
    connection.execute(  # type: ignore[attr-defined]
        text(
            "UPDATE operation_runs SET status = :status, finished_at = :finished_at, "
            "error_document = :error_document, segment = :segment WHERE run_id = :run_id"
        ),
        {"status": status, "run_id": run_id, **fields},
    )


# How to bring a new run to each status along legal transitions.
_PATHS = {
    "queued": ["queued"],
    "running": ["running"],
    "paused": ["running", "paused"],
    "completed": ["running", "completed"],
    "failed": ["running", "failed"],
    "cancelled": ["running", "cancelled"],
    "interrupted": ["running", "interrupted"],
}


def test_python_and_sql_agree_on_every_transition(engine) -> None:  # type: ignore[no-untyped-def]
    for before, after in itertools.product(sorted(STATUSES), sorted(STATUSES)):
        with engine.begin() as connection:
            first, *steps = _PATHS[before]
            run_id = _insert(connection, status=first)
            for step in steps:
                _move(connection, run_id, step)
        with engine.connect() as connection:
            allowed = (before, after) in TRANSITIONS
            try:
                _move(connection, run_id, after)
                connection.commit()
                accepted = True
            except DBAPIError:
                connection.rollback()
                accepted = False
        assert accepted is allowed, (before, after)


def test_a_finished_run_and_its_items_never_change(engine) -> None:  # type: ignore[no-untyped-def]
    with engine.begin() as connection:
        run_id = _insert(connection, items=("C:/Music/a.mp3", "C:/Music/b.mp3"))
        _move(connection, run_id, "interrupted")
    for statement in (
        "UPDATE operation_runs SET progress_document = '{\"x\": 1}' WHERE run_id = :run_id",
        "UPDATE operation_run_items SET state = 'completed' WHERE run_id = :run_id",
        "INSERT INTO operation_run_items (run_id, item_index, item, state, segment, updated_at) "
        "VALUES (:run_id, 9, 'C:/Music/c.mp3', 'pending', 1, '" + _AT + "')",
    ):
        with engine.connect() as connection, pytest.raises(DBAPIError, match="never change"):
            connection.execute(text(statement), {"run_id": run_id})
    # Never reported as a success later: completed only follows running.
    with engine.connect() as connection, pytest.raises(DBAPIError):
        _move(connection, run_id, "completed")
    with engine.begin() as connection:
        removed = OperationRunRepository(connection).prune_finished(finished_before="2027")
        assert removed == 1
        assert connection.execute(text("SELECT count(*) FROM operation_run_items")).scalar() == 0


def test_only_a_finished_run_may_be_deleted(engine) -> None:  # type: ignore[no-untyped-def]
    with engine.begin() as connection:
        run_id = _insert(connection, items=("C:/Music/a.mp3",))
    with engine.connect() as connection, pytest.raises(DBAPIError, match="only a finished"):
        connection.execute(text("DELETE FROM operation_runs WHERE run_id = :r"), {"r": run_id})
    with engine.connect() as connection, pytest.raises(DBAPIError, match="are kept"):
        connection.execute(text("DELETE FROM operation_run_items WHERE run_id = :r"), {"r": run_id})
    with engine.begin() as connection:
        assert OperationRunRepository(connection).prune_finished(finished_before="2027") == 0


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("run_id", "NOT-HEX"),
        ("operation", "Library Process"),
        ("lane", "fast"),
        ("status", "done"),
        ("transport", "HTTP!"),
        ("arguments_document", "[1]"),
        ("arguments_document", "not json"),
        ("control", "stop"),
        ("segments_document", "{}"),
        ("item_count", -1),
        ("stop_reason", "Has Spaces"),
        ("finished_at", _AT),
    ],
)
def test_the_shape_check_refuses_malformed_runs(engine, column: str, value: object) -> None:  # type: ignore[no-untyped-def]
    row = {
        "run_id": uuid.uuid4().hex,
        "operation": "library.process",
        "lane": "research",
        "status": "running",
        "transport": "http",
        "arguments_document": "{}",
        "control": None,
        "progress_document": "{}",
        "segments_document": "[]",
        "segment": 1,
        "item_count": 0,
        "stop_reason": None,
        "submitted_at": _AT,
        "finished_at": None,
        "updated_at": _AT,
    }
    row[column] = value
    with engine.connect() as connection, pytest.raises(DBAPIError):
        connection.execute(
            text(
                "INSERT INTO operation_runs (run_id, operation, lane, status, transport, "
                "arguments_document, control, progress_document, segments_document, segment, "
                "item_count, stop_reason, submitted_at, finished_at, updated_at) VALUES "
                "(:run_id, :operation, :lane, :status, :transport, :arguments_document, "
                ":control, :progress_document, :segments_document, :segment, :item_count, "
                ":stop_reason, :submitted_at, :finished_at, :updated_at)"
            ),
            row,
        )


def test_failed_needs_an_error_and_completed_none(engine) -> None:  # type: ignore[no-untyped-def]
    with engine.begin() as connection:
        run_id = _insert(connection)
    with engine.connect() as connection, pytest.raises(DBAPIError):
        connection.execute(
            text(
                "UPDATE operation_runs SET status = 'failed', finished_at = :at WHERE run_id = :r"
            ),
            {"r": run_id, "at": _AT},
        )
    with engine.connect() as connection, pytest.raises(DBAPIError):
        connection.execute(
            text(
                "UPDATE operation_runs SET status = 'completed', finished_at = :at, "
                "error_document = '{}' WHERE run_id = :r"
            ),
            {"r": run_id, "at": _AT},
        )
    with engine.connect() as connection, pytest.raises(DBAPIError, match="starts queued"):
        connection.execute(
            text(
                "INSERT INTO operation_runs (run_id, operation, status, transport, "
                "arguments_document, progress_document, segments_document, segment, "
                "item_count, submitted_at, updated_at, finished_at) VALUES (:r, "
                "'library.process', 'completed', 'http', '{}', '{}', '[]', 1, 0, :at, :at, :at)"
            ),
            {"r": uuid.uuid4().hex, "at": _AT},
        )


def test_the_repository_reads_writes_lists_interrupts_and_prunes(engine) -> None:  # type: ignore[no-untyped-def]
    items = ("C:/Music/a.mp3", "C:/Music/b.mp3", "C:/Music/c.mp3")
    with engine.begin() as connection:
        repository = OperationRunRepository(connection)
        mine = _insert(connection, items=items)
        theirs = _insert(connection, status="queued")
        repository.update(mine, owner="host:2:mine")
        repository.update_items(
            mine,
            [
                ItemUpdate(0, "completed", stage="done", outcome="written", detail={"a": 1}),
                ItemUpdate(1, "running", stage="deciding"),
            ],
            segment=1,
        )
        repository.update(mine, progress={"items_total": 3})
    with engine.connect() as connection:
        repository = OperationRunRepository(connection)
        row = repository.get(mine)
        assert row is not None and row.status == "running" and row.item_count == 3
        assert row.progress == {"items_total": 3} and row.arguments == {"paths": list(items)}
        assert repository.item_counts(mine) == {
            "completed": 1,
            "failed": 0,
            "pending": 1,
            "running": 1,
            "skipped": 0,
        }
        page = repository.items(mine, offset=1, limit=1)
        assert [(item.index, item.state, item.stage) for item in page] == [
            (1, "running", "deciding")
        ]
        first = repository.items(mine, limit=1)[0]
        assert first.outcome == "written" and first.detail == {"a": 1}
        assert [item.index for item in repository.items(mine, states=["pending"])] == [2]
        runs, total = repository.list_runs(statuses=["queued"])
        assert total == 1 and [run.run_id for run in runs] == [theirs]
        with pytest.raises(LookupError):
            repository.update("0" * 32, progress={})
    with engine.begin() as connection:
        repository = OperationRunRepository(connection)
        interrupted = repository.mark_interrupted(keep_owner="host:2:mine")
        assert interrupted == [theirs]
        row = repository.get(theirs)
        assert row is not None and row.status == "interrupted"
        assert row.stop_reason == "process_ended" and row.finished_at is not None
        assert repository.get(mine).status == "running"  # type: ignore[union-attr]
        assert repository.prune_finished(finished_before="2000-01-01") == 0
        assert repository.prune_finished(finished_before="9999-01-01") == 1
        assert repository.get(theirs) is None


def test_busy_writes_are_retried_and_other_errors_raised() -> None:
    attempts: list[int] = []

    def flaky() -> str:
        attempts.append(1)
        if len(attempts) < 3:
            raise OperationalError("UPDATE", {}, Exception("database is locked"))
        return "done"

    assert retry_when_busy(flaky, sleep=lambda _s: None) == "done" and len(attempts) == 3

    def broken() -> None:
        raise OperationalError("UPDATE", {}, Exception("no such table: x"))

    with pytest.raises(OperationalError, match="no such table"):
        retry_when_busy(broken, sleep=lambda _s: None)
    with pytest.raises(OperationalError, match="locked"):
        retry_when_busy(
            lambda: (_ for _ in ()).throw(
                OperationalError("UPDATE", {}, Exception("database is locked"))
            ),
            attempts=2,
            sleep=lambda _s: None,
        )
