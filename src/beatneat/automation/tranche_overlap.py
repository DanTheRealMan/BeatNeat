"""Tranches that name the same files, and the write that changed a frozen file (0.7.96,
part C).

Example: a cover follow-up job wrote rows of an earlier group after their review, and another
follow-up included rows of its own pilot again; the jobs skipped the changed files safely
(``source_changed_since_review``) but nobody was told beforehand, and the receipt did not say which
write had changed them.

- ``open_overlaps``: for ``library.tranche.preview``, the other jobs not finished (ready,
  running, paused or stopped at their gate) whose items name the same tracks (by inventory
  record, so a renamed file is the same track), with the overlapping paths and how many of them
  that job may still write. A warning: it never blocks a confirmation.
- ``changed_by``: for the freeze step, the journaled write whose result is a skipped file's
  current bytes (a committed tag or path write, a cover write or a truncated-frame repair, by
  the exact whole-file SHA-256 and size it left), and the tranche job that wrote it when one did.

Read-only SQL; both are bounded.

0.8.37 (part SC): a journal payload is compressed (0.8.31), so every lookup of an after-hash
decoded every committed write's payload: 3.0 s for each skipped file on production's copy, once
per file the freeze skipped. :class:`AfterHashes` reads the journals' after-hashes once (decoded
in worker processes by slices of the journal's sequence, as the Tools audits' journal loads are)
and answers every later lookup from memory while neither journal changed; the freeze keeps one
for its run. The answers are the ones the per-file read gave (the same rows, taken in the same
order: each journal in sequence order, the file journal first, then the repair receipts).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any, Final

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.parallel_work import ordered_map
from beatneat.application.worker_reads import (
    key_slices,
    read_connection,
    session_database,
    slice_count,
    slice_processes,
)
from beatneat.db.compressed_text import journal_document_sql

# Job statuses that can still write their items.
OPEN_STATUSES: Final = ("ready", "running", "paused", "gate_failed")
# Item states whose write is still to come.
_TO_WRITE: Final = frozenset({"pending", "recorded"})
_CHUNK: Final = 500
_PATHS_LISTED: Final = 20
_JOBS_LISTED: Final = 20


def open_overlaps(
    session: Session,
    items: Sequence[Mapping[str, Any]],
    *,
    exclude_tranche_id: str | None = None,
) -> list[dict[str, Any]]:
    """The open jobs naming tracks of ``items`` (normalized document items with
    ``inventory_record_id``), most overlapping first."""

    wanted = {
        int(item["inventory_record_id"]): str(item.get("current_path") or item.get("path"))
        for item in items
        if isinstance(item.get("inventory_record_id"), int)
    }
    if not wanted:
        return []
    jobs: dict[str, dict[str, Any]] = {}
    ids = sorted(wanted)
    for start in range(0, len(ids), _CHUNK):
        rows = session.execute(
            text(
                "SELECT j.tranche_id, j.name, j.status, j.created_at, i.inventory_record_id, "
                "i.state FROM tranche_job_items i JOIN tranche_jobs j "
                "ON j.tranche_id = i.tranche_id "
                "WHERE j.status IN :statuses AND i.inventory_record_id IN :ids"
            ).bindparams(bindparam("statuses", expanding=True), bindparam("ids", expanding=True)),
            {"statuses": list(OPEN_STATUSES), "ids": ids[start : start + _CHUNK]},
        ).all()
        for tranche_id, name, status, created_at, record_id, state in rows:
            if tranche_id == exclude_tranche_id:
                continue
            job = jobs.setdefault(
                str(tranche_id),
                {
                    "tranche_id": str(tranche_id),
                    "name": name,
                    "status": status,
                    "created_at": str(created_at),
                    "count": 0,
                    "to_write_count": 0,
                    "paths": [],
                },
            )
            job["count"] += 1
            job["to_write_count"] += int(state in _TO_WRITE)
            if len(job["paths"]) < _PATHS_LISTED:
                job["paths"].append(wanted[int(record_id)])
    ordered = sorted(jobs.values(), key=lambda job: (-job["count"], job["created_at"]))
    return ordered[:_JOBS_LISTED]


def overlap_warning(overlaps: Sequence[Mapping[str, Any]]) -> str | None:
    if not overlaps:
        return None
    total = sum(int(job["count"]) for job in overlaps)
    names = ", ".join(str(job.get("name") or job["tranche_id"]) for job in overlaps[:5])
    return (
        f"{total} tracks in this document also belong to {len(overlaps)} other unfinished "
        f"tranches ({names}). The first write updates the files. The later job skips files "
        f"that changed after review."
    )


# The committed writes whose after-hash a skipped file's bytes may be: (table, transaction kind,
# the payload's after-hash path, the kind a found write is reported as).
_AFTER_JOURNALS: Final = (
    ("file_transaction_events", "file_apply", "$.after.sha256_hex", "metadata"),
    ("artwork_transaction_events", "artwork_apply", "$.after.sha256", "artwork"),
)

# One committed write's after-hash as stored, its after size as stored, its operation and moment.
type _AfterRow = tuple[str, object, str, str]
# A slice of one journal: (its place in _AFTER_JOURNALS, the database, first and last sequence).
type _AfterSlice = tuple[int, str, int, int]
# A committed write as kept: (after size as stored, operation, moment, place in _AFTER_JOURNALS);
# tuples, not documents (production's journals keep about 200,000 such writes).
type _Kept = tuple[object, str, str, int]
type _Written = tuple[object, dict[str, str]]


def _after_sql(journal: int) -> str:
    """One journal's committed writes' after-hashes in a sequence range, in sequence order
    (``:kind``, ``:low``, ``:high``)."""

    table, _kind, sha_path, _label = _AFTER_JOURNALS[journal]
    # 0.8.x (unreleased; part Z): a journal payload is text or compressed (0091).
    payload_sql = journal_document_sql()
    return (
        f"SELECT operation_id, occurred_at, json_extract({payload_sql}, '{sha_path}'), "  # nosec B608 # fixed module literals
        f"json_extract({payload_sql}, '$.after.size_bytes') FROM {table} "
        "WHERE transaction_kind = :kind AND event_type = 'COMMITTED' "
        "AND sequence BETWEEN :low AND :high ORDER BY sequence"
    )


def _after_rows(rows: Iterable[Sequence[Any]]) -> list[_AfterRow]:
    """The rows whose after-hash is text (the only ones an ``IN`` of hashes could match)."""

    return [
        (sha, size, str(operation_id), str(occurred_at))
        for operation_id, occurred_at, sha, size in rows
        if isinstance(sha, str)
    ]


def _after_slice(task: _AfterSlice) -> list[_AfterRow]:
    """In a worker: one slice of a journal's committed writes' after-hashes, in sequence order."""

    journal, database, low, high = task
    with read_connection(database) as connection:
        return _after_rows(
            connection.execute(
                _after_sql(journal),
                {"kind": _AFTER_JOURNALS[journal][1], "low": low, "high": high},
            )
        )


class AfterHashes:
    """The committed writes' after-hashes of the file and cover journals (0.8.37, part SC).

    Read once, in worker processes by slices of each journal's sequence when the journals are
    large, and kept while neither journal's newest sequence moved (a tranche's freeze runs as the
    one writer, so its journals do not change while it runs). :meth:`rows` gives the writes that
    left a hash (as stored): each journal in sequence order, the file journal first, as the
    per-file read found them. One per caller (not shared between threads)."""

    def __init__(self) -> None:
        self._mark: tuple[int, int] | None = None
        self._by_sha: dict[str, list[_Kept]] = {}
        self.reads = 0

    def rows(self, sha: str) -> list[_Written]:
        """The writes whose after-hash is ``sha`` exactly: (after size as stored, document), as
        of the last :meth:`refresh`."""

        return [
            (
                size,
                {
                    "operation_id": operation_id,
                    "kind": _AFTER_JOURNALS[journal][3],
                    "occurred_at": occurred_at,
                },
            )
            for size, operation_id, occurred_at, journal in self._by_sha.get(sha, ())
        ]

    def refresh(self, session: Session) -> None:
        """Read the after-hashes unless neither journal grew since the last read (two index
        lookups: each journal's newest and oldest sequence, asked separately, since SQLite
        answers ``min`` and ``max`` together only with a walk of the table)."""

        ranges: list[tuple[int, int]] = []
        for table, _kind, _path, _label in _AFTER_JOURNALS:
            low = session.execute(
                text(f"SELECT min(sequence) FROM {table}")  # nosec B608 # fixed table names
            ).scalar()
            high = session.execute(
                text(f"SELECT max(sequence) FROM {table}")  # nosec B608 # fixed table names
            ).scalar()
            ranges.append((0, -1) if low is None or high is None else (int(low), int(high)))
        mark = (ranges[0][1], ranges[1][1])
        if mark == self._mark:
            return
        by_sha: dict[str, list[_Kept]] = {}
        for journal, rows in enumerate(self._read(session, ranges)):
            for sha, size, operation_id, occurred_at in rows:
                by_sha.setdefault(sha, []).append((size, operation_id, occurred_at, journal))
        self._by_sha = by_sha
        self._mark = mark
        self.reads += 1

    @staticmethod
    def _read(session: Session, ranges: Sequence[tuple[int, int]]) -> Iterator[list[_AfterRow]]:
        """Each journal's rows, the file journal first (one list per journal)."""

        database = session_database(session)
        processes = (
            1
            if database is None
            else slice_processes(sum(max(0, high - low + 1) for low, high in ranges))
        )
        if database is None or processes <= 1:
            for journal, (low, high) in enumerate(ranges):
                yield _after_rows(
                    session.execute(
                        text(_after_sql(journal)),
                        {"kind": _AFTER_JOURNALS[journal][1], "low": low, "high": high},
                    ).all()
                )
            return
        tasks: list[_AfterSlice] = [
            (journal, database, low, high)
            for journal, (first, last) in enumerate(ranges)
            for low, high in key_slices(first, last, slice_count(last - first + 1, processes))
        ]
        gathered: list[list[_AfterRow]] = [[] for _journal in _AFTER_JOURNALS]
        for task, found in zip(
            tasks,
            ordered_map(
                _after_slice,
                tasks,
                processes=processes,
                chunk_size=1,
                minimum_items=2,
                pause=pause_for_gui,
            ),
            strict=True,
        ):
            pause_for_gui()
            gathered[task[0]].extend(found)
        yield from gathered


