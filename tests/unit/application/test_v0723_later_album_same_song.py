"""v0.7.23 earlier-album guards (resolver 22) from a review of research proposals.

Research on v0.7.22 wrote strong rows from albums that are not the song's original album: Nick
Gilder "Hot Child in the City" on the 1980 "Rock America" (MusicBrainz links the single edit to a
track that album titles "I've Got Your Number"; the song is on City Nights, 1978), The 5th
Dimension's "Medley: Aquarius / Let the Sunshine In" on the 1993 two-act release "Fifth Dimension &
The Mamas & The Papas", Kay Starr "Wheel of Fortune" (a 1952 single) on the 1964 LP "The Fabulous
Favorites" and Stan Kenton "And Her Tears Flowed Like Wine" (1944) on "Stan Kenton Classics"
(1952). Every case is synthetic catalog data shaped like the reviewed track; no provider is
contacted.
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
    PRE_LP_ERA_LAST_ALBUM_YEAR,
    DeepResearchService,
    earlier_album_guards_may_change,
    settled_deep_research_resolver_versions,
)
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.release_policy import (
    ACCURACY_ENGINE_POLICY_MARKER,
    ALBUM_BEFORE_SINGLE_POLICY_MARKER,
    ALBUM_CHOICE_POLICY_MARKER,
    EARLIER_ALBUM_GUARDS_POLICY_MARKER,
    EARLIER_ALBUM_SAME_SONG_MARKER,
    EDIT_IDENTITY_MARKER,
    EXACT_CATALOG_TRACK_MARKER,
    HITS_COLLECTION_POLICY_MARKER,
    LATER_ALBUM_GUARDS_POLICY_MARKER,
    MATERIALLY_EARLIER_ORIGINAL_YEARS,
    MATERIALLY_LATER_ALBUM_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    ORIGINAL_SINGLE_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    SINGLE_LATER_ALBUM_MARKER,
    SOUNDTRACK_DEBUT_MARKER,
    TRACKLIST_TITLE_MISMATCH_MARKER,
    VA_ORIGINAL_MARKER,
    has_original_album_context,
    is_compilation_context,
    looks_like_split_release_title,
    original_album_rank_bonus,
)
from beatneat.automation.service import _full_auto_candidate_has_canonical_original_release
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal, CandidateRecord
from beatneat.domain.pipeline import IdentificationState, ReviewState
from beatneat.providers.musicbrainz import (
    MusicBrainzEdition,
    MusicBrainzEditionTrack,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)
from beatneat.providers.wikidata import (
    WikidataOriginalAlbumMatch,
    _parse_cached_matches,
    catalog_album_disambiguator,
    without_catalog_disambiguator,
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
# The Full Auto context of a Various Artists compilation file (the reviewed rows' situation).
_VA_CONTEXT = {
    "current_album": "Billboard Top Hits: 1978",
    "current_album_artist": "Various Artists",
    "current_date": "1993",
}


# ---- synthetic catalog --------------------------------------------------------------------------


def _release(
    release_id: str,
    title: str,
    date: str,
    artist: str,
    *secondary: str,
    primary: str = "Album",
    group: str | None = None,
) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        release_id, title, date, "US", "Official", group or f"group-{release_id}", title, date,
        secondary, primary, artist,
    )  # fmt: skip


def _recording(
    recording_id: str,
    title: str,
    artist: str,
    *releases: MusicBrainzRelease,
    length_ms: int = 200_000,
) -> MusicBrainzRecording:
    return MusicBrainzRecording(recording_id, title, artist, length_ms, releases, _NOW, False)


def _edition(release_id: str, date: str, tracks: Sequence[tuple[str, str]]) -> MusicBrainzEdition:
    return MusicBrainzEdition(
        release_id,
        date,
        "US",
        1,
        tuple(
            MusicBrainzEditionTrack(1, len(tracks), position, title, recording_id)
            for position, (title, recording_id) in enumerate(tracks, start=1)
        ),
    )


class _Catalog:
    """MusicBrainz stand-in: every search returns every recording (search order kept)."""

    def __init__(
        self,
        *recordings: MusicBrainzRecording,
        hints: Sequence[str] = (),
        editions: dict[str, tuple[MusicBrainzEdition, ...]] | None = None,
        album_search_only: Sequence[MusicBrainzRecording] = (),
    ) -> None:
        self._recordings = {recording.recording_id: recording for recording in recordings}
        # Recordings only an album-typed search returns (a full first page cut them off).
        self._album_only = {recording.recording_id: recording for recording in album_search_only}
        self._hints = frozenset(hints)
        self._editions = editions or {}
        self.lookups: list[str] = []
        self.searches: list[dict[str, object]] = []

    def search_recordings(self, **kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
        self.searches.append(kwargs)
        found = (
            self._album_only.values()
            if kwargs.get("release_primary_type") == "album"
            else self._recordings.values()
        )
        return tuple(
            MusicBrainzSearchHit(
                item.recording_id,
                item.title,
                item.artist_credit,
                item.duration_ms,
                1.0,
                _NOW,
                False,
                original_album_hint=item.recording_id in self._hints,
            )
            for item in found
        )

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        self.lookups.append(recording_id)
        return self._recordings.get(recording_id) or self._album_only[recording_id]

    def release_group_editions(self, group_id: str, **_kwargs: object) -> tuple[Any, ...]:
        return self._editions.get(group_id, ())


class _Catalogs:
    """Independent catalogs (Discogs-like answers) for the album cues."""

    def __init__(self, *matches: WikidataOriginalAlbumMatch) -> None:
        self._matches = matches

    def search_original_albums(self, **_kwargs: object) -> tuple[WikidataOriginalAlbumMatch, ...]:
        return self._matches


def _catalog_match(
    album: str, date: str, *, title: str, artist: str, kind: str = "album"
) -> WikidataOriginalAlbumMatch:
    return WikidataOriginalAlbumMatch(
        song_entity_id=f"discogs-{album}",
        title=title,
        artist=artist,
        album_entity_id=f"discogs-master-{album}",
        album=album,
        musicbrainz_release_group_id=None,
        retrieved_at=_NOW,
        from_cache=False,
        release_date=date,
        provider_key="discogs",
        provider_name="Discogs",
        album_kind=kind,
        performer_album_verified=True,
    )


def _database(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _seed(
    factory: SessionFactory,
    path: Path,
    *,
    title: str,
    artist: str,
    album: str = "Billboard Top Hits: 1978",
    album_artist: str = "Various Artists",
    seconds: float = 200.0,
) -> None:
    with factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=4096, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path, status="ok", error_message=None, title=title, artist=artist, album=album,
            album_artist=album_artist, track_number=None, track_total=None, disc_number=None,
            disc_total=None, year=None, date=None, genre=None, artwork_count=1,
            duration_seconds=seconds, bitrate=192000, sample_rate=44100, channels=2,
        )  # fmt: skip
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=seconds,
            generated_at=_NOW,
        )
        session.commit()


def _research(
    tmp_path: Path,
    catalog: _Catalog,
    *,
    title: str,
    artist: str,
    seconds: float = 200.0,
    catalogs: _Catalogs | None = None,
) -> list[CandidateRecord]:
    path = tmp_path / f"{artist} - {title}.mp3".replace("/", "-")
    factory = _database(tmp_path)
    _seed(factory, path, title=title, artist=artist, seconds=seconds)
    DeepResearchService(
        session_factory=factory, musicbrainz=catalog, original_album_web=catalogs, now=lambda: _NOW
    ).identify(path)
    with factory() as session:
        return IdentificationReviewRepository(session).list_current_candidates(path, limit=10)


# ---- Task 1: Nick Gilder "Hot Child in the City" ------------------------------------------------

_GILDER = "Nick Gilder"
_HOT_CHILD = "Hot Child in the City"
# The single edit (189 s) is linked to the single and to Rock America; City Nights carries the
# album version (213 s) under another MusicBrainz recording that search does not open first.
_GILDER_SINGLE = _recording(
    "ng-single", _HOT_CHILD, _GILDER,
    _release("hcitc-1978", _HOT_CHILD, "1978", _GILDER, primary="Single"),
    _release("rock-america-1980", "Rock America", "1980", _GILDER, group="rock-america"),
    length_ms=188_706,
)  # fmt: skip
_GILDER_ALBUM = _recording(
    "ng-album", _HOT_CHILD, _GILDER,
    _release("city-nights-1978", "City Nights", "1978", _GILDER, group="city-nights"),
    length_ms=213_000,
)  # fmt: skip
_CITY_NIGHTS = (
    _edition(
        "city-nights-1978",
        "1978",
        [("Got to Get Out", "cn-1"), ("We'll Work It Out", "cn-2"), (_HOT_CHILD, "ng-album")],
    ),
)


def _rock_america(track_two: str) -> tuple[MusicBrainzEdition, ...]:
    return (
        _edition(
            "rock-america-1980",
            "1980",
            [("Rock America", "ra-1"), (track_two, "ng-single"), ("Catch 22", "ra-3")],
        ),
    )


def _gilder_catalog(track_two: str) -> _Catalog:
    return _Catalog(
        _GILDER_SINGLE,
        _GILDER_ALBUM,
        hints=("ng-single", "ng-album"),
        editions={"rock-america": _rock_america(track_two), "city-nights": _CITY_NIGHTS},
    )


def test_a_release_that_titles_the_recording_as_another_song_yields_to_the_songs_album(
    tmp_path: Path,
) -> None:
    catalog = _gilder_catalog("I've Got Your Number")

    candidates = _research(tmp_path, catalog, title=_HOT_CHILD, artist=_GILDER, seconds=189.4)

    assert [item.album for item in candidates[:2]] == ["City Nights", "Rock America"]
    city_nights, rock_america = candidates[:2]
    assert (city_nights.original_release_date or "")[:4] == "1978"
    assert EDIT_IDENTITY_MARKER in city_nights.query_summary  # the edit's own identity score
    assert TRACKLIST_TITLE_MISMATCH_MARKER in rock_america.query_summary
    assert EARLIER_ALBUM_SAME_SONG_MARKER in rock_america.query_summary
    assert rock_america.confidence_score < city_nights.confidence_score
    assert not _full_auto_candidate_has_canonical_original_release(rock_america, **_VA_CONTEXT)
    # Research stopped at the single's recording; the album recording came from the unopened
    # album-hinted search hit (one cached lookup, no extra search).
    assert catalog.lookups == ["ng-single", "ng-album"]
    assert not any("release_primary_type" in search for search in catalog.searches)
    assert all(
        EARLIER_ALBUM_GUARDS_POLICY_MARKER in item.query_summary
        and LATER_ALBUM_GUARDS_POLICY_MARKER in item.query_summary
        for item in candidates
    )


def test_an_earlier_album_version_of_another_length_holds_the_later_album(tmp_path: Path) -> None:
    """Without the mislink the later album kept its rank before 0.7.77 (the edit may be a
    re-recording), but it is no longer canonical. Since 0.7.77
    (``album_choice_flagged_release_rank``) the earlier album leads."""

    catalog = _gilder_catalog(_HOT_CHILD)

    candidates = _research(tmp_path, catalog, title=_HOT_CHILD, artist=_GILDER, seconds=189.4)

    assert candidates[0].album == "City Nights"
    rock_america = next(item for item in candidates if item.album == "Rock America")
    assert EARLIER_ALBUM_SAME_SONG_MARKER in rock_america.query_summary
    assert TRACKLIST_TITLE_MISMATCH_MARKER not in rock_america.query_summary
    assert SINGLE_LATER_ALBUM_MARKER in rock_america.query_summary
    assert not _full_auto_candidate_has_canonical_original_release(rock_america, **_VA_CONTEXT)
    assert "City Nights" in [item.album for item in candidates]
    # Only two years apart: not materially later.
    assert MATERIALLY_LATER_ALBUM_MARKER not in rock_america.query_summary


def test_the_earlier_same_length_album_is_proposed_first(tmp_path: Path) -> None:
    """The act's earlier album carries the song, with the file's length, as another recording
    that scores a little lower: it is the album, whatever the gap (two years here)."""

    artist, title = "Test Act", "Summer Nights"
    single = _recording(
        "sn-single", title, artist,
        _release("sn-1977", title, "1977", artist, primary="Single"),
        _release("later-1979", "Second Record", "1979", artist, group="second"),
        length_ms=200_000,
    )  # fmt: skip
    album = _recording(
        "sn-album", title, artist,
        _release("first-1977", "First Record", "1977-11", artist, group="first"),
        length_ms=208_000,
    )  # fmt: skip
    catalog = _Catalog(single, album, hints=("sn-single", "sn-album"))

    candidates = _research(tmp_path, catalog, title=title, artist=artist, seconds=200.0)

    assert [item.album for item in candidates[:2]] == ["First Record", "Second Record"]
    later = candidates[1]
    assert EARLIER_ALBUM_SAME_SONG_MARKER in later.query_summary
    assert later.recording_confidence_score is not None
    assert later.confidence_score == pytest.approx(later.recording_confidence_score - 0.35)
    assert EARLIER_ALBUM_SAME_SONG_MARKER not in candidates[0].query_summary


def test_a_full_search_page_is_followed_by_one_album_typed_search(tmp_path: Path) -> None:
    """Dozens of compilation copies fill search's page; the album recording is only found by an
    album-typed search (one request), then opened (one cached lookup)."""

    copies = [
        _recording(
            f"ng-copy-{index}", _HOT_CHILD, _GILDER,
            _release(f"va-{index}", f"Hits {index}", str(1990 + index), "Various Artists",
                     "Compilation"),
            length_ms=189_000,
        )
        for index in range(25)
    ]  # fmt: skip
    catalog = _Catalog(
        _GILDER_SINGLE,
        *copies,
        hints=("ng-single",),
        editions={"rock-america": _rock_america(_HOT_CHILD)},
        album_search_only=(_GILDER_ALBUM,),
    )

    candidates = _research(tmp_path, catalog, title=_HOT_CHILD, artist=_GILDER, seconds=189.4)

    assert "City Nights" in [item.album for item in candidates]
    # 0.7.77: the earlier album leads the flagged later one.
    assert candidates[0].album == "City Nights"
    rock_america = next(item for item in candidates if item.album == "Rock America")
    assert EARLIER_ALBUM_SAME_SONG_MARKER in rock_america.query_summary
    assert sum("release_primary_type" in search for search in catalog.searches) == 1
    assert catalog.lookups[-1] == "ng-album"


def test_a_single_later_collected_on_its_album_within_a_year_is_unchanged(
    tmp_path: Path,
) -> None:
    """The user's single/later-album policy: the act's album that collected the single."""

    artist, title = "Test Act", "Night Train"
    recording = _recording(
        "nt-1", title, artist,
        _release("nt-single", title, "1977", artist, primary="Single"),
        _release("nt-lp", "Second Wind", "1978", artist),
    )  # fmt: skip
    catalog = _Catalog(recording, hints=("nt-1",))

    candidates = _research(tmp_path, catalog, title=title, artist=artist)

    assert candidates[0].album == "Second Wind"
    for marker in (
        EARLIER_ALBUM_SAME_SONG_MARKER,
        MATERIALLY_LATER_ALBUM_MARKER,
        TRACKLIST_TITLE_MISMATCH_MARKER,
    ):
        assert marker not in candidates[0].query_summary
    assert _full_auto_candidate_has_canonical_original_release(candidates[0], **_VA_CONTEXT)
    # Search saw every recording of the song (less than a full page): nothing else to open.
    assert catalog.lookups == ["nt-1"]
    assert not any("release_primary_type" in search for search in catalog.searches)


def test_another_part_of_a_work_is_not_the_same_song(tmp_path: Path) -> None:
    """ "Another Brick in the Wall, Part 2": Part 1 on an earlier record is another song."""

    artist = "Pink Floyd"
    part_two = _recording(
        "abitw-2", "Another Brick in the Wall, Part 2", artist,
        _release("abitw-single", "Another Brick in the Wall (Part II)", "1979-11", artist,
                 primary="Single"),
        _release("the-wall", "The Wall", "1979-11-30", artist),
    )  # fmt: skip
    part_one = _recording(
        "abitw-1", "Another Brick in the Wall, Part 1", artist,
        _release("demo-lp", "Early Record", "1975", artist),
    )  # fmt: skip
    assert not research._is_same_song_by(
        part_one.title, artist, song=part_two.title, song_artist=artist
    )

    candidates = _research(
        tmp_path,
        _Catalog(part_two, part_one, hints=("abitw-2", "abitw-1")),
        title="Another Brick in the Wall, Part 2",
        artist=artist,
    )

    assert candidates[0].album == "The Wall"
    assert EARLIER_ALBUM_SAME_SONG_MARKER not in candidates[0].query_summary
    assert MATERIALLY_LATER_ALBUM_MARKER not in candidates[0].query_summary


# ---- Task 1: two-act split releases (The 5th Dimension) -----------------------------------------

_FIFTH = "The 5th Dimension"
_MEDLEY = "Medley: Aquarius / Let the Sunshine In"
_SPLIT = _release(
    "split-1993", "Fifth Dimension & The Mamas & The Papas", "1993", _FIFTH, group="split"
)


def test_a_two_act_release_is_a_compilation_never_a_canonical_album() -> None:
    assert looks_like_split_release_title(_SPLIT.title, _FIFTH)
    assert is_compilation_context(_SPLIT, recording_artist=_FIFTH)
    assert original_album_rank_bonus(_SPLIT, recording_artist=_FIFTH) == 0.0
    assert not has_original_album_context((_SPLIT,), recording_artist=_FIFTH)
    # Credited to another act, a release is not the act's album (the existing credit rule).
    other = _release("other", "Golden Hits", "1993", "The Mamas & The Papas")
    assert is_compilation_context(other, recording_artist=_FIFTH)


@pytest.mark.parametrize(
    ("title", "act", "split"),
    [
        ("Fifth Dimension & The Mamas & The Papas", _FIFTH, True),
        ("The Mamas & The Papas and The 5th Dimension", _FIFTH, True),
        ("Elvis / Buddy Holly", "Elvis", True),
        ("Run-DMC vs. Jason Nevins", "Run-DMC", True),
        # The act's own name, its accompaniment, a phrase title and an ordinary album.
        ("Simon & Garfunkel", "Simon & Garfunkel", False),
        ("Earth, Wind & Fire", "Earth, Wind & Fire", False),
        ("Glenn Miller and His Orchestra", "Glenn Miller", False),
        ("Nick Gilder & Friends", _GILDER, False),
        ("Heart & Soul", "Heart", False),
        ("The Age of Aquarius", _FIFTH, False),
        ("Crosby, Stills & Nash", "Crosby, Stills, Nash & Young", False),
    ],
)
def test_split_release_titles(title: str, act: str, split: bool) -> None:
    assert looks_like_split_release_title(title, act) is split


def test_the_act_album_replaces_a_two_act_release(tmp_path: Path) -> None:
    """The split release no longer stops research at the first recording: the next one carries
    the song, same title and length, on The Age of Aquarius (1969)."""

    compiled = _recording("fd-medley", _MEDLEY, _FIFTH, _SPLIT, length_ms=289_866)
    original = _recording(
        "fd-aoa", f"{_MEDLEY} (The Flesh Failures)", _FIFTH,
        _release("aoa-single", "Aquarius / Let the Sunshine In", "1969-02", _FIFTH,
                 primary="Single"),
        _release("aoa-1969", "The Age of Aquarius", "1969-05", _FIFTH, group="aoa"),
        length_ms=291_000,
    )  # fmt: skip
    catalog = _Catalog(compiled, original, hints=("fd-medley",))

    candidates = _research(tmp_path, catalog, title=_MEDLEY, artist=_FIFTH, seconds=289.4)

    assert candidates[0].album == "The Age of Aquarius"
    assert all(item.album != _SPLIT.title for item in candidates)
    assert catalog.lookups[:2] == ["fd-medley", "fd-aoa"]


def test_a_saved_two_act_proposal_is_never_canonical() -> None:
    saved = SimpleNamespace(
        provider="musicbrainz-deep-research",
        provider_recording_id="fd-medley",
        provider_release_id="split-1993",
        release_group_id="split",
        title=_MEDLEY,
        artist=_FIFTH,
        album=_SPLIT.title,
        release_date="1993",
        original_release_date="1993",
        edition="Official",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=0.49,
        query_summary=(
            f"Deep Research ({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album "
            f"release context. Human review remains required. {PRECISION_GUARDS_POLICY_MARKER}."
        ),
    )
    assert not _full_auto_candidate_has_canonical_original_release(saved, **_VA_CONTEXT)
    assert earlier_album_guards_may_change(saved)


# ---- Task 1: fresh albums eight or more years after the single --------------------

_STARR, _WHEEL = "Kay Starr", "Wheel of Fortune"


def _kay_starr(single_year: str) -> tuple[_Catalog, _Catalogs]:
    lp = _recording(
        "ks-wheel", _WHEEL, _STARR,
        _release("tff-1964", "The Fabulous Favorites", "1964-06-01", _STARR, group="tff"),
        _release("hits-1990", "Your Hit Parade: 1952", "1990", "Various Artists", "Compilation"),
        length_ms=186_160,
    )  # fmt: skip
    catalogs = _Catalogs(
        # A 78's two sides; the catalog types it an album.
        _catalog_match(f"{_WHEEL} / Angry", single_year, title=_WHEEL, artist=_STARR),
        _catalog_match("The Fabulous Favorites!", "1964", title=_WHEEL, artist=_STARR),
    )
    return _Catalog(lp, hints=("ks-wheel",)), catalogs


def test_an_lp_twelve_years_after_the_songs_78_is_not_canonical(tmp_path: Path) -> None:
    catalog, catalogs = _kay_starr("1952")

    candidates = _research(
        tmp_path, catalog, title=_WHEEL, artist=_STARR, seconds=184.3, catalogs=catalogs
    )

    lp = candidates[0]
    assert lp.album == "The Fabulous Favorites"
    assert MATERIALLY_LATER_ALBUM_MARKER in lp.query_summary
    assert not _full_auto_candidate_has_canonical_original_release(lp, **_VA_CONTEXT)


def test_a_single_less_than_eight_years_before_the_album_keeps_it_canonical(
    tmp_path: Path,
) -> None:
    catalog, catalogs = _kay_starr("1958")

    candidates = _research(
        tmp_path, catalog, title=_WHEEL, artist=_STARR, seconds=184.3, catalogs=catalogs
    )

    assert candidates[0].album == "The Fabulous Favorites"
    assert MATERIALLY_LATER_ALBUM_MARKER not in candidates[0].query_summary


def test_stan_kenton_eight_years_is_materially_later_even_with_catalog_track_proof() -> None:
    """1944 single, 1952 LP: exactly MATERIALLY_EARLIER_ORIGINAL_YEARS. An exact catalog album
    track (the LP carries the song in 1952) does not make the LP the song's original album."""

    artist, title = "Stan Kenton and His Orchestra", "And Her Tears Flowed Like Wine"
    recording = _recording(
        "sk-1", title, artist, _release("skc-1952", "Stan Kenton Classics", "1952", artist)
    )
    proposal = CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id="sk-1",
        provider_release_id="skc-1952",
        title=title,
        artist=artist,
        album="Stan Kenton Classics",
        release_group_id="group-skc-1952",
        release_date="1952",
        original_release_date="1952",
        edition="US · Official",
        source_url=None,
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=0.49,
        rank=1,
        query_summary=(
            f"Deep Research ({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album "
            f"release context; {EXACT_CATALOG_TRACK_MARKER}. Human review remains required. "
            f"{PRECISION_GUARDS_POLICY_MARKER}."
        ),
        retrieved_at=_NOW,
    )
    single = _catalog_match(
        f"How Many Hearts Have You Broken / {title}",
        "1944",
        title=title,
        artist="Stan Kenton And His Orchestra",
    )
    inventory = SimpleNamespace(duration_seconds=186.4, fingerprint_duration_seconds=186.4)
    cue = research.TrackCue(title, artist, "current tags")
    hit = MusicBrainzSearchHit("sk-1", title, artist, None, 1.0, _NOW, False)

    (marked,) = research._with_earlier_original_policy(
        inventory,  # type: ignore[arg-type]
        [(1.0, 0, proposal)],
        recordings=[(recording, cue, hit, 1.0)],
        catalog_song_albums=(single,),
    )

    assert MATERIALLY_EARLIER_ORIGINAL_YEARS == 8
    assert MATERIALLY_LATER_ALBUM_MARKER in marked[2].query_summary
    context = {**_VA_CONTEXT, "current_album": "Music of the War Years", "current_date": "1990"}
    assert _full_auto_candidate_has_canonical_original_release(proposal, **context)
    assert not _full_auto_candidate_has_canonical_original_release(marked[2], **context)


