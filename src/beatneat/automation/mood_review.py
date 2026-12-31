"""Read and confirm local mood evidence through the shared automation service."""

from __future__ import annotations

from dataclasses import asdict, replace
from typing import TYPE_CHECKING, Any

from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.metadata_mutation import MetadataMutationError, capture_source_identity
from beatneat.db.mood_observations import MoodObservation, MoodObservations
from beatneat.db.repositories import RootRepository

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.domain.mood_review import (
        MoodReviewConfirmation,
        MoodReviewList,
        MoodReviewTrack,
    )


def _document(row: MoodObservation) -> dict[str, Any]:
    return asdict(row) | {"path": str(row.path)}


class MoodReviewOperations:
    def __init__(self, service: AutomationService) -> None:
        self.service = service

    def listing(self, query: MoodReviewList) -> dict[str, Any]:
        queue_enabled = self.service._settings().mood_review_low_confidence
        if query.low_confidence and not queue_enabled:
            raise ValueError(
                "Turn on List unsure tracks under To confirm in Settings to read this list."
            )
        with self.service.session_factory() as session:
            rows = MoodObservations(session).listing(
                limit=query.limit + 1, after=query.after, low_confidence=query.low_confidence
            )
        return {
            "items": [_document(row) for row in rows[: query.limit]],
            "next_after": rows[query.limit - 1].track_id if len(rows) > query.limit else None,
            "low_confidence_enabled": queue_enabled,
        }

    def get(self, query: MoodReviewTrack) -> dict[str, Any]:
        with self.service.session_factory() as session:
            row = MoodObservations(session).get(query.track_id)
        if row is None:
            return {"status": "unmeasured", "track_id": query.track_id}
        return _document(row) | {"status": "measured"}

    def confirm(self, choice: MoodReviewConfirmation) -> dict[str, Any]:
        if not self.service.derived_writes_allowed():
            raise ValueError("The Library writer must be ready to confirm mood axes.")
        with self.service.session_factory() as session:
            row = MoodObservations(session).get(choice.track_id)
            roots = RootRepository(session).list_roots()
        stale = "The mood review was updated or the file changed. Reload it before confirming."
        if row is None or row.review_id != choice.review_id:
            raise ValueError(stale)
        if not containing_mutation_root(row.path, roots, self.service._settings()):
            raise ValueError("The track is outside the available library folders.")
        try:
            source = capture_source_identity(row.path)
        except (MetadataMutationError, OSError) as error:
            raise ValueError(stale) from error
        with self.service.session_factory.begin() as session:
            updated = MoodObservations(session).confirm(
                choice.track_id,
                choice.review_id,
                source,
                energy=choice.energy,
                valence=choice.valence,
            )
        return _document(replace(updated, title=row.title, artist=row.artist))
