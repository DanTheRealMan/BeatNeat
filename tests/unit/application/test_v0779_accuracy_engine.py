"""0.7.79 (part A): the accuracy engine (roadmap items 20, 21 and 22).

Each choice is the default of a setting (docs/album-choice-rules.md). The fixtures are synthetic
MusicBrainz data shaped like the reviewed rows the engine settles: Manfred Mann's Earth Band
"Lies (Through the 80s)" (a file name naming "Manfred Mann" while the tags and the fingerprint name
the band's recording on "Chance"), The Gufs' 4:24 "Smile" (first released on the Empire Records
soundtrack while "The Martinis" carries a 4:09 take), Beastie Boys' "Mullet Head" (a bonus track),
a POSTDATES album, a live take and a re-recording. No provider is contacted.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.temporary_inventory import temporary_inventory

from beatneat.application import accuracy_engine as engine
from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    DeepResearchService,
    accuracy_engine_may_change,
    deep_research_scoring_policy_version,
    settled_deep_research_resolver_versions,
)
from beatneat.application.provider_runtime import album_choice_policy
from beatneat.application.release_policy import (
    ACCURACY_ENGINE_POLICY_MARKER,
    ALBUM_CHOICE_RESEARCH_FIELDS,
    BONUS_EDITION_TRACK_MARKER,
    DATE_PRECISION_REDUCED_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    EARLIEST_QUALIFYING_RELEASE_MARKER,
    EARLIEST_QUALIFYING_RELEASE_NOTE,
    FINGERPRINT_DISAGREES_MARKER,
    FINGERPRINT_IDENTITY_MARKER,
    HITS_COLLECTION_MARKER,
    NEGATIVE_MARKER_ROUTED_MARKER,
    OTHER_VERSION_MARKER,
    POSTDATES_SOURCE_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    VA_ORIGINAL_MARKER,
    AlbumChoicePolicy,
)
from beatneat.config import UserSettings
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal, CandidateRecord
from beatneat.providers.musicbrainz import (
    MusicBrainzArtistIdentity,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_NOW = datetime(2026, 10, 19, tzinfo=UTC)
_counter = [0]
_ENGINE_FIELDS = {
    "earliest_release": "research_order",
    "earliest_release_lookups": 0,
    "earliest_release_lead": "normal_gates",
    "negative_marker_routing": "flagged_only",
    "version_identity": "research_order",
    "version_tolerance_seconds": 5,
    "fingerprint_identity": "file_name_vetoes",
}


def _release(
    title: str,
    date: str | None,
    *secondary: str,
    primary: str = "Album",
    credit: str,
    status: str = "Official",
    group: str | None = None,
) -> MusicBrainzRelease:
    _counter[0] += 1
    return MusicBrainzRelease(
        f"00000000-0000-4000-8779-{_counter[0]:012d}",
        title,
        date,
        "US",
        status,
        group or f"group-{title}",
        title,
        date,
        secondary,
        primary,
        credit,
    )


def _recording(
    number: int, title: str, artist: str, seconds: float, *releases: MusicBrainzRelease
) -> MusicBrainzRecording:
    return MusicBrainzRecording(
        f"11111111-0000-4000-8779-{number:012d}",
        title,
        artist,
        int(seconds * 1000),
        releases,
        _NOW,
        True,
        artist_identities=(
            MusicBrainzArtistIdentity(f"22222222-0000-4000-8779-{number:012d}", artist, artist),
        ),
    )


@dataclass(frozen=True, slots=True)
class _File:
    """The inventory fields the engine reads (a dataclass, as ``InventoryRecord`` is)."""

    path: Path
    filename: str
    artist: str | None
    title: str
    album: str
    album_artist: str | None
    duration_seconds: float
    fingerprint_duration_seconds: float | None
    date: str | None
    year: int | None


def _inventory(
    artist: str | None,
    title: str,
    *,
    album: str = "Movie Hits",
    name: str | None = None,
    seconds: float = 240.0,
) -> Any:
    filename = name or f"{artist} - {title}.mp3"
    return _File(
        Path("C:/Library/Music") / filename,
        filename,
        artist,
        title,
        album,
        "Various Artists",
        seconds,
        None,
        "1996",
        None,
    )


def _proposal(
    album: str,
    date: str,
    summary: str = "Deep Research used tags. Human review remains required.",
    *,
    recording: str = "recording",
    group: str | None = None,
    release: float = 0.49,
    confidence: float = 0.9,
    artist: str = "The Gufs",
    title: str = "Smile",
) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=recording,
        provider_release_id=f"release-{album}",
        title=title,
        artist=artist,
        album=album,
        release_group_id=group or f"group-{album}",
        release_date=date,
        original_release_date=date,
        edition="US · Official",
        source_url=None,
        confidence_score=confidence,
        rank=1,
        query_summary=summary,
        retrieved_at=_NOW,
        recording_confidence_score=confidence,
        release_confidence_score=release,
    )


def _marked(marker: str) -> str:
    return f"Deep Research used tags; {marker}. Human review remains required."


# ---- the settings, the stamp and resolver 31 ----------------------------------------------------


def test_the_engine_defaults_are_the_roadmap_and_keep_the_stamp() -> None:
    policy = AlbumChoicePolicy()
    assert album_choice_policy(UserSettings()) == policy == DEFAULT_ALBUM_CHOICE_POLICY
    assert (
        policy.earliest_release,
        policy.earliest_release_lookups,
        policy.earliest_release_lead,
        policy.negative_marker_routing,
        policy.version_identity,
        policy.version_tolerance_seconds,
        policy.fingerprint_identity,
    ) == (
        "earliest_qualifying",
        4,
        "review",
        "earliest_clean",
        "own_recording",
        12,
        "over_file_name",
    )
    assert policy.research_stamp() == ""
    assert set(_ENGINE_FIELDS) <= set(ALBUM_CHOICE_RESEARCH_FIELDS)
    stamps = {
        replace(policy, **{field: value}).research_stamp()
        for field, value in _ENGINE_FIELDS.items()
    }
    assert "" not in stamps and len(stamps) == len(_ENGINE_FIELDS)
    assert deep_research_scoring_policy_version("earliest_album", "primary_only", "feat.") == (
        "deep-v12-earliest_album-primary_only-feat"
    )


def test_every_engine_setting_reaches_the_policy() -> None:
    settings = UserSettings(
        album_choice_earliest_release="research_order",
        album_choice_earliest_release_lookups=0,
        album_choice_earliest_release_lead="normal_gates",
        album_choice_negative_marker_routing="flagged_only",
        album_choice_version_identity="research_order",
        album_choice_version_tolerance_seconds=5,
        album_choice_fingerprint_identity="file_name_vetoes",
    )
    policy = album_choice_policy(settings)
    assert {field: getattr(policy, field) for field in _ENGINE_FIELDS} == _ENGINE_FIELDS
    with pytest.raises(ValueError):
        UserSettings(album_choice_earliest_release_lookups=13)
    with pytest.raises(ValueError):
        UserSettings(album_choice_version_tolerance_seconds=0)


def test_resolver_31_repeats_only_runs_the_engine_can_change() -> None:
    # Part B's resolver 32 (the Discogs release proof and the credit model) follows 31.
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    record = SimpleNamespace(
        album="Movie Hits",
        album_artist="Various Artists",
        artist="The Gufs",
        current_fingerprint_id=7,
    )
    clean = _proposal("Empire Records", "1995")
    postdating = _proposal("The Martinis", "1998", _marked(POSTDATES_SOURCE_MARKER))
    disagreeing = _proposal("The Martinis", "1998", _marked(FINGERPRINT_DISAGREES_MARKER))
    stamped = replace(
        postdating, query_summary=f"{postdating.query_summary} {ACCURACY_ENGINE_POLICY_MARKER}."
    )
    assert not accuracy_engine_may_change([clean], record)
    assert accuracy_engine_may_change([postdating], record)
    assert accuracy_engine_may_change([disagreeing], record)
    assert not accuracy_engine_may_change([stamped], record)
    # A run without proposals only for a file with a fingerprint.
    assert accuracy_engine_may_change([], record)
    assert not accuracy_engine_may_change([], replace_ns(record, current_fingerprint_id=None))
    settled = settled_deep_research_resolver_versions(240.0, 240.0, [clean], record)
    assert settled[:13] == (
        "42-identification-fixes",
        "41-recording-signals-0797",
        "40-owner-rulings-0796",
        "39-owner-rulings-0795",
        "38-owner-rulings-0794",
        "37-owner-rulings-0792",
        "36-owner-rulings-1031",
        "35-owner-rulings-1030",
        "34-counted-duration",
        "33-owner-rulings",
        "32-discogs-credit-proof",
        "31-accuracy-engine",
        "30-release-rules",
    )
    assert settled_deep_research_resolver_versions(240.0, 240.0, [postdating], record) == (
        "42-identification-fixes",
        "41-recording-signals-0797",
        "40-owner-rulings-0796",
        "39-owner-rulings-0795",
        "38-owner-rulings-0794",
        "37-owner-rulings-0792",
        "36-owner-rulings-1031",
        "35-owner-rulings-1030",
        "34-counted-duration",
        "33-owner-rulings",
        "32-discogs-credit-proof",
        "31-accuracy-engine",
    )


def replace_ns(namespace: Any, **changes: object) -> Any:
    return SimpleNamespace(**{**vars(namespace), **changes})


# ---- versions -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "kind"),
    [
        ("Centerfield [live]", "live"),
        ("Song - Live at Wembley", "live"),
        ('Blue Monday (12" mix)', "remix"),
        ("Song (Extended Mix)", "remix"),
        ("Let's Do It Again (Re-Recording)", "rerecording"),
        ("Layla (acoustic)", "acoustic"),
        ("Rain (Unplugged)", "acoustic"),
        ("Smells Like Teen Spirit (demo)", "alternate"),
        ("Song (instrumental)", "instrumental"),
        ("Whatever (Spanish version)", "language"),
        ("Soulshine (Radio Edit)", "studio"),
        ("Hey Jude (single version)", "studio"),
        ("Help! (mono)", "studio"),
        ("Song (2011 remaster)", "studio"),
        ("Happy Trails (1952 version)", "studio"),
        ("Live and Let Die", "studio"),
    ],
)
def test_a_titles_qualifiers_name_its_version(title: str, kind: str) -> None:
    assert engine.title_version_kind(title) == kind


def test_a_recording_only_on_live_albums_is_a_live_take() -> None:
    concert = _recording(
        1,
        "Lies",
        "Manfred Mann's Earth Band",
        275.4,
        _release("Budapest Live", "1984", "Live", credit="Manfred Mann's Earth Band"),
    )
    studio = _recording(
        2,
        "Lies",
        "Manfred Mann's Earth Band",
        276.2,
        _release("Chance", "1980-10-10", credit="Manfred Mann's Earth Band"),
    )
    assert engine.recording_version_kind(concert) == "live"
    assert engine.recording_version_kind(studio) == "studio"


# ---- identity and the version group -------------------------------------------------------------

_BAND = "Manfred Mann's Earth Band"


def _lies_pool(inventory: Any) -> list[engine.PoolMember]:
    chance = _recording(
        10, "Lies (Through the 80s)", _BAND, 276.2, _release("Chance", "1980-10-10", credit=_BAND)
    )
    best_of = _recording(
        11,
        "Lies (Through the 80's)",
        _BAND,
        276.0,
        _release("The Very Best of Manfred Mann's Earth Band", "1993", "Compilation", credit=_BAND),
    )
    concert = _recording(
        12,
        "Lies (Through the 80s)",
        _BAND,
        263.0,
        _release("Budapest Live", "1984-02-17", "Live", credit=_BAND),
    )
    return engine.build_pool(
        inventory,
        [(chance, "fingerprint", 0.97), (best_of, "fingerprint", 0.97), (concert, "opened", None)],
    )


def test_the_fingerprint_and_tags_overrule_a_conflicting_file_name() -> None:
    """Example: "Manfred Mann - Lies (Through The 80's).mp3", tagged and fingerprinted as
    Manfred Mann's Earth Band, had no proposal at all (the file name vetoed every recording)."""

    inventory = _inventory(
        _BAND,
        "Lies (Through The 80s)",
        name="Manfred Mann - Lies (Through The 80's).mp3",
        seconds=276.22,
    )
    identity = engine.FileIdentity.of(inventory)
    assert identity.names_conflict
    pool = _lies_pool(inventory)
    group = engine.version_group(inventory, pool, DEFAULT_ALBUM_CHOICE_POLICY)
    assert group is not None
    assert group.identity == "tags" and group.overrules_file_name
    assert {m.recording.title for m in group.own} == {
        "Lies (Through the 80s)",
        "Lies (Through the 80's)",
    }
    # The concert take is another version.
    assert [why for _m, why in group.excluded] == ["a live version"]
    resolved = engine.resolved_inventory(inventory, group)
    assert resolved.path.name == f"{_BAND} - Lies (Through The 80s).mp3"
    assert resolved.path.parent == inventory.path.parent
    # Under file_name_vetoes the file name decides as before 0.7.79.
    vetoed = replace(DEFAULT_ALBUM_CHOICE_POLICY, fingerprint_identity="file_name_vetoes")
    assert engine.version_group(inventory, pool, vetoed) is None


