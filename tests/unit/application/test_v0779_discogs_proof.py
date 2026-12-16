"""0.7.79 (roadmap 23): Discogs release data as review-grade proof of a pre-1965 single or LP.

The fixtures are recorded from a provider cache (read-only): the Discogs catalog search's answers
for held review rows and the 0.7.11 master tracklists
(``data/discogs_release_proof_20261019.json``): Patti Page's 1950 "Tennessee Waltz" (three 1950
pairings), Jack Scott's 1958 single and LP, Johnnie Ray's "Cry" (a 1954 EP before a 1962 single),
Rusty Draper's 1955 single, Little Willie Foster's 1957 Cobra single. A main release's formats,
label and catalog number are synthetic (no cached answer exists). No provider is contacted.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.discogs_proof import (
    DISCOGS_ALBUM_PROOF_MARKER,
    DISCOGS_COMPLETE_PROOF_MARKER,
    DISCOGS_PROOF_PROVIDER,
    DISCOGS_PROOF_REVIEW_MARKER,
    DISCOGS_SAME_YEAR_SINGLES_MARKER,
    DISCOGS_SINGLE_PROOF_MARKER,
    REVIEW_ONLY_SENTENCE,
    DiscogsLookups,
    DiscogsProofPolicy,
    choose_discogs_proof,
    corroboration_evidence,
    discogs_proof_proposals,
    discogs_song_entries,
    earliest_release_year,
    later_artist_album,
)
from beatneat.application.provider_runtime import (
    album_choice_policy,
    credit_model_policy,
    discogs_proof_policy,
)
from beatneat.application.release_policy import (
    ORIGINAL_SINGLE_MARKER,
    SINGLE_TITLE_CLASH_MARKER,
    AlbumChoicePolicy,
)
from beatneat.config import UserSettings
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.catalog_search import _match_from_cache
from beatneat.providers.discogs_release import (
    DiscogsFormat,
    DiscogsLabel,
    DiscogsMasterFacts,
    DiscogsReleaseFacts,
    DiscogsTrack,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_NOW = datetime(2026, 10, 19, 12, tzinfo=UTC)
_FIXTURE = json.loads(
    (Path(__file__).parent / "data" / "discogs_release_proof_20261019.json").read_text(
        encoding="utf-8"
    )
)


def _matches(name: str) -> tuple[WikidataOriginalAlbumMatch, ...]:
    entry = _FIXTURE["master_searches"][name]
    retrieved = datetime.fromisoformat(entry["retrieved_at"]).replace(tzinfo=UTC)
    return tuple(_match_from_cache(row, retrieved) for row in entry["matches"])


def _legacy_master(master_id: int, fetch: bool) -> DiscogsMasterFacts | None:
    del fetch
    tracks = _FIXTURE["master_tracklists"].get(str(master_id))
    if tracks is None:
        return None
    return DiscogsMasterFacts(
        master_id=master_id,
        title=None,
        artists=(),
        year=None,
        main_release_id=None,
        tracklist=tuple(DiscogsTrack(*track) for track in tracks),
        image_url=None,
        thumbnail_url=None,
        retrieved_at=_NOW,
        from_cache=True,
        complete=False,
    )


def _lookups(**overrides: Any) -> DiscogsLookups:
    return DiscogsLookups(
        master=overrides.get("master", _legacy_master),
        release=overrides.get("release", lambda _release, _fetch: None),
        requests_left=overrides.get("requests", 0),
    )


def _proof(
    name: str,
    song: str,
    performer: str,
    seconds: float | None,
    *,
    policy: DiscogsProofPolicy | None = None,
    album_policy: AlbumChoicePolicy | None = None,
    lookups: DiscogsLookups | None = None,
    only: frozenset[int] | None = None,
) -> Any:
    chosen = policy or DiscogsProofPolicy()
    matches = tuple(
        match
        for match in _matches(name)
        if only is None or int(match.album_entity_id.removeprefix("discogs-master-")) in only
    )
    entries = discogs_song_entries(
        matches,
        song=song,
        performer=performer,
        local_seconds=seconds,
        policy=chosen,
        lookups=lookups or _lookups(),
    )
    albums = album_policy or AlbumChoicePolicy()
    return entries, choose_discogs_proof(
        entries,
        policy=chosen,
        much_later_album_years=albums.much_later_album_years,
        single_later_album=albums.single_later_album,
    )


# ---- settings ------------------------------------------------------------------------------------


def test_the_defaults_are_review_only_proof_for_pre_1965_releases() -> None:
    settings = UserSettings()
    policy = discogs_proof_policy(settings)

    assert policy == DiscogsProofPolicy()
    assert (policy.mode, policy.last_year, policy.route, policy.requests, policy.albums) == (
        "propose",
        1964,
        "review_only",
        2,
        "after_single",
    )
    assert policy.research_stamp() == "" and credit_model_policy(settings).research_stamp() == ""
    # The defaults keep the research stamp of 0.7.77.
    assert album_choice_policy(settings).research_stamp() == ""
    changed = settings.model_copy(update={"discogs_release_proof_last_year": 1969})
    assert album_choice_policy(changed).research_stamp().startswith("ac")
    # Full Auto's route is not research's.
    routed = settings.model_copy(update={"discogs_release_proof_full_auto": "automatic"})
    assert album_choice_policy(routed).research_stamp() == ""


def test_the_settings_are_validated() -> None:
    with pytest.raises(ValueError):
        DiscogsProofPolicy(requests=7)
    with pytest.raises(ValueError):
        DiscogsProofPolicy(albums="maybe")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        UserSettings(discogs_release_proof_last_year=1899)


# ---- the recorded answers for held review rows ---------------------------------------------------


def test_patti_pages_1950_single_and_its_other_first_year_pairings() -> None:
    """A held row: "the 1950 Mercury single is not in the evidence"."""

    entries, proof = _proof("patti_page_tennessee_waltz", "Tennessee Waltz", "Patti Page", 181.0)

    assert proof is not None and proof.kind == "single"
    assert (proof.entry.title, proof.entry.year, proof.entry.song_position) == (
        "The Tennessee Waltz / Long Long Ago",
        1950,
        "A",
    )
    assert DISCOGS_SINGLE_PROOF_MARKER in proof.markers
    assert DISCOGS_SAME_YEAR_SINGLES_MARKER in proof.markers
    assert ORIGINAL_SINGLE_MARKER not in proof.markers
    assert {entry.title for entry in proof.alternatives} <= {
        "The Tennessee Waltz / All My Love",
        "Boogie Woogie Santa Claus / The Tennessee Waltz",
    }
    # Undated masters prove nothing.
    assert all("undated" in e.flags for e in entries if e.year is None)


def test_jack_scotts_lp_after_the_single_is_the_songs_album() -> None:
    """A held row: "the 1958 Carlton album Jack Scott that carries it is not in
    MusicBrainz"; the singles rule gives the single's later album the song."""

    _entries, proof = _proof("jack_scott_my_true_love", "My True Love", "Jack Scott", None)

    assert proof is not None and proof.kind == "album"
    assert (proof.entry.title, proof.entry.year, proof.entry.song_position) == (
        "Jack Scott",
        1958,
        "B3",
    )
    assert proof.single is not None and proof.single.title == "Leroy / My True Love"
    assert DISCOGS_ALBUM_PROOF_MARKER in proof.markers
    _entries, singles_only = _proof(
        "jack_scott_my_true_love",
        "My True Love",
        "Jack Scott",
        None,
        policy=DiscogsProofPolicy(albums="singles_only"),
    )
    assert singles_only is not None and singles_only.kind == "single"
    _entries, original = _proof(
        "jack_scott_my_true_love",
        "My True Love",
        "Jack Scott",
        None,
        album_policy=AlbumChoicePolicy(single_later_album="original_single"),
    )
    assert original is not None and original.kind == "single"