# ---- unchanged: soundtrack and compilation originals (VA-ORIGINAL) -----------------------------


def test_a_soundtrack_original_is_unchanged(tmp_path: Path) -> None:
    artist, title = "Test Singer", "Film Song"
    recording = _recording(
        "fs-1", title, artist,
        _release("ost", "The Film", "1984", "Various Artists", "Soundtrack"),
        _release("hits", "Hits of 1984", "1990", "Various Artists", "Compilation"),
    )  # fmt: skip

    candidates = _research(tmp_path, _Catalog(recording), title=title, artist=artist)

    assert candidates[0].album == "The Film"
    assert VA_ORIGINAL_MARKER in candidates[0].query_summary
    for marker in (EARLIER_ALBUM_SAME_SONG_MARKER, MATERIALLY_LATER_ALBUM_MARKER):
        assert marker not in candidates[0].query_summary


def test_a_soundtrack_debut_keeps_its_artist_album(tmp_path: Path) -> None:
    """Two years after the soundtrack: the soundtrack-debut marker alone, no search added."""

    artist, title = "Johnny Lee", "Lookin' for Love"
    recording = _recording(
        "jl-1", title, artist,
        _release("uc", "Urban Cowboy", "1980-06", "Various Artists", "Soundtrack"),
        _release("lp", "Lookin' for Love", "1982", artist),
    )  # fmt: skip
    catalog = _Catalog(recording, hints=("jl-1",))

    candidates = _research(tmp_path, catalog, title=title, artist=artist)

    assert candidates[0].album == "Lookin' for Love"
    assert SOUNDTRACK_DEBUT_MARKER in candidates[0].query_summary
    assert EARLIER_ALBUM_SAME_SONG_MARKER not in candidates[0].query_summary
    assert MATERIALLY_LATER_ALBUM_MARKER not in candidates[0].query_summary
    assert not any("release_primary_type" in search for search in catalog.searches)


