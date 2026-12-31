"""Read-only tempo and key batch scope snapshots and ordered checkpoints."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from sqlalchemy import (
    Float,
    Integer,
    Select,
    case,
    cast,
    column,
    func,
    literal,
    select,
    table,
    text,
)
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import (
    MISSING_FROM_SCAN_REASON,
    UNREACHABLE_AT_SCAN_REASON,
    library_files,
)
from beatneat.db.models import InventoryRecordModel, TrackMeasurementModel
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.unreadable_audio import kind_text

BATCH_MEASURE: Final = "library.tempo_key.batch.measure"
MOOD_BATCH_MEASURE: Final = "library.mood.batch.measure"
CONTINUABLE_MEASUREMENTS: Final = frozenset({BATCH_MEASURE, MOOD_BATCH_MEASURE})
UNREADABLE_MEASUREMENT_REASONS: Final = {
    "decode_failed": "The decoder reported an error. The file may still play.",
    "read_failed": "The file could not be read. Check that it is accessible and try again.",
    "tag_read_failed": "The tags could not be read. Check the file extension.",
}
# 0.8.64 review (T1013f): a measurement's commit refused because the writer lease it started
# under is another process's now (``WriterPermit.holds_lease_in``); nothing of it was saved.
LEASE_MOVED_ON: Final = (
    "This program no longer holds the database writer lease this measurement started under, "
    "so it stopped without saving its last tracks. The program that writes carries it on."
)
# A saved result that still suggests a tag. Results from before 0.9.1 could suggest half or twice a
# tempo; read at the usual tempo (``domain/usual_tempo``), the tag can already say it. This is
# ``tempo_key_comparison.with_usual_tempo`` in SQL, for the counts and the pages; the saved result
# itself stays as it was measured.
_SAVED_BPM: Final = "json_extract(track.measurement_document, '$.bpm')"
STILL_SUGGESTS: Final = (
    "(CASE WHEN track.has_suggestion IS NOT 1 THEN 0 "  # nosec B608
    # Most suggestions are for songs without a BPM tag: nothing to compare, and nothing to parse.
    """WHEN instr(track.measurement_document, '"bpm": []') THEN 1 """
    "WHEN NOT json_valid(track.measurement_document) THEN 1 "
    f"WHEN ({_SAVED_BPM} < 75 OR {_SAVED_BPM} >= 165) "
    "AND (SELECT count(*) FROM json_each(track.measurement_document, '$.tag_comparison.proposed')) "
    "= 1 "
    "AND json_extract(track.measurement_document, '$.tag_comparison.proposed.bpm') IS NOT NULL "
    "AND json_array_length(track.measurement_document, '$.tag_comparison.current.bpm') = 1 "
    "AND trim(json_extract(track.measurement_document, '$.tag_comparison.current.bpm[0]')) = "
    f"CAST(CAST(round(CASE WHEN {_SAVED_BPM} < 75 THEN {_SAVED_BPM} * 2 ELSE {_SAVED_BPM} / 2 END, "
    "1) + 0.5 AS INTEGER) AS TEXT) THEN 0 ELSE 1 END)"
)

_TRACKS = table(
    "tempo_key_batch_tracks",
    column("run_id"),
    column("ordinal"),
    column("inventory_id"),
    column("normalized_path"),
    column("path"),
    column("size_bytes"),
    column("modified_time_ns"),
    column("outcome"),
    column("measurement_document"),
)
_TRACK_SNAPSHOT_COLUMNS = (
    "ordinal",
    "inventory_id",
    "normalized_path",
    "path",
    "size_bytes",
    "modified_time_ns",
)


def measurement_failure_reason(
    outcome: str,
    failure_kind: str | None = None,
    *,
    empty: bool = False,
    scan_failed: bool = False,
    fingerprint_failure_kind: str | None = None,
) -> str | None:
    """Explain the recorded evidence from a bounded measurement read."""
    if outcome == "decode_failed":
        return _decode_failure_reason(
            empty=empty,
            scan_failed=scan_failed,
            no_audio=failure_kind == "no_audio",
            fingerprint_failure_kind=fingerprint_failure_kind,
        )
    if outcome == "read_failed" and failure_kind == "worker_stopped":
        from beatneat.application.parallel_work import WORKER_LOST

        return WORKER_LOST
    if outcome == "read_failed" and failure_kind == "file_in_use":
        return "Another program has the file open."
    return UNREADABLE_MEASUREMENT_REASONS.get(outcome)


def _decode_failure_reason(
    *, empty: bool, scan_failed: bool, no_audio: bool, fingerprint_failure_kind: str | None = None
) -> str:
    if empty:
        return "The file is empty."
    if fingerprint_reason := kind_text(fingerprint_failure_kind):
        return fingerprint_reason
    if scan_failed:
        return "The library scan and the decoder could not read the file."
    if no_audio:
        return "The decoder found no audio."
    return UNREADABLE_MEASUREMENT_REASONS["decode_failed"]


class MeasurementRestartRequired(ValueError):
    """The same settings or checkpoint would make the next segment fail again."""


def measurement_restart_message(error: Mapping[str, Any] | None) -> str:
    if error is None or not isinstance(message := error.get("message"), str):
        return ""
    if error.get("type") == MeasurementRestartRequired.__name__:
        return message
    # Older runs kept the original ValueError text without a separate error type.
    if message in {
        "The local mood settings changed. Start a new measurement.",
        "The local mood checkpoint is incomplete. Measure again.",
        "The tempo and key checkpoint is incomplete. Measure again.",
    }:
        return message
    return ""


@dataclass(frozen=True, slots=True)
class BatchTrack:
    ordinal: int
    path: Path
    size_bytes: int
    modified_time_ns: int
    current_inventory: bool
    duration_seconds: float | None = None
    inventory_id: int | None = None
    awaiting_rescan: bool = False


@dataclass(frozen=True, slots=True)
class TrackCheckpoint:
    ordinal: int
    outcome: str
    document: str
    has_suggestion: bool
    retain_bpm: bool = False
    retain_key: bool = False


@dataclass(frozen=True, slots=True)
class BatchCounts:
    total: int
    potential_count: int
    completed_count: int
    measured: int
    suggestion_count: int
    unreadable_count: int = 0
    source_changed_count: int = 0
    unavailable_count: int = 0


# Read failed outcome keys from the partial index. A full-library read sorts those
# lightweight keys before it touches track rows. The selected-file read stays keyed by path.
# Keep the shipped partial index's predicate and check the current inventory row before
# reading the saved decoder message. Older runs can rely on the corroborating scan.
_INDEXED_FAILURE_OUTCOMES = "'decode_failed', 'read_failed', 'tag_read_failed'"
_UNREADABLE_KEYS = (
    "WITH unreadable_keys AS MATERIALIZED ("  # nosec B608 - fixed outcome constants
    "SELECT rowid FROM tempo_key_batch_tracks INDEXED BY ix_tempo_key_batch_unreadable_outcome "
    f"WHERE outcome IN ({_INDEXED_FAILURE_OUTCOMES}) "
    "AND outcome = 'decode_failed' ORDER BY rowid) "
)
_UNREADABLE_ALL = (
    "FROM unreadable_keys AS keys "
    "CROSS JOIN tempo_key_batch_tracks AS track NOT INDEXED ON track.rowid = keys.rowid "
    "CROSS JOIN inventory_records AS inventory ON inventory.id = track.inventory_id "
)
_UNREADABLE_TRACKS = (
    "tempo_key_batch_tracks AS track INDEXED BY ix_tempo_key_batch_unreadable_outcome"
)
_UNREADABLE_SELECTED = (
    "FROM json_each(:paths) AS wanted "
    "CROSS JOIN inventory_records AS inventory INDEXED BY uq_inventory_records_normalized_path "
    "ON inventory.normalized_path = wanted.value "
    f"CROSS JOIN {_UNREADABLE_TRACKS} ON track.inventory_id = inventory.id "
)
_UNREADABLE_COLUMNS = (
    "SELECT inventory.id AS inventory_id, inventory.path, inventory.normalized_path, "
    "inventory.fingerprint_state, inventory.status, inventory.fingerprint_failure_kind, "
    "inventory.size_bytes, "
    "track.outcome, runs.operation, runs.submitted_at, runs.run_id "
)
# Keep the predicate next to its indexed table even when a windowed read wraps this query.
_UNREADABLE_MATCH = (
    "CROSS JOIN operation_runs AS runs INDEXED BY sqlite_autoindex_operation_runs_1 "
    "ON runs.run_id = track.run_id "
    f"WHERE track.outcome IN ({_INDEXED_FAILURE_OUTCOMES}) "
    "AND track.outcome = 'decode_failed' "
    "AND inventory.normalized_path = track.normalized_path "
    "AND inventory.size_bytes = track.size_bytes "
    "AND inventory.modified_time_ns = track.modified_time_ns "
    "AND (inventory.size_bytes = 0 OR inventory.status = 'error' "
    "OR CASE WHEN json_valid(track.measurement_document) "
    "THEN json_extract(track.measurement_document, '$.failure_kind') END = 'no_audio') "
)


@dataclass(frozen=True, slots=True)
class UnreadableMeasurement:
    path: str
    outcome: str
    fingerprinted: bool
    fingerprint_blocked_by_scan: bool
    empty: bool

    @property
    def message(self) -> str:
        return _decode_failure_reason(
            empty=self.empty, scan_failed=self.fingerprint_blocked_by_scan, no_audio=True
        )


def _timestamp_us(stamp: ColumnElement[Any]) -> ColumnElement[int]:
    # SQLite's Julian dates round the fractional part to milliseconds. Parse the whole
    # second with its offset, and keep the fractional microseconds separately.
    offset = case(
        (func.substr(stamp, -6, 1).in_(("+", "-")), func.substr(stamp, -6)),
        else_="",
    )
    whole = func.printf("%s%s", func.substr(stamp, 1, 19), offset)
    fractional = cast(func.printf("0%s", func.substr(stamp, 20)), Float)
    return cast(func.strftime("%s", whole), Integer) * 1_000_000 + cast(
        func.round(fractional * 1_000_000), Integer
    )


def _unreadable_candidates(paths: Sequence[str] | None) -> Select[Any]:
    source = _UNREADABLE_ALL if paths is None else _UNREADABLE_SELECTED
    keys = _UNREADABLE_KEYS if paths is None else ""
    statement = text(keys + _UNREADABLE_COLUMNS + source + _UNREADABLE_MATCH)
    if paths is not None:
        statement = statement.bindparams(paths=json.dumps(sorted(set(paths))))
    matches = statement.columns(
        column("inventory_id", Integer),
        column("path"),
        column("normalized_path"),
        column("fingerprint_state"),
        column("status"),
        column("fingerprint_failure_kind"),
        column("size_bytes", Integer),
        column("outcome"),
        column("operation"),
        column("submitted_at"),
        column("run_id"),
    ).subquery()
    track = matches.c
    current = TrackMeasurementModel
    kind = case((track.operation == BATCH_MEASURE, "tempo_key"), else_="mood")
    return select(
        track.inventory_id,
        track.path,
        track.normalized_path,
        track.fingerprint_state,
        track.status,
        track.size_bytes,
        track.outcome,
        track.submitted_at,
        track.run_id,
    ).where(
        track.operation.in_(CONTINUABLE_MEASUREMENTS),
        track.status.not_in(("unavailable", "missing")),
        track.fingerprint_state != "ready",
        ~((track.fingerprint_state == "failed") & track.fingerprint_failure_kind.is_not(None)),
        ~select(literal(1))
        .where(
            current.track_id == track.inventory_id,
            current.kind == kind,
            _timestamp_us(current.measured_at.expression) >= _timestamp_us(track.submitted_at),
            current.run_id.is_distinct_from(track.run_id),
        )
        .exists(),
    )


def _unreadable_count(session: Session, query: Select[Any]) -> int:
    paths = query.with_only_columns(query.selected_columns.inventory_id).distinct().subquery()
    return int(session.scalar(select(func.count()).select_from(paths)) or 0)


def _library_candidates(session: Session) -> Select[Any]:
    """0.9.10: the candidates among the Library's files (``db/inventory_scope``)."""

    query, record = _unreadable_candidates(None), InventoryRecordModel
    mine = select(literal(1)).where(
        record.id == query.selected_columns.inventory_id, *library_files(session)
    )
    return query.where(mine.exists())