def test_another_length_and_a_re_recording_are_other_versions() -> None:
    inventory = _inventory("The Gufs", "Smile", seconds=264.0)
    soundtrack = _recording(
        20,
        "Smile",
        "The Gufs",
        264.2,
        _release("Empire Records", "1995-08-22", "Soundtrack", credit="Various Artists"),
    )
    album_take = _recording(
        21, "Smile", "The Gufs", 249.0, _release("The Martinis", "1998", credit="The Gufs")
    )
    remake = _recording(
        22, "Smile", "The Gufs", 256.0, _release("Smile Again", "2012", credit="The Gufs")
    )
    copy = _recording(
        23,
        "Smile",
        "The Gufs",
        262.0,
        _release("Alternative Hits", "1997", "Compilation", credit="Various Artists"),
    )
    pool = engine.build_pool(
        inventory,
        [
            (soundtrack, "fingerprint", 0.99),
            (album_take, "opened", None),
            (remake, "search", None),
            (copy, "search", None),
        ],
    )
    group = engine.version_group(inventory, pool, DEFAULT_ALBUM_CHOICE_POLICY)
    assert group is not None
    assert {m.recording.recording_id for m in group.members} == {
        soundtrack.recording_id,
        copy.recording_id,
    }
    reasons = {m.recording.recording_id: why for m, why in group.excluded}
    assert reasons[album_take.recording_id] == "another length than the fingerprint's recording"
    assert reasons[remake.recording_id] == "another performance (first released years apart)"
    # A looser tolerance makes the 249 s take the same performance.
    loose = replace(DEFAULT_ALBUM_CHOICE_POLICY, version_tolerance_seconds=20)
    looser = engine.version_group(inventory, pool, loose)
    assert looser is not None and album_take.recording_id in looser.recording_ids


