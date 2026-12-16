"""v0.7.26 hits-collection rule (resolver 25) from a review of research proposals.

Research on v0.7.25 (resolver 24) proposed an act's hits collection as the song's original album,
strong on the full route: Fats Domino "Ain't That a Shame" (a 1955 single) and "My Blue Heaven"
(1956) on "Fats Domino Swings" (1959, Imperial LP 9062 "12,000,000 Records"), Tito Puente "Hong
Kong Mambo" on "Oye como va" (1994) and Dave Bartholomew "Ain't Gonna Do It" (a 1949 single) on
"Jump Children" (1983). MusicBrainz types all three Album with no secondary type.

What MusicBrainz says (production cache and three release lookups): "Fats Domino Swings" is its
group's only edition, twelve tracks, each linked to a recording of its own first released on the
LP (1959-01-01); the act's Single release groups date ten of the twelve songs 1950-1957. "Oye como
va" (XE, 18 tracks): the tracks' recordings were first released in 1956 (4), 1958 (3), 1962,
1992 and 1994 (9, "Hong Kong Mambo" among them). "Jump Children" (FR, 14 tracks): every
recording first released on it (1983); MusicBrainz knows two Dave Bartholomew singles, "Bad
Habit" (1952) and "Jump Children / Cat Music" (1954), so nothing there shows the collection.
Every case is synthetic catalog data shaped like that; no provider is contacted.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import beatneat.application.library_processing as processing
from beatneat.application import deep_research_service as research
from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    DeepResearchService,
    _ranked_proposal,
    _song_originals_from_candidates,
    _standard_tracklist,
    _tracklist_collects_earlier,
    hits_collection_may_change,
    settled_deep_research_resolver_versions,
)
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.release_policy import (
    ACCURACY_ENGINE_POLICY_MARKER,
    ALBUM_BEFORE_SINGLE_POLICY_MARKER,
    ALBUM_CHOICE_POLICY_MARKER,
    EARLIER_ALBUM_GUARDS_POLICY_MARKER,
    HITS_COLLECTION_DISTINCT_YEARS,
    HITS_COLLECTION_EARLIER_YEARS,
    HITS_COLLECTION_MARKER,
    HITS_COLLECTION_MINIMUM_TRACKS,
    HITS_COLLECTION_POLICY_MARKER,
    LATER_ALBUM_GUARDS_POLICY_MARKER,
    OFFICIAL_FIRST_RELEASE_POLICY_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    ORIGINAL_SINGLE_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    SAME_YEAR_ALBUM_POLICY_MARKER,
    SINGLE_LATER_ALBUM_MARKER,
    STANDARD_EDITION_BONUS_POLICY_MARKER,
    TAGGED_LIVE_ALBUM_POLICY_MARKER,
    VA_ORIGINAL_MARKER,
    AlbumChoicePolicy,
)
from beatneat.automation.service import (
    _catalog_album_evidence_is_sufficient,
    _full_auto_candidate_has_canonical_original_release,
    _full_auto_same_album_original_date,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository, ProviderCacheRecord
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal, CandidateRecord
from beatneat.domain.pipeline import IdentificationState, ReviewState
from beatneat.providers.http import HttpRequest
from beatneat.providers.musicbrainz import (
    MusicBrainzArtistIdentity,
    MusicBrainzEdition,
    MusicBrainzEditionTrack,
    MusicBrainzGateway,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)


def _album_choice_ran(candidates: Any) -> list[Any]:
    """These saved proposals ran resolver 29's album-choice rules (0.7.73), which would research
    a VA original, a soundtrack debut or a bonus track among others once more
    (``album_choice_rules_may_change``, test_v0773_album_choice_rules.py)."""

    stamped: list[Any] = []
    for candidate in candidates:
        summary = (
            f"{candidate.query_summary} {ALBUM_CHOICE_POLICY_MARKER}."
            f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
        )
        if dataclasses.is_dataclass(candidate) and not isinstance(candidate, type):
            stamped.append(dataclasses.replace(candidate, query_summary=summary))
        else:
            stamped.append(SimpleNamespace(**{**vars(candidate), "query_summary": summary}))
    return stamped


_NOW = datetime(2026, 9, 30, tzinfo=UTC)
_FATS = "Fats Domino"
_FATS_ID = "e787de5d-49e2-4b1f-9bde-1fd3a671b971"
_SWINGS = "Fats Domino Swings"

# ---- synthetic catalog --------------------------------------------------------------------------


def _edition(
    release_id: str, date: str | None, *tracks: tuple[str, str | None], recording: str = "rec"
) -> MusicBrainzEdition:
    """An edition whose tracks are (title, the recording's first release date)."""

    return MusicBrainzEdition(
        release_id,
        date,
        "US",
        1,
        tuple(
            MusicBrainzEditionTrack(
                1, len(tracks), position, title, f"{recording}-{position}", first
            )
            for position, (title, first) in enumerate(tracks, start=1)
        ),
    )


# "Fats Domino Swings" (release c65bfbaf): every track a recording of its own, first released on
# the LP. The track "My Blue Heaven" is recording 7593c37d.
_SWINGS_TITLES = (
    "The Fat Man", "Blue Monday", "Blueberry Hill", "I'm In Love Again", "Going To The River",
    "My Blue Heaven", "Bo Weevil", "Goin' Home", "Please Don't Leave Me", "Ain't That A Shame",
    "I'm Walkin'", "Whole Lotta Loving",
)  # fmt: skip
_SWINGS_EDITION = _edition("c65bfbaf", "1959-01-01", *((t, "1959-01-01") for t in _SWINGS_TITLES))
# The act's own Single release groups (MusicBrainz, a subset; titles as MusicBrainz spells them).
_FATS_SINGLES = (
    ("Detroit City Blues / The Fat Man", "1950-01"),
    ("Goin' Home / Reeling and Rocking", "1952-03"),
    ("Mardi Gras in New Orleans / Going to the River", "1953-03"),
    ("Please Don't Leave Me / The Girl I Love", "1953-06"),
    ("Ain\N{RIGHT SINGLE QUOTATION MARK}t It a Shame / La-La", "1955-04"),
    ("Bo Weevil / Don\N{RIGHT SINGLE QUOTATION MARK}t Blame It on Me", "1956-01"),
    ("I'm in Love Again / My Blue Heaven", "1956-03"),
    ("Blueberry Hill / Honey Chile", "1956-09"),
    ("Blue Monday / What's the Reason I'm Not Pleasing You", "1956-12"),
    ("I'm Walkin' / I'm in the Mood for Love", "1957-02"),
    ("Whole Lotta Loving / Coquette", "1958-10"),
    ("Be My Guest / I've Been Around", "1959-10"),
)
# "Oye como va" (release 8ecfd048): the tracks' recordings' first release dates.
_OYE_EDITION = _edition(
    "8ecfd048", "1994",
    ("Oye como va", "1962"), ("Cao cao maní picao", "1994"), ("El cayuco", "1958"),
    ("Varsity Drag", "1958"), ("Mamá Inez", "1992"), ("Carioca", "1994"), ("Qué será", "1956"),
    ("Mambo gozón", "1958"), ("Pa los rumberos", "1956"), ("El bajo", "1994"),
    ("Yambeque", "1956"), ("New Cha-Cha", "1994"), ("Mambo Beat", "1994"),
    ("Cha-cha-chá de los pollos", "1994"), ("Hong Kong Mambo", "1994"),
    ("Oye mi guaguancó", "1956"), ("Guaguancó Margarito", "1994"), ("Elegua Changó", "1994"),
)  # fmt: skip
# "Jump Children" (release 8f85b30c): every recording first released on it.
_JUMP_CHILDREN_TITLES = (
    "Country Gal", "Carnival Day", "Ain't Gonna Do It", "Country Boy Goes Home", "Oh Cubanas",
    "Who Drank My Beer While I Was in the Rear", "Little Girl Sing Ding a Ling", "Jump Children",
    "The Shufflin' Fox", "How Could You", "Can't Take It No More", "Good News", "Yeah-Yeah",
    "People Are Talkin'",
)  # fmt: skip
_JUMP_CHILDREN = _edition("8f85b30c", "1983", *((t, "1983") for t in _JUMP_CHILDREN_TITLES))
_BARTHOLOMEW_SINGLES = (("Bad Habit", "1952"), ("Jump Children / Cat Music", "1954"))


def _studio(year: int, *earlier: str, count: int = 12) -> MusicBrainzEdition:
    """A ``count``-track album of ``year``: one track per ``earlier`` date, the rest new."""

    tracks = [(f"Song {index}", date) for index, date in enumerate(earlier, start=1)]
    tracks += [(f"New Song {index}", str(year)) for index in range(count - len(tracks))]
    return _edition("studio", str(year), *tracks)


# ---- what MusicBrainz says, and the rule --------------------------------------------------------


def test_the_production_collections() -> None:
    assert (HITS_COLLECTION_EARLIER_YEARS, HITS_COLLECTION_MINIMUM_TRACKS) == (2, 6)
    assert HITS_COLLECTION_DISTINCT_YEARS == 3
    # Fats Domino Swings: ten of twelve tracks are his singles of 1950-1957. MusicBrainz's LP
    # recordings alone say nothing.
    assert not _tracklist_collects_earlier(_SWINGS_EDITION, album_year=1959)
    assert _tracklist_collects_earlier(_SWINGS_EDITION, album_year=1959, singles=_FATS_SINGLES)
    # Oye como va: eight of eighteen from 1956, 1958, 1962 and 1992 (not "mostly", but a span).
    assert _tracklist_collects_earlier(_OYE_EDITION, album_year=1994)
    # Jump Children: MusicBrainz knows too little (one of fourteen tracks is a 1954 single).
    assert not _tracklist_collects_earlier(
        _JUMP_CHILDREN, album_year=1983, singles=_BARTHOLOMEW_SINGLES
    )


@pytest.mark.parametrize(
    ("edition", "year", "collects"),
    [
        # "Mostly": more than half of the tracks two or more years earlier.
        (_studio(1965, *["1962"] * 7), 1965, True),
        (_studio(1965, *["1962"] * 6), 1965, False),  # exactly half
        # An LP gathering the act's singles of the year before is a normal album.
        (_studio(1963, *["1962"] * 11), 1963, False),
        # A debut gathering singles of a year or two: only the older ones count.
        (_studio(1964, "1962", "1962", "1963", "1963", "1963", "1963"), 1964, False),
        # "Spans many years": a third earlier, three years, the oldest eight or more back.
        (_studio(1994, "1956", "1958", "1962", "1956"), 1994, True),
        (_studio(1994, "1987", "1988", "1990", "1990"), 1994, False),  # oldest seven years back
        (_studio(1994, "1956", "1956", "1962", "1962"), 1994, False),  # two years only
        (_studio(1994, "1956", "1958", "1962", count=13), 1994, False),  # under a third
        # A single or EP is not judged.
        (_studio(1965, *["1960"] * 5, count=5), 1965, False),
        # Unknown first releases (a cache written before 0.7.26) prove nothing.
        (_edition("old-cache", "1959", *((t, None) for t in _SWINGS_TITLES)), 1959, False),
    ],
)
def test_the_rule(edition: MusicBrainzEdition, year: int, collects: bool) -> None:
    assert _tracklist_collects_earlier(edition, album_year=year) is collects


def test_the_acts_singles_match_either_side_and_count_once_per_recording() -> None:
    edition = _edition(
        "sides", "1960",
        ("Side A", "1960"), ("Side B", "1960"), ("Another A", "1960"), ("Another B", "1960"),
        ("New One", "1960"), ("New Two", "1960"), ("New Three", "1960"),
    )  # fmt: skip
    singles = (("Side A / Side B", "1956"), ("Another B (Remastered) / Another A", "1957"))
    assert _tracklist_collects_earlier(edition, album_year=1960, singles=singles)
    # A bracketed part alone names no song: "(Part 1)" singles do not match other "Part 1"s.
    parts = tuple((f"Song {index} (Part 1)", "1960") for index in range(7))
    assert not _tracklist_collects_earlier(
        _edition("parts", "1960", *parts), album_year=1960, singles=(("Other (Part 1)", "1950"),)
    )
    # The same recording twice on a tracklist is one track.
    doubled = MusicBrainzEdition(
        "doubled",
        "1965",
        "US",
        1,
        tuple(
            MusicBrainzEditionTrack(1, 8, position, "Old Hit", "old", "1955")
            for position in range(1, 5)
        )
        + tuple(
            MusicBrainzEditionTrack(1, 8, position, f"New {position}", f"new-{position}", "1965")
            for position in range(5, 9)
        ),
    )
    assert not _tracklist_collects_earlier(doubled, album_year=1965)


def test_the_standard_tracklist_is_a_first_year_edition() -> None:
    first = _edition("first", "1971-09", *((f"T{n}", "1971") for n in range(8)))
    own = _edition("own", "1971", *((f"T{n}", "1971") for n in range(8)))
    deluxe = _edition(
        "deluxe-2013",
        "1971",
        *((f"T{n}", "1971") for n in range(8)),
        *((f"H{n}", "1965") for n in range(12)),
    )
    later = _edition("reissue", "2003", *((f"T{n}", "1965") for n in range(20)))
    short = _edition("ten-inch", "1970", *((f"T{n}", "1960") for n in range(4)))
    editions = (later, deluxe, first, own, short)
    assert _standard_tracklist(editions, "own") is own
    # A later edition, or a first-year deluxe edition's disc of old hits, is not the album.
    assert _standard_tracklist(editions, "reissue") is first
    assert _standard_tracklist(editions, "deluxe-2013") is first
    assert _standard_tracklist((short,), None) is None


# ---- research: the marker, the act's singles and the ranking ------------------------------------


class _Editions:
    """MusicBrainz stand-in for the release positions: editions and the act's singles."""

    def __init__(
        self,
        editions: dict[str, Sequence[MusicBrainzEdition]],
        singles: dict[str, Sequence[tuple[str, str]]] | None = None,
    ) -> None:
        self._editions = editions
        self._singles = singles or {}
        self.single_browses: list[str] = []

    def release_group_editions(self, group: str, **_kwargs: object) -> tuple[Any, ...]:
        return tuple(self._editions.get(group, ()))

    def artist_singles(self, artist_id: str, **_kwargs: object) -> tuple[tuple[str, str], ...]:
        self.single_browses.append(artist_id)
        return tuple(self._singles.get(artist_id, ()))


_SUMMARY = (
    f"Deep Research used current tags ({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary "
    f"Album release context. Human review remains required. {PRECISION_GUARDS_POLICY_MARKER}."
)


def _proposal(
    title: str,
    album: str,
    group: str,
    date: str,
    *,
    artist: str = _FATS,
    recording_id: str = "7593c37d",
    summary: str = _SUMMARY,
    confidence: float = 0.99,
) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research", provider_recording_id=recording_id,
        provider_release_id=f"{group}-release", title=title, artist=artist, album=album,
        release_group_id=group, release_date=date, original_release_date=date,
        edition="US · Official", source_url=None, confidence_score=confidence,
        recording_confidence_score=confidence, release_confidence_score=0.49, rank=1,
        query_summary=summary, retrieved_at=_NOW,
    )  # fmt: skip


