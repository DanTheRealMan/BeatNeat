"""The library statistics operations (0.8.4, part C): ``library.statistics.*``.

* ``library.statistics.snapshots.list`` (read-only): the snapshots in a time range, oldest first,
  each with its scalar columns, its ``changes`` and ``totals`` and the metric groups ``metrics``
  selects (read with ``json_extract`` in SQL, no payload parsed).
* ``library.statistics.snapshots.get`` (read-only): one snapshot, by id or the latest, whole.
* ``library.statistics.snapshots.take`` (writes the database): one ``manual`` snapshot now, then
  the retention. Refused, like every write, while this process cannot write: a server or desktop
  without the writer lease, recovering or draining; a one-shot ``automation call`` while another
  live process holds the lease (the snapshot is then that process's to take).
* ``library.statistics.trend`` (read-only): the latest snapshot compared with the one taken
  ``days`` ago (the latest at or before then; the oldest when none is that old), per metric, and
  the changes applied in between (the difference of the cumulative totals).

Times are stored in UTC; every document gives ``taken_at`` (UTC) and ``taken_at_local`` (this
process's local time) beside the taking process's ``local_date`` and ``utc_offset_minutes``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any, Final

from beatneat.application.library_statistics import (
    BITRATE_BANDS,
    CHANGE_KINDS,
    LENGTH_BANDS,
    METRIC_GROUPS,
    RETENTION_POLICIES,
    SCALARS,
    SCHEMA_VERSION,
    LibraryStatisticsMonitor,
    LibraryStatisticsService,
    local_time,
)
from beatneat.db.library_statistics_repository import (
    TRIGGERS,
    LibraryStatisticsRepository,
    SnapshotRow,
    valid_metric_path,
)

MAX_LIMIT: Final = 1_000
DEFAULT_LIMIT: Final = 500
MAX_METRICS: Final = 64
MAX_TREND_DAYS: Final = 3_650
# What the trend compares when ``metrics`` is not given (the Home tiles).
DEFAULT_TREND_METRICS: Final[tuple[str, ...]] = (
    "identification",
    "covers",
    "duplicates",
    "proposals.pipeline",
)
ALL_METRICS: Final = "all"


def _metrics(value: object, *, default: Sequence[str] = ()) -> tuple[str, ...] | None:
    """The metric paths asked for: ``None`` for all (``["all"]``), else validated paths."""

    if value is None:
        return tuple(default)
    if not isinstance(value, list) or len(value) > MAX_METRICS:
        raise ValueError(f"metrics must be a list of at most {MAX_METRICS} metric paths.")
    if value == [ALL_METRICS]:
        return None
    for item in value:
        if not isinstance(item, str) or not valid_metric_path(item):
            raise ValueError(
                "Each metric path is a metric group or a key below it, lower-case words joined "
                f"by dots (for example 'formats' or 'formats.counts'): {item!r}. Groups: "
                + ", ".join(METRIC_GROUPS)
                + f"; or ['{ALL_METRICS}']."
            )
    return tuple(dict.fromkeys(value))


def _moment(value: object, name: str, *, end_of_day: bool, zone: tzinfo | None) -> datetime | None:
    """An ISO 8601 time (naive: local time) or a local date (its start, or its end)."""

    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be an ISO 8601 date or date-time.")
    text = value.strip()
    try:
        if len(text) == 10:
            day = date.fromisoformat(text)
            local = datetime.combine(day, time.max if end_of_day else time.min)
            return _as_local(local, zone).astimezone(UTC)
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{name} must be an ISO 8601 date or date-time: {value!r}") from exc
    if moment.tzinfo is None:
        moment = _as_local(moment, zone)
    return moment.astimezone(UTC)


def _as_local(moment: datetime, zone: tzinfo | None) -> datetime:
    return moment.replace(tzinfo=zone) if zone is not None else moment.astimezone()


def _int(value: object, name: str, *, default: int, minimum: int, maximum: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer from {minimum} to {maximum}.")
    return value


def _bool(value: object, name: str, *, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be true or false.")
    return value


def _triggers(value: object) -> tuple[str, ...] | None:
    if value is None:
        return None
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(item, str) or item not in TRIGGERS for item in value)
    ):
        raise ValueError("triggers must be a non-empty list of: " + ", ".join(TRIGGERS) + ".")
    return tuple(dict.fromkeys(value))


def _pick(metrics: Mapping[str, Any], path: str) -> Any:
    value: Any = metrics
    for part in path.split("."):
        if not isinstance(value, Mapping) or part not in value:
            return None
        value = value[part]
    return value


def _nest(selected: Mapping[str, Any]) -> dict[str, Any]:
    """Selected paths as one nested document (``formats.counts`` under ``formats``)."""

    nested: dict[str, Any] = {}
    for path in sorted(selected, key=lambda item: item.count(".")):
        parts = path.split(".")
        target = nested
        for part in parts[:-1]:
            existing = target.get(part)
            if not isinstance(existing, dict):
                existing = {}
                target[part] = existing
            target = existing
        if not isinstance(target.get(parts[-1]), dict):
            target[parts[-1]] = selected[path]
    return nested


def _numeric_leaves(value: Any, prefix: str) -> dict[str, float | int]:
    if isinstance(value, bool):
        return {}
    if isinstance(value, int | float):
        return {prefix: value}
    if isinstance(value, Mapping):
        leaves: dict[str, float | int] = {}
        for key, item in value.items():
            leaves.update(_numeric_leaves(item, f"{prefix}.{key}" if prefix else str(key)))
        return leaves
    return {}


class LibraryStatisticsOperations:
    """Transport-neutral argument checks and documents of ``library.statistics.*``."""

    def __init__(
        self,
        service: LibraryStatisticsService,
        *,
        admit_write: Callable[[], None],
        monitor: Callable[[], LibraryStatisticsMonitor | None] = lambda: None,
        retention: Callable[[], str] = lambda: "standard",
        zone: tzinfo | None = None,
    ) -> None:
        self._service = service
        self._admit_write = admit_write
        self._monitor = monitor
        self._retention = retention
        self._zone = zone

    # ---- documents --------------------------------------------------------------------------
    def _document(self, row: SnapshotRow, *, metrics: dict[str, Any] | None) -> dict[str, Any]:
        document: dict[str, Any] = {
            "id": row.id,
            "taken_at": row.taken_at.isoformat(),
            "taken_at_local": local_time(row.taken_at, self._zone),
            "local_date": row.local_date,
            "utc_offset_minutes": row.utc_offset_minutes,
            "trigger": row.trigger,
            "schema_version": row.schema_version,
            "track_count": row.track_count,
            "album_count": row.album_count,
            "artist_count": row.artist_count,
            "total_bytes": row.total_bytes,
            "total_duration_seconds": row.total_duration_seconds,
            "compute_milliseconds": row.compute_milliseconds,
            "changes": row.changes,
            "totals": row.totals,
        }
        if metrics is not None:
            document["metrics"] = metrics
        return document

    def _whole(self, row: SnapshotRow, paths: tuple[str, ...] | None) -> dict[str, Any]:
        payload = row.payload or {}
        stored = payload.get("metrics")
        everything: dict[str, Any] = stored if isinstance(stored, dict) else {}
        metrics = (
            dict(everything)
            if paths is None
            else _nest({path: _pick(everything, path) for path in paths})
        )
        document = self._document(row, metrics=metrics)
        document["previous_id"] = payload.get("previous_id")
        document["marks_reset"] = bool(payload.get("marks_reset", False))
        return document

    def _collection(self) -> dict[str, Any]:
        monitor = self._monitor()
        retention = self._retention()
        policy = RETENTION_POLICIES.get(retention)
        return {
            "retention": {
                "setting": "library_statistics_retention",
                "value": retention,
                "keep_all_days": None if policy is None else policy.keep_all_days,
                "daily_until_days": None if policy is None else policy.daily_days,
            },
            "monitor": None if monitor is None else monitor.document(),
            "triggers": list(TRIGGERS),
            "schema_version": SCHEMA_VERSION,
        }

    # ---- operations -------------------------------------------------------------------------
    def list_snapshots(
        self,
        *,
        since: object = None,
        until: object = None,
        metrics: object = None,
        triggers: object = None,
        limit: object = None,
        offset: object = None,
        newest_first: object = None,
    ) -> dict[str, Any]:
        start = _moment(since, "since", end_of_day=False, zone=self._zone)
        end = _moment(until, "until", end_of_day=True, zone=self._zone)
        if start is not None and end is not None and start > end:
            raise ValueError("since must not be after until.")
        paths = _metrics(metrics)
        chosen = _triggers(triggers)
        page_limit = _int(limit, "limit", default=DEFAULT_LIMIT, minimum=1, maximum=MAX_LIMIT)
        page_offset = _int(offset, "offset", default=0, minimum=0, maximum=10_000_000)
        descending = _bool(newest_first, "newest_first", default=False)
        with self._service.session() as session:
            repository = LibraryStatisticsRepository(session)
            total = repository.count(since=start, until=end, triggers=chosen)
            rows = repository.page(
                since=start,
                until=end,
                triggers=chosen,
                metric_paths=() if paths is None else paths,
                whole_payload=paths is None,
                with_changes=True,
                limit=page_limit,
                offset=page_offset,
                descending=descending,
            )
        items = [
            self._document(
                row,
                metrics=(
                    dict((row.payload or {}).get("metrics") or {})
                    if paths is None
                    else (_nest(row.selected) if paths else None)
                ),
            )
            for row in rows
        ]
        return {
            "items": items,
            "count": len(items),
            "total": total,
            "limit": page_limit,
            "offset": page_offset,
            "newest_first": descending,
            "since": None if start is None else start.isoformat(),
            "until": None if end is None else end.isoformat(),
            "metrics": "all" if paths is None else list(paths),
            "scalars": list(SCALARS),
            "metric_groups": list(METRIC_GROUPS),
            "change_kinds": list(CHANGE_KINDS),
            "band_order": {"bitrate_bands": list(BITRATE_BANDS), "lengths": list(LENGTH_BANDS)},
            "collection": self._collection(),
        }

    def get_snapshot(
        self, *, snapshot_id: object = None, latest: object = None, metrics: object = None
    ) -> dict[str, Any]:
        wants_latest = _bool(latest, "latest", default=snapshot_id is None)
        if (snapshot_id is not None) == wants_latest:
            raise ValueError("Give snapshot_id or latest (true), not both and not neither.")
        identifier = (
            None
            if snapshot_id is None
            else _int(snapshot_id, "snapshot_id", default=0, minimum=1, maximum=2**62)
        )
        paths = _metrics(metrics, default=())
        with self._service.session() as session:
            repository = LibraryStatisticsRepository(session)
            row = (
                repository.latest(payload=True)
                if identifier is None
                else repository.get(identifier, payload=True)
            )
        if row is None:
            if identifier is not None:
                raise ValueError(f"No library statistics snapshot has the id {identifier}.")
            return {"snapshot": None, "collection": self._collection()}
        return {
            "snapshot": self._whole(row, paths if paths else None),
            "collection": self._collection(),
        }

    def take_snapshot(self, *, metrics: object = None) -> dict[str, Any]:
        paths = _metrics(metrics, default=())
        self._admit_write()
        taken = self._service.take("manual")
        return {
            "snapshot": self._whole(taken.row, paths if paths else None),
            "thinned": taken.thinned,
            "collection": self._collection(),
        }

    def trend(self, *, days: object = None, metrics: object = None) -> dict[str, Any]:
        span = _int(days, "days", default=7, minimum=1, maximum=MAX_TREND_DAYS)
        paths = _metrics(metrics, default=DEFAULT_TREND_METRICS)
        with self._service.session() as session:
            repository = LibraryStatisticsRepository(session)
            latest = repository.latest(payload=True)
            baseline = None
            if latest is not None:
                target = latest.taken_at - timedelta(days=span)
                baseline = repository.latest_at_or_before(target, payload=True)
                if baseline is None:
                    oldest = repository.oldest(payload=True)
                    baseline = None if oldest is None or oldest.id == latest.id else oldest
        result: dict[str, Any] = {
            "days": span,
            "latest": None,
            "baseline": None,
            "baseline_complete": False,
            "span_days": None,
            "deltas": {},
            "applied": None,
            "metrics": "all" if paths is None else list(paths),
            "collection": self._collection(),
        }
        if latest is None:
            result["message"] = (
                "No library statistics snapshot yet. The writer saves the first within a "
                "minute of starting. You can also request a snapshot now."
            )
            return result
        result["latest"] = self._whole(latest, paths)
        values_now = self._trend_values(latest, paths)
        if baseline is None:
            result["message"] = "Only one snapshot so far: there is nothing to compare with yet."
            result["deltas"] = {
                name: {"latest": value, "baseline": None, "change": None, "percent": None}
                for name, value in values_now.items()
            }
            return result
        result["baseline"] = self._whole(baseline, paths)
        result["baseline_complete"] = baseline.taken_at <= latest.taken_at - timedelta(days=span)
        result["span_days"] = round(
            (latest.taken_at - baseline.taken_at).total_seconds() / 86_400, 3
        )
        values_then = self._trend_values(baseline, paths)
        deltas: dict[str, Any] = {}
        for name in dict.fromkeys([*values_now, *values_then]):
            now_value = values_now.get(name)
            then_value = values_then.get(name)
            change = (
                None
                if now_value is None or then_value is None
                else round(now_value - then_value, 3)
            )
            percent = (
                None if change is None or not then_value else round(change / then_value * 100.0, 2)
            )
            deltas[name] = {
                "latest": now_value,
                "baseline": then_value,
                "change": change,
                "percent": percent,
            }
        result["deltas"] = deltas
        result["applied"] = {
            kind: int((latest.totals or {}).get(kind, 0) or 0)
            - int((baseline.totals or {}).get(kind, 0) or 0)
            for kind in CHANGE_KINDS
        }
        return result

    @staticmethod
    def _trend_values(row: SnapshotRow, paths: tuple[str, ...] | None) -> dict[str, float | int]:
        values: dict[str, float | int] = {name: getattr(row, name) for name in SCALARS}
        metrics = (row.payload or {}).get("metrics") or {}
        if paths is None:
            values.update(_numeric_leaves(metrics, ""))
            return values
        for path in paths:
            values.update(_numeric_leaves(_pick(metrics, path), path))
        return values


__all__ = [
    "ALL_METRICS",
    "DEFAULT_TREND_METRICS",
    "MAX_LIMIT",
    "LibraryStatisticsOperations",
]