def test_catalog_tracks_of_another_version_prove_nothing() -> None:
    inventory = _inventory("The Gufs", "Smile", seconds=264.0)
    soundtrack = _recording(
        30,
        "Smile",
        "The Gufs",
        264.2,
        _release("Empire Records", "1995-08-22", "Soundtrack", credit="Various Artists"),
    )
    album_take = _recording(
        31,
        "Smile",
        "The Gufs",
        249.0,
        _release("The Martinis", "1998", credit="The Gufs", group="martinis"),
    )
    pool = engine.build_pool(
        inventory, [(soundtrack, "fingerprint", 0.99), (album_take, "opened", None)]
    )
    group = engine.version_group(inventory, pool, DEFAULT_ALBUM_CHOICE_POLICY)
    assert group is not None

    def match(
        album: str, seconds: float | None, group_id: str | None = None
    ) -> WikidataOriginalAlbumMatch:
        return WikidataOriginalAlbumMatch(
            "song",
            "Smile",
            "The Gufs",
            "album",
            album,
            group_id,
            _NOW,
            True,
            release_date="1998",
            duration_ms=None if seconds is None else int(seconds * 1000),
        )

    kept = engine.matches_of_version(
        (
            match("The Martinis", None, "martinis"),
            match("Other Album", 249.0),
            match("Empire Records", 263.0),
            match("Unknown Length", None),
        ),
        inventory,
        group,
        DEFAULT_ALBUM_CHOICE_POLICY,
    )
    assert [item.album for item in kept] == ["Empire Records", "Unknown Length"]