def _positions(
    catalog: _Editions,
    *proposals: CandidateProposal,
    act_ids: dict[str, str] | None = None,
    policy: AlbumChoicePolicy | None = None,
) -> tuple[CandidateProposal, ...]:
    service = DeepResearchService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type,return-value]
        musicbrainz=catalog,
        now=lambda: _NOW,
        album_choice_policy=policy or AlbumChoicePolicy(),
    )
    return service._with_release_positions(proposals, act_ids=act_ids)


def test_research_marks_fats_domino_swings_from_the_acts_singles() -> None:
    catalog = _Editions({"swings": (_SWINGS_EDITION,)}, {_FATS_ID: _FATS_SINGLES})
    act = {"7593c37d": _FATS_ID, "ffa16838": _FATS_ID}

    heaven, shame = _positions(
        catalog,
        _proposal("My Blue Heaven", _SWINGS, "swings", "1959"),
        # The catalog route's proposal (no release): the group's standard edition decides.
        _proposal("Ain't That a Shame", _SWINGS, "swings", "1959", recording_id="ffa16838"),
        act_ids=act,
    )

    assert HITS_COLLECTION_MARKER in heaven.query_summary
    assert HITS_COLLECTION_MARKER in shame.query_summary
    assert catalog.single_browses == [_FATS_ID]  # one browse per act
    for proposal in (heaven, shame):
        assert not _full_auto_candidate_has_canonical_original_release(
            proposal,  # type: ignore[arg-type]
            current_album="Billboard Top Rock'n'Roll Hits: 1955",
            current_album_artist="Various Artists",
            current_date="1988",
        )


