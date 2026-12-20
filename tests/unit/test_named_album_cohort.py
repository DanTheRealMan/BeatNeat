"""Named albums may reuse matching audio evidence, never infer a replacement album."""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application import deep_research_service as research


def fixture():
    inventory = SimpleNamespace(
        path=Path("Fixture Artist - Fixture Song.mp3"),
        title="Fixture Song",
        artist="Fixture Artist",
        album="First Album",
        album_artist="Fixture Artist",
    )
    candidate = SimpleNamespace(
        provider="musicbrainz-deep-research",
        provider_recording_id="recording",
        provider_release_id="release",
        release_group_id="group",
        title="Fixture Song",
        artist="Fixture Artist",
        album="First Album",
        confidence_score=0.98,
        recording_confidence_score=0.98,
        release_confidence_score=0.49,
        query_summary=(
            "original-album verification v18; precision-guards policy v1"
            "; canonical primary Album release context. later-album guards policy v1."
            " earlier-album guards policy v1."
        ),
        edition="Official",
        release_date="1982",
        original_release_date="1982",
        source_url="https://musicbrainz.org/release/release",
        rank=1,
        retrieved_at=datetime(2026, 9, 14, tzinfo=UTC),
        genre=None,
        composer=None,
        producer=None,
        publisher=None,
    )
    return inventory, candidate


@pytest.mark.parametrize("album", ["First Album", "  FIRST   album "])
def test_same_named_album_retains_current_proof_without_changing_review_authority(album):
    inventory, candidate = fixture()
    inventory.album = album
    proposals = research._retained_fingerprint_proposals(
        inventory, [candidate], scope="audio_cohort"
    )
    assert len(proposals) == 1
    proposal = proposals[0][2]
    assert proposal.album == "First Album"
    assert proposal.recording_confidence_score == 0.98
    assert proposal.release_confidence_score == 0.49
    assert "Human review remains required" in proposal.query_summary
    assert proposal.evidence[0].kind == "fingerprint_cohort_original_release"
    # Exact-source retry semantics are not broadened by the cross-copy optimization.
    assert not research._retained_fingerprint_proposals(
        inventory, [candidate], scope="source_snapshot"
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("album", "Other Named Album"),
        ("album", "First Album (Deluxe Edition)"),
        ("album", "First Album (Live)"),
        ("album_artist", "Unrelated Artist"),
        ("album_artist", None),
        ("path", Path("Other Artist - Fixture Song.mp3")),
        ("path", Path("Fixture Artist - Different Song.mp3")),
    ],
)
def test_named_album_reuse_rejects_different_owner_album_or_filename(field, value):
    inventory, candidate = fixture()
    setattr(inventory, field, value)
    assert not research._retained_fingerprint_proposals(
        inventory, [candidate], scope="audio_cohort"
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("provider", "independent-original-album"),
        ("provider_recording_id", None),
        ("provider_release_id", None),
        ("release_group_id", None),
        ("recording_confidence_score", 0.949),
        ("release_confidence_score", 0.479),
        ("edition", "Bootleg"),
        ("edition", "Pseudo-Release"),
        ("edition", "Promotion"),
        ("edition", "Cancelled"),
        ("album", "Greatest Hits"),
        ("query_summary", "canonical primary Album release context"),
        ("query_summary", "original-album verification v18; precision-guards policy v1"),
        # 0.7.22: a copy's research from before the later-album guards is not reused.
        (
            "query_summary",
            "original-album verification v18; precision-guards policy v1"
            "; canonical primary Album release context",
        ),
    ],
)
def test_same_names_never_replace_recording_release_and_current_policy_proof(field, value):
    inventory, candidate = fixture()
    setattr(candidate, field, value)
    assert not research._retained_fingerprint_proposals(
        inventory, [candidate], scope="audio_cohort"
    )
