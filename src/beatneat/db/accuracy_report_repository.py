"""The stored accuracy reports and refitted evidence confidence models (migration 0122).

Both tables are small: a report is one compact JSON document a month, a model a few tens of
kilobytes. The callers own the transactions (``session_factory.begin()``).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

REPORTS_TABLE: Final = "accuracy_reports"
MODELS_TABLE: Final = "evidence_confidence_models"
MAX_HISTORY: Final = 120


def _loads(value: object) -> dict[str, Any]:
    try:
        document = json.loads(str(value or "{}"))
    except (TypeError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def _dumps(document: Mapping[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def table_exists(session: Session, name: str) -> bool:
    """Whether a table of this feature exists (a database at an older revision has none)."""

    return (
        session.execute(
            text("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = :name"),
            {"name": name},
        ).first()
        is not None
    )


class AccuracyReportRepository:
    """Save and read the accuracy reports, newest first."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def save(self, report: Mapping[str, Any]) -> None:
        confident = report.get("confident") or {}
        self._session.execute(
            text(
                "INSERT INTO accuracy_reports (id, created_at, window_days, model, "
                "confident_count, confident_right, falls_behind, refit_suggested, document) "
                "VALUES (:id, :created_at, :window_days, :model, :count, :right, :behind, "
                ":suggested, :document)"
            ),
            {
                "id": str(report["id"]),
                "created_at": str(report["created_at"]),
                "window_days": int(report["window_days"]),
                "model": str(report["model"]),
                "count": int(confident.get("count") or 0),
                "right": int(confident.get("right") or 0),
                "behind": int(bool(report.get("falls_behind"))),
                "suggested": int(bool((report.get("refit") or {}).get("suggested"))),
                "document": _dumps(report),
            },
        )

    def latest(self) -> dict[str, Any] | None:
        value = self._session.execute(
            text("SELECT document FROM accuracy_reports ORDER BY created_at DESC, id DESC LIMIT 1")
        ).scalar_one_or_none()
        return None if value is None else _loads(value)

    def get(self, report_id: str) -> dict[str, Any] | None:
        value = self._session.execute(
            text("SELECT document FROM accuracy_reports WHERE id = :id"), {"id": report_id}
        ).scalar_one_or_none()
        return None if value is None else _loads(value)

    def history(self, limit: int = 24) -> list[dict[str, Any]]:
        """One summary per report, newest first: its time, window, model and the confident
        band's count and right answers."""

        if not 1 <= limit <= MAX_HISTORY:
            raise ValueError(f"limit must be 1 to {MAX_HISTORY}.")
        rows = self._session.execute(
            text(
                "SELECT id, created_at, window_days, model, confident_count, confident_right, "
                "falls_behind, refit_suggested, "
                "json_extract(document, '$.minimum_sample') AS minimum_sample "
                "FROM accuracy_reports "
                "ORDER BY created_at DESC, id DESC LIMIT :limit"
            ),
            {"limit": limit},
        ).all()
        return [
            {
                "id": str(row.id),
                "created_at": str(row.created_at),
                "window_days": int(row.window_days),
                "model": str(row.model),
                "count": int(row.confident_count),
                "right": int(row.confident_right),
                "falls_behind": bool(row.falls_behind),
                "refit_suggested": bool(row.refit_suggested),
                "minimum_sample": row.minimum_sample,
            }
            for row in rows
        ]

    def count(self) -> int:
        return int(
            self._session.execute(text("SELECT COUNT(*) FROM accuracy_reports")).scalar_one()
        )


@dataclass(frozen=True, slots=True)
class StoredModel:
    """One refitted model and where it stands."""

    id: str
    name: str
    status: str
    based_on: str
    previous_id: str | None
    examples: int
    document: dict[str, Any]
    metrics: dict[str, Any]
    created_at: str
    applied_at: str | None
    operation_id: str | None
    undone_at: str | None


_MODEL_COLUMNS: Final = (
    "id, name, status, based_on, previous_id, examples, document, metrics, created_at, "
    "applied_at, operation_id, undone_at"
)


def _model(row: Any) -> StoredModel:
    return StoredModel(
        id=str(row.id),
        name=str(row.name),
        status=str(row.status),
        based_on=str(row.based_on),
        previous_id=None if row.previous_id is None else str(row.previous_id),
        examples=int(row.examples),
        document=_loads(row.document),
        metrics=_loads(row.metrics),
        created_at=str(row.created_at),
        applied_at=None if row.applied_at is None else str(row.applied_at),
        operation_id=None if row.operation_id is None else str(row.operation_id),
        undone_at=None if row.undone_at is None else str(row.undone_at),
    )


