"""The journal of albums moved without a copy (migration 0194_move_journal).

One immutable plan document per operation and append-only events that refer to it by member
ordinal. The schema's triggers refuse gaps, replays, a commit before every member is verified, a
rollback before every moved member is back, and a second Undo.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory

type MovePhase = Literal[
    "INTENT",
    "MEMBER_MOVED",
    "COMMITTED",
    "REVERSING",
    "MEMBER_RETURNED",
    "ROLLED_BACK",
    "RECOVERY_REQUIRED",
    "KEPT",
]
type MoveKind = Literal["move", "undo"]

OPEN_PHASES: Final = ("INTENT", "MEMBER_MOVED", "REVERSING", "MEMBER_RETURNED")
FINAL_PHASES: Final = ("COMMITTED", "ROLLED_BACK", "RECOVERY_REQUIRED", "KEPT")


@dataclass(frozen=True, slots=True)
class MoveEvent:
    sequence: int
    event_index: int
    phase: MovePhase
    member_ordinal: int | None
    details: dict[str, object]
    occurred_at: int


@dataclass(frozen=True, slots=True)
class StoredMove:
    """A plan row with its events, oldest first. ``document`` is not yet validated."""

    operation_id: str
    kind: MoveKind
    parent_operation_id: str | None
    run_id: str | None
    album_key: str
    plan_digest: str
    document: dict[str, object]
    member_count: int
    created_at: int
    events: tuple[MoveEvent, ...]

    @property
    def last(self) -> MoveEvent:
        return self.events[-1]

    @property
    def open(self) -> bool:
        return self.last.phase in OPEN_PHASES

    @property
    def reversing(self) -> bool:
        return any(event.phase == "REVERSING" for event in self.events)

    def ordinals(self, phase: MovePhase) -> frozenset[int]:
        return frozenset(
            event.member_ordinal
            for event in self.events
            if event.phase == phase and event.member_ordinal is not None
        )


_INSERT_PLAN = text("""
    INSERT INTO album_move_plans (operation_id, kind, parent_operation_id, run_id, album_key,
        plan_digest, plan_document, member_count, created_at)
    VALUES (:operation_id, :kind, :parent, :run_id, :album_key, :digest, :document, :members,
        :created_at)
""")
_INSERT_EVENT = text("""
    INSERT INTO album_move_events (operation_id, event_index, phase, member_ordinal, details,
        occurred_at)
    VALUES (:operation_id,
        coalesce((SELECT max(event_index)+1 FROM album_move_events
            WHERE operation_id=:operation_id), 1),
        :phase, :ordinal, :details, :occurred_at)
""")
_PLAN = text("SELECT * FROM album_move_plans WHERE operation_id=:operation_id")
_EVENTS = text("""
    SELECT sequence, event_index, phase, member_ordinal, details, occurred_at
    FROM album_move_events WHERE operation_id=:operation_id ORDER BY event_index
""")
_HEADS = text("""
    SELECT e.operation_id FROM album_move_events AS e
    WHERE e.phase IN (:a, :b, :c, :d)
      AND NOT EXISTS (SELECT 1 FROM album_move_events AS n
          WHERE n.operation_id=e.operation_id AND n.event_index>e.event_index)
    ORDER BY e.sequence
""")
_CHILDREN = text("""
    SELECT p.operation_id, (SELECT phase FROM album_move_events
        WHERE operation_id=p.operation_id ORDER BY event_index DESC LIMIT 1) AS phase
    FROM album_move_plans AS p WHERE p.parent_operation_id=:operation_id ORDER BY p.created_at
""")


_CREATED = text("""
    SELECT DISTINCT made.value
    FROM album_move_events AS e, json_each(e.details, '$.created') AS made
    WHERE json_type(e.details, '$.created') = 'array'
""")


def load_in(session: Session, operation_id: str) -> StoredMove | None:
    """One operation's plan and events, in the caller's transaction."""
    row = session.execute(_PLAN, {"operation_id": operation_id}).mappings().first()
    if row is None:
        return None
    events = tuple(
        MoveEvent(
            sequence=int(event["sequence"]),
            event_index=int(event["event_index"]),
            phase=event["phase"],
            member_ordinal=event["member_ordinal"],
            details=json.loads(event["details"]),
            occurred_at=int(event["occurred_at"]),
        )
        for event in session.execute(_EVENTS, {"operation_id": operation_id}).mappings()
    )
    document = json.loads(row["plan_document"])
    return StoredMove(
        operation_id=row["operation_id"],
        kind=row["kind"],
        parent_operation_id=row["parent_operation_id"],
        run_id=row["run_id"],
        album_key=row["album_key"],
        plan_digest=row["plan_digest"],
        document=document if isinstance(document, dict) else {},
        member_count=int(row["member_count"]),
        created_at=int(row["created_at"]),
        events=events,
    )


def _json(value: Mapping[str, object]) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def record_intent(
    session: Session,
    *,
    operation_id: str,
    kind: MoveKind,
    parent_operation_id: str | None,
    run_id: str | None,
    album_key: str,
    plan_digest: str,
    document: Mapping[str, object],
    member_count: int,
) -> None:
    """The plan row and its INTENT event, in the caller's transaction."""
    now = time.time_ns()
    session.execute(
        _INSERT_PLAN,
        {
            "operation_id": operation_id,
            "kind": kind,
            "parent": parent_operation_id,
            "run_id": run_id,
            "album_key": album_key,
            "digest": plan_digest,
            "document": _json(document),
            "members": member_count,
            "created_at": now,
        },
    )
    append_in(session, operation_id, "INTENT", details={"by": kind})


