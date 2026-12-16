"""Full Auto evidence tiers: strong evidence applies automatically, moderate stays in Review."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application.deep_research_service import (
    _catalog_evidence_tier,
    _catalog_evidence_tier_markers,
    _web_album_summary,
)
from beatneat.application.release_policy import (
    CATALOG_DATE_CONFLICT_MARKER,
    DATE_PRECISION_REDUCED_MARKER,
    EARLIER_COMPILATION_DEBUT_MARKER,
    EXACT_CATALOG_TRACK_MARKER,
    EXACT_CATALOG_VERSION_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    UNCORROBORATED_DATE_PRECISION_MARKER,
    UNDATED_EDITION_MARKER,
)
from beatneat.automation.service import (
    _candidate_requires_original_tracklist_proof,
    _full_auto_artist_change_is_safe,
    _full_auto_candidate_has_canonical_original_release,
    _full_auto_has_explicit_identity_safeguard,
)
from beatneat.providers.musicbrainz import MusicBrainzRecording
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_NOW = datetime(2026, 9, 24, tzinfo=UTC)
_RECORDING = MusicBrainzRecording("recording-1", "Oye Como Va", "Santana", 257000, (), _NOW, False)


def _apple(release_date: str = "1970-09-23", duration_ms: int = 257000, **changes):
    match = WikidataOriginalAlbumMatch(
        song_entity_id="itunes-track-1",
        title="Oye Como Va",
        artist="Santana",
        album_entity_id="itunes-collection-2",
        album="Abraxas",
        musicbrainz_release_group_id="group-1",
        retrieved_at=_NOW,
        from_cache=False,
        release_date=release_date,
        provider_key="itunes",
        provider_name="Apple Music catalog",
        album_kind=None,
        performer_album_verified=False,
        duration_ms=duration_ms,
        collection_verified=True,
    )
    return replace(match, **changes)


def _wikidata(release_date: str):
    return _apple(
        release_date,
        provider_key="wikidata",
        provider_name="Wikidata",
        song_entity_id="Q1",
        album_entity_id="Q2",
        performer_album_verified=True,
        album_kind="studio",
        duration_ms=None,
    )


def _tier(original: str, *matches, local_seconds: float = 258.0, undated_edition: bool = False):
    return _catalog_evidence_tier(
        recording=_RECORDING,
        album="Abraxas",
        release_group_id="group-1",
        original_release_date=original,
        local_seconds=local_seconds,
        matches=matches,
        undated_edition=undated_edition,
    )


def _markers(original: str, *matches, local_seconds: float = 258.0) -> str:
    return _catalog_evidence_tier_markers(
        recording=_RECORDING,
        album="Abraxas",
        release_group_id="group-1",
        original_release_date=original,
        local_seconds=local_seconds,
        matches=matches,
    )


def test_exact_original_year_store_track_is_positive_version_evidence() -> None:
    markers = _markers("1970-09-23", _apple())
    assert EXACT_CATALOG_VERSION_MARKER in markers
    assert CATALOG_DATE_CONFLICT_MARKER not in markers
    assert UNCORROBORATED_DATE_PRECISION_MARKER not in markers


@pytest.mark.parametrize(
    ("catalog_date", "duration_ms"),
    [
        ("2017-12-06", 257000),  # reissue collection: bonus tracks possible, not original-era
        ("1970-09-23", 330000),  # album version is much longer: this file is an edit
    ],
)
def test_reissue_collection_or_edit_is_not_version_evidence(catalog_date, duration_ms) -> None:
    markers = _markers("1970", _apple(catalog_date, duration_ms))
    assert EXACT_CATALOG_VERSION_MARKER not in markers
    # An edit still proves the song's original-year album track; a reissue collection does not.
    assert (EXACT_CATALOG_TRACK_MARKER in markers) is catalog_date.startswith("1970")


def test_catalog_knowing_an_earlier_year_is_a_conflict() -> None:
    # Little Drummer Boy: catalog 1958 original vs proposed 1965 reissue title.
    tier = _tier("1965", _wikidata("1958-11-01"), _apple("1958-11-01"))
    assert CATALOG_DATE_CONFLICT_MARKER in tier.markers
    assert tier.original_release_date == "1965"
    assert EXACT_CATALOG_VERSION_MARKER not in tier.markers


@pytest.mark.parametrize(
    ("original", "catalogs", "written"),
    [
        ("1992-07-10", ("1992-07-14",), "1992-07"),  # Psalm 69: day disagrees
        ("1975-10", ("1975-09-01",), "1975"),  # Face the Music: month disagrees
        ("1995-03-27", ("1995-03-28",), "1995-03"),  # Only Everything: UK/US day
        ("1987-10-02", ("1987",), "1987"),  # Kick: only the year is corroborated
        ("2001-08-10", (), "2001"),  # no catalog corroborates the day
        ("1976-09-11", ("1976-09",), "1976-09"),  # A New World Record
        ("1970-09-23", ("1970-09-23",), "1970-09-23"),  # Abraxas: fully corroborated
    ],
)
def test_written_date_keeps_only_corroborated_precision(original, catalogs, written) -> None:
    tier = _tier(original, *(_wikidata(date) for date in catalogs))
    assert tier.original_release_date == written
    assert CATALOG_DATE_CONFLICT_MARKER not in tier.markers
    assert (DATE_PRECISION_REDUCED_MARKER in tier.markers) is (written != original)


def test_later_catalog_date_is_a_reissue_not_a_conflict() -> None:
    assert _markers("1971", _apple("2017-12-06")) == ""


@pytest.mark.parametrize(
    ("original", "catalog"),
    [
        ("1994-08-12", "1995-02-27"),  # Sex & Violins: one early MB edition vs the real release
        ("1976-12", "1977-11"),  # eleven months later, different year
        ("1994", "1995-02-27"),  # year-only proposal, next-year catalog
        ("1994-08-12", "1995-01-01"),  # next-year year-only placeholder
    ],
)
def test_catalog_date_under_a_year_later_is_a_conflict_not_a_reissue(original, catalog) -> None:
    tier = _tier(original, _apple(catalog))
    assert CATALOG_DATE_CONFLICT_MARKER in tier.markers
    assert EXACT_CATALOG_TRACK_MARKER not in tier.markers


@pytest.mark.parametrize(("original", "catalog"), [("1976-12", "1977-12"), ("1995", "2003-09-30")])
def test_catalog_date_a_year_or_more_later_is_still_a_reissue(original, catalog) -> None:
    # Pamper the Madman (1995) has a 2003 digital release; that is not a date conflict.
    assert CATALOG_DATE_CONFLICT_MARKER not in _tier(original, _apple(catalog)).markers


def test_classified_release_group_year_must_match_a_catalog_only_date() -> None:
    # Chantay Savage: Apple's 1995-01-01 placeholder vs the MusicBrainz group's 1996-03-12.
    classified = _apple(
        "1995-01-01",
        musicbrainz_classification_verified=True,
        musicbrainz_first_release_date="1996-03-12",
    )
    tier = _tier("1995-01-01", classified)
    assert CATALOG_DATE_CONFLICT_MARKER in tier.markers
    assert EXACT_CATALOG_TRACK_MARKER not in tier.markers
    agreeing = replace(classified, musicbrainz_first_release_date="1995-06-01")
    assert CATALOG_DATE_CONFLICT_MARKER not in _tier("1995-01-01", agreeing).markers


def test_undated_edition_without_catalog_dates_is_moderate() -> None:
    # Geordie: the only MB edition linking the song to Save the World (1976) is undated.
    assert UNDATED_EDITION_MARKER in _tier("1976", undated_edition=True).markers
    # Surfacing: undated edition, but a catalog dates the album, so the tier is unaffected.
    assert (
        UNDATED_EDITION_MARKER
        not in _tier("1997-07-15", _apple("1997-07-15"), undated_edition=True).markers
    )
    assert UNDATED_EDITION_MARKER not in _tier("1976").markers


def test_january_first_catalog_dates_are_year_placeholders() -> None:
    assert _markers("1970", _wikidata("1970-01-01")) == ""
    tier = _tier("1970-06-26", _wikidata("1970-01-01"))
    assert CATALOG_DATE_CONFLICT_MARKER not in tier.markers
    assert tier.original_release_date == "1970"


def _candidate(summary: str) -> SimpleNamespace:
    return SimpleNamespace(
        provider="musicbrainz-deep-research",
        provider_recording_id="recording-1",
        provider_release_id=None,
        release_group_id="group-1",
        title="Oye Como Va",
        artist="Santana",
        album="Abraxas",
        edition=None,
        release_date="1970-09-23",
        original_release_date="1970-09-23",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=0.48,
        query_summary=f"{ORIGINAL_ALBUM_VERIFICATION_MARKER}; {PRECISION_GUARDS_POLICY_MARKER}"
        + summary,
    )


def _gate(candidate) -> bool:
    return _full_auto_candidate_has_canonical_original_release(
        candidate,
        current_album="Greatest Hits Of The 70's",
        current_album_artist="Various Artists",
        current_date="2001",
    )


def _web_only_summary() -> str:
    # Apple appearance + exact MusicBrainz artist-album classification, membership unverified.
    return (
        _web_album_summary(None, _apple()) + ", plus exact MusicBrainz artist-album classification"
    )


def test_store_appearance_alone_stays_in_review() -> None:
    candidate = _candidate(_web_only_summary())
    assert _candidate_requires_original_tracklist_proof(candidate)
    assert not _gate(candidate)


def test_exact_original_era_catalog_version_is_strong_evidence() -> None:
    candidate = _candidate(_web_only_summary() + _markers("1970-09-23", _apple()))
    assert not _candidate_requires_original_tracklist_proof(candidate)
    assert _gate(candidate)


def test_title_only_filename_fallback_is_never_strong() -> None:
    # The caller consults the explicit identity safeguard before the release gate.
    summary = "Deep Research used filename title-only fallback, " + _web_only_summary()
    reason = _candidate(summary + _markers("1970-09-23", _apple())).query_summary
    assert _full_auto_has_explicit_identity_safeguard(SimpleNamespace(reason=reason))


@pytest.mark.parametrize(
    "marker",
    [CATALOG_DATE_CONFLICT_MARKER, UNCORROBORATED_DATE_PRECISION_MARKER, UNDATED_EDITION_MARKER],
)
def test_date_markers_demote_even_canonical_primary_album_evidence(marker) -> None:
    canonical = replace_candidate(
        _candidate(", canonical primary Album release context"), provider_release_id="release-1"
    )
    assert _gate(canonical)
    assert not _gate(
        replace_candidate(canonical, query_summary=canonical.query_summary + "; " + marker)
    )


def replace_candidate(candidate: SimpleNamespace, **changes) -> SimpleNamespace:
    return SimpleNamespace(**{**vars(candidate), **changes})


@pytest.mark.parametrize(
    ("current", "proposed", "safe"),
    [
        ("Dr. Hook & The Medicine Show", "Dr. Hook", False),
        ("George Baker", "George Baker Selection", False),
        ("Procul Harum", "Procol Harum", True),
        ("The Prodigy", "Prodigy", True),
        ("Various Artists", "Santana", True),
        ("", "Santana", True),
    ],
)
@pytest.mark.parametrize("policy", ["primary_only", "include_featured"])
def test_automatic_approval_never_recredits_a_named_act(current, proposed, safe, policy) -> None:
    path = Path("M:/Music/Compilation/05 Some Title.mp3")
    assert (
        _full_auto_artist_change_is_safe(current, proposed, path, featured_artist_policy=policy)
        is safe
    )


def test_filename_naming_the_proposed_artist_permits_a_tag_correction() -> None:
    path = Path("M:/Music/Compilation/Santana - Oye Como Va.mp3")
    assert _full_auto_artist_change_is_safe(
        "Tito Puente", "Santana", path, featured_artist_policy="include_featured"
    )


def test_parent_album_policy_makes_an_edit_of_a_proven_album_track_strong() -> None:
    # Disco Inferno: the file is a 3:35 edit; the original-year album track is 10:59.
    edit = _markers("1970-09-23", _apple(duration_ms=659000), local_seconds=215.0)
    assert EXACT_CATALOG_TRACK_MARKER in edit and EXACT_CATALOG_VERSION_MARKER not in edit
    summary = (
        _web_only_summary()
        + "; original-album reference duration differs: exact version unverified"
        + edit
    )
    candidate = _candidate(summary)
    assert not _candidate_requires_original_tracklist_proof(candidate)
    assert _gate(candidate)


def test_edit_without_original_year_album_track_stays_in_review() -> None:
    summary = (
        _web_only_summary()
        + "; original-album reference duration differs: exact version unverified"
        + _markers("1970", _apple("2017-12-06", 659000), local_seconds=215.0)
    )
    candidate = _candidate(summary)
    assert _candidate_requires_original_tracklist_proof(candidate)
    assert not _gate(candidate)


def test_earlier_compilation_debut_demotes_even_canonical_evidence() -> None:
    canonical = replace_candidate(
        _candidate(", canonical primary Album release context"), provider_release_id="release-1"
    )
    assert _gate(canonical)
    debut = replace_candidate(
        canonical, query_summary=canonical.query_summary + "; " + EARLIER_COMPILATION_DEBUT_MARKER
    )
    assert not _gate(debut)