def test_research_marks_oye_como_va_from_its_recordings_without_a_singles_browse() -> None:
    catalog = _Editions({"oye": (_OYE_EDITION,)})

    (mambo,) = _positions(
        catalog,
        _proposal("Hong Kong Mambo", "Oye como va", "oye", "1994", artist="Tito Puente"),
        act_ids={"7593c37d": "tito-puente"},
    )

    assert HITS_COLLECTION_MARKER in mambo.query_summary
    assert catalog.single_browses == []


def test_a_later_album_reads_no_singles_and_an_lp_of_last_years_singles_stays() -> None:
    """Only a pre-LP-era album reads the act's singles; the singles of the year before do not
    make an early-1960s LP a collection."""

    later = _Editions({"studio": (_studio(1994, "1993", "1993"),)}, {"act": (("Song 1", "1980"),)})
    (album,) = _positions(
        later, _proposal("New Song 1", "Studio", "studio", "1994"), act_ids={"7593c37d": "act"}
    )
    assert HITS_COLLECTION_MARKER not in album.query_summary
    assert later.single_browses == []

    early = _Editions(
        {"lp": (_edition("lp", "1963", *((f"Hit {n}", "1963") for n in range(12))),)},
        {"act": tuple((f"Hit {n} / B-Side {n}", "1962") for n in range(12))},
    )
    (lp,) = _positions(early, _proposal("Hit 1", "LP", "lp", "1963"), act_ids={"7593c37d": "act"})
    assert HITS_COLLECTION_MARKER not in lp.query_summary
    assert early.single_browses == ["act"]


