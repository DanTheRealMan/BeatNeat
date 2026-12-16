"""A store appearance or album classification is not original tracklist membership."""

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from beatneat.application.deep_research_service import (
    _matching_album_web_result,
    _web_album_evidence,
    _web_album_summary,
)
from beatneat.application.release_policy import (
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
)
from beatneat.automation.service import (
    _candidate_requires_original_tracklist_proof,
    _full_auto_candidate_has_canonical_original_release,
)
from beatneat.providers.musicbrainz import MusicBrainzRecording
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch


def facts(provider="itunes", group=None, kind=None):
    now = datetime(2026, 9, 13, tzinfo=UTC)
    match = WikidataOriginalAlbumMatch(
        song_entity_id="itunes-track-1" if provider == "itunes" else "Q1",
        title="Example Song",
        artist="Example Artist",
        album_entity_id="itunes-collection-2" if provider == "itunes" else "Q2",
        album="Artist Album",
        musicbrainz_release_group_id=group,
        retrieved_at=now,
        from_cache=False,
        release_date="1986-01-01",
        provider_key=provider,
        provider_name=provider,
        album_kind=kind,
        performer_album_verified=provider == "wikidata",
        duration_ms=180000,
        collection_verified=True,
    )
    recording = MusicBrainzRecording(
        "recording-1", match.title, match.artist, 180000, (), now, False
    )
    return match, recording


def candidate(summary, group=None, release=None):
    return SimpleNamespace(
        provider="musicbrainz-deep-research",
        provider_recording_id="recording-1",
        provider_release_id=release,
        release_group_id=group,
        title="Example Song",
        artist="Example Artist",
        album="Artist Album",
        edition=None,
        release_date="1986-01-01",
        original_release_date="1986-01-01",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=0.48,
        query_summary=f"{ORIGINAL_ALBUM_VERIFICATION_MARKER}; {PRECISION_GUARDS_POLICY_MARKER}"
        + summary,
    )


@pytest.mark.parametrize("group", [None, "group-1"])
@pytest.mark.parametrize(
    "provider,kind", [("itunes", None), ("itunes", "studio"), ("wikidata", None)]
)
def test_catalog_appearance_without_originating_studio_proof_stays_reviewable(
    group, provider, kind
):
    match, recording = facts(provider, group, kind)
    summary = _web_album_summary(None, match)
    proposal = candidate(summary, group)
    assert _candidate_requires_original_tracklist_proof(proposal)
    assert not _full_auto_candidate_has_canonical_original_release(
        proposal,
        current_album="Various Artists",
        current_album_artist="Various Artists",
        current_date="2001",
    )
    assert "original tracklist membership unverified" in summary
    assert (
        "original tracklist membership unverified"
        in _web_album_evidence(recording, None, match)[0].summary.casefold()
    )
    # Keep the useful match and provenance instead of erasing it during provider recovery.
    assert _matching_album_web_result(recording=recording, release=None, matches=(match,)) is match


@pytest.mark.parametrize("group", [None, "group-1"])
def test_explicit_originating_studio_relationship_remains_usable(group):
    match, _ = facts("wikidata", group, "studio")
    summary = _web_album_summary(None, match)
    assert "structured originating studio album relationship" in summary
    proposal = candidate(summary, group)
    assert not _candidate_requires_original_tracklist_proof(proposal)
    assert _full_auto_candidate_has_canonical_original_release(
        proposal,
        current_album="Various Artists",
        current_album_artist="Various Artists",
        current_date="2001",
    )


@pytest.mark.parametrize("group", [None, "group-1"])
@pytest.mark.parametrize("automatic_reapproval", [False, True])
def test_song_origin_cannot_resolve_explicit_album_version_duration_conflict(
    group, automatic_reapproval
):
    match, _ = facts("wikidata", group, "studio")
    proposal = candidate(
        _web_album_summary(None, match)
        + "; original-album reference duration differs: exact version unverified",
        group,
    )
    assert _candidate_requires_original_tracklist_proof(proposal)
    assert not _full_auto_candidate_has_canonical_original_release(
        proposal,
        current_album="Various Artists",
        current_album_artist="Various Artists",
        current_date="2001",
        allow_replacing_automatic_release=automatic_reapproval,
    )
    # Keep the song-origin evidence available for Review and later provider recovery.
    assert "structured originating studio album relationship" in proposal.query_summary


def test_current_recording_linked_release_is_not_a_web_only_version_conflict():
    proposal = candidate(
        "; canonical primary Album release context; "
        "original-album reference duration differs: exact version unverified",
        "group-1",
        "original-edition",
    )
    assert not _candidate_requires_original_tracklist_proof(proposal)
    assert _full_auto_candidate_has_canonical_original_release(
        proposal, current_album="Various Artists"
    )


@pytest.mark.parametrize("group", [None, "group-1"])
def test_legacy_generic_catalog_proof_cannot_bypass_membership_check(group):
    summary = ", plus independent structured catalog original-album proof"
    if group:
        summary += (
            ", independent structured catalog evidence and exact MusicBrainz "
            "artist-album classification"
        )
    proposal = candidate(summary, group)
    assert _candidate_requires_original_tracklist_proof(proposal)
    assert not _full_auto_candidate_has_canonical_original_release(
        proposal, current_album="Various Artists"
    )


def test_recording_linked_original_edition_is_not_held_by_web_membership_guard():
    match, _ = facts()
    release = SimpleNamespace(release_group_id="group-1")
    proposal = candidate(_web_album_summary(release, match), "group-1", "release-1")
    assert not _candidate_requires_original_tracklist_proof(proposal)
    assert _full_auto_candidate_has_canonical_original_release(
        proposal, current_album="Various Artists"
    )


def test_apple_date_cannot_hide_same_album_originating_relationship():
    apple, recording = facts()
    wikidata, _ = facts("wikidata", "group-1", "studio")
    wikidata = replace(wikidata, release_date="1986-12-01")
    assert (
        _matching_album_web_result(recording=recording, release=None, matches=(apple, wikidata))
        is wikidata
    )


@pytest.mark.parametrize("defect", ["missing_date", "non_wikidata_song", "non_wikidata_album"])
def test_incomplete_originating_relationship_is_not_authority(defect):
    match, _ = facts("wikidata", "group-1", "studio")
    if defect == "missing_date":
        match = replace(match, release_date=None)
    elif defect == "non_wikidata_song":
        match = replace(match, song_entity_id="itunes-track-1")
    else:
        match = replace(match, album_entity_id="itunes-collection-2")
    assert "original tracklist membership unverified" in _web_album_summary(None, match)


def test_identity_only_candidate_without_album_has_no_tracklist_claim():
    proposal = candidate("; identity-only research")
    proposal.album = None
    assert not _candidate_requires_original_tracklist_proof(proposal)


def test_an_independent_catalog_outranks_an_exactly_titled_discogs_master():
    """0.7.17: an Apple "(Deluxe Edition)" listing corroborates before a Discogs master."""

    apple, recording = facts("itunes", None, None)
    apple = replace(apple, album="Artist Album (Deluxe Edition)")
    discogs = replace(
        apple,
        album="Artist Album",
        provider_key="discogs",
        provider_name="Discogs",
        album_entity_id="discogs-master-9",
        song_entity_id="discogs-master-track-9-A1",
    )
    release = SimpleNamespace(
        release_group_id="group-1", release_group_title="Artist Album", title="Artist Album"
    )

    chosen = _matching_album_web_result(
        recording=recording, release=release, matches=(discogs, apple)
    )

    assert chosen is apple
