"""Append-only visible workflow outcomes, including preflight failures."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Literal, NamedTuple, cast
from uuid import uuid4

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session, aliased, sessionmaker

from beatneat.db.models import WorkflowActivityEventModel

WorkflowOperationKind = Literal[
    "metadata_apply",
    "bulk_apply",
    "artwork_embed",
    "research",
    "plex_sync",
    "full_auto",
    "backup_clear",
    # 0.8.x (unreleased, migration 0086): a tool run that left files out (one row per run).
    "tool_run",
]
WorkflowEventType = Literal["STARTED", "COMPLETED", "FAILED", "CANCELLED", "BLOCKED"]
WorkflowTimingProfile = Literal["library_process", "fingerprint", "identify", "deep_research"]
PLEX_RECEIPT = "plex-sync/"
_ALBUMS = PLEX_RECEIPT + "albums/"
_DEEP_RESEARCH_COUNT = re.compile(r"(?P<count>\d[\d,]*)\s+deeply researched", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class WorkflowActivityEvent:
    sequence: int
    operation_id: str
    event_index: int
    operation_kind: WorkflowOperationKind
    event_type: WorkflowEventType
    source_path: str
    message: str
    occurred_at: datetime


class PlexAlbumListing(NamedTuple):
    """Read-only evidence under a sync run. A blank destination means no move was planned."""

    key: str
    home: str
    titled: bool
    artist: str
    album: str
    joins: str


class WorkflowActivityEventStore:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def append(
        self,
        *,
        operation_kind: WorkflowOperationKind,
        event_type: WorkflowEventType,
        source_path: Path | str,
        message: str,
        operation_id: str,
        occurred_at: datetime | None = None,
        fence: Callable[[Session], bool] | None = None,
    ) -> WorkflowActivityEvent:
        clean_path = str(source_path).strip() or "No file selected"
        clean_message = " ".join(message.split()).strip()[:4096]
        if len(operation_id) != 32 or any(c not in "0123456789abcdef" for c in operation_id):
            raise ValueError("Workflow activity ID must be 32 lowercase hexadecimal characters.")
        if not clean_message:
            raise ValueError("Workflow activity message must not be blank.")
        with self._session_factory.begin() as session:
            if fence is not None and not fence(session):
                raise ValueError("The database writer has changed.")
            previous = session.scalars(
                select(WorkflowActivityEventModel)
                .where(WorkflowActivityEventModel.operation_id == operation_id)
                .order_by(WorkflowActivityEventModel.event_index.desc())
            ).first()
            if previous is None:
                event_index = 0
            else:
                if previous.operation_kind != operation_kind or previous.source_path != clean_path:
                    raise ValueError("Workflow transition scope does not match its operation.")
                if previous.event_type != "STARTED" or event_type == "STARTED":
                    raise ValueError("Workflow operation already has a terminal outcome.")
                event_index = previous.event_index + 1
            model = WorkflowActivityEventModel(
                operation_id=operation_id,
                event_index=event_index,
                operation_kind=operation_kind,
                event_type=event_type,
                source_path=clean_path,
                message=clean_message,
                occurred_at=(occurred_at or datetime.now(UTC)).astimezone(UTC),
            )
            session.add(model)
            session.flush()
            return _event(model)

    def list_recent(
        self, *, limit: int = 100, include_boundary: bool = False
    ) -> tuple[WorkflowActivityEvent, ...]:
        """Read the newest events, optionally with one older event to report the cutoff."""
        if not 1 <= limit <= 1000:
            raise ValueError("Workflow activity limit must be between 1 and 1000.")
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(WorkflowActivityEventModel)
                    .where(
                        (WorkflowActivityEventModel.operation_kind != "plex_sync")
                        | ~WorkflowActivityEventModel.source_path.startswith(PLEX_RECEIPT)
                    )
                    .order_by(WorkflowActivityEventModel.sequence.desc())
                    .limit(limit + int(include_boundary))
                )
            )
        return tuple(_event(model) for model in models)

    def record_plex_albums(
        self, run: str, batch: str, listings: dict[str, PlexAlbumListing]
    ) -> None:
        """Commit a comparison or scan's first listings together before dispatch.

        These are private receipt details, outside the visible per-field messages. The run
        identifies the continuation and the batch identifies its existing STARTED receipts.
        """
        if not listings:
            return
        now = datetime.now(UTC)
        with self._session_factory.begin() as session:
            session.execute(
                insert(WorkflowActivityEventModel),
                [
                    dict(
                        operation_id=uuid4().hex,
                        event_index=0,
                        operation_kind="plex_sync",
                        event_type="BLOCKED",
                        source_path=f"{_ALBUMS}{run}/{batch}/{path}",
                        message=json.dumps(entry, ensure_ascii=False),
                        occurred_at=now,
                    )
                    for path, entry in listings.items()
                ],
            )

    def plex_album_history(
        self, run: str, previous: str | None = None
    ) -> tuple[dict[str, PlexAlbumListing], set[str]]:
        """First listings and requested moves across this run's own earlier segments only."""
        from beatneat.db.operation_run_repository import OperationRunRepository

        model = WorkflowActivityEventModel
        first: dict[str, PlexAlbumListing] = {}
        asked: set[str] = set()
        with self._session_factory() as session:
            runs = {run}
            repository = OperationRunRepository(session.connection())
            while previous and previous not in runs:
                runs.add(previous)
                row = repository.get(previous)
                previous = (row.progress or {}).get("resumed_from") if row else None
            batches: set[str] = set()
            entries = (
                select(model.source_path, model.message)
                .where(
                    model.operation_kind == "plex_sync",
                    model.source_path.startswith(_ALBUMS),
                    func.substr(model.source_path, len(_ALBUMS) + 1, 32).in_(runs),
                )
                .order_by(model.sequence)
            )
            for scope, message in session.execute(entries):
                owner, batch, path = scope.removeprefix(_ALBUMS).split("/", 2)
                if owner in runs:
                    batches.add(batch)
                    first.setdefault(path, PlexAlbumListing(*json.loads(message)))
            requests = select(model.source_path).where(
                model.operation_kind == "plex_sync",
                model.event_type == "STARTED",
                model.source_path.startswith(PLEX_RECEIPT),
                func.substr(model.source_path, len(PLEX_RECEIPT) + 1, 32).in_(batches),
            )
            for scope in session.scalars(requests):
                batch, fields, path = scope.removeprefix(PLEX_RECEIPT).split("/", 2)
                if batch in batches and {"album", "album_artist"} <= set(fields.split(",")):
                    asked.add(path)
        return first, asked

    def plex_receipts(self, updates: Collection[str]) -> dict[str, dict[str, list[str]]]:
        """Newest evidence per field under its sync, independent of the workflow row limit."""
        if not updates:
            return {}
        model = WorkflowActivityEventModel
        query = (
            select(model.source_path, model.message)
            .where(
                model.operation_kind == "plex_sync",
                model.source_path.startswith(PLEX_RECEIPT),
                func.substr(model.source_path, len(PLEX_RECEIPT) + 1, 32).in_(updates),
            )
            .order_by(model.sequence.desc())
        )
        details: dict[str, dict[str, list[str]]] = {}
        seen: dict[tuple[str, str], set[str]] = {}
        with self._session_factory() as session:
            for scope, message in session.execute(query):
                batch, _, rest = scope.removeprefix(PLEX_RECEIPT).partition("/")
                fields, _, path = rest.partition("/")
                if batch not in updates or not fields or not path:
                    continue
                done = seen.setdefault((batch, path), set())
                keys = set(fields.split(","))
                if keys <= done:
                    continue
                done.update(keys)
                details.setdefault(batch, {}).setdefault(path, []).append(message)
        return details

    def unfinished_reported_tools(self, scope_prefix: str) -> tuple[WorkflowActivityEvent, ...]:
        """Find open tool events submitted to a writer by a client."""
        started = WorkflowActivityEventModel
        terminal = aliased(WorkflowActivityEventModel)
        # Client-reported maintenance IDs are namespaced UUID5s. Local maintenance uses UUID4.
        query = select(started).where(
            started.operation_kind == "tool_run",
            started.event_type == "STARTED",
            started.source_path.startswith(scope_prefix, autoescape=True),
            func.substr(started.operation_id, 13, 1) == "5",
            ~select(terminal.sequence)
            .where(terminal.operation_id == started.operation_id, terminal.event_index > 0)
            .exists(),
        )
        with self._session_factory() as session:
            return tuple(_event(model) for model in session.scalars(query))

    def unfinished(
        self, operation_kind: WorkflowOperationKind
    ) -> tuple[WorkflowActivityEvent, ...]:
        """The operations of one kind that started and have no end, oldest first."""
        started = WorkflowActivityEventModel
        terminal = aliased(WorkflowActivityEventModel)
        query = (
            select(started)
            .where(
                started.operation_kind == operation_kind,
                started.event_type == "STARTED",
                ~select(terminal.sequence)
                .where(terminal.operation_id == started.operation_id, terminal.event_index > 0)
                .exists(),
            )
            .order_by(started.sequence)
        )
        with self._session_factory() as session:
            return tuple(_event(model) for model in session.scalars(query))

    def historical_seconds_per_item(
        self,
        profile: WorkflowTimingProfile,
        *,
        sample_limit: int = 20,
    ) -> float | None:
        """Return the robust median duration from comparable completed operations."""

        if not 1 <= sample_limit <= 100:
            raise ValueError("Workflow timing sample limit must be between 1 and 100.")
        markers = {
            "library_process": "automated processing started",
            "fingerprint": "fingerprinting started",
            "identify": "identification started",
            "deep_research": "deep research started",
        }
        marker = markers[profile]
        events = self.list_recent(limit=1000)
        by_operation: dict[str, dict[str, WorkflowActivityEvent]] = {}
        for event in events:
            if event.operation_kind != "research":
                continue
            bucket = by_operation.setdefault(event.operation_id, {})
            bucket[event.event_type] = event
        samples: list[tuple[datetime, float]] = []
        automated_deep_samples: list[tuple[datetime, float]] = []
        for transitions in by_operation.values():
            started = transitions.get("STARTED")
            completed = transitions.get("COMPLETED")
            if started is None or completed is None:
                continue
            duration = (completed.occurred_at - started.occurred_at).total_seconds()
            if (
                profile == "deep_research"
                and "automated processing started" in started.message.casefold()
            ):
                match = _DEEP_RESEARCH_COUNT.search(completed.message)
                deep_count = 0 if match is None else int(match.group("count").replace(",", ""))
                if 0 < duration <= 7 * 24 * 60 * 60 and deep_count > 0:
                    # This deliberately includes the batch's cheaper stages, making the estimate
                    # conservative when a future batch reaches its expensive Deep Research lane.
                    automated_deep_samples.append((completed.occurred_at, duration / deep_count))
                continue
            if marker not in started.message.casefold():
                continue
            item_count = _workflow_scope_item_count(started.source_path)
            if 0 < duration <= 7 * 24 * 60 * 60 and item_count > 0:
                samples.append((completed.occurred_at, duration / item_count))
        if automated_deep_samples:
            samples = automated_deep_samples
        if not samples:
            return None
        recent = sorted(samples, key=lambda item: item[0], reverse=True)[:sample_limit]
        return float(median(seconds for _occurred_at, seconds in recent))


