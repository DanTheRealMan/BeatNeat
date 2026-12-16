"""Plan classical tags only from the approved recording's cached MusicBrainz evidence."""

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from beatneat.audio.classical_tags import supports_classical_write
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.db.review_repository import ReviewDecisionRecord
from beatneat.domain.classical_tags import ClassicalTags
from beatneat.domain.identification import carries_exact_values
from beatneat.providers.musicbrainz_works import cached_classical_movement


def plan_classical_work_tags(
    session: Session, decision: ReviewDecisionRecord | None, source: Path
) -> ClassicalTags | None:
    """Return the exact movement fields for a researched, manually approved recording."""

    if (
        decision is None
        or decision.origin != "manual"
        or carries_exact_values(decision.provider)
        or decision.provider_recording_id is None
    ):
        return None
    if not supports_classical_write(source):
        return None
    movement = cached_classical_movement(
        ProviderCacheRepository(session), decision.provider_recording_id, now=datetime.now(UTC)
    )
    return None if movement is None else movement.tags