class EvidenceModelRepository:
    """The refitted models: the previews, the active one and the ones it replaced."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def available(self) -> bool:
        return table_exists(self._session, MODELS_TABLE)

    def active_identity(self) -> tuple[str, str] | None:
        """The active model's id and name (no document), or None: the shipped model."""

        row = self._session.execute(
            text("SELECT id, name FROM evidence_confidence_models WHERE status = 'active'")
        ).first()
        return None if row is None else (str(row.id), str(row.name))

    def active(self) -> StoredModel | None:
        row = self._session.execute(
            text(
                f"SELECT {_MODEL_COLUMNS} FROM evidence_confidence_models "  # nosec B608
                "WHERE status = 'active'"
            )
        ).first()
        return None if row is None else _model(row)

    def get(self, model_id: str) -> StoredModel | None:
        row = self._session.execute(
            text(
                f"SELECT {_MODEL_COLUMNS} FROM evidence_confidence_models "  # nosec B608
                "WHERE id = :id"
            ),
            {"id": model_id},
        ).first()
        return None if row is None else _model(row)

    def by_operation(self, operation_id: str) -> StoredModel | None:
        row = self._session.execute(
            text(
                f"SELECT {_MODEL_COLUMNS} FROM evidence_confidence_models "  # nosec B608
                "WHERE operation_id = :id"
            ),
            {"id": operation_id},
        ).first()
        return None if row is None else _model(row)

    def latest_applied(self) -> StoredModel | None:
        """The model applied last (active, retired or undone), for the desktop's Undo."""

        row = self._session.execute(
            text(
                f"SELECT {_MODEL_COLUMNS} FROM evidence_confidence_models "  # nosec B608
                "WHERE applied_at IS NOT NULL ORDER BY applied_at DESC, id DESC LIMIT 1"
            )
        ).first()
        return None if row is None else _model(row)

    def save_preview(
        self,
        *,
        model_id: str,
        name: str,
        based_on: str,
        previous_id: str | None,
        examples: int,
        document: Mapping[str, Any],
        metrics: Mapping[str, Any],
        created_at: str,
    ) -> None:
        """Store a preview; an earlier preview not applied is replaced (one waits at a time)."""

        self._session.execute(
            text("DELETE FROM evidence_confidence_models WHERE status = 'previewed'")
        )
        self._session.execute(
            text(
                "INSERT INTO evidence_confidence_models (id, name, status, based_on, "
                "previous_id, examples, document, metrics, created_at) VALUES (:id, :name, "
                "'previewed', :based_on, :previous_id, :examples, :document, :metrics, "
                ":created_at)"
            ),
            {
                "id": model_id,
                "name": name,
                "based_on": based_on,
                "previous_id": previous_id,
                "examples": int(examples),
                "document": _dumps(document),
                "metrics": _dumps(metrics),
                "created_at": created_at,
            },
        )

    def activate(self, model_id: str, *, operation_id: str, applied_at: str) -> None:
        """Make a previewed model the active one; the model active before is retired."""

        self._session.execute(
            text("UPDATE evidence_confidence_models SET status = 'retired' WHERE status = 'active'")
        )
        changed = self._session.execute(
            text(
                "UPDATE evidence_confidence_models SET status = 'active', applied_at = :at, "
                "operation_id = :operation WHERE id = :id AND status = 'previewed'"
            ),
            {"id": model_id, "at": applied_at, "operation": operation_id},
        )
        if int(getattr(changed, "rowcount", 0) or 0) != 1:
            raise ValueError("The previewed model is no longer waiting to be applied.")

    def undo(self, model: StoredModel, *, undone_at: str) -> None:
        """Undo an applied model: it is undone and the model active before it (``previous_id``;
        none: the shipped model) is active again."""

        changed = self._session.execute(
            text(
                "UPDATE evidence_confidence_models SET status = 'undone', undone_at = :at "
                "WHERE id = :id AND status = 'active'"
            ),
            {"id": model.id, "at": undone_at},
        )
        if int(getattr(changed, "rowcount", 0) or 0) != 1:
            raise ValueError("Only the active refitted model can be undone.")
        if model.previous_id is not None:
            self._session.execute(
                text(
                    "UPDATE evidence_confidence_models SET status = 'active' "
                    "WHERE id = :id AND status = 'retired'"
                ),
                {"id": model.previous_id},
            )


__all__ = [
    "MAX_HISTORY",
    "MODELS_TABLE",
    "REPORTS_TABLE",
    "AccuracyReportRepository",
    "EvidenceModelRepository",
    "StoredModel",
    "table_exists",
]
