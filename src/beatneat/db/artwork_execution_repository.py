"""Immutable artwork-only authorizations and exact execution snapshots."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkProvenance,
)
from beatneat.db.models import (
    ArtworkAuthorizationModel,
    ArtworkExecutionSnapshotModel,
    ReviewDecisionModel,
)

_SNAPSHOT_KEYS = frozenset(
    {
        "schema_version",
        "source_path",
        "review_decision_id",
        "review_candidate_id",
        "apply_authorized",
        "artwork_provenance",
    }
)


def serialize_artwork_execution_snapshot(
    *,
    source: Path,
    provenance: ArtworkProvenance,
    authorization: ArtworkMutationAuthorization,
) -> str:
    """Return the canonical exact document authorized for one artwork Apply."""

    payload = {
        "schema_version": 1,
        "source_path": str(source),
        "review_decision_id": authorization.decision_id,
        "review_candidate_id": authorization.review_candidate_id,
        "apply_authorized": authorization.apply_authorized,
        "artwork_provenance": provenance.document(),
    }
    document = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    validate_artwork_execution_snapshot(document)
    return document


def validate_artwork_execution_snapshot(document: object) -> dict[str, object]:
    """Validate and return one canonical artwork execution snapshot."""

    if not isinstance(document, str) or len(document) < 2 or len(document) > 65_536:
        raise ValueError("Artwork execution snapshot must be bounded JSON text.")
    try:
        payload = json.loads(document)
    except json.JSONDecodeError as exc:
        raise ValueError("Artwork execution snapshot must be valid JSON.") from exc
    if not isinstance(payload, dict) or frozenset(payload) != _SNAPSHOT_KEYS:
        raise ValueError("Artwork execution snapshot has an invalid shape.")
    if payload.get("schema_version") != 1:
        raise ValueError("Artwork execution snapshot schema is unsupported.")
    source = payload.get("source_path")
    if not isinstance(source, str) or not source or len(source) > 32_767 or "\x00" in source:
        raise ValueError("Artwork execution snapshot source path is invalid.")
    provenance_value = payload.get("artwork_provenance")
    if not isinstance(provenance_value, dict):
        raise ValueError("Artwork execution snapshot provenance is invalid.")
    try:
        provenance = ArtworkProvenance(**provenance_value)
        authorization = ArtworkMutationAuthorization(
            decision_id=payload["review_decision_id"],
            review_candidate_id=payload["review_candidate_id"],
            apply_authorized=payload["apply_authorized"],
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("Artwork execution snapshot authority is invalid.") from exc
    if provenance.context_id != authorization.review_candidate_id:
        raise ValueError("Artwork execution snapshot is not bound to its Review candidate.")
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    if canonical != document:
        raise ValueError("Artwork execution snapshot must use canonical JSON.")
    return payload


def artwork_snapshot_matches_event(snapshot_document: object, event_document: object) -> bool:
    """Return whether an event payload exactly matches a valid durable snapshot."""

    try:
        snapshot = validate_artwork_execution_snapshot(snapshot_document)
        if not isinstance(event_document, str):
            return False
        event = json.loads(event_document)
    except (TypeError, ValueError, json.JSONDecodeError):
        return False
    if not isinstance(event, dict):
        return False
    candidate = {
        "schema_version": 1,
        "source_path": event.get("source_path"),
        "review_decision_id": event.get("review_decision_id"),
        "review_candidate_id": event.get("review_candidate_id"),
        "apply_authorized": event.get("apply_authorized"),
        "artwork_provenance": event.get("artwork_provenance"),
    }
    return snapshot == candidate


class ArtworkAuthorizationRepository:
    """Record explicit consent for one artwork candidate without approving metadata."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def authorize(self, *, source: Path, candidate_id: str) -> ArtworkMutationAuthorization:
        if (
            not isinstance(candidate_id, str)
            or not candidate_id.strip()
            or candidate_id != candidate_id.strip()
            or len(candidate_id) > 200
            or "\x00" in candidate_id
        ):
            raise ValueError("Artwork authorization candidate is invalid.")
        authorization = ArtworkMutationAuthorization(
            decision_id=str(uuid4()),
            review_candidate_id=candidate_id,
            apply_authorized=True,
        )
        self._session.add(
            ArtworkAuthorizationModel(
                id=authorization.decision_id,
                candidate_id=candidate_id,
                source_path=str(source),
                authorized_at=datetime.now(UTC),
            )
        )
        self._session.flush()
        return authorization


def cover_is_pinned(session: Session, source: Path, digest: str | None = None) -> bool:
    """An active or stale choice is never permission to write a different cover."""

    from beatneat.db.repositories import InventoryRepository
    from beatneat.db.reviewer_decision_repository import ReviewerDecisionRepository

    record = InventoryRepository(session).get_by_path(source)
    if record is None:
        return False
    decision = ReviewerDecisionRepository(session).track(int(record.id)).cover
    if decision is None:
        return False
    choice = decision.document.get("cover") or {}
    return bool(choice.get("keep_current") or not digest or choice.get("sha256") != digest)


def require_cover_pin(session: Session, source: Path, digest: str) -> None:
    if cover_is_pinned(session, source, digest):
        from beatneat.ui.messages_pages import COVER_PINNED

        raise ValueError(COVER_PINNED())


class ArtworkExecutionSnapshotRepository:
    """Bind one artwork-only approval to exact selected bytes and provenance."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def bind(
        self,
        *,
        source: Path,
        provenance: ArtworkProvenance,
        authorization: ArtworkMutationAuthorization,
    ) -> None:
        require_cover_pin(self._session, source, provenance.payload_sha256)
        document = serialize_artwork_execution_snapshot(
            source=source,
            provenance=provenance,
            authorization=authorization,
        )
        decision = self._session.scalar(
            select(ArtworkAuthorizationModel).where(
                ArtworkAuthorizationModel.id == authorization.decision_id
            )
        )
        if decision is None:
            legacy = self._session.scalar(
                select(ReviewDecisionModel).where(
                    ReviewDecisionModel.id == authorization.decision_id
                )
            )
            if (
                legacy is not None
                and legacy.decision == "approved"
                and legacy.candidate_id == authorization.review_candidate_id
                and legacy.path == str(source)
            ):
                decision = ArtworkAuthorizationModel(
                    id=authorization.decision_id,
                    candidate_id=authorization.review_candidate_id,
                    source_path=str(source),
                    authorized_at=datetime.now(UTC),
                )
                self._session.add(decision)
                self._session.flush()
        if (
            decision is None
            or decision.candidate_id != authorization.review_candidate_id
            or decision.source_path != str(source)
        ):
            raise ValueError("Artwork snapshot requires the exact artwork-only authorization.")
        existing = self._session.get(ArtworkExecutionSnapshotModel, authorization.decision_id)
        if existing is not None:
            if (
                existing.candidate_id,
                existing.source_path,
                existing.snapshot_document,
                existing.apply_authorized,
            ) != (
                authorization.review_candidate_id,
                str(source),
                document,
                True,
            ):
                raise ValueError("Review decision is already bound to different artwork.")
            return
        self._session.add(
            ArtworkExecutionSnapshotModel(
                decision_id=authorization.decision_id,
                candidate_id=authorization.review_candidate_id,
                source_path=str(source),
                snapshot_document=document,
                apply_authorized=True,
                created_at=datetime.now(UTC),
            )
        )
        self._session.flush()