def test_a_single_soundtrack_or_unknown_act_is_not_judged() -> None:
    catalog = _Editions({"swings": (_SWINGS_EDITION,)}, {_FATS_ID: _FATS_SINGLES})
    single = _proposal(
        "My Blue Heaven",
        _SWINGS,
        "swings",
        "1959",
        summary=_SUMMARY.replace(". Human", f"; {ORIGINAL_SINGLE_MARKER}. Human"),
    )
    soundtrack = _proposal(
        "My Blue Heaven",
        _SWINGS,
        "swings",
        "1959",
        summary=_SUMMARY.replace(". Human", f"; {VA_ORIGINAL_MARKER}. Human"),
    )
    for proposal in (single, soundtrack):
        (result,) = _positions(catalog, proposal, act_ids={"7593c37d": _FATS_ID})
        assert HITS_COLLECTION_MARKER not in result.query_summary
    # No act ID (a two-act credit, or a reused proposal): the singles are not read.
    (unknown,) = _positions(catalog, _proposal("My Blue Heaven", _SWINGS, "swings", "1959"))
    assert HITS_COLLECTION_MARKER not in unknown.query_summary
    assert catalog.single_browses == []


def test_the_collection_ranks_below_the_songs_earlier_single() -> None:
    catalog = _Editions({"swings": (_SWINGS_EDITION,)}, {_FATS_ID: _FATS_SINGLES})
    lp = _proposal("My Blue Heaven", _SWINGS, "swings", "1959")
    single = _proposal(
        "My Blue Heaven",
        "I'm in Love Again / My Blue Heaven",
        "single-1956",
        "1956-03",
        recording_id="single-recording",
        summary=_SUMMARY.replace(", canonical primary Album release context", ""),
        confidence=0.95,
    )

    first, second = _positions(catalog, lp, single, act_ids={"7593c37d": _FATS_ID})

    assert first.album == "I'm in Love Again / My Blue Heaven"
    assert second.album == _SWINGS and HITS_COLLECTION_MARKER in second.query_summary
    assert second.confidence_score < first.confidence_score
    assert second.recording_confidence_score == 0.99  # identity confidence is kept
    # Also below a single research proposed because no album carries the song.
    original = _proposal(
        "My Blue Heaven",
        "I'm in Love Again / My Blue Heaven",
        "single-1956",
        "1956-03",
        recording_id="single-recording",
        summary=_SUMMARY.replace(". Human", f"; {ORIGINAL_SINGLE_MARKER}. Human"),
        confidence=0.95,
    )
    first, second = _positions(catalog, lp, original, act_ids={"7593c37d": _FATS_ID})
    assert (first.album, second.album) == ("I'm in Love Again / My Blue Heaven", _SWINGS)


