"""Cover facts per inventory record (0.8.14, migration ``0083_cover_facts``).

One row per inventory record: what its file's embedded picture is (``application/
cover_fact_reader``), with the size and modification time it was read from. The upsert stores it
only when the record's size and modification time are the ones it was read from (and clears
``stale_at``). Migration 0084: when the record's identity changes, the trigger keeps the row and
sets ``stale_at`` (cleared again if the identity comes back), so **a row is current exactly
while ``stale_at`` is NULL** and its ``facts_version`` is the reader's; every read of the table
says so (:data:`CURRENT_ROW_SQL`, :data:`CURRENT_FACTS_SQL`). Stale rows are counted apart
("changed since their cover facts were read"). Writes are short transactions: one upsert per
chunk of files, so a stopped read keeps what it stored.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.domain.cover_facts import FACTS_VERSION, CoverFacts

type FactSource = Literal["read", "scan"]
_CHUNK: Final = 500
# The join condition that makes a fact row current for its inventory row (``f`` the facts,
# ``r`` the inventory). Bound parameter: ``:facts_version``.
CURRENT_ROW_SQL: Final = (
    "f.inventory_record_id = r.id AND f.size_bytes = r.size_bytes "
    "AND f.modified_time_ns = r.modified_time_ns AND f.facts_version = :facts_version "
    "AND f.stale_at IS NULL"
)
# A fact row current on its own (no join): not stale, of the reader's version (``f`` the facts).
CURRENT_FACTS_SQL: Final = "f.stale_at IS NULL AND f.facts_version = :facts_version"


def utc_stamp(moment: datetime | None = None) -> str:
    """A fixed-width UTC ISO 8601 time (32 characters), as the table's check requires."""

    value = (moment or datetime.now(UTC)).astimezone(UTC)
    return value.isoformat(timespec="microseconds")


@dataclass(frozen=True, slots=True)
class FactEntry:
    """One record's facts to store and the file identity they were read from."""

    record_id: int
    size_bytes: int
    modified_time_ns: int
    facts: CoverFacts
    source: FactSource = "read"


@dataclass(frozen=True, slots=True)
class StoredFact:
    """One stored row."""

    record_id: int
    size_bytes: int
    modified_time_ns: int
    facts_version: int
    facts: CoverFacts
    source: str
    read_at: datetime
    # When its file changed since it was read (0084); None while current.
    stale_at: datetime | None = None

    def current_for(self, size_bytes: int, modified_time_ns: int) -> bool:
        return (
            self.stale_at is None
            and self.size_bytes == int(size_bytes)
            and self.modified_time_ns == int(modified_time_ns)
            and self.facts_version == FACTS_VERSION
        )


def _row_values(entry: FactEntry, stamp: str) -> Mapping[str, Any]:
    facts = entry.facts
    return {
        "record_id": int(entry.record_id),
        "size_bytes": int(entry.size_bytes),
        "modified_time_ns": int(entry.modified_time_ns),
        "facts_version": FACTS_VERSION,
        "status": facts.status,
        "width": facts.width,
        "height": facts.height,
        "byte_count": facts.byte_count,
        "mime_type": facts.mime_type,
        "sha256": facts.sha256,
        "fingerprint": facts.fingerprint,
        "source": entry.source,
        "read_at": stamp,
    }


