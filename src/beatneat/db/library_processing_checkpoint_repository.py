"""Durable restart checkpoint for one desktop Process To Approval batch."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.db.models import AppSettingModel

LIBRARY_PROCESSING_CHECKPOINT_KEY = "library-processing-checkpoint-v1"
_MAX_PATHS = 100_000


@dataclass(frozen=True, slots=True)
class LibraryProcessingCheckpoint:
    """Validated immutable scope whose completed durable work may be skipped on resume."""

    paths: tuple[Path, ...]
    selected_scope: bool
    status: Literal["running", "resumable", "failed"]
    stage: str
    completed_units: int
    total_units: int
    updated_at: datetime


class LibraryProcessingCheckpointRepository:
    """Store processing scope separately from user settings and media transactions."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def begin(
        self,
        paths: tuple[Path, ...],
        *,
        selected_scope: bool,
        stage: str = "Preparing",
        completed_units: int = 0,
    ) -> None:
        normalized = _validated_paths(paths)
        total_units = len(normalized) * 5
        self._save(
            paths=normalized,
            selected_scope=selected_scope,
            status="running",
            stage=" ".join(stage.split())[:80] or "Preparing",
            completed_units=_bounded_progress(completed_units, total_units),
            total_units=total_units,
        )

    def update(self, *, stage: str, completed_units: int, total_units: int) -> None:
        checkpoint = self.load()
        if checkpoint is None:
            return
        self._save(
            paths=checkpoint.paths,
            selected_scope=checkpoint.selected_scope,
            status="running",
            stage=" ".join(stage.split())[:80] or "Processing",
            completed_units=_bounded_progress(completed_units, total_units),
            total_units=max(1, total_units),
        )

    def mark_resumable(self, *, failed: bool = False) -> None:
        checkpoint = self.load()
        if checkpoint is None:
            return
        self._save(
            paths=checkpoint.paths,
            selected_scope=checkpoint.selected_scope,
            status="failed" if failed else "resumable",
            stage=checkpoint.stage,
            completed_units=checkpoint.completed_units,
            total_units=checkpoint.total_units,
        )

    def clear(self) -> None:
        model = self._session.get(AppSettingModel, LIBRARY_PROCESSING_CHECKPOINT_KEY)
        if model is not None:
            self._session.delete(model)

    def load(self) -> LibraryProcessingCheckpoint | None:
        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == LIBRARY_PROCESSING_CHECKPOINT_KEY)
        )
        if model is None:
            return None
        try:
            raw = json.loads(model.value)
            if not isinstance(raw, dict) or raw.get("schema_version") != 1:
                return None
            paths = _validated_paths(tuple(Path(value) for value in raw["paths"]))
            selected_scope = raw["selected_scope"]
            status = raw["status"]
            stage = raw["stage"]
            completed_units = raw["completed_units"]
            total_units = raw["total_units"]
            updated_at = datetime.fromisoformat(raw["updated_at"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return None
        if not isinstance(selected_scope, bool) or status not in {
            "running",
            "resumable",
            "failed",
        }:
            return None
        if not isinstance(stage, str) or not stage.strip() or len(stage) > 80:
            return None
        if (
            isinstance(completed_units, bool)
            or not isinstance(completed_units, int)
            or isinstance(total_units, bool)
            or not isinstance(total_units, int)
            or not 0 <= completed_units <= total_units
            or total_units < 1
        ):
            return None
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=UTC)
        return LibraryProcessingCheckpoint(
            paths=paths,
            selected_scope=selected_scope,
            status=status,
            stage=stage,
            completed_units=completed_units,
            total_units=total_units,
            updated_at=updated_at.astimezone(UTC),
        )

    def _save(
        self,
        *,
        paths: tuple[Path, ...],
        selected_scope: bool,
        status: Literal["running", "resumable", "failed"],
        stage: str,
        completed_units: int,
        total_units: int,
    ) -> None:
        now = datetime.now(UTC)
        model = self._session.get(AppSettingModel, LIBRARY_PROCESSING_CHECKPOINT_KEY)
        if model is None:
            model = AppSettingModel(key=LIBRARY_PROCESSING_CHECKPOINT_KEY)
            self._session.add(model)
        model.value = json.dumps(
            {
                "schema_version": 1,
                "paths": [str(path) for path in paths],
                "selected_scope": selected_scope,
                "status": status,
                "stage": stage,
                "completed_units": completed_units,
                "total_units": total_units,
                "updated_at": now.isoformat(),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        model.updated_at = now


def _validated_paths(paths: tuple[Path, ...]) -> tuple[Path, ...]:
    normalized = tuple(dict.fromkeys(path.absolute() for path in paths))
    if not normalized or len(normalized) > _MAX_PATHS:
        raise ValueError(f"Library processing checkpoints require 1-{_MAX_PATHS:,} paths.")
    if any(not path.is_absolute() for path in normalized):
        raise ValueError("Library processing checkpoint paths must be absolute.")
    return normalized


def _bounded_progress(completed: int, total: int) -> int:
    if (
        isinstance(completed, bool)
        or not isinstance(completed, int)
        or isinstance(total, bool)
        or not isinstance(total, int)
        or total < 1
    ):
        raise ValueError("Library processing checkpoint progress is invalid.")
    return min(max(0, completed), total)
