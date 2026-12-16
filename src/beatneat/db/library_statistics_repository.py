"""Library statistics snapshots (0.8.4, part C; migration ``0082_library_statistics_snapshots``).

``library_statistics_snapshots`` holds one row per snapshot of the Library's aggregate statistics
(``application/library_statistics`` computes and takes them). A row is a few scalar columns beside
its time (``taken_at``: UTC, fixed-width ISO 8601 with microseconds, so text order is time order;
``local_date`` and ``utc_offset_minutes`` of the process that took it) and a JSON
``payload_document`` with its own ``schema_version``. Rows are derived statistics: retention
deletes them (never a journal), and a database without the table (built without the migrations)
reads as empty and takes nothing.

A selected metric is read with ``json_extract`` over the payload in SQL (``metric_paths``), so a
series of one metric over a time range never parses whole payloads.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

TABLE: Final = "library_statistics_snapshots"
TRIGGERS: Final[tuple[str, ...]] = ("daily", "after_scan", "after_apply", "manual")
MAX_PAYLOAD_BYTES: Final = 262_144
# A metric path names a key of the payload's ``metrics`` (``formats``) or one below it
# (``formats.counts``): lower-case words joined by dots, at most four deep.
_PATH: Final = re.compile(r"[a-z][a-z0-9_]{0,63}(\.[a-z0-9_]{1,64}){0,3}")
_COLUMNS: Final = (
    "id, taken_at, local_date, utc_offset_minutes, trigger_kind, schema_version, track_count, "
    "album_count, artist_count, total_bytes, total_duration_seconds, compute_milliseconds"
)


def format_taken_at(moment: datetime) -> str:
    """``moment`` in UTC as the column stores it (32 characters, microseconds always written)."""

    if moment.tzinfo is None:
        raise ValueError("A snapshot time must be timezone-aware.")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def parse_taken_at(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


def valid_metric_path(path: str) -> bool:
    return isinstance(path, str) and _PATH.fullmatch(path) is not None


@dataclass(frozen=True, slots=True)
class SnapshotRow:
    """One snapshot's scalar columns (and, when read, its payload or selected metrics)."""

    id: int
    taken_at: datetime
    local_date: str
    utc_offset_minutes: int
    trigger: str
    schema_version: int
    track_count: int
    album_count: int
    artist_count: int
    total_bytes: int
    total_duration_seconds: float
    compute_milliseconds: int
    payload: dict[str, Any] | None = None
    # metric path -> its value (``metric_paths`` reads); absent paths are None.
    selected: dict[str, Any] = field(default_factory=dict)
    # The payload's ``changes`` and ``totals`` (``page(with_changes=True)`` reads them).
    changes: dict[str, Any] | None = None
    totals: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class NewSnapshot:
    taken_at: datetime
    local_date: str
    utc_offset_minutes: int
    trigger: str
    schema_version: int
    track_count: int
    album_count: int
    artist_count: int
    total_bytes: int
    total_duration_seconds: float
    compute_milliseconds: int
    payload: Mapping[str, Any]