def _event(model: WorkflowActivityEventModel) -> WorkflowActivityEvent:
    occurred_at = model.occurred_at
    if occurred_at.tzinfo is None:
        occurred_at = occurred_at.replace(tzinfo=UTC)
    return WorkflowActivityEvent(
        sequence=model.sequence,
        operation_id=model.operation_id,
        event_index=model.event_index,
        operation_kind=cast(WorkflowOperationKind, model.operation_kind),
        event_type=cast(WorkflowEventType, model.event_type),
        source_path=model.source_path,
        message=model.message,
        occurred_at=occurred_at.astimezone(UTC),
    )


def _workflow_scope_item_count(source_path: str) -> int:
    normalized = " ".join(source_path.split()).casefold()
    if "library file" not in normalized and "library track" not in normalized:
        return 1
    first = normalized.split(maxsplit=1)[0]
    if not first.isascii() or not first.isdigit():
        return 1
    return max(1, min(int(first), 1_000_000))


def usual_seconds(
    factory: sessionmaker[Session], *profiles: WorkflowTimingProfile
) -> dict[str, float | None]:
    """How long one item took in earlier runs, or None: nothing waits for it, also when the
    history can't be read. Never on the window's thread (0.2 to 0.4 s with many runs)."""

    store = WorkflowActivityEventStore(factory)
    found: dict[str, float | None] = {}
    for profile in profiles:
        try:
            found[profile] = store.historical_seconds_per_item(profile)
        except Exception:
            found[profile] = None
    return found