_UPSERT: Final = (
    "INSERT INTO cover_facts (inventory_record_id, size_bytes, modified_time_ns, facts_version, "
    "status, width, height, byte_count, mime_type, sha256, fingerprint, source, read_at) "
    "VALUES (:record_id, :size_bytes, :modified_time_ns, :facts_version, :status, :width, "
    ":height, :byte_count, :mime_type, :sha256, :fingerprint, :source, :read_at) "
    "ON CONFLICT(inventory_record_id) DO UPDATE SET size_bytes = excluded.size_bytes, "
    "modified_time_ns = excluded.modified_time_ns, facts_version = excluded.facts_version, "
    "status = excluded.status, width = excluded.width, height = excluded.height, "
    "byte_count = excluded.byte_count, mime_type = excluded.mime_type, "
    "sha256 = excluded.sha256, fingerprint = excluded.fingerprint, source = excluded.source, "
    "read_at = excluded.read_at, stale_at = NULL"
)
# Stored only for a record the inventory still has with exactly this size and modification
# time (one retired, or changed since the facts were read, is skipped, never an error): together
# with the trigger, every stored row is current.
_UPSERT_EXISTING: Final = _UPSERT.replace(
    "VALUES (:record_id, :size_bytes, :modified_time_ns, :facts_version, :status, :width, "
    ":height, :byte_count, :mime_type, :sha256, :fingerprint, :source, :read_at) ",
    "SELECT :record_id, :size_bytes, :modified_time_ns, :facts_version, :status, :width, "
    ":height, :byte_count, :mime_type, :sha256, :fingerprint, :source, :read_at "
    "WHERE EXISTS (SELECT 1 FROM inventory_records WHERE id = :record_id "
    "AND size_bytes = :size_bytes AND modified_time_ns = :modified_time_ns) ",
)


_UPSERT_BY_PATH: Final = _UPSERT.replace(
    "VALUES (:record_id, :size_bytes, :modified_time_ns, :facts_version, :status, :width, "
    ":height, :byte_count, :mime_type, :sha256, :fingerprint, :source, :read_at) ",
    "SELECT r.id, :size_bytes, :modified_time_ns, :facts_version, :status, :width, "
    ":height, :byte_count, :mime_type, :sha256, :fingerprint, :source, :read_at "
    "FROM inventory_records AS r WHERE r.normalized_path = :normalized_path "
    "AND r.size_bytes = :size_bytes AND r.modified_time_ns = :modified_time_ns ",
)


def store_in_session(session: Session, entries: Sequence[FactEntry]) -> int:
    """Upsert ``entries`` in the caller's transaction; returns how many were stored (a record
    retired or changed since its facts were read is skipped)."""

    stored = 0
    stamp = utc_stamp()
    for entry in entries:
        result = session.execute(text(_UPSERT_EXISTING), _row_values(entry, stamp))
        stored += int(getattr(result, "rowcount", 0) or 0)
    return stored


# The stale mark's time, as migration 0084's trigger writes it (fixed-width UTC).
_NOW_SQL: Final = "strftime('%Y-%m-%dT%H:%M:%f', 'now') || '000+00:00'"
_CARRY: Final = (
    "UPDATE cover_facts SET inventory_record_id = :to_record, stale_at = CASE "
    "WHEN size_bytes = (SELECT size_bytes FROM inventory_records WHERE id = :to_record) "
    "AND modified_time_ns = (SELECT modified_time_ns FROM inventory_records WHERE id = :to_record) "  # nosec B608 # fixed text
    f"THEN NULL ELSE coalesce(stale_at, {_NOW_SQL}) END "
    "WHERE inventory_record_id = :from_record "
    "AND NOT EXISTS (SELECT 1 FROM cover_facts WHERE inventory_record_id = :to_record)"
)


def carry_in_session(session: Session, *, from_record_id: int, to_record_id: int) -> int:
    """0.8.15: a file's facts follow it to the record that holds it now (a committed
    write promoted a rescan's row of its target over the source's record). Moved only when the
    target has no facts of its own; stale unless the target record has the identity the facts
    were read from (a later identity change re-marks them through the trigger). Returns how
    many rows moved (0 or 1)."""

    if int(from_record_id) == int(to_record_id):
        return 0
    result = session.execute(
        text(_CARRY),  # nosec B608 # only the fixed time expression is interpolated
        {"from_record": int(from_record_id), "to_record": int(to_record_id)},
    )
    return int(getattr(result, "rowcount", 0) or 0)