def unreadable_measurement_ids(session: Session) -> list[int]:
    """The inventory ids of the files that ``unreadable_measurements`` lists."""

    query = _library_candidates(session)
    only = query.with_only_columns(query.selected_columns.inventory_id)
    return sorted(session.scalars(only.distinct()))


def unreadable_measurements(
    session: Session, *, paths: Sequence[str] | None, offset: int, limit: int
) -> tuple[int, list[UnreadableMeasurement]]:
    """List corroborated decoder failures for current files, once per file: of the Library, or of
    the files ``paths`` names, wherever these are."""
    candidates = _library_candidates(session) if paths is None else _unreadable_candidates(paths)
    track = candidates.selected_columns
    latest = candidates.add_columns(
        func.row_number()
        .over(
            partition_by=track.inventory_id,
            order_by=(_timestamp_us(track.submitted_at).desc(), track.run_id),
        )
        .label("rank")
    ).subquery()
    page = session.execute(
        select(
            latest.c.path,
            latest.c.outcome,
            latest.c.fingerprint_state,
            latest.c.status,
            latest.c.size_bytes,
            func.count().over().label("total"),
        )
        .where(latest.c.rank == 1)
        .order_by(latest.c.normalized_path)
        .offset(offset)
        .limit(limit)
    ).all()
    if not page:
        total = _unreadable_count(session, candidates) if offset or limit == 0 else 0
        return total, []
    return int(page[0].total), [
        UnreadableMeasurement(path, outcome, state == "ready", status == "error", size == 0)
        for path, outcome, state, status, size, _total in page
    ]