def changed_by(
    session: Session,
    states: Iterable[tuple[int, str]],
    *,
    hashes: AfterHashes | None = None,
) -> dict[str, dict[str, Any]]:
    """For each (size, SHA-256) of a file's current bytes, the latest journaled write that left
    exactly those bytes: ``{sha256: {operation_id, kind, occurred_at, tranche?}}``.

    0.8.37 (part SC): the journals' writes come from ``hashes`` (:class:`AfterHashes`, read once
    and kept by the caller for its later lookups); without one they are read for this call."""

    wanted = {sha.lower(): int(size) for size, sha in states}
    if not wanted:
        return {}
    shas = sorted(wanted)
    found: dict[str, dict[str, Any]] = {}
    after = hashes if hashes is not None else AfterHashes()

    def note(sha: str, size: object, document: dict[str, Any]) -> None:
        if wanted.get(sha) != size:
            return
        current = found.get(sha)
        if current is None or str(document["occurred_at"]) >= str(current["occurred_at"]):
            found[sha] = document

    after.refresh(session)
    for sha in shas:
        for size, written in after.rows(sha):
            note(sha, size, written)
    for start in range(0, len(shas), _CHUNK):
        chunk = shas[start : start + _CHUNK]
        rows = session.execute(
            text(
                "SELECT operation_id, created_at, after_sha256, after_size "
                "FROM audio_repair_receipts WHERE after_sha256 IN :shas AND undone_at IS NULL "
                "AND state = 'done'"
            ).bindparams(bindparam("shas", expanding=True)),
            {"shas": chunk},
        ).all()
        for operation_id, created_at, sha, size in rows:
            note(
                str(sha).lower(),
                size,
                {
                    "operation_id": str(operation_id),
                    "kind": "repair",
                    "occurred_at": str(created_at),
                },
            )
    for document in found.values():
        tranche = _tranche_of(session, str(document["operation_id"]))
        if tranche is not None:
            document["tranche"] = tranche
    return found