# ---- the decision -------------------------------------------------------------------------------


def _group(*, own: bool = True) -> engine.VersionGroup:
    soundtrack = _recording(
        40,
        "Smile",
        "The Gufs",
        264.2,
        _release("Empire Records", "1995-08-22", "Soundtrack", credit="Various Artists"),
    )
    member = engine.PoolMember(
        soundtrack, "fingerprint" if own else "search", 0.99 if own else None, "both", "studio"
    )
    other = engine.PoolMember(
        _recording(
            41, "Smile", "The Gufs", 249.0, _release("The Martinis", "1998", credit="The Gufs")
        ),
        "opened",
        None,
        "both",
        "studio",
    )
    return engine.VersionGroup(
        members=(member,),
        own=(member,) if own else (),
        file_kind="studio",
        identity="both",
        excluded=((other, "another length than the fingerprint's recording"),),
    )


_SOUNDTRACK_ID = "11111111-0000-4000-8779-000000000040"
_ALBUM_TAKE_ID = "11111111-0000-4000-8779-000000000041"


def _decide(
    current: tuple[CandidateProposal, ...],
    resolved: list[CandidateProposal],
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
    group: engine.VersionGroup | None = None,
) -> engine.EngineDecision:
    return engine.decide(
        _inventory("The Gufs", "Smile", seconds=264.0),
        current,
        resolved,
        group or _group(),
        policy,
        opened={},
        now=_NOW,
        maximum=8,
    )