# ---- Task 4: Wikipedia disambiguators in catalog album titles ----------------------------------


@pytest.mark.parametrize(
    ("label", "artist", "album"),
    [
        ("Car Wash (soundtrack)", "Rose Royce", "Car Wash"),
        ("Thriller (album)", "Michael Jackson", "Thriller"),
        ("Blue (EP)", "Test Act", "Blue"),
        ("Heroes (David Bowie album)", "David Bowie", "Heroes"),
        ("Weezer (1994 album)", "Weezer", "Weezer"),
        ("Purple Rain (film soundtrack)", "Prince", "Purple Rain"),
        # Part of a release title, not a disambiguator.
        ("Grease (Original Soundtrack Album)", "Various Artists", None),
        ("Heroes (Deluxe album)", "David Bowie", None),
        ("Car Wash", "Rose Royce", None),
    ],
)
def test_wikipedia_disambiguators(label: str, artist: str, album: str | None) -> None:
    assert (catalog_album_disambiguator(label, artist=artist) is not None) is (album is not None)
    assert without_catalog_disambiguator(label, artist=artist) == (album or label)


def test_a_release_titled_with_the_qualifier_keeps_it() -> None:
    assert (
        without_catalog_disambiguator(
            "Car Wash (soundtrack)", artist="Rose Royce", release_title="car wash (Soundtrack)"
        )
        == "Car Wash (soundtrack)"
    )


