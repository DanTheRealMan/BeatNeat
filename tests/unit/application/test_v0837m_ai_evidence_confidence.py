"""0.8.37 merge (parts AC2 and AI): stored AI answers never change a fitted evidence confidence.

Part AI's answers join the hard-track evidence as the kinds ``ai_research_report`` and
``ai_cover_reading`` (``application/ai_evidence``). Part AC2's evidence-confidence model
(``application/evidence_confidence``) was fitted before any AI answer existed and knows neither
kind: such an item is no independent kind of evidence, adds no feature with a weight and counts as
no support, so the per-field values, the kinds behind them and what is confident stay exactly as
without it. An uncited answer (a local model's) is never a suggestion at all, so it never agrees.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from beatneat.application.ai_evidence import (
    COVER_KIND,
    COVER_SOURCE,
    REPORT_KIND,
    REPORT_SOURCE,
)
from beatneat.application.evidence_confidence import (
    KINDS,
    EvidenceFact,
    FileFacts,
    ProposalFacts,
    classify,
    evidence_confidence,
    features,
    proposal_facts,
)
from beatneat.application.evidence_confidence_model import MODEL
from beatneat.application.hard_track_evidence import Suggestion, with_evidence
from beatneat.domain.identification import CandidateProposal

_AI_KINDS = (REPORT_KIND, COVER_KIND)


def _facts(*evidence: EvidenceFact) -> ProposalFacts:
    return ProposalFacts(
        provider="musicbrainz-deep-research",
        score=0.97,
        title="Xanadu",
        artist="Rush",
        album="A Farewell to Kings",
        date="1977-09-01",
        recording_score=0.97,
        release_score=0.9,
        candidates=2,
        alternatives=1,
        evidence=(
            EvidenceFact("fingerprint_match", True, "AcoustID"),
            EvidenceFact("duration_integrity", True, "MusicBrainz"),
            EvidenceFact("metadata_similarity", True, "File tags"),
            *evidence,
        ),
        file=FileFacts(title="Xanadu", artist="Rush", album="Exit Stage Left", date="1981"),
    )


def _same(left: object, right: object) -> None:
    assert getattr(left, "values") == getattr(right, "values")  # noqa: B009
    assert getattr(left, "supports") == getattr(right, "supports")  # noqa: B009
    assert getattr(left, "contradicts") == getattr(right, "contradicts")  # noqa: B009
    assert getattr(left, "confident") == getattr(right, "confident")  # noqa: B009


def test_the_model_knows_no_ai_kind() -> None:
    for kind in _AI_KINDS:
        assert classify(kind, REPORT_SOURCE) == (None, frozenset())
        assert classify(kind, COVER_SOURCE) == (None, frozenset())
        assert kind not in KINDS
    weighted = {
        name
        for fields in MODEL["weights"].values()
        for name in fields  # type: ignore[index]
    }
    assert not any(kind in name for name in weighted for kind in _AI_KINDS)


@pytest.mark.parametrize("supports", [True, False])
def test_an_ai_answer_changes_no_fitted_confidence(supports: bool) -> None:
    plain = evidence_confidence(_facts())
    with_ai = evidence_confidence(
        _facts(
            EvidenceFact(REPORT_KIND, supports, REPORT_SOURCE),
            EvidenceFact(COVER_KIND, supports, COVER_SOURCE),
        )
    )
    _same(plain, with_ai)
    # An uncited report provides no candidate model input.
    added = set(features(_facts(EvidenceFact(REPORT_KIND, supports, REPORT_SOURCE)))) - set(
        features(_facts())
    )
    assert not added


def _proposal(**values: object) -> CandidateProposal:
    base: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "provider_recording_id": "rec-1",
        "provider_release_id": "rel-1",
        "title": "Xanadu",
        "artist": "Rush",
        "album": "A Farewell to Kings",
        "release_group_id": None,
        "release_date": "1977-09-01",
        "original_release_date": "1977-09-01",
        "edition": "Official",
        "source_url": None,
        "confidence_score": 0.97,
        "recording_confidence_score": 0.97,
        "release_confidence_score": 0.9,
        "rank": 1,
        "query_summary": "original-album verification v18. Human review remains required.",
        "retrieved_at": datetime.now(UTC),
    }
    base.update(values)
    return CandidateProposal(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize("album", ["A Farewell to Kings", "Exit Stage Left"])
def test_ai_suggestions_joined_as_evidence_change_no_fitted_confidence(album: str) -> None:
    """Through the hard-track step: a cited report and a cover reading (agreeing with the
    proposal, or naming another album) become evidence items, also a corroboration with a
    catalogue, and the proposal's evidence confidence stays the same."""

    lead = _proposal()
    file = FileFacts(title="Xanadu", artist="Rush", album="Exit Stage Left", date="1981")
    suggestions = (
        Suggestion(
            source=REPORT_SOURCE,
            kind=REPORT_KIND,
            title="Xanadu",
            artist="Rush",
            album=album,
            date="1977-09-01",
            summary="The report names this track.",
            url="https://example.org/recording",
        ),
        Suggestion(
            source=COVER_SOURCE,
            kind=COVER_KIND,
            artist="Rush",
            album=album,
            summary="The cover reads this album.",
        ),
    )
    (annotated,) = with_evidence((lead,), suggestions, retrieved_at=datetime.now(UTC))
    kinds = {item.kind for item in annotated.evidence}
    assert {REPORT_KIND, COVER_KIND} <= kinds
    before = evidence_confidence(proposal_facts(lead, candidates=(lead,), file=file))
    annotated_facts = proposal_facts(annotated, candidates=(annotated,), file=file)
    sign = "+" if album == "A Farewell to Kings" else "-"
    assert features(annotated_facts)[f"item:{REPORT_KIND}:other:{sign}"] == 1
    after = evidence_confidence(annotated_facts)
    _same(before, after)
    # The same proposal with evidence the model does know still moves (the test can fail).
    known = replace(
        annotated,
        evidence=(
            *annotated.evidence,
            *(
                replace(item, kind="fingerprint_match", source="AcoustID", supports=True)
                for item in annotated.evidence
                if item.kind == REPORT_KIND
            ),
        ),
    )
    moved = evidence_confidence(proposal_facts(known, candidates=(known,), file=file))
    assert moved.supports["song"] != before.supports["song"]