def test_an_earlier_ep_means_the_later_single_is_no_original() -> None:
    """A held row: Johnnie Ray's 1951 Okeh single is not on Discogs' first page; the 1954 EP
    and the 1957 EP carry "Cry" before the 1962 single, so Discogs proves nothing."""

    entries, proof = _proof("johnnie_ray_cry", "Cry", "Johnnie Ray", 191.0)

    assert proof is None
    assert {e.kind for e in entries if e.master_id in {1386725, 516829}} == {"ep"}


def test_a_few_seconds_off_is_no_agreement_but_still_the_song() -> None:
    """A held row: Rusty Draper's 1955 single lists the song at 2:39; the file is 2:45."""

    _entries, proof = _proof(
        "rusty_draper_shifting_whispering_sands",
        "The Shifting, Whispering Sands",
        "Rusty Draper",
        165.0,
    )

    assert proof is not None and proof.kind == "single" and proof.entry.year == 1955
    assert proof.entry.flags == ("length_unconfirmed",)
    assert not proof.complete
    # Much further away it is another recording.
    _entries, other = _proof(
        "rusty_draper_shifting_whispering_sands",
        "The Shifting, Whispering Sands",
        "Rusty Draper",
        240.0,
    )
    assert other is None


def test_the_proof_year_limit_and_78s() -> None:
    _entries, too_late = _proof(
        "little_willie_foster_crying_the_blues",
        "Crying The Blues",
        "Little Willie Foster",
        160.0,
        policy=DiscogsProofPolicy(last_year=1956),
    )
    assert too_late is None
    shellac = DiscogsReleaseFacts(
        release_id=9,
        master_id=1324501,
        title="Crying The Blues / Little Girl",
        artists=("Little Willie Foster",),
        year=1957,
        released="1957",
        country="US",
        formats=(DiscogsFormat("Shellac", ('10"', "78 RPM")),),
        labels=(DiscogsLabel("Cobra", "5014"),),
        tracklist=(DiscogsTrack("A", "Crying The Blues", 160000), DiscogsTrack("B", "Little Girl")),
        image_url=None,
        thumbnail_url=None,
        retrieved_at=_NOW,
        from_cache=True,
    )

    def master(master_id: int, fetch: bool) -> DiscogsMasterFacts | None:
        facts = _legacy_master(master_id, fetch)
        if facts is None:
            return None
        return DiscogsMasterFacts(
            master_id, "Crying The Blues / Little Girl", ("Little Willie Foster",), 1957, 9,
            facts.tracklist, None, None, _NOW, True,
        )  # fmt: skip

    lookups = _lookups(master=master, release=lambda _r, _f: shellac, requests=2)
    _entries, as_78 = _proof(
        "little_willie_foster_crying_the_blues",
        "Crying The Blues",
        "Little Willie Foster",
        160.0,
        policy=DiscogsProofPolicy(last_year=1956),
        lookups=lookups,
    )
    assert as_78 is not None and as_78.entry.shellac
    assert as_78.complete