class LibraryStatisticsRepository:
    """Insert, read and thin ``library_statistics_snapshots`` within one session."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._available: bool | None = None

    @property
    def available(self) -> bool:
        """Whether the table exists (a database migrated to 0082 or later)."""

        if self._available is None:
            self._available = (
                self._session.execute(
                    text("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = :name"),
                    {"name": TABLE},
                ).first()
                is not None
            )
        return self._available

    # ---- writes -----------------------------------------------------------------------------
    def insert(self, snapshot: NewSnapshot) -> int:
        if not self.available:
            raise RuntimeError("The library statistics table is missing (migration 0082).")
        if snapshot.trigger not in TRIGGERS:
            raise ValueError(f"Unknown snapshot trigger: {snapshot.trigger}")
        document = json.dumps(
            {**snapshot.payload, "schema_version": snapshot.schema_version},
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        if len(document) > MAX_PAYLOAD_BYTES:
            raise ValueError("The snapshot payload is larger than its bound.")
        row = self._session.execute(
            text(
                f"INSERT INTO {TABLE} (taken_at, local_date, utc_offset_minutes, trigger_kind, "  # nosec B608 # fixed table name
                "schema_version, track_count, album_count, artist_count, total_bytes, "
                "total_duration_seconds, compute_milliseconds, payload_document) VALUES "
                "(:taken_at, :local_date, :offset, :trigger, :schema, :tracks, :albums, "
                ":artists, :bytes, :duration, :compute, :payload) RETURNING id"
            ),
            {
                "taken_at": format_taken_at(snapshot.taken_at),
                "local_date": snapshot.local_date,
                "offset": int(snapshot.utc_offset_minutes),
                "trigger": snapshot.trigger,
                "schema": int(snapshot.schema_version),
                "tracks": int(snapshot.track_count),
                "albums": int(snapshot.album_count),
                "artists": int(snapshot.artist_count),
                "bytes": int(snapshot.total_bytes),
                "duration": float(snapshot.total_duration_seconds),
                "compute": int(snapshot.compute_milliseconds),
                "payload": document,
            },
        ).scalar_one()
        return int(row)

    def delete(self, ids: Iterable[int]) -> int:
        """Delete the rows ``ids`` (retention), in batches; returns how many were deleted."""

        chosen = sorted({int(value) for value in ids})
        if not chosen or not self.available:
            return 0
        deleted = 0
        for start in range(0, len(chosen), 500):
            batch = chosen[start : start + 500]
            names = ",".join(f":i{index}" for index in range(len(batch)))
            result = self._session.execute(
                text(f"DELETE FROM {TABLE} WHERE id IN ({names})"),  # nosec B608 # fixed table, bound ids
                {f"i{index}": value for index, value in enumerate(batch)},
            )
            deleted += int(getattr(result, "rowcount", 0) or 0)
        return deleted

    # ---- reads ------------------------------------------------------------------------------
    def latest(self, *, payload: bool = False) -> SnapshotRow | None:
        return self._one("ORDER BY taken_at DESC, id DESC", {}, payload=payload)

    def oldest(self, *, payload: bool = False) -> SnapshotRow | None:
        return self._one("ORDER BY taken_at ASC, id ASC", {}, payload=payload)

    def get(self, snapshot_id: int, *, payload: bool = True) -> SnapshotRow | None:
        return self._one("WHERE id = :id", {"id": int(snapshot_id)}, payload=payload)

    def latest_at_or_before(self, moment: datetime, *, payload: bool = False) -> SnapshotRow | None:
        return self._one(
            "WHERE taken_at <= :moment ORDER BY taken_at DESC, id DESC",
            {"moment": format_taken_at(moment)},
            payload=payload,
        )

    def has_local_date(self, local_date: str) -> bool:
        if not self.available:
            return False
        return (
            self._session.execute(
                text(f"SELECT 1 FROM {TABLE} WHERE local_date = :date LIMIT 1"),  # nosec B608 # fixed table name
                {"date": local_date},
            ).first()
            is not None
        )

    def count(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        triggers: Sequence[str] | None = None,
    ) -> int:
        if not self.available:
            return 0
        where, parameters = _where(since, until, triggers)
        return int(
            self._session.execute(
                text(f"SELECT COUNT(*) FROM {TABLE} {where}"),  # nosec B608 # fixed table, bound values
                parameters,
            ).scalar_one()
        )

    def page(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        triggers: Sequence[str] | None = None,
        metric_paths: Sequence[str] = (),
        whole_payload: bool = False,
        with_changes: bool = False,
        limit: int = 500,
        offset: int = 0,
        descending: bool = False,
    ) -> list[SnapshotRow]:
        """The rows in ``[since, until]`` (oldest first unless ``descending``), each with the
        selected metrics (``json_extract`` of ``$.metrics.<path>``) or its whole payload, and
        with ``with_changes`` its ``changes`` and ``totals``."""

        if not self.available:
            return []
        where, parameters = _where(since, until, triggers)
        selections, names = _selections(metric_paths)
        payload_column = ", payload_document" if whole_payload else ""
        if with_changes:
            payload_column += (
                ", json_extract(payload_document, '$.changes') AS changes_document"
                ", json_extract(payload_document, '$.totals') AS totals_document"
            )
        order = "DESC" if descending else "ASC"
        rows = self._session.execute(
            text(
                f"SELECT {_COLUMNS}{payload_column}{selections} FROM {TABLE} {where} "  # nosec B608 # fixed table and columns, validated paths, bound values
                f"ORDER BY taken_at {order}, id {order} LIMIT :limit OFFSET :offset"
            ),
            {**parameters, "limit": int(limit), "offset": int(offset)},
        ).all()
        return [
            _row(row, payload=whole_payload, names=names, with_changes=with_changes) for row in rows
        ]

    def retention_rows(self) -> list[tuple[int, datetime, str]]:
        """Every row's id, time and local date (oldest first), for the retention plan."""

        if not self.available:
            return []
        return [
            (int(row.id), parse_taken_at(str(row.taken_at)), str(row.local_date))
            for row in self._session.execute(
                text(f"SELECT id, taken_at, local_date FROM {TABLE} ORDER BY taken_at, id")  # nosec B608 # fixed table name
            ).all()
        ]

    def _one(
        self, clause: str, parameters: Mapping[str, Any], *, payload: bool
    ) -> SnapshotRow | None:
        if not self.available:
            return None
        payload_column = ", payload_document" if payload else ""
        row = self._session.execute(
            text(f"SELECT {_COLUMNS}{payload_column} FROM {TABLE} {clause} LIMIT 1"),  # nosec B608 # fixed table and clauses, bound values
            dict(parameters),
        ).first()
        return None if row is None else _row(row, payload=payload, names=())


