"""Convert an existing database to lossless compressed storage (0.8.x, unreleased; part Z).

``db/compressed_text`` stores the large documents compressed and each fingerprint once from the
moment ``database_compression`` is on; the rows written before stay plain text and read the same
way. This service converts them, in two operations:

* :meth:`DatabaseCompressionService.preview` (``maintenance.database.compress.preview``),
  read-only: per table the rows, a sample's stored size and compression ratio, the expected
  saving and an estimate of the time, and the database file's size;
* :meth:`DatabaseCompressionService.execute` (``maintenance.database.compress.execute``): the
  conversion, table by table in chunks of rows, each chunk its own short write transaction.

**A chunk.** Its rows are read, each long text value is compressed and decoded back in memory
and compared with the original (a mismatch stops the run before anything is written), then
written with a compare-and-swap UPDATE (the row must still hold exactly the text read, so a
concurrent write is never overwritten: that row is skipped and counted) and read back and
decoded once more inside the transaction; only when every written row reads back byte for byte
as the original does the chunk commit. The journals' and snapshots' append-only guards
(migration 0091) also refuse any UPDATE whose decoded text differs. The fingerprints are stored
once the same way: a file's own copy is cleared only where its current fingerprint row holds
exactly the same text, and its fingerprint is read back through that row before the commit.

**Stoppable and resumable.** Pause, Stop and a drain end the run between two chunks; each chunk
is complete or not written. A converted row is stored compressed (or shared), so a resumed or
repeated run skips it: the conversion is idempotent and a resume simply runs again.

**Never a change of meaning.** No value is changed, only how it is stored: every reader returns
the same text, receipts, exports, "Copy as text", the journal and the MCP results stay
byte-identical. The rows' change generations move once per chunk (the Albums view and the
Duplicates comparison read their data again), as after any write.

**Afterwards.** The file keeps its size: the space freed is reused by later writes until a
compaction makes it smaller. 0.8.36 (part LM): ``maintenance.database.compact`` with
``at_next_start`` schedules it for the next start (``application/database_compaction``: the copy
is written while nothing writes, checked and swapped in). The sequence the user guide documents:
back up, compress, schedule the compaction, restart.
"""

from __future__ import annotations

import hashlib
import json
import random
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.db.compressed_text import (
    THRESHOLD_BYTES,
    compression_enabled,
    decode,
    encode,
    inventory_fingerprint_sql,
    is_compressed,
)
from beatneat.db.engine import SessionFactory

type TargetKind = Literal["shared_fingerprints", "inline", "journal"]

DEFAULT_CHUNK_ROWS: Final = 500
MIN_CHUNK_ROWS: Final = 50
MAX_CHUNK_ROWS: Final = 5_000
# A chunk also stops at this much text, so one write transaction stays short.
CHUNK_TEXT_BYTES: Final = 8 * 1024 * 1024
DEFAULT_SAMPLE_ROWS: Final = 2_000
# The sample is read in short runs of consecutive rows from random starting points: rows written
# together (one research run, one apply) resemble each other, so many short runs estimate better
# than a few long ones (Z3, five seeds: the research results' stored size within -14 % to +1 % with
# runs of 5, -17 % to +33 % with runs of 20).
SAMPLE_ROWS_PER_PROBE: Final = 5
# The preview's time estimate: the conversion's rates measured on a copy of a 21 GB library's
# database on a spinning disk (Z3: 5.7 million rows in 49 minutes), per examined row: a plain
# column (0.18 ms), and a journal row (1.3 ms: its guards, CHECK and indexes see every UPDATE). A
# solid-state disk is faster.
ESTIMATE_SECONDS_PER_ROW: Final = 0.00018
ESTIMATE_SECONDS_PER_JOURNAL_ROW: Final = 0.0013


class DatabaseCompressionError(RuntimeError):
    """The conversion could not be proven lossless; nothing of the failing chunk was written."""


@dataclass(frozen=True, slots=True)
class CompressionTarget:
    """One stored column the conversion handles."""

    name: str
    table: str
    column: str
    key: str
    kind: TargetKind
    label: str