def test_the_collection_keeps_its_place_before_a_later_album() -> None:
    """Before 0.7.77 only an earlier release of the song outranked the collection; the marker
    still holds it (``album_choice_flagged_release_rank=research_order``). Since 0.7.77 the
    collection does not lead while research also found an unflagged album."""

    catalog = _Editions(
        {"swings": (_SWINGS_EDITION,), "later": (_studio(1962),)}, {_FATS_ID: _FATS_SINGLES}
    )
    proposals = (
        _proposal("My Blue Heaven", _SWINGS, "swings", "1959"),
        _proposal("My Blue Heaven", "Later Album", "later", "1962", recording_id="later"),
    )
    first, second = _positions(
        catalog,
        *proposals,
        act_ids={"7593c37d": _FATS_ID},
        policy=AlbumChoicePolicy(flagged_release_rank="research_order"),
    )
    assert (first.album, second.album) == (_SWINGS, "Later Album")
    assert HITS_COLLECTION_MARKER in first.query_summary
    first, second = _positions(catalog, *proposals, act_ids={"7593c37d": _FATS_ID})
    assert (first.album, second.album) == ("Later Album", _SWINGS)
    assert HITS_COLLECTION_MARKER in second.query_summary


# ---- research end to end ------------------------------------------------------------------------


def _release(
    release_id: str,
    title: str,
    date: str,
    *secondary: str,
    primary: str = "Album",
    group: str | None = None,
) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        release_id, title, date, "US", "Official", group or release_id, title, date, secondary,
        primary, _FATS,
    )  # fmt: skip


def _recording(recording_id: str, *releases: MusicBrainzRelease) -> MusicBrainzRecording:
    return MusicBrainzRecording(
        recording_id,
        "My Blue Heaven",
        _FATS,
        132_000,
        releases,
        _NOW,
        False,
        artist_identities=(MusicBrainzArtistIdentity(_FATS_ID, _FATS, _FATS, "Domino, Fats"),),
    )


# The LP's own recording (7593c37d), and the 1956 single's recording.
_LP_RECORDING = _recording(
    "7593c37d-c255-4019-b839-87dcb3dc46d3",
    _release("c65bfbaf", _SWINGS, "1959-01-01", group="swings"),
)
_SINGLE_RECORDING = _recording(
    "11111111-1956-4000-8000-000000000001",
    _release("single-1956", "I'm in Love Again / My Blue Heaven", "1956-03", primary="Single"),
    _release("va-1988", "Rock 'n' Roll Hits", "1988", "Compilation"),
)


class _Catalog(_Editions):
    """Search returns both recordings; lookups, editions and the act's singles are served."""

    def __init__(self) -> None:
        super().__init__({"swings": (_SWINGS_EDITION,)}, {_FATS_ID: _FATS_SINGLES})
        self._recordings = {item.recording_id: item for item in (_LP_RECORDING, _SINGLE_RECORDING)}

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
            for item in self._recordings.values()
        )

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        return self._recordings[recording_id]


def _database(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _research(tmp_path: Path, catalog: _Catalog) -> list[CandidateRecord]:
    path = tmp_path / "92 My Blue Heaven.mp3"
    factory = _database(tmp_path)
    with factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=4096, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path, status="ok", error_message=None, title="My Blue Heaven", artist=_FATS,
            album="Fats Domino Swings (12,000,000 Records)", album_artist=_FATS,
            track_number=6, track_total=12, disc_number=None, disc_total=None, year=None,
            date="1959", genre=None, artwork_count=1, duration_seconds=132.2, bitrate=192000,
            sample_rate=44100, channels=2,
        )  # fmt: skip
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=132.2,
            generated_at=_NOW,
        )
        session.commit()
    DeepResearchService(session_factory=factory, musicbrainz=catalog, now=lambda: _NOW).identify(
        path
    )
    with factory() as session:
        return IdentificationReviewRepository(session).list_current_candidates(path, limit=10)


def test_research_proposes_the_single_before_the_hits_lp(tmp_path: Path) -> None:
    catalog = _Catalog()

    candidates = _research(tmp_path, catalog)

    albums = [item.album for item in candidates]
    assert albums[:2] == ["I'm in Love Again / My Blue Heaven", _SWINGS]
    single, lp = candidates[:2]
    assert HITS_COLLECTION_MARKER in lp.query_summary
    assert HITS_COLLECTION_MARKER not in single.query_summary
    assert lp.confidence_score < single.confidence_score
    assert all(HITS_COLLECTION_POLICY_MARKER in item.query_summary for item in candidates)
    assert not any(hits_collection_may_change(item) for item in candidates)
    assert catalog.single_browses == [_FATS_ID]
    assert not _full_auto_candidate_has_canonical_original_release(
        lp, current_album=lp.album, current_album_artist=_FATS, current_date="1959"
    )


# ---- Full Auto: no route writes the marked album ------------------------------------------------

_FRESH = (
    f"Deep Research used canonical recording data and original-release chronology "
    f"({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album release context; "
    f"{HITS_COLLECTION_MARKER}. Human review remains required. "
    f"{PRECISION_GUARDS_POLICY_MARKER}. {HITS_COLLECTION_POLICY_MARKER}."
)
_CONTEXT = {
    "current_album": "Billboard Top Rock'n'Roll Hits: 1955",
    "current_album_artist": "Various Artists",
    "current_date": "1988",
}


