"""Append-only companion creation state and exact restart evidence."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, cast

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory
from beatneat.db.models import (
    ArtworkExecutionSnapshotModel,
    ArtworkTransactionEventModel,
    CompanionCreationEventModel,
    CoverCompanionCopyAuthorizationModel,
)

CompanionEventType = Literal[
    "INTENT_RECORDED",
    "PREPARED",
    "PUBLISHED",
    "COMMITTED",
    "ABORTED",
    "UNDO_INTENT",
    "UNDO_ABORTED",
    "UNDONE",
    "RECOVERY_REQUIRED",
]
_ALLOWED: dict[str | None, frozenset[str]] = {
    None: frozenset({"INTENT_RECORDED"}),
    "INTENT_RECORDED": frozenset({"PREPARED", "ABORTED", "RECOVERY_REQUIRED"}),
    "PREPARED": frozenset({"PUBLISHED", "ABORTED", "RECOVERY_REQUIRED"}),
    "PUBLISHED": frozenset({"COMMITTED", "ABORTED", "RECOVERY_REQUIRED"}),
    "COMMITTED": frozenset({"UNDO_INTENT"}),
    "UNDO_ABORTED": frozenset({"UNDO_INTENT"}),
    "UNDO_INTENT": frozenset({"UNDONE", "UNDO_ABORTED", "RECOVERY_REQUIRED"}),
}
_PENDING = ("INTENT_RECORDED", "PREPARED", "PUBLISHED", "UNDO_INTENT")


def _artwork_started(session: Session, decision_id: str, operation_id: str) -> bool:
    events = ArtworkTransactionEventModel
    return (
        session.scalar(
            select(events.operation_id)
            .where(
                or_(
                    events.review_decision_id == decision_id,
                    events.operation_id == operation_id,
                )
            )
            .limit(1)
        )
        is not None
    )


@dataclass(frozen=True, slots=True)
class CompanionCreationEvent:
    sequence: int
    occurred_at: datetime
    operation_id: str
    parent_operation_id: str
    event_type: CompanionEventType
    plan_document: str
    details: dict[str, object]


class CompanionCreationEventStore:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    @property
    def session_factory(self) -> SessionFactory:
        return self._session_factory

    def authorize_cover_copy(
        self,
        *,
        authority: str,
        parent_decision_id: str,
        parent_operation_id: str,
        parent_source: str,
        plan_document: str,
    ) -> None:
        """Bind one exact image plan to a written track's still-unused artwork consent."""
        plan = json.loads(plan_document)
        if (
            not isinstance(plan, dict)
            or plan.get("authority") != authority
            or plan.get("kind") not in {"cover_front", "cover_back", "cover_disc"}
            or plan.get("owner") == parent_source
        ):
            raise ValueError("Cover copies require exact current image-only authority.")
        with self._session_factory.begin() as session:
            snapshot = session.get(ArtworkExecutionSnapshotModel, parent_decision_id)
            if (
                snapshot is None
                or snapshot.source_path != parent_source
                or not snapshot.apply_authorized
                or _artwork_started(session, parent_decision_id, parent_operation_id)
            ):
                raise ValueError("Cover copies require exact current image-only authority.")
            session.add(
                CoverCompanionCopyAuthorizationModel(
                    id=authority,
                    parent_decision_id=parent_decision_id,
                    parent_operation_id=parent_operation_id,
                    parent_source=parent_source,
                    plan_document=plan_document,
                )
            )

    def append(
        self,
        *,
        operation_id: str,
        parent_operation_id: str,
        event_type: CompanionEventType,
        plan_document: str,
        details: dict[str, object] | None = None,
    ) -> CompanionCreationEvent:
        if any(
            re.fullmatch(r"[0-9a-f]{32}", key) is None
            for key in (
                operation_id,
                parent_operation_id,
            )
        ):
            raise ValueError("Companion operation IDs are invalid.")
        proof = details or {}
        if event_type in {"PREPARED", "PUBLISHED"} and (
            type(proof.get("device")) is not int or type(proof.get("inode")) is not int
        ):
            raise ValueError("Companion publication requires exact file object proof.")
        undo = proof.get("parent_undo")
        if event_type == "UNDO_INTENT" and (
            not isinstance(undo, str) or re.fullmatch(r"[0-9a-f]{32}", undo) is None
        ):
            raise ValueError("Companion Undo requires its exact parent operation.")
        with self._session_factory.begin() as session:
            model = CompanionCreationEventModel
            previous = session.scalar(
                select(model)
                .where(model.operation_id == operation_id)
                .order_by(model.event_index.desc())
                .limit(1)
            )
            state = None if previous is None else previous.event_type
            if event_type not in _ALLOWED.get(state, ()) or (
                previous is not None
                and (
                    previous.plan_document != plan_document
                    or previous.parent_operation_id != parent_operation_id
                )
            ):
                raise ValueError("The companion event changed its plan or transaction phase.")
            if previous is None:
                self._require_unused_cover_copy(session, plan_document, parent_operation_id)
            row = model(
                operation_id=operation_id,
                parent_operation_id=parent_operation_id,
                event_index=1 if previous is None else previous.event_index + 1,
                event_type=event_type,
                plan_document=plan_document,
                details_document=json.dumps(
                    details or {},
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                ),
                occurred_at=datetime.now(UTC),
            )
            session.add(row)
            session.flush()
            return _event(row)

    @staticmethod
    def _require_unused_cover_copy(
        session: Session, plan_document: str, parent_operation_id: str
    ) -> None:
        plan = json.loads(plan_document)
        authority = plan.get("authority") if isinstance(plan, dict) else None
        if not isinstance(authority, str):
            return  # The ordinary companion guard validates the rest.
        copy = session.get(CoverCompanionCopyAuthorizationModel, authority)
        if copy is None:
            return
        if (
            copy.parent_operation_id != parent_operation_id
            or copy.plan_document != plan_document
            or _artwork_started(session, copy.parent_decision_id, parent_operation_id)
        ):
            raise ValueError("The companion does not match its current copy authority.")
        event = CompanionCreationEventModel
        used = session.scalar(
            select(event.operation_id)
            .where(
                event.parent_operation_id == parent_operation_id,
                func.json_extract(event.plan_document, "$.authority") == authority,
            )
            .limit(1)
        )
        if used is not None:
            raise ValueError("The companion copy authority was already used.")

    def load(self, operation_id: str) -> tuple[CompanionCreationEvent, ...]:
        model = CompanionCreationEventModel
        with self._session_factory() as session:
            return tuple(
                _event(row)
                for row in session.scalars(
                    select(model)
                    .where(model.operation_id == operation_id)
                    .order_by(model.event_index)
                )
            )

    def for_parent(self, parent_operation_id: str) -> tuple[CompanionCreationEvent, ...]:
        model = CompanionCreationEventModel
        with self._session_factory() as session:
            return tuple(
                _event(row)
                for row in session.scalars(
                    select(model)
                    .where(model.parent_operation_id == parent_operation_id)
                    .order_by(model.sequence)
                )
            )

    def pending(self) -> tuple[CompanionCreationEvent, ...]:
        model = CompanionCreationEventModel
        latest = select(func.max(model.sequence)).group_by(model.operation_id)
        with self._session_factory() as session:
            return tuple(
                _event(row)
                for row in session.scalars(
                    select(model)
                    .where(model.sequence.in_(latest), model.event_type.in_(_PENDING))
                    .order_by(model.sequence)
                )
            )

    def recent(self, *, limit: int) -> tuple[CompanionCreationEvent, ...]:
        if not 1 <= limit <= 1000:
            raise ValueError("Companion event limit must be between 1 and 1000.")
        model = CompanionCreationEventModel
        with self._session_factory() as session:
            return tuple(
                _event(row)
                for row in session.scalars(
                    select(model).order_by(model.sequence.desc()).limit(limit)
                )
            )


def _event(model: CompanionCreationEventModel) -> CompanionCreationEvent:
    return CompanionCreationEvent(
        sequence=model.sequence,
        occurred_at=model.occurred_at.replace(tzinfo=UTC),
        operation_id=model.operation_id,
        parent_operation_id=model.parent_operation_id,
        event_type=cast(CompanionEventType, model.event_type),
        plan_document=model.plan_document,
        details=cast(dict[str, object], json.loads(model.details_document)),
    )
