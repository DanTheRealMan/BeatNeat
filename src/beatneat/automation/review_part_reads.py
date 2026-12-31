"""Read the decision and naming evidence for one bounded Apply preview together."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import select

from beatneat.application.release_identity import IdentifierReader, recording_evidence
from beatneat.application.review_album_artist import (
    ReviewAlbumArtistEvidence,
    ReviewAlbumArtistRules,
)
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    decision_clears_for,
)
from beatneat.domain.release_identity import MusicBrainzIdentifiers

if TYPE_CHECKING:
    from pathlib import Path

    from beatneat.automation.service import AutomationService


class PartReads:
    def __init__(self, service: AutomationService, targets: list[ReviewDecisionTarget]):
        self.identifiers: dict[str, MusicBrainzIdentifiers] = {}
        settings = service._settings()
        paths = [t.path for t in targets]
        self.policy = service._genre_policy()
        with service.session_factory() as session:
            self.roots = RootRepository(session).list_roots()
            records = InventoryRepository(session).get_by_paths(paths)
            self.inventory = dict(zip(paths, records, strict=True))
            repo = IdentificationReviewRepository(session, settings=settings)
            self.approved = repo.get_approved_decisions(targets)
            self.clears = decision_clears_for(session, [d.id for d in self.approved.values()])
            candidates = list(
                session.scalars(
                    select(IdentificationCandidateModel).where(
                        IdentificationCandidateModel.id.in_([t.candidate_id for t in targets])
                    )
                )
            )
            # The identity map now holds every candidate for this lookup.
            self.recordings = recording_evidence(session, candidates)
            self.contexts = {c.id: repo.get_candidate_release_context(c.id) for c in candidates}
            names = {v for c in candidates for v in (c.artist, c.album_artist) if v}
            names.update(v for row in records if row for v in (row.artist, row.album_artist) if v)
            names.update(d.proposed_artist for d in self.approved.values() if d.proposed_artist)
            evidence = ReviewAlbumArtistEvidence.read(session, settings, candidates, names)
            self.rules = ReviewAlbumArtistRules(
                service.session_factory,
                lambda: settings,
                queue_evidence=evidence,
                artist_cache=service._library_spellings,
                album_cache=service._library_albums,
            )

    def reader_for(self, path: Path, sha256: str) -> IdentifierReader:
        """Reuse only the identifiers of a byte-identical MP3 in this preview part."""
        if path.suffix.casefold() != ".mp3":
            return read_musicbrainz_identifiers
        known = self.identifiers.get(sha256)
        if known is None:
            known = read_musicbrainz_identifiers(path)
            if known is not None:
                self.identifiers[sha256] = known
        return lambda _: known
