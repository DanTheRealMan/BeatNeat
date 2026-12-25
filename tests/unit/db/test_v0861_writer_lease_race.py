"""0.8.61: two processes that take the writer lease at the same instant.

Each lease has its own engine (its own SQLite connection) on one database file. A barrier holds
both after they have read the lease row and before either claims it, so both decide on the same
row. Exactly one becomes the writer; the other reports it as the holder, without an error (until
0.8.61 the second insert failed with a UNIQUE constraint error, and two takeovers of a stale lease
both believed they held it).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, event, text

from beatneat.db.engine import create_database
from beatneat.db.writer_lease import PROGRAM_NAMES, WriterLease

_READ = "SELECT holder, kind, process_id, heartbeat_at FROM writer_leases WHERE id = 1"


@pytest.fixture
def engines(tmp_path: Path) -> Iterator[tuple[Engine, Engine]]:
    database = tmp_path / "inventory.sqlite3"
    first, second = create_database(database), create_database(database)
    try:
        yield first, second
    finally:
        first.dispose()
        second.dispose()


def _hold_after_first_read(engine: Engine, barrier: threading.Barrier) -> Any:
    """Make each acquiring thread wait for the other once it has read the lease row."""

    waited: set[int] = set()

    def _after(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        ident = threading.get_ident()
        if statement.strip() == _READ and ident not in waited:
            waited.add(ident)
            barrier.wait(timeout=10)

    event.listen(engine, "after_cursor_execute", _after)
    return _after


def _race(first: WriterLease, second: WriterLease) -> dict[str, object]:
    outcomes: dict[str, object] = {}

    def take(lease: WriterLease) -> None:
        try:
            outcomes[lease.kind] = lease.acquire()
        except Exception as exc:  # the failure this test guards against
            outcomes[lease.kind] = exc

    threads = [threading.Thread(target=take, args=(lease,)) for lease in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert not any(thread.is_alive() for thread in threads)
    return outcomes


def _holder(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(connection.execute(text("SELECT holder FROM writer_leases")).scalar_one())


@pytest.mark.parametrize("row", ["none", "stale"])
def test_two_simultaneous_acquisitions_give_one_writer_and_no_error(
    engines: tuple[Engine, Engine], row: str
) -> None:
    first_engine, second_engine = engines
    if row == "stale":
        old = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        with first_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO writer_leases "
                    "(id, holder, kind, process_id, acquired_at, heartbeat_at) "
                    "VALUES (1, 'another-computer:4242:dead0001', 'automation API server', "
                    "4242, :old, :old)"
                ),
                {"old": old},
            )
    barrier = threading.Barrier(2)
    holds = [(engine, _hold_after_first_read(engine, barrier)) for engine in engines]
    first = WriterLease(first_engine, kind="automation API server", heartbeat_seconds=3600)
    second = WriterLease(second_engine, kind="automation MCP server", heartbeat_seconds=3600)

    outcomes = _race(first, second)
    for engine, hold in holds:
        event.remove(engine, "after_cursor_execute", hold)

    assert sorted(map(repr, outcomes.values())) == ["False", "True"], outcomes
    winner, loser = (first, second) if outcomes[first.kind] is True else (second, first)
    assert winner.held and not loser.held
    assert loser.other_holder_record is not None
    assert loser.other_holder_record.holder == winner.holder
    # The words a person reads: the API server is the "background server" there.
    shown = PROGRAM_NAMES.get(winner.kind, winner.kind)
    assert loser.other_holder is not None and shown in loser.other_holder
    assert _holder(first_engine) == winner.holder
    # The winner keeps renewing; the other one stays read-only until the lease is released.
    assert winner.renew() and not loser.renew()
    winner.release()
    assert loser.acquire() and _holder(second_engine) == loser.holder


def test_a_lease_released_between_the_read_and_the_claim_is_reported_free(
    engines: tuple[Engine, Engine],
) -> None:
    first_engine, second_engine = engines
    holder = WriterLease(second_engine, kind="automation API server", heartbeat_seconds=3600)
    assert holder.acquire()
    old = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    with second_engine.begin() as connection:
        connection.execute(text("UPDATE writer_leases SET heartbeat_at = :old"), {"old": old})
    lease = WriterLease(first_engine, kind="desktop app", heartbeat_seconds=3600)
    released = False

    @event.listens_for(first_engine, "after_cursor_execute")
    def _after(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        nonlocal released
        if statement.strip() == _READ and not released:
            released = True
            holder.release()

    assert not lease.acquire()
    assert not lease.held and lease.other_holder is None and lease.other_holder_record is None
    assert lease.acquire() and _holder(first_engine) == lease.holder