def test_another_version_ranks_below_the_files_own_recording() -> None:
    """Example: The Gufs' 4:24 "Smile" is the Empire Records soundtrack take; research
    proposed "The Martinis" (1998), which carries a 4:09 take."""

    martinis = _proposal("The Martinis", "1998", recording=_ALBUM_TAKE_ID, confidence=0.95)
    empire = _proposal(
        "Empire Records",
        "1995-08-22",
        _marked(VA_ORIGINAL_MARKER),
        recording=_SOUNDTRACK_ID,
        release=0.45,
        confidence=0.9,
    )
    decision = _decide((martinis,), [empire])
    assert decision.reason == "other_version"
    leader, follower = decision.proposals
    assert leader.album == "Empire Records" and leader.rank == 1
    assert EARLIEST_QUALIFYING_RELEASE_MARKER in leader.query_summary
    assert leader.evidence[-1].kind == "earliest_qualifying_release"
    assert follower.album == "The Martinis" and OTHER_VERSION_MARKER in follower.query_summary
    assert engine.review_leader(decision.proposals) is leader
    # research_order keeps research's lead.
    off = replace(DEFAULT_ALBUM_CHOICE_POLICY, version_identity="research_order")
    assert _decide((martinis,), [empire], off).reason != "other_version"


def test_a_flagged_proposal_is_routed_below_the_earliest_clean_release() -> None:
    """Roadmap item 21: POSTDATES proposals were accepted 5% of the time."""

    group = _group(own=False)
    late = _proposal(
        "Collected",
        "2017-08-25",
        _marked(POSTDATES_SOURCE_MARKER),
        recording="late",
        confidence=0.97,
    )
    empire = _proposal("Empire Records", "1995-08-22", recording=_SOUNDTRACK_ID, release=0.45)
    decision = _decide((late,), [empire], group=group)
    assert decision.reason == "routed"
    assert decision.proposals[0].album == "Empire Records"
    assert NEGATIVE_MARKER_ROUTED_MARKER in decision.proposals[0].query_summary
    off = replace(DEFAULT_ALBUM_CHOICE_POLICY, negative_marker_routing="flagged_only")
    assert _decide((late,), [empire], off, group).reason == "unchanged"
    # A release flagged as badly is no alternative.
    bonus = replace(empire, query_summary=_marked(HITS_COLLECTION_MARKER))
    assert _decide((late,), [bonus], group=group).reason == "unchanged"


def test_routing_severity_tiers() -> None:
    assert engine.routing_severity(_proposal("A", "1990")) == 0
    assert (
        engine.routing_severity(_proposal("A", "1990", _marked(DATE_PRECISION_REDUCED_MARKER))) == 1
    )
    assert engine.routing_severity(_proposal("A", "1990", _marked(POSTDATES_SOURCE_MARKER))) == 2
    assert engine.routing_severity(_proposal("A", "1990", _marked(BONUS_EDITION_TRACK_MARKER))) == 3
    assert engine.routing_severity(_proposal("A", "1990", _marked(HITS_COLLECTION_MARKER))) == 4


def test_an_earlier_clean_release_leads_and_the_same_release_is_confirmed() -> None:
    group = _group(own=False)
    later = _proposal("Second Album", "1999", recording="later")
    earlier = _proposal("First Album", "1996-03", recording=_SOUNDTRACK_ID)
    decision = _decide((later,), [earlier], group=group)
    assert decision.reason == "earlier" and decision.proposals[0].album == "First Album"
    off = replace(DEFAULT_ALBUM_CHOICE_POLICY, earliest_release="research_order")
    assert _decide((later,), [earlier], off, group).reason == "unchanged"
    same = replace(earlier, provider_recording_id="other")
    assert _decide((same,), [earlier], group=group).reason == "confirmed"
    # Same year at the precision both share is no earlier release.
    year_only = replace(earlier, original_release_date="1999", release_date="1999")
    assert _decide((later,), [year_only], group=group).reason == "unchanged"