def test_an_unofficial_main_release_proves_nothing() -> None:
    bootleg = DiscogsReleaseFacts(
        release_id=9,
        master_id=845341,
        title="The Shifting, Whispering Sands",
        artists=("Rusty Draper",),
        year=1955,
        released=None,
        country="Thailand",
        formats=(DiscogsFormat("Vinyl", ('7"', "EP", "Unofficial Release")),),
        labels=(),
        tracklist=(),
        image_url=None,
        thumbnail_url=None,
        retrieved_at=_NOW,
        from_cache=True,
    )

    def master(master_id: int, fetch: bool) -> DiscogsMasterFacts | None:
        facts = _legacy_master(master_id, fetch)
        if facts is None:
            return None
        return DiscogsMasterFacts(
            master_id, "x", (), 1955, 9, facts.tracklist, None, None, _NOW, True
        )

    entries, proof = _proof(
        "rusty_draper_shifting_whispering_sands",
        "The Shifting, Whispering Sands",
        "Rusty Draper",
        159.0,
        lookups=_lookups(master=master, release=lambda _r, _f: bootleg, requests=2),
    )
    assert "unofficial" in next(e for e in entries if e.master_id == 845341).flags
    assert proof is None or proof.entry.master_id != 845341


def test_another_acts_masters_are_not_read() -> None:
    entries, proof = _proof("patti_page_tennessee_waltz", "Tennessee Waltz", "Kay Starr", 181.0)
    assert entries == () and proof is None


def test_the_request_budget_and_failed_lookups() -> None:
    calls: list[tuple[int, bool]] = []

    def master(master_id: int, fetch: bool) -> DiscogsMasterFacts | None:
        calls.append((master_id, fetch))
        if fetch:
            raise ValueError("offline")
        return _legacy_master(master_id, fetch)

    lookups = _lookups(master=master, requests=1)
    _proof("patti_page_tennessee_waltz", "Tennessee Waltz", "Patti Page", 181.0, lookups=lookups)

    assert sum(1 for _id, fetch in calls if fetch) == 1
    assert lookups.requests_left == 0 and lookups.failures


# ---- proposals -------------------------------------------------------------------------------


def test_the_proposal_is_review_only_with_its_discogs_evidence() -> None:
    _entries, proof = _proof("patti_page_tennessee_waltz", "Tennessee Waltz", "Patti Page", 181.0)
    proposals = discogs_proof_proposals(
        proof,
        title="Tennessee Waltz",
        artist="Patti Page",
        local_seconds=181.0,
        policy=DiscogsProofPolicy(),
        featured_artist_policy="primary_only",
        featured_artist_join_style="feat.",
        timestamp=_NOW,
    )

    lead = proposals[0]
    assert lead.provider == DISCOGS_PROOF_PROVIDER
    assert (lead.album, lead.original_release_date, lead.album_artist, lead.artist) == (
        "The Tennessee Waltz / Long Long Ago",
        "1950",
        "Patti Page",
        "Patti Page",
    )
    assert lead.provider_release_id == "discogs-master-410932"
    assert lead.release_confidence_score == 0.45
    assert REVIEW_ONLY_SENTENCE in lead.query_summary
    assert DISCOGS_PROOF_REVIEW_MARKER in lead.query_summary
    assert len(proposals) >= 2 and all(p.rank == i + 1 for i, p in enumerate(proposals))
    assert any(item.kind == "discogs_release_proof" for item in lead.evidence)