def _candidate(summary: str = _FRESH, **changes: object) -> Any:
    values: dict[str, object] = {
        "id": "candidate",
        "provider": "musicbrainz-deep-research",
        "provider_recording_id": "7593c37d",
        "provider_release_id": "c65bfbaf",
        "release_group_id": "3d3a94ef",
        "title": "My Blue Heaven",
        "artist": _FATS,
        "album": _SWINGS,
        "release_date": "1959-01-01",
        "original_release_date": "1959",
        "edition": "Official",
        "confidence_score": 0.97,
        "recording_confidence_score": 0.97,
        "release_confidence_score": 0.49,
        "query_summary": summary,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def test_full_auto_refuses_every_album_route_for_the_marked_album() -> None:
    unmarked = _candidate(_FRESH.replace(f"; {HITS_COLLECTION_MARKER}", ""))
    assert _full_auto_candidate_has_canonical_original_release(unmarked, **_CONTEXT)

    marked = _candidate()
    assert not _full_auto_candidate_has_canonical_original_release(marked, **_CONTEXT)
    evidence = [
        SimpleNamespace(
            kind="original_album_web_search", supports=True, source="Apple Music", summary=""
        )
    ]
    assert not _catalog_album_evidence_is_sufficient(
        marked,  # type: ignore[arg-type]
        evidence,
        current_artist=_FATS,
        current_album=_SWINGS,
        local_seconds=132.2,
    )
    # The file's own album keeps its date too.
    assert (
        _full_auto_same_album_original_date(
            marked,  # type: ignore[arg-type]
            current_album=_SWINGS,
            current_album_artist=_FATS,
            current_date="2003",
        )
        is None
    )


def test_a_marked_saved_proposal_is_no_original_album() -> None:
    marked = _candidate(status="proposed")
    plain = _candidate(_FRESH.replace(f"; {HITS_COLLECTION_MARKER}", ""), status="proposed")
    assert _song_originals_from_candidates([marked], title="My Blue Heaven", artist=_FATS) == ()
    assert len(_song_originals_from_candidates([plain], title="My Blue Heaven", artist=_FATS)) == 1


# ---- resolver 25: only what the rule can change is researched again -----------------------------

_SAVED = (
    f"Deep Research ({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album release "
    f"context. Human review remains required. {PRECISION_GUARDS_POLICY_MARKER}. "
    f"{LATER_ALBUM_GUARDS_POLICY_MARKER}. {EARLIER_ALBUM_GUARDS_POLICY_MARKER}. "
    f"{STANDARD_EDITION_BONUS_POLICY_MARKER}. {ALBUM_BEFORE_SINGLE_POLICY_MARKER}."
)


def _saved(album: str, date: str, summary: str = _SAVED, **changes: object) -> Any:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "album": album,
        "title": "My Blue Heaven",
        "artist": _FATS,
        "original_release_date": date,
        "release_date": date,
        "query_summary": summary,
        "release_disc_number": 1,
        "release_track_total": 12,
        "status": "proposed",
        "confidence_score": 0.89,
        "recording_confidence_score": 0.89,
        "release_confidence_score": 0.49,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def _with(summary: str, marker: str) -> str:
    return summary.replace(". Human review", f"; {marker}. Human review", 1)


def test_resolver_25_repeats_only_research_the_rule_can_change() -> None:
    # 0.7.31 bumped it to 26 (test_v0731_same_year_albums.py).
    # 0.7.32 bumped it to 27 (test_v0732_official_first_release.py).
    # 0.7.33 bumped it to 28 (test_v0733_tagged_live_album.py).
    # 0.7.73 bumped it to 29 (test_v0773_album_choice_rules.py).
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    changed = [
        _saved(_SWINGS, "1959"),
        _saved("This Is Fats", "1957", release_track_total=None),
        # An album that collected the recording's single two or more years later.
        _saved("Cross Road", "1994", _with(_SAVED, SINGLE_LATER_ALBUM_MARKER)),
    ]
    unchanged = [
        _saved("Oye como va", "1994"),  # researched again only for another reason
        _saved(_SWINGS, "1959", f"{_SAVED} {HITS_COLLECTION_POLICY_MARKER}."),
        _saved("EP", "1959", release_track_total=4),
        _saved("My Blue Heaven", "1956", _with(_SAVED, ORIGINAL_SINGLE_MARKER)),
        _saved("The Film", "1955", _with(_SAVED, VA_ORIGINAL_MARKER)),
        _saved(_SWINGS, "1959", provider="acoustid+musicbrainz"),
    ]
    for candidate in changed:
        assert hits_collection_may_change(candidate), candidate.album
        assert settled_deep_research_resolver_versions(240.0, 239.2, [candidate]) == (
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
            "29-album-choice-rules",
            "28-tagged-live-album",
            "27-official-first-release",
            "26-same-year-albums",
            "25-hits-collection",
        )
    for candidate in unchanged:
        assert not hits_collection_may_change(candidate), candidate.album
    assert settled_deep_research_resolver_versions(240.0, 239.2, _album_choice_ran(unchanged)) == (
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
        "29-album-choice-rules",
        "28-tagged-live-album",
        "27-official-first-release",
        "26-same-year-albums",
        "25-hits-collection",
        "24-album-before-single",
        "23-standard-edition-bonus",
        "22-earlier-album-same-song",
        "21-later-album-guards",
        "20-decoded-duration",
        "19-duration-priority",
    )


def test_research_stamps_the_rule() -> None:
    ranked = _ranked_proposal(_proposal("My Blue Heaven", _SWINGS, "swings", "1959"), 1, 0.0)
    assert ranked.query_summary.endswith(
        f" {ALBUM_BEFORE_SINGLE_POLICY_MARKER}. {HITS_COLLECTION_POLICY_MARKER}."
        f" {SAME_YEAR_ALBUM_POLICY_MARKER}. {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}."
        f" {TAGGED_LIVE_ALBUM_POLICY_MARKER}."
        f" {ALBUM_CHOICE_POLICY_MARKER}."
        f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
    )
    assert not hits_collection_may_change(ranked)


def _library(
    monkeypatch: pytest.MonkeyPatch, candidate: object, decision: object | None = None
) -> LibraryProcessingService:
    class Review:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            return (candidate,)

        def get_latest_decision(self, _path: Path) -> object | None:
            return decision

    class Work:
        def __init__(self, _session: object) -> None:
            pass

        def current_run_is_settled_research(
            self, _record_id: int, *, resolver_version: str, scoring_policy_version: str
        ) -> bool:
            return resolver_version == "24-album-before-single"

    monkeypatch.setattr(processing, "IdentificationReviewRepository", Review)
    monkeypatch.setattr(processing, "IdentificationWorkRepository", Work)
    monkeypatch.setattr(processing, "_candidate_has_unreviewed_metadata_changes", lambda *_: False)
    service = LibraryProcessingService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_factory=lambda: None,  # type: ignore[arg-type,return-value]
        deep_research_policy_version="deep-v12-earliest_album-primary_only-feat",
    )
    monkeypatch.setattr(service, "_provider_retry_is_due", lambda _record: True)
    return service


