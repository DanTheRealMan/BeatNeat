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

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker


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


__all__ = ["BulkWriteRuns", "RunChunk"]
