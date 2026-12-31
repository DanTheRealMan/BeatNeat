"""What Review has selected: the proposal, its candidates, and the cover chosen for it.

``ReviewSelectionState`` is the one shared state object of Review's controllers
(``window.review_selection``). The Review page draws it, the selection controller fills and
clears it when the table's selection changes, the field controller reads the candidate and the
current tags, the cover lookup fills the cover choice, and the approvals and the writes (tags,
paths and the cover) read all of it. It holds values only: no widgets, no slots, nothing that
runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.artwork_service import ArtworkCandidate
from beatneat.audio.id3_reader import ID3Metadata
from beatneat.domain.external_links import ReviewExternalLinks
from beatneat.domain.identification import CandidateRecord
from beatneat.providers.artwork import ArtworkImageBytes


@dataclass(eq=False)
class ReviewSelectionState:
    """The selected Review proposal and the cover chosen for it."""

    # The proposal: its file, the candidate shown, every candidate, the file's current tags.
    review_path: Path | None = None
    candidate_id: str | None = None
    applied_summary: str = ""
    applied_operation: str | None = None
    candidates: list[CandidateRecord] = field(default_factory=list)
    current_tags: ID3Metadata | None = None
    album_artist_keeps: dict[str, str | None] = field(default_factory=dict)
    artist_spelling: str | None = None
    candidate_has_metadata_changes: bool = False
    links: ReviewExternalLinks | None = None
    cover_art_release_id: str | None = None
    # Counts each drawing of a proposal, so a late result for an earlier one is ignored.
    render_epoch: int = 0
    # The cover chosen for it (a provider's candidate or the reviewer's own image), its bytes and
    # where they came from; the generation counts each new choice so stale fetches are dropped.
    artwork_candidate: ArtworkCandidate | None = None
    artwork_payload: ArtworkImageBytes | None = None
    artwork_provenance: ArtworkProvenance | None = None
    artwork_generation: int = 0