TARGETS: Final[tuple[CompressionTarget, ...]] = (
    CompressionTarget(
        "inventory_fingerprints_once",
        "inventory_records",
        "fingerprint",
        "id",
        "shared_fingerprints",
        "Fingerprints stored once",
    ),
    CompressionTarget(
        "inventory_fingerprints",
        "inventory_records",
        "fingerprint",
        "id",
        "inline",
        "Other file fingerprints",
    ),
    CompressionTarget(
        "fingerprints",
        "fingerprints",
        "fingerprint_payload",
        "id",
        "inline",
        "Fingerprints",
    ),
    CompressionTarget(
        "provider_cache_entries",
        "provider_cache_entries",
        "payload",
        "id",
        "inline",
        "Provider cache",
    ),
    CompressionTarget(
        "provider_results",
        "provider_results",
        "payload",
        "rowid",
        "inline",
        "Research results",
    ),
    CompressionTarget(
        "review_execution_snapshots",
        "review_execution_snapshots",
        "manifest_document",
        "rowid",
        "inline",
        "Approved changes",
    ),
    CompressionTarget(
        "artwork_execution_snapshots",
        "artwork_execution_snapshots",
        "snapshot_document",
        "rowid",
        "inline",
        "Approved covers",
    ),
    CompressionTarget(
        "artwork_transaction_events",
        "artwork_transaction_events",
        "payload_document",
        "sequence",
        "journal",
        "Cover change history",
    ),
    CompressionTarget(
        "file_transaction_events",
        "file_transaction_events",
        "payload_document",
        "sequence",
        "journal",
        "File change history",
    ),
)
TARGET_NAMES: Final = tuple(target.name for target in TARGETS)

# The journals' lookup columns, each the json_extract of the payload it copies (migration
# 0091): an UPDATE computes them from the row's own text, so they are exactly SQLite's values.
_JOURNAL_LOOKUPS: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "file_transaction_events": (
        (
            "manifest_decision_id",
            "json_extract(json_extract(payload_document, '$.manifest_document'), '$.decision_id')",
        ),
        ("before_size_bytes", "json_extract(payload_document, '$.before.size_bytes')"),
        ("before_sha256", "json_extract(payload_document, '$.before.sha256_hex')"),
    ),
    "artwork_transaction_events": (
        ("review_decision_id", "json_extract(payload_document, '$.review_decision_id')"),
        ("before_size_bytes", "json_extract(payload_document, '$.before.size_bytes')"),
        ("before_sha256", "json_extract(payload_document, '$.before.sha256')"),
    ),
}


@dataclass(slots=True)
class TableEstimate:
    """The preview of one target: measured on a sample of its rows."""

    target: CompressionTarget
    rows: int
    sampled: int
    already_converted_share: float
    convertible_share: float
    stored_bytes: int
    expected_bytes: int

    @property
    def expected_saving(self) -> int:
        return max(0, self.stored_bytes - self.expected_bytes)

    def document(self) -> dict[str, Any]:
        return {
            "name": self.target.name,
            "table": self.target.table,
            "column": self.target.column,
            "label": self.target.label,
            "rows": self.rows,
            "sampled_rows": self.sampled,
            "already_converted_share": round(self.already_converted_share, 4),
            "convertible_share": round(self.convertible_share, 4),
            "stored_bytes": self.stored_bytes,
            "expected_bytes": self.expected_bytes,
            "expected_saving_bytes": self.expected_saving,
        }


@dataclass(frozen=True, slots=True)
class CompressionPreview:
    """What a conversion would do, measured read-only."""

    estimates: tuple[TableEstimate, ...]
    file_bytes: int
    wal_bytes: int
    page_size: int
    page_count: int
    freelist_count: int
    compression_on: bool
    estimated_seconds: float

    @property
    def expected_saving(self) -> int:
        return sum(estimate.expected_saving for estimate in self.estimates)

    @property
    def expected_file_bytes(self) -> int:
        used = (self.page_count - self.freelist_count) * self.page_size
        return max(self.page_size, used - self.expected_saving)

    def document(self) -> dict[str, Any]:
        return {
            "tables": [estimate.document() for estimate in self.estimates],
            "database": {
                "file_bytes": self.file_bytes,
                "wal_bytes": self.wal_bytes,
                "page_size": self.page_size,
                "page_count": self.page_count,
                "freelist_count": self.freelist_count,
                "used_bytes": (self.page_count - self.freelist_count) * self.page_size,
            },
            "expected_saving_bytes": self.expected_saving,
            "expected_file_bytes_after_compact": self.expected_file_bytes,
            "estimated_seconds": round(self.estimated_seconds, 1),
            "rows": sum(estimate.rows for estimate in self.estimates),
            "database_compression": "on" if self.compression_on else "off",
            "effect": (
                "Stores the large documents compressed and each fingerprint once, in "
                "short verified chunks. Every value reads back exactly as before. "
                "Schedule database compaction at the next start to make the file smaller."
            ),
        }


