"""The chunks of a bulk tool's run (migration 0085, 0.8.23): one action, one Undo.

A bulk tool run with stop hooks writes its files in chunks (``automation/isolated_writes.py``),
each its own bulk transaction with its own receipt. ``BulkWriteRuns`` records each written
chunk right after it commits and answers which run a chunk belongs to and the run's chunks in
order, so the tool's Undo reverses every chunk of the run (newest first) and Activity shows the
run as one row. A direct, synchronous call records nothing. The rows are kept like the journals.

0.9.10: a run can also write each file as a chunk of its own (``FILE_RUNS``): Fill missing release
fields, and one Apply of Mood or of BPM and key, whose ``run_id`` is the operation run that first
claimed the confirmation. ``fill_groups`` counts all of such a run, however long ago it was, and
``newest_file_runs`` lists the runs themselves.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import batched
from threading import Lock
from typing import Any, Final
from weakref import WeakKeyDictionary

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session, sessionmaker

FILL_RETAINED: Final = "release-fill"
FILL_HISTORY: Final = "release-fill-history"
MOOD_FILL: Final = "mood-tags"
TEMPO_KEY_FILL: Final = "tempo-key-tags"
# The runs whose files are chunks of their own, each with its own receipt.
FILE_RUNS: Final = (FILL_RETAINED, FILL_HISTORY, MOOD_FILL, TEMPO_KEY_FILL)


@dataclass(frozen=True, slots=True)
class FillGroup:
    count: int
    retained: bool
    undone: int = 0
    provider: str = FILL_RETAINED
    # When its first file was written, and when the first of them was restored.
    began_at: datetime | None = field(default=None, compare=False)
    restored_at: datetime | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class FileRun:
    """A run whose files are chunks of their own, and the last file it wrote."""

    run_id: str
    provider: str
    last_operation_id: str


class _Counted:
    """The counts of a database's runs, and up to where its journal was read for them."""

    def __init__(self) -> None:
        self.event = self.row = 0
        self.groups: dict[str, FillGroup] = {}


# A run of 10,000 files is counted again only when one of its files was written or undone since.
_COUNTED_LOCK: Final = Lock()
_COUNTED: Final[WeakKeyDictionary[Any, _Counted]] = WeakKeyDictionary()
# In order, each at its next free position; a file that is recorded already stays where it is.
_RECORD_FILE: Final = text(
    "INSERT OR IGNORE INTO bulk_write_runs "
    "(run_id, position, chunk_operation_id, provider, file_count, created_at) "
    "SELECT :run, coalesce(max(position) + 1, 0), :chunk, :provider, 1, :created "
    "FROM bulk_write_runs WHERE run_id = :run"
)
# One step of the primary key for each run: the table holds a row for every file.
_NEWEST_FILE_RUNS: Final = text(
    "WITH RECURSIVE runs(run_id) AS (SELECT min(run_id) FROM bulk_write_runs UNION ALL "
    "SELECT (SELECT min(run_id) FROM bulk_write_runs WHERE run_id > runs.run_id) FROM runs "
    "WHERE runs.run_id IS NOT NULL) "
    "SELECT last.run_id, last.provider, last.chunk_operation_id FROM runs "
    "JOIN bulk_write_runs AS last ON last.run_id = runs.run_id AND last.position = "
    "(SELECT max(position) FROM bulk_write_runs WHERE run_id = runs.run_id) "
    "WHERE last.provider IN :providers ORDER BY last.created_at DESC LIMIT :limit"
).bindparams(bindparam("providers", expanding=True))
_FILL_GROUPS: Final = text(
    "SELECT run_id, SUM(file_count), MAX(provider), COUNT(restored), (SELECT MAX(w.occurred_at) "
    "FROM file_transaction_events AS w WHERE w.operation_id=(SELECT f.chunk_operation_id "
    "FROM bulk_write_runs AS f WHERE f.run_id=files.run_id ORDER BY f.position LIMIT 1) "
    "AND w.event_type IN ('COMMITTED','RECOVERED_COMMITTED')), MIN(restored) FROM ("
    "SELECT c.run_id, c.file_count, c.provider, (SELECT MIN(e.occurred_at) "
    "FROM file_transaction_events AS e WHERE e.parent_operation_id=c.chunk_operation_id "
    "AND e.transaction_kind='file_undo' AND e.event_type IN ('COMMITTED','RECOVERED_COMMITTED')) "
    "AS restored FROM bulk_write_runs AS c WHERE c.run_id IN :runs AND c.provider IN :providers) "
    "AS files GROUP BY run_id"
).bindparams(bindparam("runs", expanding=True), bindparam("providers", expanding=True))
_TOUCHED: Final = text(
    "SELECT c.run_id FROM file_transaction_events AS e "
    "JOIN bulk_write_runs AS c ON c.chunk_operation_id = e.parent_operation_id "
    "WHERE e.sequence > :event AND e.transaction_kind = 'file_undo' "
    "UNION SELECT run_id FROM bulk_write_runs WHERE rowid > :row"
)


