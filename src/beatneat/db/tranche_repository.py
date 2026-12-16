"""Tranche jobs and their items (0.7.82 part A, migration ``0071_tranche_jobs``).

One row per job (``library.tranche.execute``) and one per decided track. Every write is a short
transaction of the caller's session (``automation/tranche_operations.py``); the migration's
guards keep a completed job and its items unchanged.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.domain.curation_rule_names import named_decision

STATUSES: Final = frozenset({"ready", "running", "paused", "gate_failed", "completed", "failed"})
FINISHED_STATUSES: Final = frozenset({"completed", "failed"})
DECISIONS: Final = ("automatic", "candidate", "values", "keep", "hold")
ITEM_STATES: Final = frozenset(
    {"pending", "recorded", "written", "not_written", "failed", "skipped"}
)
_JOB_COLUMNS = (
    "tranche_id, name, status, step, document_sha256, settings_document, steps_document, "
    "receipt_document, error_document, stop_reason, item_count, created_at, updated_at, "
    "finished_at"
)
_ITEM_COLUMNS = (
    "tranche_id, item_index, path, current_path, inventory_record_id, decision, pilot, batch, "
    "state, outcome, verification, unwritten_check, frozen_sha256, decision_document, "
    "detail_document, updated_at"
)
_JOB_UPDATABLE = frozenset(
    {"name", "status", "step", "steps", "receipt", "error", "stop_reason", "finished_at"}
)
_ITEM_UPDATABLE = frozenset(
    {
        "current_path",
        "inventory_record_id",
        "batch",
        "state",
        "outcome",
        "verification",
        "unwritten_check",
        "frozen_sha256",
        "detail",
    }
)


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _load(value: object) -> Any:
    return None if value is None else json.loads(str(value))


@dataclass(frozen=True, slots=True)
class TrancheJobRow:
    tranche_id: str
    name: str | None
    status: str
    step: str
    document_sha256: str
    settings: dict[str, Any]
    steps: dict[str, Any]
    receipt: dict[str, Any] | None
    error: dict[str, Any] | None
    stop_reason: str | None
    item_count: int
    created_at: str
    updated_at: str
    finished_at: str | None

    def document(self) -> dict[str, Any]:
        return {
            "tranche_id": self.tranche_id,
            "name": self.name,
            "status": self.status,
            "step": self.step,
            "document_sha256": self.document_sha256,
            "settings": self.settings,
            "steps": self.steps,
            "stop_reason": self.stop_reason,
            "error": self.error,
            "item_count": self.item_count,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "finished_at": self.finished_at,
        }


@dataclass(frozen=True, slots=True)
class TrancheItemRow:
    tranche_id: str
    index: int
    path: str
    current_path: str
    inventory_record_id: int | None
    decision: str
    pilot: bool
    batch: int | None
    state: str
    outcome: str | None
    verification: str | None
    unwritten_check: str | None
    frozen_sha256: str | None
    decision_document: dict[str, Any]
    detail: dict[str, Any]
    updated_at: str

    def document(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "path": self.path,
            "current_path": self.current_path,
            "inventory_record_id": self.inventory_record_id,
            "decision": self.decision,
            "pilot": self.pilot,
            "batch": self.batch,
            "state": self.state,
            "outcome": self.outcome,
            "verification": self.verification,
            "unwritten_check": self.unwritten_check,
            "frozen_sha256": self.frozen_sha256,
            # 0.8.36: a rule code an older version recorded is read as the rule's name.
            "decided": named_decision(self.decision_document),
            "detail": self.detail,
            "updated_at": self.updated_at,
        }


def _job(row: Any) -> TrancheJobRow:
    return TrancheJobRow(
        tranche_id=str(row.tranche_id),
        name=row.name,
        status=str(row.status),
        step=str(row.step),
        document_sha256=str(row.document_sha256),
        settings=dict(_load(row.settings_document) or {}),
        steps=dict(_load(row.steps_document) or {}),
        receipt=_load(row.receipt_document),
        error=_load(row.error_document),
        stop_reason=row.stop_reason,
        item_count=int(row.item_count),
        created_at=str(row.created_at),
        updated_at=str(row.updated_at),
        finished_at=row.finished_at,
    )


def _item(row: Any) -> TrancheItemRow:
    return TrancheItemRow(
        tranche_id=str(row.tranche_id),
        index=int(row.item_index),
        path=str(row.path),
        current_path=str(row.current_path),
        inventory_record_id=None
        if row.inventory_record_id is None
        else int(row.inventory_record_id),
        decision=str(row.decision),
        pilot=bool(row.pilot),
        batch=None if row.batch is None else int(row.batch),
        state=str(row.state),
        outcome=row.outcome,
        verification=row.verification,
        unwritten_check=row.unwritten_check,
        frozen_sha256=row.frozen_sha256,
        decision_document=dict(_load(row.decision_document) or {}),
        detail=dict(_load(row.detail_document) or {}),
        updated_at=str(row.updated_at),
    )


class TrancheJobRepository:
    """Reads and short writes of tranche jobs (see the module)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    # ---- jobs ------------------------------------------------------------------------------------
    def insert(
        self,
        *,
        tranche_id: str,
        name: str | None,
        document_sha256: str,
        settings: Mapping[str, Any],
        steps: Mapping[str, Any],
        items: Sequence[Mapping[str, Any]],
        now: str | None = None,
    ) -> None:
        stamp = now or utc_now()
        self._session.execute(
            text(
                f"INSERT INTO tranche_jobs ({_JOB_COLUMNS}) VALUES (:tranche_id, :name, 'ready', "  # nosec B608
                ":step, :document_sha256, :settings, :steps, NULL, NULL, NULL, :item_count, "
                ":now, :now, NULL)"
            ),
            {
                "tranche_id": tranche_id,
                "name": name,
                "step": next(iter(steps), "receipt"),
                "document_sha256": document_sha256,
                "settings": _dump(dict(settings)),
                "steps": _dump(dict(steps)),
                "item_count": len(items),
                "now": stamp,
            },
        )
        for item in items:
            self._session.execute(
                text(
                    f"INSERT INTO tranche_job_items ({_ITEM_COLUMNS}) VALUES (:tranche_id, "  # nosec B608
                    ":item_index, :path, :current_path, :inventory_record_id, :decision, "
                    ":pilot, NULL, 'pending', NULL, NULL, NULL, :frozen_sha256, :decided, "
                    "'{}', :now)"
                ),
                {
                    "tranche_id": tranche_id,
                    "item_index": int(item["index"]),
                    "path": str(item["path"]),
                    "current_path": str(item["current_path"]),
                    "inventory_record_id": item.get("inventory_record_id"),
                    "decision": str(item["decision"]),
                    "pilot": 1 if item.get("pilot") else 0,
                    "frozen_sha256": item.get("sha256"),
                    "decided": _dump(dict(item)),
                    "now": stamp,
                },
            )

    def get(self, tranche_id: str) -> TrancheJobRow | None:
        row = self._session.execute(
            text(f"SELECT {_JOB_COLUMNS} FROM tranche_jobs WHERE tranche_id = :id"),  # nosec B608
            {"id": tranche_id},
        ).first()
        return None if row is None else _job(row)

    def find_by_document(self, document_sha256: str) -> TrancheJobRow | None:
        row = self._session.execute(
            text(
                f"SELECT {_JOB_COLUMNS} FROM tranche_jobs WHERE document_sha256 = :sha "  # nosec B608
                "ORDER BY created_at DESC LIMIT 1"
            ),
            {"sha": document_sha256},
        ).first()
        return None if row is None else _job(row)

    def list_jobs(self, *, status: str | None, limit: int, offset: int) -> list[TrancheJobRow]:
        where = "" if status is None else "WHERE status = :status"
        rows = self._session.execute(
            text(
                f"SELECT {_JOB_COLUMNS} FROM tranche_jobs {where} "  # nosec B608
                "ORDER BY created_at DESC LIMIT :limit OFFSET :offset"
            ),
            {"status": status, "limit": limit, "offset": offset},
        ).all()
        return [_job(row) for row in rows]

    def count(self, *, status: str | None) -> int:
        where = "" if status is None else "WHERE status = :status"
        return int(
            self._session.execute(
                text(f"SELECT count(*) FROM tranche_jobs {where}"),  # nosec B608
                {"status": status},
            ).scalar_one()
        )

    def update(self, tranche_id: str, **fields: Any) -> None:
        unknown = set(fields) - _JOB_UPDATABLE
        if unknown:
            raise ValueError(f"Unknown tranche job fields: {sorted(unknown)}")
        columns = {
            "steps": "steps_document",
            "receipt": "receipt_document",
            "error": "error_document",
        }
        assignments = ["updated_at = :updated_at"]
        values: dict[str, Any] = {"tranche_id": tranche_id, "updated_at": utc_now()}
        for name, value in fields.items():
            column = columns.get(name, name)
            assignments.append(f"{column} = :{name}")
            values[name] = None if value is None else _dump(value) if name in columns else value
        self._session.execute(
            text(
                f"UPDATE tranche_jobs SET {', '.join(assignments)} "  # nosec B608
                "WHERE tranche_id = :tranche_id"
            ),
            values,
        )

    # ---- items -----------------------------------------------------------------------------------
    def items(
        self, tranche_id: str, *, offset: int = 0, limit: int | None = None
    ) -> list[TrancheItemRow]:
        rows = self._session.execute(
            text(
                f"SELECT {_ITEM_COLUMNS} FROM tranche_job_items WHERE tranche_id = :id "  # nosec B608
                "ORDER BY item_index LIMIT :limit OFFSET :offset"
            ),
            {"id": tranche_id, "limit": -1 if limit is None else limit, "offset": offset},
        ).all()
        return [_item(row) for row in rows]

    def update_item(self, tranche_id: str, index: int, **fields: Any) -> None:
        unknown = set(fields) - _ITEM_UPDATABLE
        if unknown:
            raise ValueError(f"Unknown tranche item fields: {sorted(unknown)}")
        assignments = ["updated_at = :updated_at"]
        values: dict[str, Any] = {"tranche_id": tranche_id, "index": index, "updated_at": utc_now()}
        for name, value in fields.items():
            column = "detail_document" if name == "detail" else name
            assignments.append(f"{column} = :{name}")
            values[name] = _dump(value) if name == "detail" else value
        self._session.execute(
            text(
                f"UPDATE tranche_job_items SET {', '.join(assignments)} "  # nosec B608
                "WHERE tranche_id = :tranche_id AND item_index = :index"
            ),
            values,
        )

    def item_counts(self, tranche_id: str) -> dict[str, dict[str, int]]:
        counts: dict[str, dict[str, int]] = {}
        for column in ("state", "decision", "outcome", "verification", "unwritten_check"):
            rows = self._session.execute(
                text(
                    f"SELECT {column} AS value, count(*) AS total FROM tranche_job_items "  # nosec B608
                    f"WHERE tranche_id = :id GROUP BY {column}"
                ),
                {"id": tranche_id},
            ).all()
            counts[column] = {
                str(row.value): int(row.total) for row in rows if row.value is not None
            }
        return counts
