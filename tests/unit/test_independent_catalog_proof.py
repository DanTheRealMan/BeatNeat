"""Independent evidence must prove identity AND a studio release, not just a store hit."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application.deep_research_service import _independent_catalog_proposals
from beatneat.automation.service import _full_auto_candidate_has_canonical_original_release
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch


def _facts():
    now = datetime(2026, 9, 11, tzinfo=UTC)
    wikidata = WikidataOriginalAlbumMatch(
        "Q1",
        "Example Song",
        "Example Artist",
        "Q2",
        "First Album",
        None,
        now,
        False,
        release_date="1984-01-01",
        album_kind="studio",
        performer_album_verified=True,
    )
    apple = replace(
        wikidata,
        provider_key="itunes",
        provider_name="Apple Music catalog",
        song_entity_id="itunes-track-1",
        album_entity_id="itunes-collection-2",
        duration_ms=201000,
        collection_verified=True,
        provider_url="https://music.apple.com/us/album/example/2",
    )
    inventory = SimpleNamespace(
        path=Path("Example Artist - Example Song.mp3"),
        title="Example Song",
        artist="Example Artist",
        duration_seconds=201.0,
        fingerprint_duration_seconds=201.0,
        album="Various Artists",
        album_artist="Various Artists",
    )
    return inventory, wikidata, apple


def test_independent_proposal_does_not_invent_musicbrainz_identity():
    inventory, wikidata, apple = _facts()
    result = _independent_catalog_proposals(inventory, (wikidata, apple))
    assert len(result) == 1
    proposal = result[0][2]
    assert proposal.provider == "independent-original-album"
    assert proposal.provider_recording_id == "itunes-track-1"
    assert proposal.release_group_id is None
    assert proposal.album == "First Album"
    assert len(proposal.evidence) == 2
    assert _full_auto_candidate_has_canonical_original_release(
        proposal, current_album="Various Artists"
    )
    assert not _full_auto_candidate_has_canonical_original_release(
        proposal, current_album="Other Artist Album"
    )
    assert not _full_auto_candidate_has_canonical_original_release(
        replace(proposal, query_summary="Unverified store match"), current_album="Various Artists"
    )


@pytest.mark.parametrize(
    ("policy", "expected"),
    [("primary_only", "Example Artist"), ("include_featured", "Example Artist ft. Guest")],
)
def test_independent_proof_preserves_featured_artist_settings(policy, expected):
    inventory, wikidata, apple = _facts()
    credit = "Example Artist feat. Guest"
    inventory.path = Path(f"{credit} - Example Song.mp3")
    inventory.artist = credit
    result = _independent_catalog_proposals(
        inventory,
        (replace(wikidata, artist=credit), replace(apple, artist=credit)),
        featured_artist_policy=policy,
        featured_artist_join_style="ft.",
    )
    assert result[0][2].artist == expected


@pytest.mark.parametrize(
    "defect",
    [
        "one_provider",
        "duration",
        "missing_duration",
        "unverified_collection",
        "not_studio",
        "unverified_performer",
        "chronology",
        "conflicting_album",
        "variant",
        "conflicting_filename",
        "broadcast_tags",
    ],
)
def test_independent_proof_fails_closed(defect):
    inventory, wikidata, apple = _facts()
    if defect == "one_provider":
        wikidata = replace(wikidata, provider_key="itunes")
    elif defect == "duration":
        apple = replace(apple, duration_ms=240000)
    elif defect == "missing_duration":
        apple = replace(apple, duration_ms=None)
    elif defect == "unverified_collection":
        apple = replace(apple, collection_verified=False)
    elif defect == "not_studio":
        wikidata = replace(wikidata, album_kind=None)
    elif defect == "unverified_performer":
        wikidata = replace(wikidata, performer_album_verified=False)
    elif defect == "chronology":
        apple = replace(apple, release_date="2001-01-01")
    elif defect == "conflicting_album":
        apple = replace(apple, album="Other Album")
    elif defect == "variant":
        inventory.path = Path("Example Artist - Example Song (Live).mp3")
    elif defect == "broadcast_tags":
        inventory.album = "KCRW broadcast"
    else:
        inventory.path = Path("Other Artist - Example Song.mp3")
    assert _independent_catalog_proposals(inventory, (wikidata, apple)) == ()