def _record(tmp_path: Path) -> Any:
    return SimpleNamespace(
        id=1,
        path=tmp_path / "92 My Blue Heaven.mp3",
        candidate_count=1,
        identification_state=IdentificationState.IDENTIFIED,
        review_state=ReviewState.REQUIRED,
        confidence_score=0.89,
        album="Fats Domino Swings (12,000,000 Records)",
        album_artist=_FATS,
        artist=_FATS,
        title="My Blue Heaven",
        duration_seconds=132.2,
        fingerprint_duration_seconds=132.2,
    )


def test_library_processing_researches_a_changed_proposal_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = _record(tmp_path)

    service = _library(monkeypatch, _saved(_SWINGS, "1959"))
    assert service._research_is_settled(record) is False
    assert service._needs_deep_research(record) is True

    stamped = _saved(
        _SWINGS, "1959", f"{_with(_SAVED, HITS_COLLECTION_MARKER)} {HITS_COLLECTION_POLICY_MARKER}."
    )
    settled = _library(monkeypatch, stamped)
    assert settled._research_is_settled(record) is True  # resolver 24 still settles it
    assert settled._needs_deep_research(record) is False

    # A reviewer's decision stays authoritative.
    manual = _library(
        monkeypatch,
        _saved(_SWINGS, "1959"),
        decision=SimpleNamespace(origin="manual", decision="approved"),
    )
    assert manual._needs_deep_research(record) is False


def test_a_copys_pre_lp_proposal_needs_the_stamp_and_carries_the_marker() -> None:
    inventory = SimpleNamespace(
        path=Path("Fats Domino - My Blue Heaven.mp3"),
        title="My Blue Heaven",
        artist=_FATS,
        album="Billboard Hot 100 Singles 1956",
        album_artist="Various Artists",
    )

    def copy(summary: str) -> Any:
        return SimpleNamespace(
            provider="musicbrainz-deep-research",
            provider_recording_id="7593c37d",
            provider_release_id="c65bfbaf",
            release_group_id="3d3a94ef",
            title="My Blue Heaven",
            artist=_FATS,
            album=_SWINGS,
            confidence_score=0.97,
            recording_confidence_score=0.97,
            release_confidence_score=0.49,
            query_summary=summary,
            edition="Official",
            release_date="1959-01-01",
            original_release_date="1959",
            source_url=None,
            rank=1,
            retrieved_at=_NOW,
            genre=None,
            composer=None,
            producer=None,
            publisher=None,
            release_track_total=12,
        )

    assert not research._retained_fingerprint_proposals(
        inventory, [copy(_SAVED)], scope="audio_cohort"
    )
    ((_score, _rank, kept),) = research._retained_fingerprint_proposals(
        inventory, [copy(f"{_SAVED} {HITS_COLLECTION_POLICY_MARKER}.")], scope="audio_cohort"
    )
    assert kept.query_summary.endswith(
        f" {HITS_COLLECTION_POLICY_MARKER}. {SAME_YEAR_ALBUM_POLICY_MARKER}."
        f" {OFFICIAL_FIRST_RELEASE_POLICY_MARKER}."
        f" {TAGGED_LIVE_ALBUM_POLICY_MARKER}."
    )
    ((_score, _rank, carried),) = research._retained_fingerprint_proposals(
        inventory,
        [copy(f"{_with(_SAVED, HITS_COLLECTION_MARKER)} {HITS_COLLECTION_POLICY_MARKER}.")],
        scope="audio_cohort",
    )
    assert HITS_COLLECTION_MARKER in carried.query_summary
    assert not _full_auto_candidate_has_canonical_original_release(carried, **_CONTEXT)


