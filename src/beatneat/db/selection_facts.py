"""Selection details from the Library index. Three aggregates, in display order."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from itertools import batched
from typing import Any

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql import ColumnElement

from beatneat.db.models import IdentificationCandidateModel as Candidate
from beatneat.db.models import InventoryRecordModel as Track
from beatneat.db.proposal_continuity import current_candidate
from beatneat.db.repositories import (
    InventoryRepository,
    applied_record_ids,
    damaged_source_expression,
)
from beatneat.domain.library import InventoryFilter

FIELDS = ("artist", "album", "year", "genre", "title", "track_number")


def _state(session: Session) -> ColumnElement[str]:
    """Keep the track table's precedence, including applied changes taken back by Undo."""
    detail = func.coalesce(func.nullif(Track.error_message, ""), Track.unresolved_reason)
    written = (
        select(Candidate.inventory_record_id)
        .join(Track, current_candidate())
        .where(Candidate.status == "applied")
    )
    unreviewed = Track.review_state == "not_ready"
    return case(
        (
            or_(
                Track.metadata_state == "failed",
                Track.fingerprint_state == "failed",
                Track.provider_lookup_state == "failed_terminal",
                Track.identification_state == "failed",
                damaged_source_expression(),
                detail.like("%zero-filled%"),
                detail.like("%no recoverable mp4/m4a audio%"),
            ),
            "failed",
        ),
        (
            or_(
                Track.fingerprint_state == "blocked",
                Track.provider_lookup_state == "blocked",
                Track.identification_state == "blocked",
            ),
            "blocked",
        ),
        (Track.review_state == "approved", "approved"),
        (Track.review_state == "required", "ready"),
        (and_(unreviewed, Track.id.in_(applied_record_ids(session))), "applied"),
        (and_(unreviewed, Track.id.in_(written)), "undone"),
        (Track.provider_lookup_state == "failed_retryable", "retryable"),
        (Track.provider_lookup_state == "no_match", "no_match"),
        (
            or_(
                Track.identification_state.in_(("ambiguous", "unresolved")),
                Track.review_state == "rejected",
            ),
            "unresolved",
        ),
        (Track.metadata_state.in_(("pending", "reading")), "not_started"),
        (Track.identification_state == "identified", "up_to_date"),
        else_="read",
    )


def _matches(ids: Sequence[int]) -> ColumnElement[bool]:
    values = func.json_each(json.dumps(ids)).table_valued("value")
    return Track.id.in_(select(values.c.value))


def selection_parts(
    session: Session,
    *,
    inventory_filter: InventoryFilter | None = None,
    ids: Sequence[int] | None = None,
    excluded_ids: Sequence[int] = (),
) -> Iterator[dict[str, Any]]:
    """Yield small answers from one SQLite snapshot. An empty set of ids means no rows."""
    if ids is None and inventory_filter is None:
        raise ValueError("Choose songs or a Library filter.")
    connection = session.connection()
    driver = connection.connection.driver_connection
    if driver is None:
        raise RuntimeError("The Library is closed.")
    if not driver.in_transaction:
        connection.exec_driver_sql("BEGIN")
    where: list[ColumnElement[bool]] = []
    if inventory_filter is not None:
        predicate = InventoryRepository(session).filter_expression(inventory_filter)
        if predicate is not None:
            where.append(predicate)
    if ids is not None:
        where.append(_matches(ids))
    if excluded_ids:
        where.append(~_matches(excluded_ids))

    count, length, known, size = session.execute(
        select(
            func.count(Track.id),
            func.sum(Track.duration_seconds),
            func.count(Track.duration_seconds),
            func.sum(Track.size_bytes),
        ).where(*where)
    ).one()
    yield {
        "count": count,
        "duration_seconds": length or 0,
        "unknown_lengths": count - known,
        "size_bytes": size or 0,
        "missing": 0 if ids is None else len(set(ids)) - count,
    }

    # MIN and MAX ignore NULL. Count the known values too, so a partial tag never
    # appears as common. Group by display state, never by high-cardinality song titles.
    aggregates: list[Any] = []
    for field in FIELDS:
        value = getattr(Track, field)
        if field not in ("year", "track_number"):
            value = func.nullif(value, "")
        aggregates.extend((func.count(value), func.min(value), func.max(value)))
    state = _state(session).label("song_state")
    query = (
        select(
            state,
            func.count(Track.id),
            func.count().filter(Track.review_state.in_(("required", "approved"))),
            *aggregates,
        )
        .where(*where)
        .group_by("song_state")
    )
    states: dict[str, int] = {}
    review_count = 0
    known_tags = dict.fromkeys(FIELDS, 0)
    bounds: dict[str, set[Any]] = {key: set() for key in FIELDS}
    for key, number, waiting, *tags in session.execute(query):
        states[key] = number
        review_count += waiting
        for field, (amount, low, high) in zip(FIELDS, batched(tags, 3), strict=True):
            known_tags[field] += amount
            if amount:
                bounds[field].update((low, high))
    same = {
        key: next(iter(values))
        for key, values in bounds.items()
        if len(values) == 1 and known_tags[key] == count
    }
    yield {
        "same": same,
        "different": [k for k in FIELDS if known_tags[k] and k not in same],
        "states": states,
        "review_count": review_count,
    }

    artists, albums = session.execute(
        select(
            func.count(func.distinct(func.nullif(Track.artist, ""))),
            func.count(func.distinct(func.nullif(Track.album, ""))),
        ).where(*where)
    ).one()
    yield {"artists": artists, "albums": albums}
