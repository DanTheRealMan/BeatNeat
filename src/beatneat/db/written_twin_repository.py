"""Read-only lookups of committed media writes by the exact bytes they started from (0.7.36).

A "byte event" is one committed change of a file's bytes that BeatNeat recorded with the exact
whole-file identity before and after it: a metadata (tag/path) write (``file_transaction_events``
``file_apply`` ``COMMITTED``), an artwork write (``artwork_transaction_events`` ``artwork_apply``
``COMMITTED``) or a truncated-final-frame repair (``audio_repair_receipts``). An event that was
undone (any Undo that did not fail before changing the file) or that left the bytes unchanged is
never returned. Every byte-event query uses the literal kinds and the source columns the partial
indexes ``ix_file_event_committed_apply_before`` and ``ix_artwork_event_committed_apply_before``
(migration 0091) hold; ``research_summaries`` (0.7.39) reads one file's research runs through
``ix_identification_runs_inventory``.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from beatneat.db.compressed_text import journal_document_sql

ByteEventKind = Literal["metadata", "artwork", "repair"]

# An Undo whose latest event is one of these failed before changing the file (the Apply stands).
_FAILED_UNDO_EVENTS = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})

# The source facts of a committed Apply in its indexed columns (migration 0091:
# ``ix_file_event_committed_apply_before``, ``ix_artwork_event_committed_apply_before``).
# 0.8.36 (part JX, migration 0096): every event has them, so they are the only lookup; the JSON
# expression indexes of 0056 held NULL for every compressed payload and were dropped. Each journal
# is read through its index by name (INDEXED BY): with production's statistics SQLite chose the
# event-type index and read every committed artwork event (130 ms a lookup).
_FILE_APPLY_SOURCE = "file_transaction_events INDEXED BY ix_file_event_committed_apply_before"
_ARTWORK_APPLY_SOURCE = (
    "artwork_transaction_events INDEXED BY ix_artwork_event_committed_apply_before"
)
_FILE_APPLY_SOURCE_COLUMNS = (
    "transaction_kind = 'file_apply' AND event_type = 'COMMITTED' AND before_size_bytes = :size"
)
_ARTWORK_APPLY_SOURCE_COLUMNS = (
    "transaction_kind = 'artwork_apply' AND event_type = 'COMMITTED' AND before_size_bytes = :size"
)
_DOCUMENT = journal_document_sql()


@dataclass(frozen=True, slots=True)
class ByteState:
    """One exact whole-file identity: size and lowercase SHA-256, the path it had and (0.9.9)
    its modification time, when the journal has it."""

    size_bytes: int
    sha256: str
    path: str
    modified_time_ns: int | None = field(default=None, compare=False)

    @property
    def key(self) -> tuple[int, str]:
        return (self.size_bytes, self.sha256)


@dataclass(frozen=True, slots=True)
class ByteEvent:
    """One committed, not undone, bytes-changing write of one inventory file."""

    kind: ByteEventKind
    operation_id: str
    occurred_at: datetime
    order: int
    inventory_record_id: int | None
    before: ByteState
    after: ByteState
    decision_id: str | None
    candidate_id: str | None
    # A metadata write: the exact managed values it wrote (``ManagedID3Values`` fields).
    managed_values: Mapping[str, Any] | None = None
    # The cover it embedded, when it replaced the front cover: the artwork provenance document
    # (provider_key, candidate_id, final_url, payload_sha256, provider_name ...).
    cover: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class DecisionFacts:
    """The Review decision a write executed."""

    id: str
    inventory_record_id: int
    candidate_id: str
    decision: str
    origin: str
    decided_at: datetime
    reason: str | None


@dataclass(frozen=True, slots=True)
class CandidateFacts:
    """The researched candidate a decision approved, and its research run's policy stamp."""

    id: str
    inventory_record_id: int
    provider: str
    provider_recording_id: str | None
    provider_release_id: str | None
    release_group_id: str | None
    album: str | None
    edition: str | None
    source_url: str | None
    scoring_policy_version: str | None
    # 0.7.39: the dates research gave for the candidate's album (its edition and the album's
    # original release), which a twin's written date is compared with.
    release_date: str | None = None
    original_release_date: str | None = None
    # 0.7.77: the candidate's research summary, whose markers today's twin checks read.
    query_summary: str | None = None