def test_the_engine_adds_a_proposal_research_did_not_make() -> None:
    empire = _proposal("Empire Records", "1995-08-22", recording=_SOUNDTRACK_ID, release=0.45)
    decision = _decide((), [empire])
    assert decision.reason == "added"
    assert [item.album for item in decision.proposals] == ["Empire Records"]
    assert engine.decision_note(decision) is not None


def test_under_normal_gates_the_moved_release_carries_an_informational_mark() -> None:
    policy = replace(DEFAULT_ALBUM_CHOICE_POLICY, earliest_release_lead="normal_gates")
    late = _proposal("Collected", "2017", _marked(POSTDATES_SOURCE_MARKER), recording="late")
    empire = _proposal("Empire Records", "1995-08-22", recording=_SOUNDTRACK_ID, release=0.45)
    leader = _decide((late,), [empire], policy, _group(own=False)).proposals[0]
    assert EARLIEST_QUALIFYING_RELEASE_NOTE in leader.query_summary
    assert EARLIEST_QUALIFYING_RELEASE_MARKER not in leader.query_summary
    assert NEGATIVE_MARKER_ROUTED_MARKER not in leader.query_summary


def test_an_invisible_release_never_leads() -> None:
    hidden = _proposal("Smile", "1995", recording=_SOUNDTRACK_ID, release=0.37)
    assert _decide((_proposal("The Martinis", "1998"),), [hidden]).reason == "unchanged"


def test_every_research_proposal_carries_the_engine_stamp() -> None:
    from beatneat.application.deep_research_service import _ranked_proposal

    ranked = _ranked_proposal(_proposal("Album", "1990"), 1, 0.0)
    assert ranked.query_summary.endswith(
        f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
    )


# ---- research end to end (synthetic MusicBrainz, a real database) -------------------------------


class _Catalog:
    """MusicBrainz stand-in: the search names ``searched``; ``cached`` cost no request."""

    def __init__(
        self,
        searched: tuple[MusicBrainzRecording, ...],
        cached: tuple[MusicBrainzRecording, ...] = (),
        requestable: tuple[MusicBrainzRecording, ...] = (),
    ) -> None:
        self.searched = searched
        self.recordings = {item.recording_id: item for item in (*searched, *cached, *requestable)}
        self.cached = {item.recording_id for item in (*searched, *cached)}
        self.requested: list[str] = []

    def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
        return tuple(
            MusicBrainzSearchHit(
                item.recording_id,
                item.title,
                item.artist_credit,
                item.duration_ms,
                1.0,
                _NOW,
                False,
                artist_identities=item.artist_identities,
                original_album_hint=True,
            )
            for item in self.searched
        )

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        self.requested.append(recording_id)
        return self.recordings[recording_id]

    def cached_recording(self, recording_id: str) -> MusicBrainzRecording | None:
        return self.recordings.get(recording_id) if recording_id in self.cached else None

    def release_group_editions(self, _group: str, **_kwargs: object) -> tuple[Any, ...]:
        return ()

    def artist_singles(self, *_args: object, **_kwargs: object) -> tuple[Any, ...]:
        return ()


class _NoCatalogs:
    def search_original_albums(self, **_kwargs: object) -> tuple[Any, ...]:
        return ()