def store_scanned_in_session(
    session: Session,
    *,
    normalized_path: str,
    size_bytes: int,
    modified_time_ns: int,
    facts: CoverFacts,
) -> int:
    """Upsert the facts a scan's inspection held for the inventory row of ``normalized_path``
    in the scan's own transaction (source ``scan``); 0 when the row is not there."""

    values = dict(
        _row_values(FactEntry(0, size_bytes, modified_time_ns, facts, "scan"), utc_stamp())
    )
    values.pop("record_id")
    values["normalized_path"] = normalized_path
    result = session.execute(text(_UPSERT_BY_PATH), values)
    return int(getattr(result, "rowcount", 0) or 0)


def _stored(row: Any) -> StoredFact:
    return StoredFact(
        record_id=int(row[0]),
        size_bytes=int(row[1]),
        modified_time_ns=int(row[2]),
        facts_version=int(row[3]),
        facts=CoverFacts(
            status=str(row[4]),  # type: ignore[arg-type]
            width=None if row[5] is None else int(row[5]),
            height=None if row[6] is None else int(row[6]),
            byte_count=None if row[7] is None else int(row[7]),
            mime_type=None if row[8] is None else str(row[8]),
            sha256=None if row[9] is None else str(row[9]),
            fingerprint=None if row[10] is None else str(row[10]),
        ),
        source=str(row[11]),
        read_at=datetime.fromisoformat(str(row[12])),
        stale_at=None if row[13] is None else datetime.fromisoformat(str(row[13])),
    )


class CoverFactsStore:
    """Read and write the cover facts."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def put_many(self, entries: Sequence[FactEntry]) -> int:
        """Store (replace) these rows in one short transaction; returns how many were stored."""

        if not entries:
            return 0
        with self._session_factory.begin() as session:
            return store_in_session(session, entries)

    def get_many(self, record_ids: Iterable[int]) -> dict[int, StoredFact]:
        """The stored rows of these records, current or not."""

        wanted = sorted({int(value) for value in record_ids})
        found: dict[int, StoredFact] = {}
        with self._session_factory() as session:
            for start in range(0, len(wanted), _CHUNK):
                chunk = wanted[start : start + _CHUNK]
                parameters = {f"k{index}": value for index, value in enumerate(chunk)}
                placeholders = ", ".join(f":k{index}" for index in range(len(chunk)))
                rows = session.execute(
                    text(
                        "SELECT inventory_record_id, size_bytes, modified_time_ns, facts_version, "
                        "status, width, height, byte_count, mime_type, sha256, fingerprint, "
                        "source, read_at, stale_at FROM cover_facts "
                        f"WHERE inventory_record_id IN ({placeholders})"  # nosec B608 # bound
                    ),
                    parameters,
                )
                for row in rows:
                    stored = _stored(row)
                    found[stored.record_id] = stored
        return found

    def counts(self) -> dict[str, int]:
        """Rows by status and by source, and the total, of the current rows; ``stale``: the
        rows whose file changed since they were read (0084), counted apart."""

        found: dict[str, int] = {"rows": 0, "stale": 0}
        with self._session_factory() as session:
            for status, source, stale, count in session.execute(
                text(
                    "SELECT status, source, stale_at IS NOT NULL, count(*) FROM cover_facts "
                    "GROUP BY status, source, stale_at IS NOT NULL"
                )
            ):
                if stale:
                    found["stale"] += int(count)
                    continue
                found["rows"] += int(count)
                found[f"status.{status}"] = found.get(f"status.{status}", 0) + int(count)
                found[f"source.{source}"] = found.get(f"source.{source}", 0) + int(count)
        return found


__all__ = [
    "CURRENT_FACTS_SQL",
    "CURRENT_ROW_SQL",
    "CoverFactsStore",
    "FactEntry",
    "FactSource",
    "StoredFact",
    "carry_in_session",
    "store_in_session",
    "store_scanned_in_session",
    "utc_stamp",
]