class WrittenTwinRepository:
    """Exact-bytes history queries; never writes."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def has_events_from_size(self, size_bytes: int) -> bool:
        """Whether any committed write started from a file of exactly this size (cheap filter)."""

        parameters = {"size": int(size_bytes)}
        for statement in (
            f"SELECT 1 FROM {_FILE_APPLY_SOURCE} WHERE {_FILE_APPLY_SOURCE_COLUMNS} LIMIT 1",  # nosec B608 # fixed module literal
            f"SELECT 1 FROM {_ARTWORK_APPLY_SOURCE} WHERE {_ARTWORK_APPLY_SOURCE_COLUMNS} "  # nosec B608 # fixed module literal
            "LIMIT 1",
            "SELECT 1 FROM audio_repair_receipts WHERE before_size = :size LIMIT 1",
        ):
            if self._session.execute(text(statement), parameters).first() is not None:
                return True
        return False

    def events_from(self, size_bytes: int, sha256: str) -> tuple[ByteEvent, ...]:
        """Committed, not undone writes that started from exactly these bytes, oldest first."""

        parameters = {"size": int(size_bytes), "sha": sha256.lower()}
        metadata_rows = self._session.execute(
            text(
                f"SELECT operation_id, sequence, {_DOCUMENT}, occurred_at "  # nosec B608 # fixed module literal
                f"FROM {_FILE_APPLY_SOURCE} WHERE {_FILE_APPLY_SOURCE_COLUMNS} AND "
                "before_sha256 = :sha ORDER BY sequence"
            ),
            parameters,
        ).all()
        artwork_rows = self._session.execute(
            text(
                f"SELECT operation_id, sequence, {_DOCUMENT}, occurred_at "  # nosec B608 # fixed module literal
                f"FROM {_ARTWORK_APPLY_SOURCE} WHERE {_ARTWORK_APPLY_SOURCE_COLUMNS} AND "
                "before_sha256 = :sha ORDER BY sequence"
            ),
            parameters,
        ).all()
        repair_rows = self._session.execute(
            text(
                "SELECT operation_id, inventory_record_id, path, before_size, before_sha256, "
                "after_size, after_sha256, created_at FROM audio_repair_receipts "
                "WHERE before_size = :size AND before_sha256 = :sha AND undone_at IS NULL "
                "AND state = 'done'"
            ),
            parameters,
        ).all()
        undone_metadata = self._undone("file_transaction_events", "file_undo", metadata_rows)
        undone_artwork = self._undone("artwork_transaction_events", "artwork_undo", artwork_rows)
        events: list[ByteEvent] = []
        for operation_id, sequence, document, occurred_at in metadata_rows:
            if operation_id in undone_metadata:
                continue
            event = _metadata_event(operation_id, int(sequence), document, occurred_at)
            if event is not None:
                events.append(event)
        for operation_id, sequence, document, occurred_at in artwork_rows:
            if operation_id in undone_artwork:
                continue
            event = _artwork_event(operation_id, int(sequence), document, occurred_at)
            if event is not None:
                events.append(event)
        for row in repair_rows:
            event = _repair_event(row)
            if event is not None:
                events.append(event)
        resolved = self._with_inventory_records(events)
        return tuple(
            sorted(
                (event for event in resolved if event.before.key != event.after.key),
                key=lambda event: (event.occurred_at, event.kind, event.order),
            )
        )

    def decisions(self, decision_ids: Iterable[str]) -> dict[str, DecisionFacts]:
        identifiers = sorted({value for value in decision_ids if value})
        if not identifiers:
            return {}
        rows = self._session.execute(
            text(
                "SELECT id, inventory_record_id, candidate_id, decision, origin, decided_at, "
                "reason FROM review_decisions WHERE id IN :ids"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": identifiers},
        ).all()
        return {
            str(row[0]): DecisionFacts(
                id=str(row[0]),
                inventory_record_id=int(row[1]),
                candidate_id=str(row[2]),
                decision=str(row[3]),
                origin=str(row[4]),
                decided_at=_timestamp(row[5]),
                reason=None if row[6] is None else str(row[6]),
            )
            for row in rows
        }

    def candidate(self, candidate_id: str) -> CandidateFacts | None:
        row = self._session.execute(
            text(
                "SELECT candidate.id, candidate.inventory_record_id, candidate.provider, "
                "candidate.provider_recording_id, candidate.provider_release_id, "
                "candidate.release_group_id, candidate.album, candidate.edition, "
                "candidate.source_url, run.scoring_policy_version, candidate.release_date, "
                "candidate.original_release_date, candidate.query_summary "
                "FROM identification_candidates AS candidate "
                "LEFT JOIN identification_runs AS run "
                "ON run.id = candidate.identification_run_id WHERE candidate.id = :id"
            ),
            {"id": candidate_id},
        ).first()
        if row is None:
            return None
        return CandidateFacts(
            id=str(row[0]),
            inventory_record_id=int(row[1]),
            provider=str(row[2]),
            provider_recording_id=row[3],
            provider_release_id=row[4],
            release_group_id=row[5],
            album=row[6],
            edition=row[7],
            source_url=row[8],
            scoring_policy_version=row[9],
            release_date=row[10],
            original_release_date=row[11],
            query_summary=row[12],
        )

    def research_summaries(
        self,
        inventory_record_id: int,
        *,
        source_size_bytes: int,
        researched_before: datetime | None = None,
        markers: Sequence[str],
    ) -> tuple[str, ...]:
        """Proposal summaries of one file's research runs of a given size that carry a marker.

        0.7.39: the written-twin version check asks whether research of the copy's bytes (the
        copy's own runs, or the twin's runs before its write) found the file's album to be a live
        or remix release (``LIVE_SOURCE_MARKER``, ``REMIX_SOURCE_MARKER``). Read-only.
        """

        wanted = tuple(marker for marker in markers if marker)
        if not wanted:
            return ()
        clauses = " OR ".join(
            f"instr(candidate.query_summary, :marker{index}) > 0" for index in range(len(wanted))
        )
        parameters: dict[str, object] = {
            "record": int(inventory_record_id),
            "size": int(source_size_bytes),
            **{f"marker{index}": marker for index, marker in enumerate(wanted)},
        }
        cutoff = ""
        if researched_before is not None:
            cutoff = " AND run.created_at <= :before"
            parameters["before"] = (
                researched_before.astimezone(UTC).replace(tzinfo=None).isoformat(sep=" ")
            )
        rows = self._session.execute(
            text(
                "SELECT candidate.query_summary FROM identification_runs AS run "
                "JOIN identification_candidates AS candidate "
                "ON candidate.identification_run_id = run.id "
                "WHERE run.inventory_record_id = :record AND run.source_size_bytes = :size"
                f"{cutoff} AND ({clauses})"  # nosec B608 # fixed fragments; markers and cutoff are bound
            ),
            parameters,
        ).all()
        return tuple(str(row[0]) for row in rows)

    def inventory_available(self, inventory_record_id: int) -> bool:
        """0.7.92: the record is a current inventory file (not unavailable, missing or error)."""

        row = self._session.execute(
            text("SELECT status FROM inventory_records WHERE id = :id"),
            {"id": inventory_record_id},
        ).first()
        return row is not None and row[0] not in {"unavailable", "missing", "error"}

    def inventory_path(self, inventory_record_id: int) -> str | None:
        """The record's current path while it is an available inventory file."""

        row = self._session.execute(
            text("SELECT path, status FROM inventory_records WHERE id = :id"),
            {"id": inventory_record_id},
        ).first()
        if row is None or row[1] == "unavailable":
            return None
        return str(row[0])

    def _undone(self, table: str, undo_kind: str, rows: Sequence[Any]) -> set[str]:
        """Apply operations an Undo reverted or may have reverted (any Undo that did not fail)."""

        operation_ids = sorted({str(row[0]) for row in rows})
        if not operation_ids:
            return set()
        undo_rows = self._session.execute(
            text(
                f"SELECT parent_operation_id, operation_id, event_type FROM {table} "  # nosec B608 # table and undo_kind are the fixed pairs events_from passes
                f"WHERE transaction_kind = '{undo_kind}' AND parent_operation_id IN :ids "
                "ORDER BY sequence"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": operation_ids},
        ).all()
        latest: dict[str, tuple[str, str]] = {}
        for parent, operation, event_type in undo_rows:
            latest[str(operation)] = (str(parent), str(event_type))
        return {
            parent
            for parent, event_type in latest.values()
            if event_type not in _FAILED_UNDO_EVENTS
        }

    def _with_inventory_records(self, events: list[ByteEvent]) -> list[ByteEvent]:
        """Bind each write to the inventory record whose decision (or candidate) it executed."""

        decisions = self.decisions(
            event.decision_id for event in events if event.decision_id is not None
        )
        candidate_ids = sorted(
            {
                event.candidate_id
                for event in events
                if event.inventory_record_id is None
                and event.candidate_id is not None
                and (event.decision_id is None or event.decision_id not in decisions)
            }
        )
        candidate_records: dict[str, int] = {}
        if candidate_ids:
            rows = self._session.execute(
                text(
                    "SELECT id, inventory_record_id FROM identification_candidates WHERE id IN :ids"
                ).bindparams(bindparam("ids", expanding=True)),
                {"ids": candidate_ids},
            ).all()
            candidate_records = {str(row[0]): int(row[1]) for row in rows}
        resolved: list[ByteEvent] = []
        for event in events:
            record_id = event.inventory_record_id
            if record_id is None and event.decision_id in decisions:
                record_id = decisions[event.decision_id].inventory_record_id
            if record_id is None and event.candidate_id is not None:
                record_id = candidate_records.get(event.candidate_id)
            resolved.append(
                event
                if record_id == event.inventory_record_id
                else _replace_record(event, record_id)
            )
        return resolved


def _replace_record(event: ByteEvent, record_id: int | None) -> ByteEvent:
    return ByteEvent(
        kind=event.kind,
        operation_id=event.operation_id,
        occurred_at=event.occurred_at,
        order=event.order,
        inventory_record_id=record_id,
        before=event.before,
        after=event.after,
        decision_id=event.decision_id,
        candidate_id=event.candidate_id,
        managed_values=event.managed_values,
        cover=event.cover,
    )


def _metadata_event(
    operation_id: str, sequence: int, document: str, occurred_at: object
) -> ByteEvent | None:
    try:
        payload = json.loads(document)
        manifest = json.loads(payload["manifest_document"])
        before = _state(payload["before"], sha_field="sha256_hex")
        after = _state(payload["after"], sha_field="sha256_hex")
        managed = manifest["managed_values"]
    except (KeyError, TypeError, ValueError):
        return None
    if (
        payload.get("apply_authorized") is not True
        or before is None
        or after is None
        or not isinstance(managed, dict)
    ):
        return None
    cover: Mapping[str, Any] | None = None
    artwork = manifest.get("artwork")
    if manifest.get("artwork_action") == "replace_front_cover" and isinstance(artwork, dict):
        provenance = artwork.get("provenance")
        if isinstance(provenance, dict):
            cover = {**provenance, "payload_sha256": artwork.get("payload_sha256")}
    decision_id = manifest.get("decision_id")
    candidate_id = payload.get("review_candidate_id")
    return ByteEvent(
        kind="metadata",
        operation_id=operation_id,
        occurred_at=_timestamp(occurred_at),
        order=sequence,
        inventory_record_id=None,
        before=before,
        after=after,
        decision_id=decision_id if isinstance(decision_id, str) else None,
        candidate_id=candidate_id if isinstance(candidate_id, str) else None,
        managed_values=managed,
        cover=cover,
    )


def _artwork_event(
    operation_id: str, sequence: int, document: str, occurred_at: object
) -> ByteEvent | None:
    try:
        payload = json.loads(document)
        before = _state(payload["before"], sha_field="sha256", path=payload.get("source_path"))
        after = _state(payload["after"], sha_field="sha256", path=payload.get("source_path"))
    except (KeyError, TypeError, ValueError):
        return None
    if payload.get("apply_authorized") is not True or before is None or after is None:
        return None
    provenance = payload.get("artwork_provenance")
    decision_id = payload.get("review_decision_id")
    candidate_id = payload.get("review_candidate_id")
    return ByteEvent(
        kind="artwork",
        operation_id=operation_id,
        occurred_at=_timestamp(occurred_at),
        order=sequence,
        inventory_record_id=None,
        before=before,
        after=after,
        decision_id=decision_id if isinstance(decision_id, str) else None,
        candidate_id=candidate_id if isinstance(candidate_id, str) else None,
        cover=provenance if isinstance(provenance, dict) else None,
    )


def _repair_event(row: Any) -> ByteEvent | None:
    operation_id, record_id, path, before_size, before_sha, after_size, after_sha, created = row
    if not isinstance(before_sha, str) or not isinstance(after_sha, str):
        return None
    return ByteEvent(
        kind="repair",
        operation_id=str(operation_id),
        occurred_at=_timestamp(created),
        order=0,
        inventory_record_id=None if record_id is None else int(record_id),
        before=ByteState(int(before_size), before_sha.lower(), str(path)),
        after=ByteState(int(after_size), after_sha.lower(), str(path)),
        decision_id=None,
        candidate_id=None,
    )


def _state(value: object, *, sha_field: str, path: object = None) -> ByteState | None:
    if not isinstance(value, dict):
        return None
    size = value.get("size_bytes")
    sha = value.get(sha_field)
    location = value.get("path", path)
    if (
        isinstance(size, bool)
        or not isinstance(size, int)
        or not isinstance(sha, str)
        or len(sha) != 64
    ):
        return None
    modified = value.get("modified_time_ns")
    return ByteState(
        size,
        sha.lower(),
        "" if location is None else str(location),
        modified if type(modified) is int else None,
    )


def _timestamp(value: object) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