def _tranche_of(session: Session, operation_id: str) -> dict[str, Any] | None:
    """The tranche job whose item records ``operation_id`` (its Full Auto write), if any."""

    row = session.execute(
        text(
            "SELECT j.tranche_id, j.name, i.item_index FROM tranche_job_items i "
            "JOIN tranche_jobs j ON j.tranche_id = i.tranche_id "
            "WHERE i.detail_document LIKE :pattern LIMIT 1"
        ),
        {"pattern": f"%{operation_id}%"},
    ).first()
    if row is None:
        return None
    return {"tranche_id": str(row[0]), "name": row[1], "index": int(row[2])}


def changed_message(change: Mapping[str, Any] | None) -> str:
    if not change:
        return "No journaled write left the file's current bytes (changed outside BeatNeat)."
    tranche = change.get("tranche")
    by = (
        f" by tranche job {tranche.get('name') or tranche['tranche_id']} (item {tranche['index']})"
        if isinstance(tranche, Mapping)
        else ""
    )
    return (
        f"Changed by the journaled {change['kind']} write {change['operation_id']} at "
        f"{change['occurred_at']}{by}."
    )


__all__ = [
    "OPEN_STATUSES",
    "changed_by",
    "changed_message",
    "open_overlaps",
    "overlap_warning",
]