# ---- the MusicBrainz reads ----------------------------------------------------------------------


class _Http:
    requests_per_second = 1.0

    def __init__(self, *responses: dict[str, object]) -> None:
        self.responses = list(responses)
        self.requests: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        return self.responses.pop(0)


class _Cache:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str], ProviderCacheRecord] = {}

    def get(
        self, *, provider: str, key: str, now: datetime | None = None
    ) -> ProviderCacheRecord | None:
        del now
        return self.records.get((provider, key))

    def upsert(
        self,
        *,
        provider: str,
        key: str,
        payload: dict[str, object],
        retrieved_at: datetime | None = None,
        expires_at: datetime | None = None,
        **_unused: Any,
    ) -> ProviderCacheRecord:
        record = ProviderCacheRecord(
            provider=provider,
            key=key,
            payload=payload,
            retrieved_at=retrieved_at or _NOW,
            expires_at=expires_at,
        )
        self.records[(provider, key)] = record
        return record


_GROUP = "3d3a94ef-3bbb-4a00-89d5-edd57d019658"
_TRACK = "7593c37d-c255-4019-b839-87dcb3dc46d3"


def test_the_edition_browse_keeps_each_recordings_first_release_date() -> None:
    page = {
        "release-count": 1,
        "releases": [
            {
                "id": "c65bfbaf-f8d3-465f-9f44-c38cc3494600",
                "date": "1959-01-01",
                "country": None,
                "media": [
                    {
                        "position": 1,
                        "track-count": 1,
                        "tracks": [
                            {
                                "position": 1,
                                "title": "My Blue Heaven",
                                "recording": {
                                    "id": _TRACK,
                                    "length": 132213,
                                    "first-release-date": "1959-01-01",
                                },
                            }
                        ],
                    }
                ],
            }
        ],
    }
    http = _Http(page)
    cache = _Cache()
    gateway = MusicBrainzGateway(http_client=http, cache=cache, now=lambda: _NOW)

    (edition,) = gateway.release_group_editions(_GROUP)
    (again,) = gateway.release_group_editions(_GROUP)

    assert len(http.requests) == 1
    assert edition.tracks[0].first_release_date == "1959-01-01"
    assert again == edition
    # v2 caches: the page keeps the date, and the editions carry it.
    assert ("musicbrainz", f"release-group-official-editions-page:v2:{_GROUP}:0") in cache.records
    cached = cache.records[("musicbrainz", f"release-group-editions:v2:{_GROUP}")].payload
    assert cached["editions"][0]["tracks"][0][-1] == "1959-01-01"  # type: ignore[index]


def test_a_legacy_cached_edition_has_no_first_release_date() -> None:
    cache = _Cache()
    cache.upsert(
        provider="musicbrainz",
        key=f"release-group-editions:v2:{_GROUP}",
        payload={
            "editions": [
                {
                    "release_id": "c65bfbaf-f8d3-465f-9f44-c38cc3494600",
                    "date": "1959-01-01",
                    "country": None,
                    "disc_count": 1,
                    "tracks": [[1, 1, 1, "My Blue Heaven", _TRACK]],
                }
            ]
        },
    )
    gateway = MusicBrainzGateway(http_client=_Http(), cache=cache, now=lambda: _NOW)

    (edition,) = gateway.release_group_editions(_GROUP)

    assert edition.tracks[0] == MusicBrainzEditionTrack(1, 1, 1, "My Blue Heaven", _TRACK)
    assert edition.tracks[0].first_release_date is None


def test_the_acts_singles_are_browsed_once_and_cached() -> None:
    def group(title: str, date: str | None, *secondary: str, primary: str = "Single") -> Any:
        return {
            "title": title,
            "first-release-date": date,
            "primary-type": primary,
            "secondary-types": list(secondary),
        }

    first = {
        "release-group-count": 102,
        "release-groups": [group("Detroit City Blues / The Fat Man", "1950-01")]
        + [group(f"Single {n}", f"19{50 + n % 20}") for n in range(98)]
        + [group("Live Single", "1971", "Live"), group("Undated", None)],
    }
    second = {
        "release-group-count": 102,
        "release-groups": [group("Be My Guest / I've Been Around", "1959-10"), group("x", "")],
    }
    http = _Http(first, second)
    cache = _Cache()
    gateway = MusicBrainzGateway(http_client=http, cache=cache, now=lambda: _NOW)

    singles = gateway.artist_singles(_FATS_ID)
    again = gateway.artist_singles(_FATS_ID)

    assert len(http.requests) == 2
    assert "release-group?artist=" + _FATS_ID in http.requests[0].url
    assert "type=single" in http.requests[0].url and "offset=100" in http.requests[1].url
    assert singles == again
    assert singles[0] == ("Detroit City Blues / The Fat Man", "1950-01")
    assert singles[-1] == ("Be My Guest / I've Been Around", "1959-10")
    assert len(singles) == 100  # the live, undated and blank-dated singles are left out
    assert ("musicbrainz", f"artist-single-release-groups:v1:{_FATS_ID}") in cache.records
