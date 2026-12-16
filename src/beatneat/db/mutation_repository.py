"""Repository for immutable non-executable mutation planning records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from beatneat.application.mutation_plan import (
    MutationManifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.db.models import MutationJournalModel


@dataclass(frozen=True, slots=True)
class MutationJournalEntry:
    """Validated durable mutation-plan state."""

    manifest: MutationManifest
    status: str
    created_at: datetime
    updated_at: datetime
    cancelled_at: datetime | None
    cancellation_reason: str | None


class MutationJournalRepository:
    """Persist plans and cancellations; execution transitions do not exist."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def record_plan(self, manifest: MutationManifest, *, now: datetime) -> MutationJournalEntry:
        document = serialize_mutation_manifest(manifest)
        existing = self._session.get(MutationJournalModel, manifest.manifest_id)
        if existing is not None:
            if (
                existing.manifest_document != document
                or existing.decision_id != manifest.decision_id
            ):
                raise ValueError(
                    "The manifest identity is already bound to different immutable data."
                )
            return _entry(existing)
        timestamp = _as_utc(now)
        model = MutationJournalModel(
            manifest_id=manifest.manifest_id,
            decision_id=manifest.decision_id,
            manifest_document=document,
            status="planned",
            created_at=timestamp,
            updated_at=timestamp,
            cancelled_at=None,
            cancellation_reason=None,
        )
        self._session.add(model)
        self._session.flush()
        return _entry(model)

    def get(self, manifest_id: str) -> MutationJournalEntry | None:
        _validate_manifest_id(manifest_id)
        model = self._session.get(MutationJournalModel, manifest_id)
        return None if model is None else _entry(model)

    def cancel(
        self,
        manifest_id: str,
        *,
        reason: str,
        now: datetime,
    ) -> MutationJournalEntry:
        _validate_manifest_id(manifest_id)
        cancellation_reason = _validate_reason(reason)
        timestamp = _as_utc(now)
        result = cast(
            CursorResult[tuple[object, ...]],
            self._session.execute(
                update(MutationJournalModel)
                .where(
                    MutationJournalModel.manifest_id == manifest_id,
                    MutationJournalModel.status == "planned",
                )
                .values(
                    status="cancelled",
                    updated_at=timestamp,
                    cancelled_at=timestamp,
                    cancellation_reason=cancellation_reason,
                )
            ),
        )
        if result.rowcount != 1:
            if self._session.get(MutationJournalModel, manifest_id) is None:
                raise LookupError("Mutation manifest does not exist.")
            raise ValueError("Mutation manifest is not an active planned manifest.")
        model = self._session.get(MutationJournalModel, manifest_id)
        if model is None:  # pragma: no cover - guarded by the successful update
            raise RuntimeError("Cancelled mutation manifest disappeared.")
        return _entry(model)


def _entry(model: MutationJournalModel) -> MutationJournalEntry:
    return MutationJournalEntry(
        manifest=deserialize_mutation_manifest(model.manifest_document),
        status=model.status,
        created_at=_from_database_time(model.created_at),
        updated_at=_from_database_time(model.updated_at),
        cancelled_at=(
            None if model.cancelled_at is None else _from_database_time(model.cancelled_at)
        ),
        cancellation_reason=model.cancellation_reason,
    )


def _validate_manifest_id(value: object) -> None:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(ch not in "0123456789abcdef" for ch in value)
    ):
        raise ValueError("Manifest identity must be a lowercase SHA-256 value.")


def _validate_reason(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or "\x00" in value
        or len(value) > 1000
    ):
        raise ValueError("Cancellation reason must be bounded non-blank text.")
    return value


def _as_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("Journal timestamps must be timezone-aware datetimes.")
    return value.astimezone(UTC)


def _from_database_time(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