def append_in(
    session: Session,
    operation_id: str,
    phase: MovePhase,
    *,
    ordinal: int | None = None,
    details: Mapping[str, object] | None = None,
) -> None:
    session.execute(
        _INSERT_EVENT,
        {
            "operation_id": operation_id,
            "phase": phase,
            "ordinal": ordinal,
            "details": _json(details or {}),
            "occurred_at": time.time_ns(),
        },
    )


class MoveJournal:
    def __init__(self, factory: SessionFactory) -> None:
        self.factory = factory

    def append(
        self,
        operation_id: str,
        phase: MovePhase,
        *,
        ordinal: int | None = None,
        details: Mapping[str, object] | None = None,
    ) -> None:
        with self.factory.begin() as session:
            append_in(session, operation_id, phase, ordinal=ordinal, details=details)

    def load(self, operation_id: str) -> StoredMove | None:
        with self.factory() as session:
            return load_in(session, operation_id)

    def created_folders(self) -> tuple[str, ...]:
        """Every folder a move of the core recorded as made by itself (``details.created``)."""
        with self.factory() as session:
            rows = session.execute(_CREATED)
            return tuple(str(row[0]) for row in rows if isinstance(row[0], str))

    def heads(self, phases: tuple[str, ...]) -> tuple[str, ...]:
        padded = (*phases, *(phases[-1],) * (4 - len(phases)))
        with self.factory() as session:
            rows = session.execute(_HEADS, dict(zip("abcd", padded, strict=True)))
            return tuple(str(row[0]) for row in rows)

    def unfinished(self) -> tuple[str, ...]:
        return self.heads(OPEN_PHASES)

    def needing_attention(self) -> tuple[str, ...]:
        return self.heads(("RECOVERY_REQUIRED",))

    def children(self, operation_id: str) -> tuple[tuple[str, str | None], ...]:
        with self.factory() as session:
            rows = session.execute(_CHILDREN, {"operation_id": operation_id})
            return tuple((str(row[0]), row[1]) for row in rows)


def in_flight_paths(session: Session) -> tuple[tuple[str, str], ...]:
    """(source, target) of every member of an album that has an intent and has not committed or
    gone back, the recorded case-only intermediate names included.

    For Navidrome's selective scans. An album waiting for a person (``RECOVERY_REQUIRED``) still
    counts: its files are in no known place. Raises ValueError for a document that cannot be read:
    it cannot rule a move out.
    """
    rows = session.execute(
        text("""
        SELECT p.plan_document FROM album_move_plans AS p
        WHERE p.operation_id IN (
            SELECT e.operation_id FROM album_move_events AS e
            WHERE e.phase IN ('INTENT','MEMBER_MOVED','REVERSING','MEMBER_RETURNED',
                'RECOVERY_REQUIRED')
              AND NOT EXISTS (SELECT 1 FROM album_move_events AS n
                  WHERE n.operation_id=e.operation_id AND n.event_index>e.event_index))
        """)
    )
    found: list[tuple[str, str]] = []
    for (text_document,) in rows:
        try:
            document = json.loads(text_document)
            members = document["plan"]["members"]
            intermediates = document.get("intermediates", {})
            for member in members:
                source, target = member["source"], member["target"]
                if not isinstance(source, str) or not isinstance(target, str):
                    raise TypeError(source, target)
                found.append((source, target))
                step = intermediates.get(str(member["ordinal"]))
                if step is not None:
                    found.append((str(step), target))
        except (KeyError, TypeError, AttributeError) as error:
            raise ValueError("An album move in flight cannot be read.") from error
    return tuple(found)


__all__ = [
    "FINAL_PHASES",
    "OPEN_PHASES",
    "MoveEvent",
    "MoveJournal",
    "MoveKind",
    "MovePhase",
    "StoredMove",
    "append_in",
    "in_flight_paths",
    "load_in",
    "record_intent",
]
