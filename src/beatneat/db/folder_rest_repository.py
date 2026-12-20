"""Append-only record of the files that moved along with a whole album (0.9.2)."""

from __future__ import annotations

import json
import time
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import func, select

from beatneat.db.engine import SessionFactory
from beatneat.db.models import FolderRestEventModel

type FolderRestPhase = Literal[
    "PLANNED", "MOVING", "PLAYLISTS", "MOVED", "KEPT", "ABANDONED", "UNDO_PLANNED", "UNDONE"
]
# A start finishes or closes these. The others are outcomes.
OPEN_PHASES: Final = frozenset({"PLANNED", "MOVING", "PLAYLISTS", "UNDO_PLANNED"})
DOCUMENT_LIMIT: Final = 1_048_576


@dataclass(frozen=True, slots=True)
class FolderRestEvent:
    sequence: int
    operation_id: str
    event_index: int
    parent_operation_id: str
    phase: str
    plan: dict[str, object]
    details: dict[str, object]


class FolderRestStore:
    """One operation per write that moved an album's last song."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def append(
        self,
        operation_id: str,
        parent_operation_id: str,
        phase: FolderRestPhase,
        *,
        plan: Mapping[str, object] | None = None,
        details: Mapping[str, object] | None = None,
    ) -> None:
        with self._session_factory.begin() as session:
            index = session.scalar(
                select(func.max(FolderRestEventModel.event_index)).where(
                    FolderRestEventModel.operation_id == operation_id
                )
            )
            session.add(
                FolderRestEventModel(
                    operation_id=operation_id,
                    event_index=(index or 0) + 1,
                    parent_operation_id=parent_operation_id,
                    phase=phase,
                    plan_document=_text(plan or {}),
                    details_document=_text(details or {}),
                    occurred_at=time.time_ns(),
                )
            )

    def events(self, operation_id: str) -> tuple[FolderRestEvent, ...]:
        with self._session_factory() as session:
            rows = session.scalars(
                select(FolderRestEventModel)
                .where(FolderRestEventModel.operation_id == operation_id)
                .order_by(FolderRestEventModel.event_index)
            )
            return tuple(_event(row) for row in rows)

    def operation_of(self, parent_operation_id: str) -> str | None:
        with self._session_factory() as session:
            return session.scalar(
                select(FolderRestEventModel.operation_id)
                .where(FolderRestEventModel.parent_operation_id == parent_operation_id)
                .limit(1)
            )

    def latest_of(self, parents: Collection[str]) -> dict[str, FolderRestEvent]:
        """The last event of each write's files that moved along, by the write."""

        wanted = list(dict.fromkeys(parents))
        found: dict[str, FolderRestEvent] = {}
        with self._session_factory() as session:
            for start in range(0, len(wanted), 500):
                latest = (
                    select(func.max(FolderRestEventModel.sequence))
                    .where(
                        FolderRestEventModel.parent_operation_id.in_(wanted[start : start + 500])
                    )
                    .group_by(FolderRestEventModel.parent_operation_id)
                )
                for row in session.scalars(
                    select(FolderRestEventModel).where(FolderRestEventModel.sequence.in_(latest))
                ):
                    found[row.parent_operation_id] = _event(row)
        return found

    def unfinished(self) -> tuple[str, ...]:
        """The operations a crash, a lost drive or a file in use left open, oldest first."""

        with self._session_factory() as session:
            latest = select(func.max(FolderRestEventModel.sequence)).group_by(
                FolderRestEventModel.operation_id
            )
            return tuple(
                session.scalars(
                    select(FolderRestEventModel.operation_id)
                    .where(
                        FolderRestEventModel.sequence.in_(latest),
                        FolderRestEventModel.phase.in_(OPEN_PHASES),
                    )
                    .order_by(FolderRestEventModel.sequence)
                )
            )


def _text(document: Mapping[str, object]) -> str:
    return json.dumps(document, ensure_ascii=False, separators=(",", ":"))


def _event(row: FolderRestEventModel) -> FolderRestEvent:
    return FolderRestEvent(
        sequence=row.sequence,
        operation_id=row.operation_id,
        event_index=row.event_index,
        parent_operation_id=row.parent_operation_id,
        phase=row.phase,
        plan=json.loads(row.plan_document),
        details=json.loads(row.details_document),
    )