def _research(
    catalog: _Catalog,
    *,
    name: str,
    title: str,
    artist: str,
    album: str,
    seconds: float,
    leads: tuple[tuple[float, tuple[str, ...]], ...] = (),
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
    maximum_candidates: int = 8,
) -> list[CandidateRecord]:
    with temporary_inventory() as (folder, factory):
        path = folder / name
        with factory() as session:
            repository = InventoryRepository(session)
            record = repository.upsert_discovered_file(
                path=path, size_bytes=4096, modified_time_ns=1, status="ok"
            )
            repository.mark_inspected(
                path=path,
                status="ok",
                error_message=None,
                title=title,
                artist=artist,
                album=album,
                album_artist="Various Artists",
                track_number=1,
                track_total=12,
                disc_number=None,
                disc_total=None,
                year=None,
                date="1996",
                genre=None,
                artwork_count=1,
                duration_seconds=seconds,
                bitrate=192000,
                sample_rate=44100,
                channels=2,
            )
            work = IdentificationWorkRepository(session)
            fingerprint = work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="fingerprint",
                duration_seconds=seconds,
                generated_at=_NOW,
            )
            if leads:
                run = work.begin_identification_run(
                    inventory_record_id=record.id,
                    resolver_version="3-original-album-context",
                    scoring_policy_version="conservative-v4",
                    now=_NOW,
                )
                job = work.enqueue_provider_lookup(
                    fingerprint_id=fingerprint.id,
                    identification_run_id=run.id,
                    provider="acoustid",
                    lookup_kind="fingerprint",
                    request_summary="fingerprint lookup",
                    now=_NOW,
                )
                for index, (score, recording_ids) in enumerate(leads):
                    work.store_provider_result(
                        identification_run_id=run.id,
                        provider_lookup_job_id=job.id,
                        provider="acoustid",
                        result_kind="fingerprint_match",
                        external_id=f"acoustid-{index}",
                        payload={"score": score, "recording_ids": list(recording_ids)},
                        from_cache=False,
                        retrieved_at=_NOW,
                    )
                work.finish_provider_lookup(
                    job.id, attempt_id=job.attempt_id, status="succeeded", now=_NOW
                )
                work.finish_identification_run(
                    run.id,
                    status="completed",
                    final_disposition="review_required",
                    summary="AcoustID",
                    now=_NOW,
                )
            session.commit()
        DeepResearchService(
            session_factory=factory,
            musicbrainz=catalog,
            original_album_web=_NoCatalogs(),  # type: ignore[arg-type]
            now=lambda: _NOW,
            album_choice_policy=policy,
            maximum_candidates=maximum_candidates,
        ).identify(path)
        with factory() as session:
            candidates = IdentificationReviewRepository(session).list_current_candidates(
                path, limit=10
            )
        return sorted(candidates, key=lambda item: item.rank or 99)


def test_research_proposes_the_fingerprints_recording_against_a_conflicting_file_name() -> None:
    chance = _recording(
        50, "Lies (Through the 80s)", _BAND, 276.2, _release("Chance", "1980-10-10", credit=_BAND)
    )
    catalog = _Catalog((chance,))
    arguments: dict[str, Any] = {
        "name": "Manfred Mann - Lies (Through The 80's).mp3",
        "title": "Lies (Through The 80s)",
        "artist": _BAND,
        "album": "Chance",
        "seconds": 276.22,
        "leads": ((0.97, (chance.recording_id,)),),
    }
    candidates = _research(catalog, **arguments)
    assert [item.album for item in candidates][:1] == ["Chance"]
    top = candidates[0]
    assert FINGERPRINT_IDENTITY_MARKER in top.query_summary
    assert EARLIEST_QUALIFYING_RELEASE_MARKER in top.query_summary
    assert top.query_summary.endswith(f" {ACCURACY_ENGINE_POLICY_MARKER}.")
    vetoed = replace(DEFAULT_ALBUM_CHOICE_POLICY, fingerprint_identity="file_name_vetoes")
    assert _research(catalog, **arguments, policy=vetoed) == []


def test_research_leads_with_the_soundtrack_of_the_files_own_take() -> None:
    soundtrack = _recording(
        60,
        "Smile",
        "The Gufs",
        264.2,
        _release(
            "Empire Records: The Soundtrack", "1995-08-22", "Soundtrack", credit="Various Artists"
        ),
    )
    album_take = _recording(
        61, "Smile", "The Gufs", 249.0, _release("The Martinis", "1998-03-03", credit="The Gufs")
    )
    catalog = _Catalog((album_take, soundtrack))
    arguments: dict[str, Any] = {
        "name": "The Gufs - Smile.mp3",
        "title": "Smile",
        "artist": "The Gufs",
        "album": "Empire Records: The Soundtrack",
        "seconds": 264.0,
        "leads": ((0.99, (soundtrack.recording_id,)),),
    }
    before = _research(
        catalog,
        **arguments,
        policy=replace(
            DEFAULT_ALBUM_CHOICE_POLICY,
            **{
                key: value
                for key, value in _ENGINE_FIELDS.items()
                if key != "version_tolerance_seconds"
            },
        ),
    )
    assert before[0].album == "The Martinis"
    candidates = _research(catalog, **arguments)
    assert candidates[0].album == "Empire Records: The Soundtrack"
    assert EARLIEST_QUALIFYING_RELEASE_MARKER in candidates[0].query_summary
    martinis = next(item for item in candidates if item.album == "The Martinis")
    assert OTHER_VERSION_MARKER in martinis.query_summary