@dataclass(slots=True)
class TableResult:
    """What the conversion did in one target."""

    target: CompressionTarget
    rows_examined: int = 0
    rows_converted: int = 0
    rows_kept: int = 0
    rows_changed: int = 0
    bytes_before: int = 0
    bytes_after: int = 0

    def document(self) -> dict[str, Any]:
        return {
            "name": self.target.name,
            "table": self.target.table,
            "column": self.target.column,
            "label": self.target.label,
            "rows_examined": self.rows_examined,
            "rows_converted": self.rows_converted,
            "rows_kept": self.rows_kept,
            "rows_changed_meanwhile": self.rows_changed,
            "bytes_before": self.bytes_before,
            "bytes_after": self.bytes_after,
            "bytes_saved": self.bytes_before - self.bytes_after,
        }


@dataclass(slots=True)
class CompressionResult:
    """What one conversion run did."""

    results: list[TableResult] = field(default_factory=list)
    chunks: int = 0
    stopped: bool = False
    seconds: float = 0.0

    def document(self) -> dict[str, Any]:
        saved = sum(result.bytes_before - result.bytes_after for result in self.results)
        return {
            "tables": [result.document() for result in self.results],
            "rows_converted": sum(result.rows_converted for result in self.results),
            "bytes_saved": saved,
            "chunks": self.chunks,
            "seconds": round(self.seconds, 1),
            "cancelled": self.stopped,
            "status": "stopped" if self.stopped else "completed",
            "verified": "Every converted value was decoded and compared with the original "
            "before and after it was written.",
            "next_step": (
                "Continue to convert what is left (the converted rows are skipped)."
                if self.stopped
                else (
                    "Later writes reuse the freed space. Schedule database compaction at "
                    "the next start to make the file smaller while this is the only "
                    "process with the database open."
                )
            ),
        }


def _targets(names: Sequence[str] | None) -> tuple[CompressionTarget, ...]:
    if names is None:
        return TARGETS
    unknown = sorted(set(names) - set(TARGET_NAMES))
    if unknown:
        raise ValueError(
            f"Unknown table(s) to compress: {', '.join(unknown)}; choose from "
            f"{', '.join(TARGET_NAMES)}."
        )
    return tuple(target for target in TARGETS if target.name in set(names))


def _utf8_size(value: str) -> int:
    return len(value.encode("utf-8"))


def _stored_size(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, str):
        return _utf8_size(value)
    if isinstance(value, bytes | bytearray | memoryview):
        return len(value)
    return len(str(value).encode("utf-8"))