def test_a_cached_wikidata_label_loses_its_disambiguator() -> None:
    """Wikidata answers cached before 0.7.23 kept the label "Car Wash (soundtrack)"."""

    (match,) = _parse_cached_matches(
        {
            "matches": [
                {
                    "song_entity_id": "Q1",
                    "title": "Car Wash",
                    "artist": "Rose Royce",
                    "album_entity_id": "Q5037249",
                    "album": "Car Wash (soundtrack)",
                    "musicbrainz_release_group_id": None,
                    "release_date": "1976-09-13",
                    "performer_album_verified": True,
                }
            ]
        },
        _NOW,
    )

    assert match.album == "Car Wash"


# ---- resolver 22: only what the guards can change is researched again ---------------------------

_SAVED = (
    f"Deep Research ({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album release "
    f"context. Human review remains required. {PRECISION_GUARDS_POLICY_MARKER}. "
    f"{LATER_ALBUM_GUARDS_POLICY_MARKER}."
)


def _saved(album: str, date: str, summary: str = _SAVED, **changes: object) -> Any:
    values: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "album": album,
        "artist": "Test Act",
        "original_release_date": date,
        "release_date": date,
        "query_summary": summary,
        "release_disc_number": 1,
        "confidence_score": 0.99,
        "recording_confidence_score": 0.99,
        "release_confidence_score": 0.49,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def test_resolver_22_repeats_only_research_the_earlier_album_guards_can_change() -> None:
    # 0.7.24 bumped the resolver to 23 (test_v0724_standard_edition_bonus.py), 0.7.25 to 24
    # (test_v0725_album_before_single.py) and 0.7.26 to 25 (test_v0726_hits_collection.py); a
    # resolver-22 run still settles these sources, except a pre-LP-era album and one that
    # collected the song's single years later, which resolver 25's hits-collection rule (and a
    # pre-LP-era album also resolver 24's guard) researches once more.
    # 0.7.31 bumped it to 26 (test_v0731_same_year_albums.py).
    # 0.7.32 bumped it to 27 (test_v0732_official_first_release.py).
    # 0.7.33 bumped it to 28 (test_v0733_tagged_live_album.py).
    # 0.7.73 bumped it to 29 (test_v0773_album_choice_rules.py).
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    assert PRE_LP_ERA_LAST_ALBUM_YEAR == 1966
    changed = [
        _saved("Rock America", "1980", _SAVED.replace(".", f"; {SINGLE_LATER_ALBUM_MARKER}.", 1)),
        _saved("The Fabulous Favorites", "1964-06-01"),
        _saved("Test Act & Other Act", "1993"),
        _saved("Car Wash (soundtrack)", "1976"),
    ]
    unchanged = [
        _saved("Second Wind", "1978"),
        _saved("Rock America", "1980", f"{_SAVED} {EARLIER_ALBUM_GUARDS_POLICY_MARKER}."),
        _saved("Wheel of Fortune", "1952", _SAVED.replace(".", f"; {ORIGINAL_SINGLE_MARKER}.", 1)),
        _saved("The Film", "1955", _SAVED.replace(".", f"; {VA_ORIGINAL_MARKER}.", 1)),
        _saved("Old LP", "1958", provider="acoustid+musicbrainz"),
    ]
    for candidate in changed:
        assert earlier_album_guards_may_change(candidate), candidate.album
        assert settled_deep_research_resolver_versions(240.0, 239.2, [candidate]) == (
            (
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
            if candidate.album in {"The Fabulous Favorites", "Rock America"}
            else (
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
            )
        )
    for candidate in unchanged:
        assert not earlier_album_guards_may_change(candidate), candidate.album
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


def _library(monkeypatch: pytest.MonkeyPatch, candidate: object) -> LibraryProcessingService:
    class Review:
        def __init__(self, _session: object) -> None:
            pass

        def list_current_candidates(self, _path: Path, *, limit: int) -> tuple[object, ...]:
            return (candidate,)

        def get_latest_decision(self, _path: Path) -> object | None:
            return None

    class Work:
        def __init__(self, _session: object) -> None:
            pass

        def current_run_is_settled_research(
            self, _record_id: int, *, resolver_version: str, scoring_policy_version: str
        ) -> bool:
            return resolver_version == "21-later-album-guards"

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


def _library_record(tmp_path: Path) -> Any:
    return SimpleNamespace(
        id=1,
        path=tmp_path / "Kay Starr - Wheel of Fortune.mp3",
        candidate_count=1,
        identification_state=IdentificationState.IDENTIFIED,
        review_state=ReviewState.REQUIRED,
        confidence_score=0.99,
        album="Billboard Pop Memories 1950-54",
        album_artist="Various Artists",
        artist=_STARR,
        title=_WHEEL,
        duration_seconds=184.3,
        fingerprint_duration_seconds=184.3,
    )


def test_library_processing_researches_a_changed_proposal_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = _library_record(tmp_path)
    saved = _saved(
        "The Fabulous Favorites", "1964-06-01", status="proposed", title=_WHEEL, artist=_STARR
    )

    service = _library(monkeypatch, saved)
    assert service._research_is_settled(record) is False
    assert service._needs_deep_research(record) is True

    # Stamped by every rule that can change a pre-LP-era album (resolvers 22, 24 and 25).
    stamped = _saved(
        "The Fabulous Favorites",
        "1964-06-01",
        f"{_SAVED} {EARLIER_ALBUM_GUARDS_POLICY_MARKER}. {ALBUM_BEFORE_SINGLE_POLICY_MARKER}."
        f" {HITS_COLLECTION_POLICY_MARKER}.",
        status="proposed",
        title=_WHEEL,
        artist=_STARR,
    )
    settled = _library(monkeypatch, stamped)
    assert settled._research_is_settled(record) is True  # resolver 21 still settles it
    assert settled._needs_deep_research(record) is False


def test_a_copys_proposal_needs_the_earlier_album_stamp_to_be_reused() -> None:
    inventory = SimpleNamespace(
        path=Path("Nick Gilder - Hot Child in the City.mp3"),
        title=_HOT_CHILD,
        artist=_GILDER,
        album="Billboard Top Hits: 1978",
        album_artist="Various Artists",
    )

    def copy(summary: str) -> Any:
        return SimpleNamespace(
            provider="musicbrainz-deep-research",
            provider_recording_id="ng-single",
            provider_release_id="rock-america-1980",
            release_group_id="rock-america",
            title=_HOT_CHILD,
            artist=_GILDER,
            album="Rock America",
            confidence_score=0.99,
            recording_confidence_score=0.99,
            release_confidence_score=0.49,
            query_summary=summary,
            edition="US · Official",
            release_date="1980",
            original_release_date="1980",
            source_url=None,
            rank=1,
            retrieved_at=_NOW,
            genre=None,
            composer=None,
            producer=None,
            publisher=None,
        )

    old = copy(_SAVED)
    assert not research._retained_fingerprint_proposals(inventory, [old], scope="audio_cohort")
    # An earlier-album marker may come from an album the 0.7.25 guard discards, so the copy
    # also needs the album-before-single stamp (test_v0725_album_before_single.py).
    stamped = copy(
        f"{_SAVED.replace('.', f'; {EARLIER_ALBUM_SAME_SONG_MARKER}.', 1)} "
        f"{EARLIER_ALBUM_GUARDS_POLICY_MARKER}. {ALBUM_BEFORE_SINGLE_POLICY_MARKER}."
    )
    (kept,) = research._retained_fingerprint_proposals(inventory, [stamped], scope="audio_cohort")
    # The reused summary carries the marker and both stamps.
    assert EARLIER_ALBUM_SAME_SONG_MARKER in kept[2].query_summary
    assert EARLIER_ALBUM_GUARDS_POLICY_MARKER in kept[2].query_summary
    assert not _full_auto_candidate_has_canonical_original_release(kept[2], **_VA_CONTEXT)


# ---- the tracklist check itself -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("track_title", "mismatch"),
    [
        ("I've Got Your Number", True),
        (_HOT_CHILD, False),
        ("Hot Child In The City (Single Version)", False),
        ("Medley: Hot Child in the City / Rockaway", False),
        ("Hot Child", False),
    ],
)
def test_tracklist_title_check(track_title: str, mismatch: bool) -> None:
    editions = _rock_america(track_title)
    assert (
        research._tracklist_names_another_song(
            editions, "rock-america-1980", "ng-single", _HOT_CHILD
        )
        is mismatch
    )
    # A recording the release does not list is not judged.
    assert not research._tracklist_names_another_song(
        editions, "rock-america-1980", "unlisted", _HOT_CHILD
    )