def test_the_resolver_reads_cached_recordings_free_and_requests_within_its_budget() -> None:
    """Research opened one recording (``maximum_candidates=1``); the song's earlier album sits on a
    search hit research left closed. A cached one costs nothing; an uncached one is requested only
    while research's lead is flagged, and only within ``album_choice_earliest_release_lookups``."""

    late = _recording(
        70, "Smile", "The Gufs", 264.0, _release("Collected", "2017-08-25", credit="The Gufs")
    )
    first = _recording(
        71,
        "Smile",
        "The Gufs",
        258.0,
        _release("Smile", "1995-02-01", primary="Single", credit="The Gufs"),
        _release("Gufs", "1995-06-01", credit="The Gufs"),
    )
    arguments: dict[str, Any] = {
        "name": "The Gufs - Smile.mp3",
        "title": "Smile",
        "artist": "The Gufs",
        "album": "Movie Hits",
        "seconds": 264.0,
        "maximum_candidates": 1,
    }
    cached = _Catalog((late, first))
    candidates = _research(cached, **arguments)
    assert candidates[0].album == "Gufs"
    assert NEGATIVE_MARKER_ROUTED_MARKER in candidates[0].query_summary
    assert cached.requested == [late.recording_id]
    off = replace(
        DEFAULT_ALBUM_CHOICE_POLICY,
        earliest_release="research_order",
        negative_marker_routing="flagged_only",
        version_identity="research_order",
    )
    assert _research(_Catalog((late, first)), **arguments, policy=off)[0].album == "Collected"
    # The earlier recording is not cached: one request within the budget, none without it.
    uncached = _Catalog((late,), requestable=(first,))
    uncached.searched = (late, first)
    assert _research(uncached, **arguments)[0].album == "Gufs"
    assert uncached.requested == [late.recording_id, first.recording_id]
    budgetless = _Catalog((late,), requestable=(first,))
    budgetless.searched = (late, first)
    no_lookups = replace(DEFAULT_ALBUM_CHOICE_POLICY, earliest_release_lookups=0)
    assert _research(budgetless, **arguments, policy=no_lookups)[0].album == "Collected"
    assert budgetless.requested == [late.recording_id]


def test_a_recordings_disambiguation_is_kept_and_names_its_version() -> None:
    from beatneat.providers.musicbrainz import _normalized_cache_payload, _parse_recording

    recording_id = "11111111-0000-4000-8779-000000000099"
    payload = {
        "id": recording_id,
        "title": "Wanted Dead or Alive",
        "length": 300000,
        "disambiguation": "live, 2001-10-20: Madison Square Garden",
        "artist-credit": [{"name": "Bon Jovi", "joinphrase": ""}],
        "releases": [],
    }
    parsed = _parse_recording(payload, _NOW, expected_recording_id=recording_id, from_cache=False)
    assert parsed.disambiguation == "live, 2001-10-20: Madison Square Garden"
    assert engine.recording_version_kind(parsed) == "live"
    cached = _parse_recording(
        _normalized_cache_payload(parsed), _NOW, expected_recording_id=recording_id, from_cache=True
    )
    assert cached.disambiguation == parsed.disambiguation
    # A recording cached before 0.7.79 has none.
    del payload["disambiguation"]
    assert (
        _parse_recording(
            payload, _NOW, expected_recording_id=recording_id, from_cache=True
        ).disambiguation
        is None
    )


def test_a_collection_never_leads_by_the_engine() -> None:
    """Examples: neither an act's "The Greatest Hits" nor a chart series (its title
    with a typographic apostrophe) is the earliest qualifying release of a song."""

    group = _group(own=False)
    late = _proposal("Collected", "2017", _marked(POSTDATES_SOURCE_MARKER), recording="late")
    hits = _proposal("The Greatest Hits", "1996", recording=_SOUNDTRACK_ID)
    assert _decide((late,), [hits], group=group).reason == "unchanged"
    chart = _proposal(
        "Now That\N{RIGHT SINGLE QUOTATION MARK}s What I Call Music 3",
        "1984-07-23",
        _marked(VA_ORIGINAL_MARKER),
        recording=_SOUNDTRACK_ID,
        release=0.45,
    )
    assert engine.routing_severity(chart) == 4
    assert _decide((late,), [chart], group=group).reason == "unchanged"
