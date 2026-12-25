"""The chunks of a bulk tool's run (migration 0085, 0.8.23): one action, one Undo.

A bulk tool run with stop hooks writes its files in chunks (``automation/isolated_writes.py``),
each its own bulk transaction with its own receipt. ``BulkWriteRuns`` records each written
chunk right after it commits and answers which run a chunk belongs to and the run's chunks in
order, so the tool's Undo reverses every chunk of the run (newest first) and Activity shows the
run as one row. A direct, synchronous call records nothing. The rows are kept like the journals.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from typing import Final

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session, sessionmaker

FILL_RETAINED: Final = "release-fill"
FILL_HISTORY: Final = "release-fill-history"


@dataclass(frozen=True, slots=True)
class FillGroup:
    count: int
    retained: bool
    undone: int = 0


@dataclass(frozen=True, slots=True)
class RunChunk:
    """One written chunk of a run."""

    run_id: str
    position: int
    chunk_operation_id: str
    provider: str
    file_count: int


def _hex32(value: str, name: str) -> str:
    clean = str(value).strip()
    if len(clean) != 32 or any(char not in "0123456789abcdef" for char in clean):
        raise ValueError(f"{name} must be 32 lowercase hexadecimal characters.")
    return clean


class BulkWriteRuns:
    """The ``bulk_write_runs`` table (see the module)."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def record(
        self, *, run_id: str, position: int, chunk_operation_id: str, provider: str, file_count: int
    ) -> None:
        """Record one written chunk (after it committed)."""

        with self._session_factory.begin() as session:
            session.execute(
                text(
                    "INSERT INTO bulk_write_runs (run_id, position, chunk_operation_id, provider, "
                    "file_count, created_at) VALUES (:run, :position, :chunk, :provider, :count, "
                    ":created)"
                ),
                {
                    "run": _hex32(run_id, "run_id"),
                    "position": int(position),
                    "chunk": _hex32(chunk_operation_id, "chunk_operation_id"),
                    "provider": str(provider)[:64],
                    "count": max(1, int(file_count)),
                    "created": datetime.now(UTC).isoformat(),
                },
            )

    def run_of(self, chunk_operation_id: str) -> str | None:
        """The run a chunk belongs to (None: a write that was not chunked)."""

        with self._session_factory() as session:
            value = session.execute(
                text("SELECT run_id FROM bulk_write_runs WHERE chunk_operation_id = :chunk"),
                {"chunk": str(chunk_operation_id).strip()},
            ).scalar()
        return None if value is None else str(value)

    def chunks(self, run_id: str) -> list[RunChunk]:
        """A run's chunks in the order they were written."""

        with self._session_factory() as session:
            rows = session.execute(
                text(
                    "SELECT run_id, position, chunk_operation_id, provider, file_count "
                    "FROM bulk_write_runs WHERE run_id = :run ORDER BY position"
                ),
                {"run": str(run_id).strip()},
            ).all()
        return [
            RunChunk(str(row[0]), int(row[1]), str(row[2]), str(row[3]), int(row[4]))
            for row in rows
        ]

    def chunk_with_member(self, member_operation_id: str, committed_at: datetime) -> str | None:
        """0.9.9: the recorded chunk a file's write belongs to (None: none). A chunk that wrote
        one file has that file's own id; the others name their files in their batch's intent.
        A chunk is recorded right after it commits, so the ones recorded from ``committed_at``
        on are read first."""

        member = _hex32(member_operation_id, "member_operation_id")
        if self.run_of(member) is not None:
            return member
        at = committed_at.astimezone(UTC).isoformat()
        queries = (
            "SELECT chunk_operation_id FROM bulk_write_runs WHERE created_at >= :at "
            "ORDER BY created_at, position",
            "SELECT chunk_operation_id FROM bulk_write_runs WHERE created_at < :at "
            "ORDER BY created_at DESC, position DESC",
        )
        intent = text(
            "SELECT 1 FROM bulk_file_transaction_events AS b, "
            "json_each(b.payload_document, '$.member_operation_ids') AS member "
            "WHERE b.operation_id = :chunk AND b.event_index = 1 "
            "AND b.transaction_kind = 'bulk_file_apply' AND member.value = :member"
        )
        with self._session_factory() as session:
            for query in queries:
                for (chunk,) in session.execute(text(query), {"at": at}).all():
                    if session.scalar(intent, {"chunk": chunk, "member": member}) is not None:
                        return str(chunk)
        return None

    def member_operations(self, chunk_operation_ids: list[str]) -> list[str]:
        """0.9.9: the file operations of these chunks, in order."""

        members: list[str] = []
        query = text(
            "SELECT member.value FROM bulk_file_transaction_events AS b, "
            "json_each(b.payload_document, '$.member_operation_ids') AS member "
            "WHERE b.operation_id = :chunk AND b.event_index = 1 ORDER BY member.key"
        )
        with self._session_factory() as session:
            for chunk in chunk_operation_ids:
                found = [str(value) for value in session.scalars(query, {"chunk": chunk})]
                members.extend(found or [chunk])
        return members

    def undone_chunks(self, run_id: str) -> set[str]:
        """Only a durable, successful Undo removes a chunk from a retry."""
        with self._session_factory() as session:
            rows = session.execute(
                text("""
                    SELECT c.chunk_operation_id FROM bulk_write_runs AS c
                    JOIN file_transaction_events AS e ON e.parent_operation_id=c.chunk_operation_id
                    WHERE c.run_id=:run AND e.transaction_kind='file_undo'
                    AND e.event_type IN ('COMMITTED','RECOVERED_COMMITTED')
                    UNION
                    SELECT c.chunk_operation_id FROM bulk_write_runs AS c
                    JOIN bulk_file_transaction_events AS e
                        ON e.parent_operation_id=c.chunk_operation_id
                    WHERE c.run_id=:run AND e.transaction_kind='bulk_file_undo'
                    AND e.event_type IN ('COMMITTED','RECOVERED_COMMITTED')
                """),
                {"run": str(run_id).strip()},
            )
            return {str(row[0]) for row in rows}

    def undone_operations(self, operation_ids: list[str]) -> set[str]:
        """0.9.9: which of these writes (a bulk one's id, or a single file's) a successful Undo
        put back, recorded as a run's chunk or not."""

        undone: set[str] = set()
        query = text(
            "SELECT parent_operation_id FROM file_transaction_events "
            "WHERE parent_operation_id IN :ids AND transaction_kind='file_undo' "
            "AND event_type IN ('COMMITTED','RECOVERED_COMMITTED') "
            "UNION SELECT parent_operation_id FROM bulk_file_transaction_events "
            "WHERE parent_operation_id IN :ids AND transaction_kind='bulk_file_undo' "
            "AND event_type IN ('COMMITTED','RECOVERED_COMMITTED')"
        ).bindparams(bindparam("ids", expanding=True))
        with self._session_factory() as session:
            for group in batched(operation_ids, 500):
                undone.update(str(value) for value in session.scalars(query, {"ids": group}))
        return undone

    def chunk_counts(self, runs: set[str]) -> dict[str, int]:
        """Detect runs cut off by the Activity window without reading every receipt."""
        counts: dict[str, int] = {}
        query = text(
            "SELECT run_id, COUNT(*) FROM bulk_write_runs WHERE run_id IN :ids GROUP BY run_id"
        ).bindparams(bindparam("ids", expanding=True))
        with self._session_factory() as session:
            for group in batched(runs, 500):
                for run, count in session.execute(query, {"ids": group}):
                    counts[run] = int(count)
        return counts

    def chunk_groups(self, chunk_operation_ids: list[str]) -> dict[str, str]:
        """For each of these chunk ids that belongs to a run: its run id (Activity's grouping)."""

        ids = [str(value) for value in chunk_operation_ids if value]
        if not ids:
            return {}
        found: dict[str, str] = {}
        with self._session_factory() as session:
            for start in range(0, len(ids), 500):
                part = ids[start : start + 500]
                names = ", ".join(f":id{index}" for index in range(len(part)))
                rows = session.execute(
                    text(
                        "SELECT chunk_operation_id, run_id FROM bulk_write_runs "
                        f"WHERE chunk_operation_id IN ({names})"  # nosec B608 - bound names
                    ),
                    {f"id{index}": value for index, value in enumerate(part)},
                ).all()
                found.update({str(row[0]): str(row[1]) for row in rows})
        return found

    def fill_groups(self, runs: set[str]) -> dict[str, FillGroup]:
        """Count the complete Fill, even when Activity reads just its newest receipt."""
        result: dict[str, FillGroup] = {}
        statement = text(
            "SELECT run_id, SUM(file_count), MIN(provider=:retained), SUM(EXISTS ("
            "SELECT 1 FROM file_transaction_events AS e "
            "WHERE e.parent_operation_id=c.chunk_operation_id AND e.transaction_kind='file_undo' "
            "AND e.event_type IN ('COMMITTED','RECOVERED_COMMITTED'))) FROM bulk_write_runs AS c "
            "WHERE run_id IN :runs AND provider IN (:retained, :history) GROUP BY run_id"
        ).bindparams(bindparam("runs", expanding=True))
        with self._session_factory() as session:
            for group in batched(runs, 500):
                rows = session.execute(
                    statement, {"runs": group, "retained": FILL_RETAINED, "history": FILL_HISTORY}
                )
                for run, count, kept, restored in rows:
                    result[run] = FillGroup(int(count), bool(kept), int(restored))
        return result


__all__ = ["FILL_HISTORY", "FILL_RETAINED", "BulkWriteRuns", "FillGroup", "RunChunk"]