def test_a_complete_proof_may_be_automatic_when_allowed() -> None:
    release = DiscogsReleaseFacts(
        release_id=77,
        master_id=845341,
        title="The Shifting, Whispering Sands / Time",
        artists=("Rusty Draper",),
        year=1955,
        released="1955-08",
        country="US",
        formats=(DiscogsFormat("Vinyl", ('7"', "45 RPM", "Single")),),
        labels=(DiscogsLabel("Mercury", "70633"),),
        tracklist=(
            DiscogsTrack("A", "The Shifting, Whispering Sands", 159000),
            DiscogsTrack("B", "Time", 135000),
        ),
        image_url=None,
        thumbnail_url=None,
        retrieved_at=_NOW,
        from_cache=True,
    )

    def master(master_id: int, fetch: bool) -> DiscogsMasterFacts | None:
        facts = _legacy_master(master_id, fetch)
        if facts is None:
            return None
        if master_id != 845341:
            return facts
        return DiscogsMasterFacts(
            master_id, "x", (), 1955, 77, facts.tracklist, None, None, _NOW, True
        )

    policy = DiscogsProofPolicy(route="automatic")
    _entries, proof = _proof(
        "rusty_draper_shifting_whispering_sands",
        "The Shifting, Whispering Sands",
        "Rusty Draper",
        160.0,
        policy=policy,
        lookups=_lookups(master=master, release=lambda _r, _f: release, requests=4),
        only=frozenset({845341}),
    )
    assert proof is not None and proof.complete
    lead = discogs_proof_proposals(
        proof,
        title="The Shifting, Whispering Sands",
        artist="Rusty Draper",
        local_seconds=160.0,
        policy=policy,
        featured_artist_policy="primary_only",
        featured_artist_join_style="feat.",
        timestamp=_NOW,
    )[0]
    assert DISCOGS_COMPLETE_PROOF_MARKER in lead.query_summary
    assert REVIEW_ONLY_SENTENCE not in lead.query_summary
    assert (lead.original_release_date, lead.provider_release_id) == (
        "1955-08",
        "discogs-release-77",
    )
    assert "Mercury 70633" in (lead.edition or "")


def test_a_single_named_like_the_acts_album_is_tagged_as_the_single() -> None:
    _entries, proof = _proof(
        "little_willie_foster_crying_the_blues", "Crying The Blues", "Little Willie Foster", 160.0
    )
    proposals = discogs_proof_proposals(
        proof,
        title="Crying The Blues",
        artist="Little Willie Foster",
        local_seconds=160.0,
        policy=DiscogsProofPolicy(),
        featured_artist_policy="primary_only",
        featured_artist_join_style="feat.",
        act_album_titles=("Crying The Blues / Little Girl",),
        timestamp=_NOW,
    )
    assert proposals[0].album == "Crying The Blues / Little Girl (single)"
    assert SINGLE_TITLE_CLASH_MARKER in proposals[0].query_summary


def _mb(album: str, date: str, summary: str = "Deep Research used tags.") -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id="r",
        provider_release_id="x",
        title="My True Love",
        artist="Jack Scott",
        album=album,
        release_group_id="g",
        release_date=date,
        original_release_date=date,
        edition=None,
        source_url=None,
        confidence_score=0.9,
        rank=1,
        query_summary=summary,
        retrieved_at=_NOW,
    )


def test_musicbrainz_as_early_and_a_later_artist_album_keep_the_lead() -> None:
    proposals = (_mb("The Legendary Jack Scott", "1982"), _mb("Leroy / My True Love", "1958"))

    assert earliest_release_year(proposals) == 1958
    assert (
        later_artist_album(proposals, single_year=1956, much_later_album_years=5, flags=()) is None
    )
    album = _mb("Jack Scott", "1959")
    assert (
        later_artist_album((album,), single_year=1958, much_later_album_years=5, flags=()) is album
    )
    _entries, proof = _proof("jack_scott_my_true_love", "My True Love", "Jack Scott", None)
    assert proof is not None
    single = proof.single
    assert single is not None
    evidence = corroboration_evidence(single, _mb("Leroy / My True Love", "1958"))
    assert evidence is not None and evidence.kind == "discogs_release_corroboration"