def _fenced(session: Session, fence: Callable[[Session], bool] | None) -> None:
    if fence is not None and not fence(session):
        raise WriterLeaseUnavailableError(LEASE_MOVED_ON)


@dataclass(frozen=True, slots=True)
class SavedMeasurement:
    document: str
    empty: bool
    scan_failed: bool
    fingerprint_failure_kind: str | None


class TempoKeyBatchRepository:
    def __init__(
        self, sessions: SessionFactory, *, operation: str = BATCH_MEASURE, label: str | None = None
    ) -> None:
        """``label`` names the run in refusals (0.8.61: the MusicBrainz check shares these
        tables); by default the tempo and key or the mood measurement."""

        self._sessions = sessions
        self._operation = operation
        self._label = label or ("tempo and key" if operation == BATCH_MEASURE else "mood")

    def prepare(
        self,
        run_id: str,
        resumed_from: str | None,
        scope: Select[int],
        candidates: Select[int] | None,
        *,
        fence: Callable[[Session], bool] | None = None,
    ) -> None:
        """The run's scope snapshot (once). ``fence`` (T1013f, see :meth:`save`)."""

        with self._sessions.begin() as session:
            _fenced(session, fence)
            runs = OperationRunRepository(session.connection())
            current = runs.get(run_id)
            if (
                current is None
                or current.operation != self._operation
                or current.status != "running"
            ):
                raise ValueError(f"A running {self._label} measurement is required.")
            found = session.scalar(
                text("SELECT run_id FROM tempo_key_batches WHERE run_id = :run"), {"run": run_id}
            )
            if found is not None:
                return
            if resumed_from is not None:
                previous = runs.get(resumed_from)
                if (
                    previous is None
                    or (
                        previous.status != "interrupted"
                        and not (
                            previous.status == "failed"
                            and previous.stop_reason != "refused"
                            and self._operation in CONTINUABLE_MEASUREMENTS
                        )
                    )
                    or previous.operation != current.operation
                    or previous.arguments != current.arguments
                    or current.progress.get("resumed_from") != resumed_from
                ):
                    raise ValueError(
                        f"Continue requires the original {self._label} run and settings."
                    )
                copied = session.execute(
                    text(
                        "INSERT INTO tempo_key_batches (run_id, scope_count, candidate_count) "
                        "SELECT :run, scope_count, candidate_count "
                        "FROM tempo_key_batches WHERE run_id = :previous RETURNING run_id"
                    ),
                    {"run": run_id, "previous": resumed_from},
                ).scalar_one_or_none()
                if copied is not None:
                    session.execute(
                        text(
                            "INSERT INTO tempo_key_batch_tracks "
                            "(run_id, ordinal, inventory_id, normalized_path, path, size_bytes, "
                            "modified_time_ns, outcome, measurement_document, has_suggestion) "
                            "SELECT :run, ordinal, inventory_id, normalized_path, "
                            "path, size_bytes, "
                            "modified_time_ns, outcome, measurement_document, has_suggestion "
                            "FROM tempo_key_batch_tracks WHERE run_id = :previous"
                        ),
                        {"run": run_id, "previous": resumed_from},
                    )
                    return

            total = session.scalar(select(func.count()).select_from(scope.subquery()))
            session.execute(
                text(
                    "INSERT INTO tempo_key_batches (run_id, scope_count, candidate_count) "
                    "VALUES (:run, :total, 0)"
                ),
                {"run": run_id, "total": total},
            )
            if candidates is not None and total:
                model = InventoryRecordModel
                ordered = candidates.with_only_columns(
                    func.row_number().over(order_by=model.normalized_path),
                    model.id,
                    model.normalized_path,
                    model.path,
                    model.size_bytes,
                    model.modified_time_ns,
                )
                session.execute(
                    _TRACKS.insert().from_select(
                        ("run_id", *_TRACK_SNAPSHOT_COLUMNS),
                        select(literal(run_id), *ordered.subquery().c),
                    )
                )
                session.execute(
                    text(
                        "UPDATE tempo_key_batches SET candidate_count = "
                        "(SELECT count(*) FROM tempo_key_batch_tracks WHERE run_id = :run) "
                        "WHERE run_id = :run"
                    ),
                    {"run": run_id},
                )

    def counts(self, run_id: str) -> BatchCounts:
        with self._sessions() as session:
            run = OperationRunRepository(session.connection()).get(run_id)
            if run is None or run.operation != self._operation:
                raise ValueError(
                    "No measurements of the requested kind are available for this run."
                )
            row = session.execute(
                text(
                    "SELECT batch.scope_count, batch.candidate_count, "  # nosec B608
                    "count(track.outcome), coalesce(sum(track.outcome = 'measured'), 0), "
                    f"coalesce(sum({STILL_SUGGESTS}), 0), "
                    "coalesce(sum(track.outcome IN "
                    "('decode_failed', 'read_failed', 'tag_read_failed')), 0), "
                    "coalesce(sum(track.outcome = 'source_changed'), 0), "
                    "coalesce(sum(track.outcome = 'unavailable'), 0) "
                    "FROM tempo_key_batches AS batch LEFT JOIN tempo_key_batch_tracks AS track "
                    "ON track.run_id = batch.run_id WHERE batch.run_id = :run GROUP BY batch.run_id"
                ),
                {"run": run_id},
            ).one_or_none()
        if row is None:
            raise ValueError("No measurements are available for this run.")
        return BatchCounts(*map(int, row))

    def retained_count(self, run_id: str) -> int:
        """Count tracks whose earlier BPM or key could not be confirmed."""

        with self._sessions() as session:
            return int(
                session.scalar(
                    text(
                        "SELECT count(*) FROM tempo_key_batch_tracks WHERE run_id = :run "
                        "AND CASE WHEN json_valid(measurement_document) THEN "
                        "json_extract(measurement_document, '$.retained_bpm') IS NOT NULL OR "
                        "json_extract(measurement_document, '$.retained_initial_key') IS "
                        "NOT NULL END"
                    ),
                    {"run": run_id},
                )
                or 0
            )

    def pending(self, run_id: str, *, after: int, limit: int) -> list[BatchTrack]:
        with self._sessions() as session:
            rows = session.execute(
                text(
                    "SELECT track.ordinal, track.path, track.size_bytes, track.modified_time_ns, "
                    "inventory.id IS NOT NULL, inventory.duration_seconds, inventory.id, "
                    "inventory.status = 'unavailable' "
                    "FROM tempo_key_batch_tracks AS track "
                    "LEFT JOIN inventory_records AS inventory ON "
                    "inventory.id = track.inventory_id AND inventory.path = track.path AND "
                    "inventory.normalized_path = track.normalized_path AND "
                    "inventory.size_bytes = track.size_bytes AND "
                    "inventory.modified_time_ns = track.modified_time_ns "
                    # Continue can verify a file missing during a scan. Never treat
                    # hidden, staging or retired tracks as returning from an outage.
                    "AND (:measurement = 0 OR inventory.status <> 'unavailable' "
                    "OR inventory.error_message IN (:missing, :unreachable)) "
                    "WHERE track.run_id = :run AND track.ordinal > :after "
                    "AND track.outcome IS NULL ORDER BY track.ordinal LIMIT :limit"
                ),
                {
                    "run": run_id,
                    "after": after,
                    "limit": limit,
                    "measurement": self._operation in CONTINUABLE_MEASUREMENTS,
                    "missing": MISSING_FROM_SCAN_REASON,
                    "unreachable": UNREACHABLE_AT_SCAN_REASON,
                },
            )
            return [
                BatchTrack(
                    ordinal,
                    Path(path),
                    size,
                    modified,
                    bool(current),
                    duration,
                    track_id,
                    bool(away),
                )
                for ordinal, path, size, modified, current, duration, track_id, away in rows
            ]

    def save(
        self,
        run_id: str,
        checkpoints: Sequence[TrackCheckpoint],
        *,
        project: Callable[[Session], None] | None = None,
        fence: Callable[[Session], bool] | None = None,
    ) -> None:
        """Commit the checkpoints (and what ``project`` writes with them: the current
        measurements, mood observations) in one transaction. A completed tempo vote records
        any earlier value it could not confirm, separate from suggestions and this vote.
        ``fence`` (0.8.64 review, T1013f:
        the run's ``WriterPermit.holds_lease_in``) is its first statement: it takes the write
        lock and finds the lease row still naming the run's acquisition, else nothing is saved
        (:class:`WriterLeaseUnavailableError`, :data:`LEASE_MOVED_ON`)."""

        if not checkpoints:
            return
        with self._sessions.begin() as session:
            _fenced(session, fence)
            session.execute(
                text(
                    "UPDATE tempo_key_batch_tracks SET outcome = :outcome, "
                    "measurement_document = CASE WHEN :retain_bpm OR :retain_key THEN "
                    "coalesce((SELECT json_patch(:document, json_object("
                    "'retained_bpm', CASE WHEN :retain_bpm THEN coalesce(prior.bpm, "
                    "prior.retained_bpm) END, "
                    "'retained_initial_key', CASE WHEN :retain_key THEN "
                    "coalesce(prior.initial_key, prior.retained_initial_key) END)) "
                    "FROM track_measurements AS prior "
                    "JOIN inventory_records AS inventory ON inventory.id = prior.track_id "
                    "WHERE prior.kind = 'tempo_key' "
                    "AND inventory.id = tempo_key_batch_tracks.inventory_id "
                    "AND inventory.normalized_path = tempo_key_batch_tracks.normalized_path "
                    "AND inventory.size_bytes = tempo_key_batch_tracks.size_bytes "
                    "AND inventory.modified_time_ns = tempo_key_batch_tracks.modified_time_ns "
                    "AND inventory.status <> 'unavailable' "
                    "AND prior.size_bytes = inventory.size_bytes "
                    "AND prior.modified_time_ns = inventory.modified_time_ns "
                    "), :document) "
                    "ELSE :document END, has_suggestion = :suggestion "
                    "WHERE run_id = :run AND ordinal = :ordinal AND outcome IS NULL"
                ),
                [
                    {
                        "run": run_id,
                        "ordinal": item.ordinal,
                        "outcome": item.outcome,
                        "document": item.document,
                        "suggestion": item.has_suggestion,
                        "retain_bpm": item.retain_bpm,
                        "retain_key": item.retain_key,
                    }
                    for item in checkpoints
                ],
            )

            if project is not None:
                project(session)

    def page(
        self, run_id: str, *, offset: int, limit: int, suggestions_only: bool
    ) -> list[SavedMeasurement]:
        with self._sessions() as session:
            rows = session.execute(
                text(
                    "SELECT CASE WHEN inventory.id IS NULL THEN "  # nosec B608
                    "json_remove(track.measurement_document, '$.retained_bpm', "
                    "'$.retained_initial_key') ELSE track.measurement_document END, "
                    "track.size_bytes, CASE WHEN track.outcome = 'decode_failed' AND "
                    "inventory.fingerprint_state != 'ready' THEN inventory.status END, "
                    "CASE WHEN track.outcome = 'decode_failed' AND "
                    "inventory.fingerprint_state = 'failed' "
                    "THEN inventory.fingerprint_failure_kind END "
                    "FROM tempo_key_batch_tracks AS track LEFT JOIN inventory_records AS inventory "
                    "ON inventory.id = track.inventory_id "
                    "AND inventory.normalized_path = track.normalized_path "
                    "AND inventory.size_bytes = track.size_bytes "
                    "AND inventory.modified_time_ns = track.modified_time_ns "
                    "AND inventory.status NOT IN ('missing', 'unavailable') "
                    "WHERE track.run_id = :run AND track.outcome IS NOT NULL "
                    f"AND (:suggestions_only = 0 OR {STILL_SUGGESTS}) "
                    "ORDER BY track.ordinal LIMIT :limit OFFSET :offset"
                ),
                {
                    "run": run_id,
                    "offset": offset,
                    "limit": limit,
                    "suggestions_only": suggestions_only,
                },
            )
            return [
                SavedMeasurement(document, size == 0, status == "error", fingerprint_failure_kind)
                for document, size, status, fingerprint_failure_kind in rows
            ]

    def selected_suggestions(self, run_id: str, normalized_paths: Sequence[str]) -> dict[str, str]:
        """Read the completed suggestions for these exact paths in the saved measurement."""

        with self._sessions() as session:
            rows = session.execute(
                select(_TRACKS.c.normalized_path, _TRACKS.c.measurement_document).where(
                    _TRACKS.c.run_id == run_id,
                    _TRACKS.c.normalized_path.in_(
                        select(
                            func.json_each(json.dumps(list(normalized_paths)))
                            .table_valued("value")
                            .c.value
                        )
                    ),
                    _TRACKS.c.measurement_document.is_not(None),
                )
            )
            return {str(key): str(document) for key, document in rows}
