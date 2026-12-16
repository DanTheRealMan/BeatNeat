"""Cover recordings cannot inherit another performer's album or cached authority."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from tests.unit.providers.test_wikidata import _entity_claim, _memory_gateway

from beatneat.application.deep_research_service import (
    _has_originating_studio_relationship,
    _independent_album_group_is_sufficient,
    _web_album_evidence,
    _web_album_summary,
)
from beatneat.application.release_policy import proposal_requires_original_album_recheck
from beatneat.providers.http import ProviderResponseError
from beatneat.providers.musicbrainz import MusicBrainzRecording
from beatneat.providers.wikidata import (
    WikidataOriginalAlbumMatch,
    _cache_document,
    _parse_cached_matches,
    _parse_matches,
)

NOW = datetime(2026, 9, 14, tzinfo=UTC)
GROUP = "00000000-0000-4000-8000-000000000001"


def entity(label, claims):
    return {"labels": {"en": {"value": label}}, "claims": claims}


def fixture():
    songs = {
        "Q1": entity(
            "Fixture Song",
            {
                "P175": [_entity_claim("Q2"), _entity_claim("Q3")],
                "P13602": [_entity_claim("Q4"), _entity_claim("Q5")],
            },
        )
    }
    references = {
        "Q2": entity("Original Artist", {}),
        "Q3": entity("Cover Artist", {}),
        "Q4": entity("Original LP", {"P175": [_entity_claim("Q2")]}),
        "Q5": entity("Cover LP", {"P175": [_entity_claim("Q3")]}),
    }
    return songs, references


def parse(songs, references):
    return _parse_matches(
        songs,
        references,
        title="Fixture Song",
        artist="Cover Artist",
        retrieved_at=NOW,
        from_cache=False,
    )


def test_multi_performer_composition_only_returns_the_cover_performers_album():
    songs, references = fixture()
    result = parse(songs, references)
    assert [m.album for m in result] == ["Cover LP"]
    assert result[0].performer_album_verified


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_owner",
        "unknown_owner",
        "additional_owner",
        "deprecated_owner",
        "deprecated_song_performer",
        "deprecated_relationship",
        "conflicting_qualifier",
        "unknown_qualifier",
    ],
)
def test_incomplete_conflicting_or_deprecated_relationship_is_not_album_proof(mutation):
    songs, references = fixture()
    song = songs["Q1"]["claims"]
    owners = references["Q5"]["claims"]["P175"]
    if mutation == "missing_owner":
        references["Q5"]["claims"].pop("P175")
    elif mutation == "unknown_owner":
        owners[:] = [_entity_claim("Q9")]
    elif mutation == "additional_owner":
        owners.append(_entity_claim("Q2"))
    elif mutation == "deprecated_owner":
        owners[0]["rank"] = "deprecated"
    elif mutation == "deprecated_song_performer":
        song["P175"][1]["rank"] = "deprecated"
    elif mutation == "deprecated_relationship":
        song["P13602"][1]["rank"] = "deprecated"
    else:
        song["P13602"][1]["qualifiers"] = {
            "P175": [
                _entity_claim("Q2")["mainsnak"]
                if mutation == "conflicting_qualifier"
                else {"snaktype": "somevalue"}
            ]
        }
    assert parse(songs, references) == ()


def test_explicit_matching_performer_qualifier_is_preserved():
    songs, references = fixture()
    songs["Q1"]["claims"]["P13602"][1]["qualifiers"] = {"P175": [_entity_claim("Q3")["mainsnak"]]}
    assert [m.album for m in parse(songs, references)] == ["Cover LP"]


def match():
    return WikidataOriginalAlbumMatch(
        "Q1",
        "Fixture Song",
        "Cover Artist",
        "Q5",
        "Cover LP",
        GROUP,
        NOW,
        False,
        release_date="2003",
        album_kind="studio",
    )


def test_unverified_wikidata_relationship_cannot_survive_outage_as_original_proof():
    assert not _has_originating_studio_relationship(match())
    assert not _independent_album_group_is_sufficient([match()])


def test_verified_performer_relationship_survives_outage_without_inventing_mb_success():
    verified = replace(match(), performer_album_verified=True)
    assert _has_originating_studio_relationship(verified)
    assert _independent_album_group_is_sufficient([verified])
    recording = MusicBrainzRecording(GROUP, "Fixture Song", "Cover Artist", 201000, (), NOW, False)
    evidence = _web_album_evidence(recording, None, verified)[0]
    assert "independently classified" not in evidence.summary
    assert evidence.weight == 0.82


def test_release_group_identifier_does_not_claim_successful_classification():
    owned = replace(match(), performer_album_verified=True, album_kind=None)
    recording = MusicBrainzRecording(GROUP, "Fixture Song", "Cover Artist", 201000, (), NOW, False)
    assert "artist-album classification" not in _web_album_summary(None, owned)
    assert "independently classified" not in _web_album_evidence(recording, None, owned)[0].summary
    verified = replace(owned, musicbrainz_classification_verified=True)
    assert "artist-album classification" in _web_album_summary(None, verified)
    assert "independently classified" in _web_album_evidence(recording, None, verified)[0].summary


def test_cache_cannot_upgrade_legacy_relationship_or_musicbrainz_id_to_proof():
    document = _cache_document(match())
    with pytest.raises(ProviderResponseError, match="performer"):
        _parse_cached_matches({"matches": [document]}, NOW)
    verified = replace(match(), performer_album_verified=True)
    cached = _parse_cached_matches({"matches": [_cache_document(verified)]}, NOW)[0]
    assert cached.performer_album_verified and cached.from_cache
    assert not cached.musicbrainz_classification_verified


def test_gateway_does_not_read_pre_ownership_normalized_cache():
    from hashlib import sha256

    from tests.unit.providers.test_itunes_artwork import FakeCache

    cache = FakeCache()
    key = sha256("\0".join(("fixture song", "cover artist", "5")).encode()).hexdigest()
    cache.upsert(
        provider="wikidata",
        key=f"original-album:normalized-v4:{key}",
        payload={"matches": [_cache_document(match())]},
        retrieved_at=NOW,
        expires_at=None,
    )
    gateway, transport = _memory_gateway([{"search": []}])
    gateway._cache = cache
    assert gateway.search_original_albums(title="Fixture Song", artist="Cover Artist") == ()
    assert len(transport.requests) == 1


@pytest.mark.parametrize("provider", ["musicbrainz-deep-research", "independent-original-album"])
def test_pre_ownership_automatic_proposal_needs_fresh_research(provider):
    assert proposal_requires_original_album_recheck(
        "Cover LP",
        "original-album verification v17; independent studio album proof v1",
        provider=provider,
    )


def test_regular_fingerprint_proposal_does_not_require_a_deep_research_marker():
    assert not proposal_requires_original_album_recheck(
        "Cover LP",
        "Fingerprint match with primary Album release context",
        provider="acoustid+musicbrainz",
    )


@pytest.mark.parametrize("value", [None, []])
def test_absent_original_album_claim_never_invents_membership(value):
    songs, references = fixture()
    songs["Q1"]["claims"]["P13602"] = value
    assert parse(songs, references) == ()


@pytest.mark.parametrize("state", ["successful", "failed_retryable", "failed_terminal", "no_match"])
@pytest.mark.parametrize("owned", [True, False])
def test_verification_pipeline_records_actual_classification_success_only(state, owned):
    from types import SimpleNamespace

    from beatneat.application.deep_research_service import DeepResearchService
    from beatneat.providers.musicbrainz import MusicBrainzReleaseGroupClassification

    classification = MusicBrainzReleaseGroupClassification(
        GROUP, "Cover LP", "Cover Artist", "2003", "Album", (), NOW, False
    )
    calls = []

    def classify(**kwargs):
        calls.append(kwargs)
        return (
            classification if state == "successful" else None,
            state if state.startswith("failed_") else None,
        )

    service = SimpleNamespace(_research_musicbrainz_album_classification=classify)
    result, failures = DeepResearchService._verify_unlinked_web_albums(
        service,
        run=None,
        matches=(replace(match(), performer_album_verified=owned),),
        recordings=[],
        timestamp=NOW,
        is_cancelled=lambda: False,
    )
    assert bool(calls) == owned
    assert bool(result) == (owned and state in {"successful", "failed_retryable"})
    if result:
        assert result[0].musicbrainz_classification_verified == (state == "successful")
    assert bool(failures) == (owned and state.startswith("failed_"))


@pytest.mark.parametrize("qualifiers", [None, {"P175": "bad"}, {"P175": []}, {"P175": [{}] * 33}])
def test_malformed_performer_qualifiers_fail_closed(qualifiers):
    songs, references = fixture()
    songs["Q1"]["claims"]["P13602"][1]["qualifiers"] = qualifiers
    with pytest.raises(ProviderResponseError, match="qualifiers"):
        parse(songs, references)
