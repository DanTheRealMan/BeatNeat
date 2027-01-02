"""Immutable exact execution snapshots for approved Review decisions."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from sqlalchemy import exists, select
from sqlalchemy.orm import InstrumentedAttribute, Session
from sqlalchemy.sql.selectable import Exists

from beatneat.application.mutation_plan import (
    MutationAuthorization,
    MutationManifest,
    serialize_mutation_manifest,
)
from beatneat.db.models import ReviewDecisionModel, ReviewExecutionSnapshotModel
from beatneat.domain.identification import (
    INBOX_WRITE_PROVIDER,
    LYRICS_WRITE_PROVIDER,
    TAG_EDITOR_WRITE_PROVIDER,
)


def grouped_metadata_decision(decision_id: str | InstrumentedAttribute[str | None]) -> Exists:
    """Whether this decision can be undone only with its reviewed batch."""
    decision = ReviewDecisionModel
    return exists().where(
        decision.id == decision_id,
        decision.provider.in_((LYRICS_WRITE_PROVIDER, TAG_EDITOR_WRITE_PROVIDER)),
        decision.batch_id != decision.id,
    )


def inbox_decision_matches(decision: ReviewDecisionModel, manifest: MutationManifest) -> bool:
    """An ordinary approval can never supply authority for an Inbox write, or vice versa."""
    if manifest.managed_values.inbox is None:
        return decision.provider != INBOX_WRITE_PROVIDER
    return (
        decision.provider == INBOX_WRITE_PROVIDER
        and decision.provider_recording_id == manifest.manifest_id
        and decision.keep_current_filename
        and decision.origin == "full_auto"
        and (
            manifest.artwork is None
            or manifest.artwork.provenance.context_id == decision.candidate_id
        )
    )


class ReviewExecutionSnapshotRepository:
    """Bind approved decisions to immutable canonical executable manifests."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def bind(
        self,
        manifest: MutationManifest,
        authorization: MutationAuthorization,
    ) -> None:
        """Insert an immutable snapshot, or accept an exact idempotent retry."""

        if manifest.artwork is not None:
            from beatneat.db.artwork_execution_repository import require_cover_pin

            require_cover_pin(self._session, manifest.source.path, manifest.artwork.payload_sha256)
        document = serialize_mutation_manifest(manifest)
        decision = self._session.scalar(
            select(ReviewDecisionModel).where(ReviewDecisionModel.id == manifest.decision_id)
        )
        if (
            decision is None
            or decision.decision != "approved"
            or decision.candidate_id != authorization.review_candidate_id
            or decision.path != str(manifest.source.path)
            or decision.proposed_lyrics != manifest.managed_values.lyrics
            or not inbox_decision_matches(decision, manifest)
            or (decision.provider == TAG_EDITOR_WRITE_PROVIDER)
            != (manifest.managed_values.tag_patch is not None)
            or (
                manifest.managed_values.tag_patch is not None
                and (
                    decision.provider_recording_id != manifest.manifest_id
                    or decision.origin != "manual"
                    or not decision.keep_current_filename
                    or decision.candidate_id != f"{TAG_EDITOR_WRITE_PROVIDER}:{decision.id}"
                )
            )
            or any(
                getattr(manifest.managed_values, name) != value
                for name, value in json.loads(decision.kept_release_values_json).items()
            )
            or authorization.manifest_id != manifest.manifest_id
            or authorization.apply_authorized is not True
            or authorization.source_removal_authorized is not manifest.requires_source_removal
        ):
            raise ValueError(
                "Execution snapshot requires the exact matching approved Review decision."
            )
        existing = self._session.get(ReviewExecutionSnapshotModel, manifest.manifest_id)
        expected = (
            manifest.decision_id,
            authorization.review_candidate_id,
            str(manifest.source.path),
            document,
            authorization.apply_authorized,
            authorization.source_removal_authorized,
        )
        if existing is not None:
            actual = (
                existing.decision_id,
                existing.candidate_id,
                existing.source_path,
                existing.manifest_document,
                existing.apply_authorized,
                existing.source_removal_authorized,
            )
            if actual != expected:
                raise ValueError(
                    "Execution manifest identifier is already bound to different evidence."
                )
            return
        self._session.add(
            ReviewExecutionSnapshotModel(
                decision_id=manifest.decision_id,
                manifest_id=manifest.manifest_id,
                candidate_id=authorization.review_candidate_id,
                source_path=str(manifest.source.path),
                manifest_document=document,
                apply_authorized=True,
                source_removal_authorized=authorization.source_removal_authorized,
                created_at=datetime.now(UTC),
            )
        )
        self._session.flush()

    def require_exact(
        self,
        manifest: MutationManifest,
        authorization: MutationAuthorization,
    ) -> None:
        """Fail unless the durable snapshot exactly equals this execution request."""

        snapshot = self._session.get(ReviewExecutionSnapshotModel, manifest.manifest_id)
        if (
            snapshot is None
            or snapshot.decision_id != manifest.decision_id
            or snapshot.candidate_id != authorization.review_candidate_id
            or snapshot.source_path != str(manifest.source.path)
            or snapshot.manifest_document != serialize_mutation_manifest(manifest)
            or snapshot.apply_authorized is not authorization.apply_authorized
            or snapshot.source_removal_authorized is not authorization.source_removal_authorized
        ):
            raise ValueError("File Apply lacks the exact immutable Review execution snapshot.")
