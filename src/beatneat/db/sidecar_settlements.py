"""Append-only choices and file proofs linked to one unresolved local sidecar receipt."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import PureWindowsPath
from time import time
from typing import Final, Literal, cast
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from beatneat.db.engine import SessionFactory
from beatneat.db.models import PendingFileRecoveryModel
from beatneat.db.models import ReviewedSidecarSettlementEventModel as Row
from beatneat.db.plex_nfo_repository import PREVIEW_SECONDS, PlexNfoEvent

type SettlementPhase = Literal[
    "PREVIEWED",
    "KEPT",
    "INTENT_RECORDED",
    "PREPARED",
    "SETTLED",
    "RECOVERY_REQUIRED",
    "UNDO_INTENT",
    "UNDO_PREPARED",
    "UNDO_ABORTED",
    "UNDONE",
]

PENDING: Final = ("INTENT_RECORDED", "PREPARED", "UNDO_INTENT", "UNDO_PREPARED")
FAMILY: Final = "sidecar_settlement"
_ALLOWED: Final[dict[SettlementPhase, frozenset[SettlementPhase]]] = {
    "PREVIEWED": frozenset({"KEPT", "INTENT_RECORDED"}),
    "INTENT_RECORDED": frozenset({"PREPARED", "RECOVERY_REQUIRED"}),
    "PREPARED": frozenset({"SETTLED", "RECOVERY_REQUIRED"}),
    "SETTLED": frozenset({"UNDO_INTENT"}),
    "UNDO_INTENT": frozenset({"UNDO_PREPARED", "UNDO_ABORTED", "RECOVERY_REQUIRED"}),
    "UNDO_PREPARED": frozenset({"UNDONE", "UNDO_ABORTED", "RECOVERY_REQUIRED"}),
    "UNDO_ABORTED": frozenset({"UNDO_INTENT"}),
}
_AGAIN = "Check the sidecar in Activity again. This choice is no longer current."


@dataclass(frozen=True, slots=True)
class Settlement:
    sequence: int
    operation_id: str
    family: str
    parent_operation_id: str
    parent_sequence: int
    target_key: str
    event_index: int
    phase: SettlementPhase
    plan_document: str
    details: dict[str, object]
    occurred_at: int

    @property
    def plan(self) -> dict[str, object]:
        return cast(dict[str, object], json.loads(self.plan_document))


def _event(row: Row) -> Settlement:
    return Settlement(
        row.sequence,
        row.operation_id,
        row.family,
        row.parent_operation_id,
        row.parent_sequence,
        row.target_key,
        row.event_index,
        cast(SettlementPhase, row.phase),
        row.plan_document,
        json.loads(row.details_document),
        row.occurred_at,
    )


def _json(value: dict[str, object]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _identity(proof: object, *, exact: bool = False) -> tuple[object, ...] | None:
    """Compare bytes for a new copy and the full physical identity for a promotion."""
    if proof is None:
        return None
    if not isinstance(proof, dict) or set(proof) != {"identity", "device", "inode"}:
        raise ValueError(_AGAIN)
    identity = proof["identity"]
    if (
        not isinstance(identity, dict)
        or set(identity) != {"path", "sha256_hex", "size_bytes", "modified_time_ns"}
        or not isinstance(identity["path"], str)
        or not identity["path"]
        or "\x00" in identity["path"]
        or type(identity["modified_time_ns"]) is not int
        or type(identity["size_bytes"]) is not int
        or not 0 <= identity["size_bytes"] <= 25_000_000
        or not isinstance(identity["sha256_hex"], str)
        or not re.fullmatch(r"[0-9a-f]{64}", identity["sha256_hex"])
        or type(proof["device"]) is not int
        or proof["device"] < 0
        or type(proof["inode"]) is not int
        or proof["inode"] <= 0
    ):
        raise ValueError(_AGAIN)
    fields = (identity["size_bytes"], identity["sha256_hex"])
    if exact:
        return (*fields, identity["modified_time_ns"], proof["device"], proof["inode"])
    return fields


def _proof(previous: Settlement, phase: SettlementPhase, details: dict[str, object]) -> None:
    plan = previous.plan
    if phase in ("PREPARED", "UNDO_PREPARED"):
        before, after = ("current", "earlier") if phase == "PREPARED" else ("earlier", "current")
        if (
            set(details) != {"safety", "stage"}
            or _identity(details["safety"]) != _identity(plan[before])
            or _identity(details["stage"]) != _identity(plan[after])
        ):
            raise ValueError(_AGAIN)
    elif phase in ("KEPT", "SETTLED", "UNDONE"):
        source = plan["current"] if phase == "KEPT" else previous.details["stage"]
        if set(details) != {"result"} or _identity(details["result"], exact=True) != _identity(
            source, exact=True
        ):
            raise ValueError(_AGAIN)
    elif details and phase in ("UNDO_ABORTED", "RECOVERY_REQUIRED"):
        index = previous.event_index - int(previous.phase in ("PREPARED", "UNDO_PREPARED"))
        retained = details.get("kept_stage")
        if (
            len(details) != 1
            or not isinstance(retained, str)
            or "\x00" in retained
            or PureWindowsPath(retained).name != f".{previous.operation_id}.sidecar-{index}"
        ):
            raise ValueError(_AGAIN)
    elif details:
        raise ValueError(_AGAIN)


class SettlementStore:
    def __init__(self, factory: SessionFactory) -> None:
        self._sessions = factory

    def preview(self, family: str, parent: PlexNfoEvent, plan: dict[str, object]) -> Settlement:
        if (
            parent.phase != "RECOVERY_REQUIRED"
            or family not in {"album_cover", "artist_image", "plex_nfo"}
            or (family == "artist_image" and not parent.target_key.startswith("folder:"))
            or set(plan) != {"current", "earlier", "attributes"}
            or type(plan["attributes"]) is not int
            or plan["attributes"] not in (0, 2, 4, 6)
            or (plan["current"] is None and plan["attributes"] != 0)
        ):
            raise ValueError(_AGAIN)
        _identity(plan["current"])
        if plan["earlier"] is not None and _identity(plan["earlier"]) != _identity(
            json.loads(parent.plan_document)["existing"]
        ):
            raise ValueError(_AGAIN)
        return self._insert(
            Settlement(
                0,
                uuid4().hex,
                family,
                parent.operation_id,
                parent.sequence,
                parent.target_key,
                1,
                "PREVIEWED",
                _json(plan),
                {},
                int(time()),
            )
        )

    def advance(
        self, previous: Settlement, phase: SettlementPhase, details: dict[str, object] | None = None
    ) -> Settlement:
        now = int(time())
        if phase not in _ALLOWED.get(previous.phase, ()) or (
            previous.phase == "PREVIEWED" and not 0 <= now - previous.occurred_at < PREVIEW_SECONDS
        ):
            raise ValueError(_AGAIN)
        _proof(previous, phase, details or {})
        return self._insert(
            replace(
                previous,
                sequence=0,
                event_index=previous.event_index + 1,
                phase=phase,
                details=details or {},
                occurred_at=max(now, previous.occurred_at),
            )
        )

    def transaction(self, operation_id: str) -> tuple[Settlement, ...]:
        if not re.fullmatch("[0-9a-f]{32}", operation_id):
            raise ValueError("Choose a valid sidecar settlement receipt.")
        with self._sessions() as session:
            return tuple(
                _event(row)
                for row in session.scalars(
                    select(Row).where(Row.operation_id == operation_id).order_by(Row.event_index)
                )
            )

    def latest(self, family: str, sequences: Iterable[int]) -> dict[int, Settlement]:
        """Resolve a page of conflict heads in one read. A preview changes no status."""
        ids = list(sequences)
        if not ids:
            return {}
        heads = (
            select(func.max(Row.sequence))
            .where(Row.family == family, Row.parent_sequence.in_(ids), Row.phase != "PREVIEWED")
            .group_by(Row.parent_sequence)
        )
        with self._sessions() as session:
            return {
                row.parent_sequence: _event(row)
                for row in session.scalars(select(Row).where(Row.sequence.in_(heads)))
            }

    def for_parent(self, family: str, sequence: int) -> tuple[Settlement, ...]:
        """Recent actions for one Activity row, without unused confirmation IDs."""
        with self._sessions() as session:
            rows = tuple(
                _event(row)
                for row in session.scalars(
                    select(Row)
                    .where(
                        Row.family == family,
                        Row.parent_sequence == sequence,
                        Row.phase != "PREVIEWED",
                    )
                    .order_by(Row.sequence.desc())
                    .limit(200)
                )
            )
        return rows[::-1]

    def pending(self) -> tuple[Settlement, ...]:
        heads = select(PendingFileRecoveryModel.event_sequence).where(
            PendingFileRecoveryModel.family == FAMILY, PendingFileRecoveryModel.volume == ""
        )
        with self._sessions() as session:
            return tuple(
                _event(row)
                for row in session.scalars(
                    select(Row)
                    .where(Row.sequence.in_(heads), Row.phase.in_(PENDING))
                    .order_by(Row.sequence)
                )
            )

    def recent(self, *, limit: int) -> tuple[Settlement, ...]:
        if not 1 <= limit <= 1000:
            raise ValueError("Retrieve between 1 and 1,000 sidecar settlement events.")
        with self._sessions() as session:
            return tuple(
                _event(row)
                for row in session.scalars(
                    select(Row)
                    .where(Row.phase != "PREVIEWED")
                    .order_by(Row.sequence.desc())
                    .limit(limit)
                )
            )

    def _insert(self, item: Settlement) -> Settlement:
        try:
            with self._sessions.begin() as session:
                row = Row(
                    operation_id=item.operation_id,
                    family=item.family,
                    parent_operation_id=item.parent_operation_id,
                    parent_sequence=item.parent_sequence,
                    target_key=item.target_key,
                    event_index=item.event_index,
                    phase=item.phase,
                    plan_document=item.plan_document,
                    details_document=_json(item.details),
                    occurred_at=item.occurred_at,
                )
                session.add(row)
                session.flush()
                return _event(row)
        except IntegrityError as error:
            raise ValueError(_AGAIN) from error