@dataclass(frozen=True, slots=True)
class RunChunk:
    """One written chunk of a run."""

    run_id: str
    position: int
    chunk_operation_id: str
    provider: str
    file_count: int
    created_at: str = ""


def _moment(stamp: str | None) -> datetime | None:
    """A journal's time (UTC, without a time zone)."""

    return datetime.fromisoformat(stamp).replace(tzinfo=UTC) if stamp else None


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

    def record_files(
        self,
        *,
        run_id: str,
        provider: str,
        operations: Sequence[str],
        written_at: str | None = None,
    ) -> None:
        """Record written files that are chunks of their own, in the order they were written. One
        that is recorded already stays as it is."""

        if not operations:
            return
        run = _hex32(run_id, "run_id")
        created = written_at or datetime.now(UTC).isoformat()
        with self._session_factory.begin() as session:
            session.execute(
                _RECORD_FILE,
                [
                    {
                        "run": run,
                        "chunk": _hex32(operation, "chunk_operation_id"),
                        "provider": provider[:64],
                        "created": created,
                    }
                    for operation in operations
                ],
            )

    def newest_file_runs(self, limit: int, *providers: str) -> list[FileRun]:
        """The newest runs (of these providers) whose files are chunks of their own, newest
        first."""

        with self._session_factory() as session:
            rows = session.execute(
                _NEWEST_FILE_RUNS, {"providers": providers or FILE_RUNS, "limit": int(limit)}
            ).all()
        return [FileRun(str(run), str(provider), str(last)) for run, provider, last in rows]

    def newest_chunks(self, run_id: str, limit: int, *, offset: int = 0) -> list[str]:
        """The operations of a run's last chunks, newest first."""

        with self._session_factory() as session:
            return [
                str(value)
                for value in session.scalars(
                    text(
                        "SELECT chunk_operation_id FROM bulk_write_runs WHERE run_id = :run "
                        "ORDER BY position DESC LIMIT :limit OFFSET :offset"
                    ),
                    {"run": run_id, "limit": int(limit), "offset": offset},
                )
            ]

    def step_count(self, run_id: str) -> int:
        """How many journal entries the files of this run have."""

        with self._session_factory() as session:
            return int(
                session.scalar(
                    text(
                        "SELECT count(*) FROM bulk_write_runs AS c JOIN file_transaction_events "
                        "AS e ON e.operation_id = c.chunk_operation_id WHERE c.run_id = :run"
                    ),
                    {"run": run_id},
                )
                or 0
            )

    def undo_step_count(self, undo_operation_id: str) -> int:
        """How many journal entries the Undos of a run have (by any one of them)."""

        with self._session_factory() as session:
            return int(
                session.scalar(
                    text(
                        "SELECT count(*) FROM bulk_write_runs AS c JOIN file_transaction_events "
                        "AS e ON e.parent_operation_id = c.chunk_operation_id "
                        "AND e.transaction_kind = 'file_undo' WHERE c.run_id = ("
                        "SELECT own.run_id FROM file_transaction_events AS undo "
                        "JOIN bulk_write_runs AS own "
                        "ON own.chunk_operation_id = undo.parent_operation_id "
                        "WHERE undo.operation_id = :undo LIMIT 1)"
                    ),
                    {"undo": undo_operation_id},
                )
                or 0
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
                    "SELECT run_id, position, chunk_operation_id, provider, file_count, created_at "
                    "FROM bulk_write_runs WHERE run_id = :run ORDER BY position"
                ),
                {"run": str(run_id).strip()},
            ).all()
        return [
            RunChunk(str(row[0]), int(row[1]), str(row[2]), str(row[3]), int(row[4]), str(row[5]))
            for row in rows
        ]

    def chunk_with_member(self, member_operation_id: str, committed_at: datetime) -> str | None:
        """0.9.9: the recorded chunk a file's write belongs to (None: none). A chunk that wrote
        one file has that file's own id; the others name their files in their batch's intent.
        A chunk is recorded right after it commits, so the ones recorded from ``committed_at``
        on are read first. The files of ``FILE_RUNS`` have their own ids, so none is looked at."""

        member = _hex32(member_operation_id, "member_operation_id")
        if self.run_of(member) is not None:
            return member
        at = committed_at.astimezone(UTC).isoformat()
        queries = (
            "SELECT chunk_operation_id FROM bulk_write_runs WHERE created_at >= :at "
            "AND provider NOT IN :files ORDER BY created_at, position",
            "SELECT chunk_operation_id FROM bulk_write_runs WHERE created_at < :at "
            "AND provider NOT IN :files ORDER BY created_at DESC, position DESC",
        )
        intent = text(
            "SELECT 1 FROM bulk_file_transaction_events AS b, "
            "json_each(b.payload_document, '$.member_operation_ids') AS member "
            "WHERE b.operation_id = :chunk AND b.event_index = 1 "
            "AND b.transaction_kind = 'bulk_file_apply' AND member.value = :member"
        )
        with self._session_factory() as session:
            for query in queries:
                chunks = text(query).bindparams(bindparam("files", expanding=True))
                for (chunk,) in session.execute(chunks, {"at": at, "files": FILE_RUNS}).all():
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
        """Count all of each run whose files are chunks of their own, even when Activity reads
        just its newest receipt."""

        with self._session_factory() as session:
            # First the marks, then the counts: what is written between the two is read next time.
            event = int(
                session.scalar(text("SELECT max(sequence) FROM file_transaction_events")) or 0
            )
            row = int(session.scalar(text("SELECT max(rowid) FROM bulk_write_runs")) or 0)
            with _COUNTED_LOCK:
                counted = _COUNTED.setdefault(session.get_bind(), _Counted())
                known = dict(counted.groups)
                since = {"event": counted.event, "row": counted.row}
            if event < since["event"] or row < since["row"]:  # not the database it was
                known = {}
            elif known and since != {"event": event, "row": row}:
                for run in session.scalars(_TOUCHED, since):
                    known.pop(str(run), None)
            for group in batched(sorted(runs - known.keys()), 500):
                for run, count, provider, undone, began, restored in session.execute(
                    _FILL_GROUPS, {"runs": group, "providers": list(FILE_RUNS)}
                ):
                    known[str(run)] = FillGroup(
                        int(count),
                        provider != FILL_HISTORY,
                        int(undone),
                        str(provider),
                        _moment(began),
                        _moment(restored),
                    )
            with _COUNTED_LOCK:
                counted.event, counted.row, counted.groups = event, row, known
        return {run: known[run] for run in runs & known.keys()}


__all__ = [
    "FILE_RUNS",
    "FILL_HISTORY",
    "FILL_RETAINED",
    "MOOD_FILL",
    "TEMPO_KEY_FILL",
    "BulkWriteRuns",
    "FileRun",
    "FillGroup",
    "RunChunk",
]
