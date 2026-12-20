"""0.8.37 part AC2: Full Auto acts on the evidence confidence under
``research_confidence_routing = calibrated``: a field is written automatically only when it is
confident (0.95 or more from at least two independent kinds of evidence).

Synthetic seed library only (``seed_synthetic_uat``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from beatneat.application.evidence_confidence import EvidenceConfidence
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget

_CANONICAL = (
    "Deep Research used filename, MusicBrainz indexed search, canonical recording data and "
    "original-release chronology (original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)


def _confidence(song: float, album: float, date: float, kinds: int = 2) -> str:
    supports = ("musicbrainz", "fingerprint", "file")[:kinds]
    values = {"song": song, "album": album, "date": date}
    confident = {}
    previous = True
    for name in ("song", "album", "date"):
        previous = previous and values[name] >= 0.95 and kinds >= 2
        confident[name] = previous
    return EvidenceConfidence(
        values=values,  # type: ignore[arg-type]
        supports={name: supports for name in ("song", "album", "date")},  # type: ignore[misc]
        contradicts={name: () for name in ("song", "album", "date")},  # type: ignore[misc]
        model="test",
        confident=confident,  # type: ignore[arg-type]
    ).json()


def _seed(
    tmp_path: Path,
    name: str,
    *,
    routing: str,
    confidence: str | None,
    threshold: int = 95,
    provider: str = "musicbrainz-deep-research",
) -> tuple[Path, Any]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    settings = service._settings().model_copy(
        update={
            "full_auto_moderate_evidence": "apply_confident_fields",
            "research_confidence_routing": routing,
            "research_confidence_threshold_percent": threshold,
        }
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    renamed = seeded.source_path.with_name("Snap - Rhythm Is a Dancer.mp3")
    seeded.source_path.rename(renamed)
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.path = str(renamed)
        inventory.normalized_path = normalize_path(renamed)
        inventory.filename = renamed.name
        inventory.artist, inventory.title = ("DJ Upload", "Rhythm Is A Dancer (Snap!)")
        inventory.album = "Megamix"
        inventory.album_artist = None
        inventory.date = "1994-02-10"
        candidate.provider = provider
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.artist, candidate.title = ("Snap!", "Rhythm Is a Dancer")
        candidate.album = "Canonical Original Album"
        candidate.release_date = "1992-03-17"
        candidate.original_release_date = "1992-03-17"
        candidate.edition = "US \N{MIDDLE DOT} Official"
        candidate.recording_confidence_score = 0.99
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.99
        candidate.composer = None
        candidate.query_summary = _CANONICAL
        candidate.status = "proposed"
        candidate.evidence_confidence_json = confidence
        candidate.evidence_confidence = (
            None if confidence is None else EvidenceConfidence.from_json(confidence).overall  # type: ignore[union-attr]
        )
        inventory.review_state = "required"
        inventory.provider_lookup_state = "completed"
        inventory.current_identification_run_id = candidate.identification_run_id
    return renamed, service


def _select(path: Path, service: Any) -> tuple[Any, dict[str, Any] | None]:
    try:
        item, _release_preserved = service._full_auto_review_selection(path)
        outcome = None if item is not None else service._full_auto_expected_outcome(path)
    finally:
        service.close()
    return item, outcome


def test_a_confident_proposal_takes_the_full_route_as_before(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path, "confident", routing="calibrated", confidence=_confidence(0.99, 0.98, 0.97)
    )
    item, _outcome = _select(path, service)
    assert item is not None and item.review_state == "approved"
    assert item.proposed_album == "Canonical Original Album"


def test_a_song_short_of_the_band_writes_nothing(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path, "weak-song", routing="calibrated", confidence=_confidence(0.9, 0.8, 0.7)
    )
    item, outcome = _select(path, service)
    assert item is None
    assert outcome is not None
    assert "evidence_confidence_below_band" in str(outcome)
    assert "Song 90 %" in str(outcome)


def test_full_auto_and_review_apply_the_selected_percentage_to_saved_evidence(
    tmp_path: Path,
) -> None:
    path, service = _seed(
        tmp_path,
        "selected-band",
        routing="calibrated",
        confidence=_confidence(0.91, 0.90, 0.89),
        threshold=88,
    )
    try:
        item = service._review_queue_item(path)
        assert service._full_auto_confidence_gate(path, item) is None
        why = service.get_review_why(path=path)
        assert "Date 89 %" in str(why)
        stricter = service._settings().model_copy(
            update={"research_confidence_threshold_percent": 92}
        )
        service._settings = lambda: stricter
        gate = service._full_auto_confidence_gate(path, item)
        assert gate is not None and gate[0] == "song"
        assert "below 92 %" in str(service.get_review_why(path=path))
    finally:
        service.close()


def test_one_kind_of_evidence_is_never_confident(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path,
        "one-kind",
        routing="calibrated",
        confidence=_confidence(0.99, 0.99, 0.99, kinds=1),
    )
    item, outcome = _select(path, service)
    assert item is None
    assert "one kind of evidence is not enough" in str(outcome)


def test_a_confident_song_with_a_doubtful_album_keeps_the_release_fields(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path, "weak-album", routing="calibrated", confidence=_confidence(0.99, 0.80, 0.70)
    )
    try:
        item, release_preserved = service._full_auto_review_selection(path)
    finally:
        service.close()
    # The identity route: the song's fields are approved, every release field is kept.
    assert item is not None and item.review_state == "approved"
    assert release_preserved is True
    assert item.proposed_album != "Canonical Original Album"


def test_score_routing_ignores_the_evidence_confidence(tmp_path: Path) -> None:
    path, service = _seed(tmp_path, "score", routing="score", confidence=_confidence(0.5, 0.4, 0.3))
    item, _outcome = _select(path, service)
    assert item is not None and item.review_state == "approved"
    assert item.proposed_album == "Canonical Original Album"


@pytest.mark.parametrize("routing", ["calibrated", "score"])
def test_unknown_providers_cannot_route_to_full_auto(tmp_path: Path, routing: str) -> None:
    path, service = _seed(
        tmp_path,
        "unknown-provider",
        routing=routing,
        confidence=_confidence(1.0, 1.0, 1.0),
        provider="fake-musicbrainz-x",
    )
    before = path.read_bytes()
    item, outcome = _select(path, service)
    assert item is None
    assert "unrecognized_proposal_provider" in str(outcome)
    assert path.read_bytes() == before


def test_full_auto_holds_an_old_automatic_approval_from_an_unknown_provider(tmp_path: Path) -> None:
    path, service = _seed(
        tmp_path,
        "unknown-provider-replay",
        routing="calibrated",
        confidence=_confidence(1.0, 1.0, 1.0),
        provider="fake-musicbrainz-x",
    )
    before = path.read_bytes()
    target = ReviewDecisionTarget(path, service._review_queue_item(path).top_candidate_id)
    with service.session_factory.begin() as session:
        IdentificationReviewRepository(session).approve_candidates((target,), origin="full_auto")
    item, outcome = _select(path, service)
    assert item is None
    assert "unrecognized_proposal_provider" in str(outcome)
    assert path.read_bytes() == before


def test_a_candidate_stored_before_it_is_worked_out_on_the_fly(tmp_path: Path) -> None:
    path, service = _seed(tmp_path, "unstored", routing="calibrated", confidence=None)
    gate = service._full_auto_confidence_gate(path, service._review_queue_item(path))
    service.close()
    # The seed's candidate has no stored evidence: its album is not confident.
    assert gate is not None and gate[1] == "evidence_confidence_below_band"