class DatabaseCompressionService:
    """Preview and execute the conversion (see the module)."""

    def __init__(self, session_factory: SessionFactory, *, database_path: Path | None) -> None:
        self._session_factory = session_factory
        self._database_path = database_path

    # ---- preview --------------------------------------------------------------------------

    def preview(
        self,
        *,
        tables: Sequence[str] | None = None,
        sample_rows: int = DEFAULT_SAMPLE_ROWS,
        seed: int | None = None,
    ) -> CompressionPreview:
        """Measure, read-only, what a conversion would store and save (sampled)."""

        if not 20 <= sample_rows <= 5_000:
            raise ValueError("The sample size must be between 20 and 5,000 rows.")
        chooser = random.Random(seed)  # nosec B311 # sampling for an estimate, not security
        estimates: list[TableEstimate] = []
        seconds = 0.0
        with self._session_factory() as session:
            for target in _targets(tables):
                estimate, _convertible_bytes = self._estimate(session, target, sample_rows, chooser)
                estimates.append(estimate)
                seconds += estimate.rows * (
                    ESTIMATE_SECONDS_PER_JOURNAL_ROW
                    if target.kind == "journal"
                    else ESTIMATE_SECONDS_PER_ROW
                )
            facts = _file_facts(session)
        file_bytes = wal_bytes = 0
        if self._database_path is not None:
            file_bytes = _size(self._database_path)
            wal_bytes = _size(self._database_path.with_name(self._database_path.name + "-wal"))
        return CompressionPreview(
            estimates=tuple(estimates),
            file_bytes=file_bytes,
            wal_bytes=wal_bytes,
            page_size=facts[0],
            page_count=facts[1],
            freelist_count=facts[2],
            compression_on=compression_enabled(),
            estimated_seconds=seconds,
        )

    def _estimate(
        self,
        session: Session,
        target: CompressionTarget,
        sample_rows: int,
        chooser: random.Random,
    ) -> tuple[TableEstimate, int]:
        table, column, key = target.table, target.column, target.key
        low, high, rows = session.execute(
            text(f"SELECT min({key}), max({key}), count(*) FROM {table}")  # nosec B608 # fixed targets
        ).one()
        rows = int(rows or 0)
        sample: list[tuple[object, object, object]] = []
        if rows and low is not None and high is not None:
            per_probe = SAMPLE_ROWS_PER_PROBE
            probes = max(1, sample_rows // per_probe)
            if target.kind == "shared_fingerprints":
                statement = text(
                    "SELECT i.fingerprint, i.fingerprint_shared, f.fingerprint_payload, i.id "
                    "FROM inventory_records AS i LEFT JOIN fingerprints AS f "
                    "ON f.id = i.current_fingerprint_id WHERE i.id >= :start "
                    "ORDER BY i.id LIMIT :limit"
                )
            elif target.kind == "journal":
                statement = text(
                    f"SELECT payload_document, payload_compressed, NULL, {key} FROM {table} "  # nosec B608 # fixed targets
                    f"WHERE {key} >= :start ORDER BY {key} LIMIT :limit"
                )
            elif table == "inventory_records":
                # A file's own fingerprint that the shared target stores once is not counted
                # again here: the row reads as shared (its current fingerprint row holds it).
                statement = text(
                    "SELECT i.fingerprint, f.fingerprint_payload, i.fingerprint_shared, i.id "
                    "FROM inventory_records AS i LEFT JOIN fingerprints AS f "
                    "ON f.id = i.current_fingerprint_id WHERE i.id >= :start "
                    "ORDER BY i.id LIMIT :limit"
                )
            else:
                statement = text(
                    f"SELECT {column}, NULL, 0, {key} FROM {table} "  # nosec B608 # fixed targets
                    f"WHERE {key} >= :start ORDER BY {key} LIMIT :limit"
                )
            # A run counts only when a row holds the drawn key itself: every row is then equally
            # likely to be sampled however the keys are spread (rows right after a gap left by
            # removed rows would otherwise be drawn more often).
            accepted = attempts = 0
            fallback: list[tuple[object, object, object]] = []
            while accepted < probes and attempts < probes * 8:
                attempts += 1
                start = chooser.randint(int(low), int(high))
                found = [
                    tuple(row)
                    for row in session.execute(statement, {"start": start, "limit": per_probe})
                ]
                if found and int(found[0][3]) == start:
                    accepted += 1
                    sample.extend((row[0], row[1], row[2]) for row in found)
                elif len(fallback) < sample_rows:
                    fallback.extend((row[0], row[1], row[2]) for row in found)
            if not sample:
                sample = fallback
        stored = expected = converted = convertible = 0
        convertible_text = 0
        for row in sample:
            if target.kind == "shared_fingerprints":
                own, shared, payload = row
                size = _stored_size(own)
                stored += size
                if shared:
                    converted += 1
                    continue
                if (
                    isinstance(own, str | bytes)
                    and isinstance(payload, str | bytes)
                    and decode(own) == decode(payload)
                ):
                    convertible += 1
                    continue
                expected += size
                continue
            if target.kind == "journal":
                plain, packed, _unused = row
                if packed is not None:
                    converted += 1
                    stored += _stored_size(packed)
                    expected += _stored_size(packed)
                    continue
                value = plain
            else:
                value, payload_value, shared_flag = row
                if target.table == "inventory_records" and (
                    shared_flag
                    or (
                        isinstance(value, str | bytes)
                        and isinstance(payload_value, str | bytes)
                        and decode(value) == decode(payload_value)
                    )
                ):
                    continue
            size = _stored_size(value)
            stored += size
            if not isinstance(value, str):
                converted += 1 if is_compressed(value) else 0
                expected += size
                continue
            packed_value = encode(value, enabled=True)
            if isinstance(packed_value, bytes):
                convertible += 1
                convertible_text += size
                expected += len(packed_value)
            else:
                expected += size
        sampled = len(sample)
        factor = rows / sampled if sampled else 0.0
        estimate = TableEstimate(
            target=target,
            rows=rows,
            sampled=sampled,
            already_converted_share=converted / sampled if sampled else 0.0,
            convertible_share=convertible / sampled if sampled else 0.0,
            stored_bytes=round(stored * factor),
            expected_bytes=round(expected * factor),
        )
        return estimate, round(convertible_text * factor)

    # ---- execute --------------------------------------------------------------------------

    def execute(
        self,
        *,
        tables: Sequence[str] | None = None,
        chunk_rows: int = DEFAULT_CHUNK_ROWS,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> CompressionResult:
        """Convert the rows still stored plain (see the module); stops between two chunks."""

        if not MIN_CHUNK_ROWS <= chunk_rows <= MAX_CHUNK_ROWS:
            raise ValueError(
                f"The chunk size must be between {MIN_CHUNK_ROWS} and {MAX_CHUNK_ROWS} rows."
            )
        if not compression_enabled():
            raise DatabaseCompressionError(
                "Database compression is off in Settings, so nothing is "
                "converted. Turn it on to make the database smaller."
            )
        chosen = _targets(tables)
        started = time.monotonic()
        with self._session_factory() as session:
            totals = {
                target.name: int(
                    session.execute(
                        text(f"SELECT count(*) FROM {target.table}")  # nosec B608 # fixed targets
                    ).scalar_one()
                )
                for target in chosen
            }
        scope = sum(totals.values())
        done = 0
        outcome = CompressionResult()
        for target in chosen:
            result = TableResult(target)
            outcome.results.append(result)
            cursor: int = -(2**63)
            while True:
                if is_cancelled is not None and is_cancelled():
                    outcome.stopped = True
                    break
                if progress is not None:
                    progress(done, scope, target.label)
                examined, last = self._chunk(target, cursor, chunk_rows, result)
                if examined == 0 or last is None:
                    break
                outcome.chunks += 1
                done += examined
                cursor = last
            if outcome.stopped:
                break
        if progress is not None:
            progress(scope if not outcome.stopped else done, scope, "Done")
        outcome.seconds = time.monotonic() - started
        return outcome

    def _chunk(
        self, target: CompressionTarget, cursor: int, limit: int, result: TableResult
    ) -> tuple[int, int | None]:
        if target.kind == "shared_fingerprints":
            return self._share_fingerprints(cursor, limit, result)
        if target.kind == "journal":
            return self._compress_journal(target, cursor, limit, result)
        return self._compress_inline(target, cursor, limit, result)

    # A chunk reads its rows (a read that ends before the first write, so the write transaction
    # starts fresh and waits its turn for SQLite's lock), prepares and verifies them in memory,
    # then writes and reads back in one transaction, which commits only when every row verified.

    def _compress_inline(
        self, target: CompressionTarget, cursor: int, limit: int, result: TableResult
    ) -> tuple[int, int | None]:
        table, column, key = target.table, target.column, target.key
        shared_filter = " AND fingerprint_shared = 0" if table == "inventory_records" else ""
        with self._session_factory.begin() as session:
            rows = session.execute(
                text(
                    f"SELECT {key}, {column} FROM {table} WHERE {key} > :cursor "  # nosec B608 # fixed targets
                    f"AND typeof({column}) = 'text'{shared_filter} ORDER BY {key} LIMIT :limit"
                ),
                {"cursor": cursor, "limit": limit},
            ).all()
            if not rows:
                return 0, None
            prepared, last = _prepare(rows)
            result.rows_examined += len(prepared)
            written: dict[int, tuple[str, bytes]] = {}
            for row_key, original, packed in prepared:
                if packed is None:
                    result.rows_kept += 1
                    continue
                changed = (
                    session.connection()
                    .execute(
                        text(
                            f"UPDATE {table} SET {column} = :packed "  # nosec B608 # fixed targets
                            f"WHERE {key} = :key AND {column} = :original"
                        ),
                        {"packed": packed, "key": row_key, "original": original},
                    )
                    .rowcount
                )
                if changed == 1:
                    written[row_key] = (original, packed)
                else:
                    result.rows_changed += 1
            self._read_back(session, table, column, key, written)
            result.rows_converted += len(written)
            result.bytes_before += sum(_utf8_size(value) for value, _packed in written.values())
            result.bytes_after += sum(len(packed) for _value, packed in written.values())
            return len(prepared), last

    def _compress_journal(
        self, target: CompressionTarget, cursor: int, limit: int, result: TableResult
    ) -> tuple[int, int | None]:
        table = target.table
        assignments = ", ".join(
            f"{column} = {expression}" for column, expression in _JOURNAL_LOOKUPS[table]
        )
        with self._session_factory.begin() as session:
            rows = session.execute(
                text(
                    f"SELECT sequence, payload_document FROM {table} WHERE sequence > :cursor "  # nosec B608 # fixed targets
                    "AND payload_document IS NOT NULL ORDER BY sequence LIMIT :limit"
                ),
                {"cursor": cursor, "limit": limit},
            ).all()
            if not rows:
                return 0, None
            prepared, last = _prepare(rows)
            result.rows_examined += len(prepared)
            written: dict[int, tuple[str, bytes]] = {}
            for sequence, original, packed in prepared:
                if packed is None:
                    result.rows_kept += 1
                    continue
                # SET expressions read the row as it was, so the lookup columns are computed
                # from the very text being moved.
                changed = (
                    session.connection()
                    .execute(
                        text(
                            f"UPDATE {table} SET payload_compressed = :packed, {assignments}, "  # nosec B608 # fixed targets
                            "payload_document = NULL "
                            "WHERE sequence = :key AND payload_document = :original"
                        ),
                        {"packed": packed, "key": sequence, "original": original},
                    )
                    .rowcount
                )
                if changed == 1:
                    written[sequence] = (original, packed)
                else:
                    result.rows_changed += 1
            self._read_back(session, table, "payload_compressed", "sequence", written)
            result.rows_converted += len(written)
            result.bytes_before += sum(_utf8_size(value) for value, _packed in written.values())
            result.bytes_after += sum(len(packed) for _value, packed in written.values())
            return len(prepared), last

    def _share_fingerprints(
        self, cursor: int, limit: int, result: TableResult
    ) -> tuple[int, int | None]:
        with self._session_factory.begin() as session:
            rows = session.execute(
                text(
                    "SELECT i.id, i.fingerprint, i.current_fingerprint_id, f.fingerprint_payload "
                    "FROM inventory_records AS i LEFT JOIN fingerprints AS f "
                    "ON f.id = i.current_fingerprint_id WHERE i.id > :cursor "
                    "ORDER BY i.id LIMIT :limit"
                ),
                {"cursor": cursor, "limit": limit},
            ).all()
            if not rows:
                return 0, None
            result.rows_examined += len(rows)
            shared: dict[int, tuple[str, int]] = {}
            for record_id, own, fingerprint_id, payload in rows:
                if own is None or fingerprint_id is None or payload is None:
                    continue
                own_text = decode(own)
                if own_text != decode(payload):
                    result.rows_kept += 1
                    continue
                changed = (
                    session.connection()
                    .execute(
                        text(
                            "UPDATE inventory_records SET fingerprint = NULL, "
                            "fingerprint_shared = 1 "
                            "WHERE id = :id AND fingerprint_shared = 0 AND fingerprint = :own "
                            "AND current_fingerprint_id = :fingerprint_id"
                        ),
                        {"id": record_id, "own": own, "fingerprint_id": fingerprint_id},
                    )
                    .rowcount
                )
                if changed == 1:
                    shared[int(record_id)] = (own_text, _stored_size(own))
                else:
                    result.rows_changed += 1
            if shared:
                found = {
                    int(record_id): value
                    for record_id, value in session.execute(
                        text(
                            f"SELECT id, {inventory_fingerprint_sql()} FROM inventory_records "  # nosec B608 # fixed SQL
                            f"WHERE id IN ({', '.join(str(key) for key in shared)})"
                        )
                    )
                }
                for record_id, (original, _size_before) in shared.items():
                    if found.get(record_id) != original:
                        raise DatabaseCompressionError(
                            "A file's fingerprint did not read back unchanged through its "
                            "fingerprint row; nothing of this chunk was written."
                        )
            result.rows_converted += len(shared)
            result.bytes_before += sum(size for _value, size in shared.values())
            return len(rows), int(rows[-1][0])

    @staticmethod
    def _read_back(
        session: Session,
        table: str,
        column: str,
        key: str,
        written: dict[int, tuple[str, bytes]],
    ) -> None:
        """Every written row decodes to its original text, or the chunk rolls back."""

        if not written:
            return
        found: dict[int, object] = {
            int(row[0]): row[1]
            for row in session.execute(
                text(
                    f"SELECT {key}, {column} FROM {table} "  # nosec B608 # fixed targets
                    f"WHERE {key} IN ({', '.join(str(int(item)) for item in written)})"
                )
            )
        }
        for row_key, (original, packed) in written.items():
            stored = found.get(row_key)
            if not isinstance(stored, bytes) or stored != packed or decode(stored) != original:
                raise DatabaseCompressionError(
                    f"A converted value of {table} did not read back byte for byte; nothing of "
                    "this chunk was written."
                )


def _prepare(
    rows: Sequence[Any],
) -> tuple[list[tuple[int, str, bytes | None]], int]:
    """Each row's compressed form, verified in memory, up to the chunk's text budget."""

    prepared: list[tuple[int, str, bytes | None]] = []
    budget = 0
    last = int(rows[-1][0])
    for row_key, value in rows:
        original = str(value)
        size = _utf8_size(original)
        if prepared and budget + size > CHUNK_TEXT_BYTES:
            last = int(prepared[-1][0])
            break
        budget += size
        packed = encode(original, enabled=True) if size > THRESHOLD_BYTES else original
        if isinstance(packed, bytes):
            if decode(packed) != original:
                raise DatabaseCompressionError(
                    "A value did not decompress to its original text in memory; nothing of this "
                    "chunk was written."
                )
            prepared.append((int(row_key), original, packed))
        else:
            prepared.append((int(row_key), original, None))
    return prepared, last


def _file_facts(session: Session) -> tuple[int, int, int]:
    connection = session.connection()
    return (
        int(connection.exec_driver_sql("PRAGMA page_size").scalar_one()),
        int(connection.exec_driver_sql("PRAGMA page_count").scalar_one()),
        int(connection.exec_driver_sql("PRAGMA freelist_count").scalar_one()),
    )


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def preview_scope_digest(tables: Iterable[str] | None, chunk_rows: int) -> str:
    """The confirmation of a conversion's scope (the tables and chunk size it was shown)."""

    scope = {"tables": sorted(tables) if tables is not None else list(TARGET_NAMES)}
    scope["chunk_rows"] = [str(chunk_rows)]
    return hashlib.sha256(json.dumps(scope, sort_keys=True).encode("utf-8")).hexdigest()


__all__ = [
    "DEFAULT_CHUNK_ROWS",
    "DEFAULT_SAMPLE_ROWS",
    "MAX_CHUNK_ROWS",
    "MIN_CHUNK_ROWS",
    "TARGETS",
    "TARGET_NAMES",
    "CompressionPreview",
    "CompressionResult",
    "CompressionTarget",
    "DatabaseCompressionError",
    "DatabaseCompressionService",
    "TableEstimate",
    "TableResult",
    "preview_scope_digest",
]