def _where(
    since: datetime | None, until: datetime | None, triggers: Sequence[str] | None
) -> tuple[str, dict[str, Any]]:
    clauses: list[str] = []
    parameters: dict[str, Any] = {}
    if since is not None:
        clauses.append("taken_at >= :since")
        parameters["since"] = format_taken_at(since)
    if until is not None:
        clauses.append("taken_at <= :until")
        parameters["until"] = format_taken_at(until)
    if triggers:
        chosen = [value for value in dict.fromkeys(triggers) if value in TRIGGERS]
        names = ",".join(f":t{index}" for index in range(len(chosen))) or "''"
        clauses.append(f"trigger_kind IN ({names})")
        parameters.update({f"t{index}": value for index, value in enumerate(chosen)})
    return ("WHERE " + " AND ".join(clauses)) if clauses else "", parameters


def _selections(paths: Sequence[str]) -> tuple[str, tuple[str, ...]]:
    chosen = tuple(dict.fromkeys(paths))
    for path in chosen:
        if not valid_metric_path(path):
            raise ValueError(f"Invalid metric path: {path!r}")
    # The JSON path is a literal (validated above), the value and its type read in one row.
    parts = [
        f", json_type(payload_document, '$.metrics.{path}') AS t{index}, "
        f"json_extract(payload_document, '$.metrics.{path}') AS v{index}"
        for index, path in enumerate(chosen)
    ]
    return "".join(parts), chosen


def _object(value: object) -> dict[str, Any] | None:
    if value is None:
        return None
    parsed = json.loads(str(value))
    return parsed if isinstance(parsed, dict) else None


def _row(
    row: Any, *, payload: bool, names: Sequence[str], with_changes: bool = False
) -> SnapshotRow:
    mapping = row._mapping
    selected: dict[str, Any] = {}
    for index, name in enumerate(names):
        kind = mapping[f"t{index}"]
        value = mapping[f"v{index}"]
        selected[name] = json.loads(value) if kind in {"object", "array"} else value
    document = json.loads(str(mapping["payload_document"])) if payload else None
    changes = totals = None
    if document is not None:
        changes = document.get("changes")
        totals = document.get("totals")
    elif with_changes:
        changes = _object(mapping["changes_document"])
        totals = _object(mapping["totals_document"])
    return SnapshotRow(
        id=int(mapping["id"]),
        taken_at=parse_taken_at(str(mapping["taken_at"])),
        local_date=str(mapping["local_date"]),
        utc_offset_minutes=int(mapping["utc_offset_minutes"]),
        trigger=str(mapping["trigger_kind"]),
        schema_version=int(mapping["schema_version"]),
        track_count=int(mapping["track_count"]),
        album_count=int(mapping["album_count"]),
        artist_count=int(mapping["artist_count"]),
        total_bytes=int(mapping["total_bytes"]),
        total_duration_seconds=float(mapping["total_duration_seconds"]),
        compute_milliseconds=int(mapping["compute_milliseconds"]),
        payload=document,
        selected=selected,
        changes=changes if isinstance(changes, dict) else None,
        totals=totals if isinstance(totals, dict) else None,
    )


__all__ = [
    "MAX_PAYLOAD_BYTES",
    "TABLE",
    "TRIGGERS",
    "LibraryStatisticsRepository",
    "NewSnapshot",
    "SnapshotRow",
    "format_taken_at",
    "parse_taken_at",
    "valid_metric_path",
]
