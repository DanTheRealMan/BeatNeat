"""Home finds which interrupted runs were continued in one read for all its cards (0.9.7)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import event, text

from beatneat.db.engine import create_database
from beatneat.db.operation_run_repository import OperationRunRepository

SINCE = "2026-12-21T00:00:00+00:00"


def _add(
    repository: OperationRunRepository,
    run_id: str,
    *,
    operation: str = "library.scan",
    resumed_from: str | None = None,
    continues: str | None = None,
) -> None:
    assert repository.insert(
        run_id=run_id,
        operation=operation,
        lane=None,
        status="running",
        transport="http",
        arguments={},
        items=[],
        owner=None,
        owner_process_id=None,
        progress={} if resumed_from is None else {"resumed_from": resumed_from},
        continues=continues,
        now="2026-12-01T00:00:00+00:00",
    )


def _end(
    repository: OperationRunRepository, run_id: str, minute: int, status: str = "interrupted"
) -> None:
    stamp = f"2026-12-22T00:{minute:02d}:00+00:00"
    repository.connection.execute(
        text(
            "UPDATE operation_runs SET status = :status, finished_at = :stamp, "
            "updated_at = :stamp WHERE run_id = :run_id"
        ),
        {"status": status, "stamp": stamp, "run_id": run_id},
    )


def test_interrupted_cards_read_their_continuations_together(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "runs.sqlite3")
    try:
        a, b, c, d, e = (letter * 32 for letter in "abcde")
        early, child, other = "1" * 32, "2" * 32, "3" * 32
        with engine.begin() as connection:
            repository = OperationRunRepository(connection)
            # A run naming d before d existed is not d's continuation.
            _add(repository, early, resumed_from=d)
            for run_id in (a, b, c, d):
                _add(repository, run_id)
            for minute, run_id in enumerate((a, b, c, d, early)):
                _end(repository, run_id, minute)
            _add(repository, child, resumed_from=b, continues=b)
            # Another operation naming c does not continue it.
            _add(repository, other, operation="plex.sync", resumed_from=c)
            _add(repository, e)
            for run_id in (child, other, e):
                _end(repository, run_id, 9, "completed")

        statements: list[str] = []

        def record(*args: Any) -> None:
            statements.append(str(args[2]))

        with engine.connect() as connection:
            event.listen(connection, "before_cursor_execute", record)
            cards = OperationRunRepository(connection).home_run_cards(interrupted_since=SINCE)
        assert [card.run_id for card in cards] == [early, d, c, a]
        assert all(card.status == "interrupted" for card in cards)
        # One read lists the cards and one finds every continuation, however many cards show.
        assert len(statements) == 2, statements
    finally:
        engine.dispose()


def test_interrupted_rows_below_twelve_shown_cards_are_not_scanned(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "runs.sqlite3")
    try:
        interrupted = [f"{number:032x}" for number in range(3)]
        paused = [f"e{number:031x}" for number in range(12)]
        with engine.begin() as connection:
            repository = OperationRunRepository(connection)
            for run_id in (*interrupted, *paused):
                _add(repository, run_id)
            for minute, run_id in enumerate(interrupted):
                _end(repository, run_id, minute)
            # Twelve paused runs listed above them fill Home's twelve cards.
            connection.execute(
                text(
                    "UPDATE operation_runs SET status = 'paused', "
                    "updated_at = '2026-12-22T01:00:00+00:00' WHERE run_id LIKE 'e%'"
                )
            )

        statements: list[str] = []

        def record(*args: Any) -> None:
            statements.append(str(args[2]))

        with engine.connect() as connection:
            event.listen(connection, "before_cursor_execute", record)
            cards = OperationRunRepository(connection).home_run_cards(interrupted_since=SINCE)
        assert [card.run_id for card in cards] == paused
        # Rows that can never show need no read of the later runs.
        assert len(statements) == 1, statements
    finally:
        engine.dispose()
