"""Test helper: many copies of one real journal entry, for the counts of large writes.

The copies name a file that exists, but nothing wrote them: they can be read and counted. An Undo
is tested with real writes.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.bulk_write_runs import BulkWriteRuns

_STAMP = "%Y-%m-%d %H:%M:%S.%f"


def copy_write(
    sessions: sessionmaker[Session],
    operation: str,
    count: int,
    *,
    first: datetime,
    apart: timedelta = timedelta(seconds=0.2),
    undo_of: Sequence[str] = (),
) -> list[str]:
    """``count`` more committed writes like ``operation``, the first at ``first`` (UTC).
    ``undo_of``: ``operation`` is an Undo, and each copy is the Undo of one of these."""

    names = [uuid4().hex for _ in range(count)]
    stamped = [(name, (first + place * apart).strftime(_STAMP)) for place, name in enumerate(names)]
    with sessions.begin() as session:
        columns = [
            str(row[1])
            for row in session.execute(text("PRAGMA table_xinfo(file_transaction_events)"))
            if row[6] == 0 and row[1] != "sequence"
        ]
        found = session.execute(
            text(
                f"SELECT {', '.join(columns)} FROM file_transaction_events "
                "WHERE operation_id = :operation ORDER BY event_index"
            ),
            {"operation": operation},
        ).all()
        events = [dict(zip(columns, row, strict=True)) for row in found]
        # The journal refuses a second write of one decision, and rightly: only this made-up
        # Library may hold copies, so its guard is out of the way for as long as they are added.
        guards = session.execute(
            text(
                "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' "
                "AND tbl_name = 'file_transaction_events' AND sql LIKE '%INSERT ON%'"
            )
        ).all()
        for name, _sql in guards:
            session.execute(text(f'DROP TRIGGER "{name}"'))
        session.execute(
            text(
                f"INSERT INTO file_transaction_events ({', '.join(columns)}) "
                f"VALUES ({', '.join(f':{name}' for name in columns)})"
            ),
            [
                {
                    **event,
                    "operation_id": name,
                    "occurred_at": when,
                    "parent_operation_id": undo_of[place]
                    if undo_of
                    else event["parent_operation_id"],
                }
                for place, (name, when) in enumerate(stamped)
                for event in events
            ],
        )
        for _name, sql in guards:
            session.connection().exec_driver_sql(str(sql))
    return names


def record_run(
    sessions: sessionmaker[Session], provider: str, operations: Sequence[str], run_id: str = ""
) -> str:
    """One recorded run of these writes."""

    run_id = run_id or uuid4().hex
    BulkWriteRuns(sessions).record_files(
        run_id=run_id, provider=provider, operations=list(operations)
    )
    return run_id


__all__ = ["copy_write", "record_run"]
