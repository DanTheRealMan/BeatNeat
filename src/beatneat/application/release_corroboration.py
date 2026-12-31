"""Optional, read-only Wikidata release evidence for the selected Review proposal."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from beatneat.application.provider_runtime import create_wikidata_gateway
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateRecord
from beatneat.providers.http import ProviderHttpError, ProviderResponseError

READ_ONLY_REASON = "This window can't save the lookup's cache. Use the window with write access."


def has_musicbrainz_release(candidate: CandidateRecord) -> bool:
    """Whether the proposal already has a known MusicBrainz release or release group."""
    if candidate.release_group_id:
        return True
    if candidate.provider_release_id is None:
        return False
    try:
        UUID(candidate.provider_release_id)
    except ValueError:
        return False
    return True


def review_release_corroboration(
    factory: SessionFactory,
    settings: UserSettings,
    candidate_id: str,
    *,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Look up evidence without adding to the proposal, workflow, or decision record."""
    if not candidate_id.strip() or len(candidate_id) > 128:
        raise ValueError("Name one Review proposal.")
    if not settings.online_lookup_enabled or not settings.wikidata_release_corroboration_enabled:
        return {"status": "disabled"}
    with factory() as session:
        dossier = IdentificationReviewRepository(session).get_dossier(candidate_id)
    if dossier is None:
        raise ValueError("Unknown Review candidate.")
    candidate = dossier.candidate
    if has_musicbrainz_release(candidate):
        return {"status": "musicbrainz"}
    artist = candidate.album_artist or candidate.artist
    if not candidate.album or not artist:
        return {"status": "missing_release"}
    try:
        match = create_wikidata_gateway(
            factory, settings, service="wikidata_releases"
        ).corroborate_release(title=candidate.album, artist=artist, is_cancelled=is_cancelled)
    except (ProviderHttpError, ProviderResponseError):
        return {"status": "unavailable"}
    if match is None:
        return {"status": "no_match"}
    return {
        "status": "matched",
        "source": "Wikidata",
        "license": "CC0",
        "entity_id": match.entity_id,
        "title": match.title,
        "artist": match.artist,
        "statement_url": match.statement_url,
        "source_urls": list(match.source_urls),
        "retrieved_at": match.retrieved_at.isoformat(),
        "from_cache": match.from_cache,
    }
