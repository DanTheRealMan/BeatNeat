"""v0.7.19 research and title guards from a review of 1,000 research proposals.

Each case reproduces a reviewed track from the saved research evidence, with fakes instead of
providers.
"""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from beatneat.application.deep_research_service import (
    DeepResearchService,
    TrackCue,
    _catalog_evidence_tier,
    _with_soundtrack_debut_markers,
)
from beatneat.application.proposal_quality import (
    filename_title_hint,
    research_title_in_doubt,
)
from beatneat.application.release_policy import (
    CATALOG_DATE_CONFLICT_MARKER,
    CATALOG_YEAR_CORROBORATED_MARKER,
    SOUNDTRACK_DEBUT_MARKER,
    album_dates_in_evidence,
    looks_like_soundtrack_title,
    most_precise_album_date,
    soundtrack_date_comes_first,
    soundtrack_source_predates_album,
)
from beatneat.automation.service import _full_auto_candidate_has_canonical_original_release
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.curation_rules import LEGACY_DATE_SOURCE_ORDER
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.musicbrainz import (
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_NOW = datetime(2026, 9, 29, tzinfo=UTC)

# ---- guard 1: an album change never keeps the replaced album's date ---------------------------


def _catalog(provider: str, album: str, date: str, *, title: str, artist: str):
    return WikidataOriginalAlbumMatch(
        f"{provider}-song", title, artist, f"{provider}-album", album, None, _NOW, False,
        release_date=date, provider_key=provider,
    )  # fmt: skip


def _tier(title: str, artist: str, album: str, date: str, catalogs, *, musicbrainz_dated=True):
    # 0.7.90 (ruling ak): these guards are the date rule of 0.7.8-0.7.89, the date-source order
    # "catalog_consensus" (MusicBrainz first is test_v0790a_curation_rules.py's).
    recording = MusicBrainzRecording("r1", title, artist, 180000, (), _NOW, False)
    return _catalog_evidence_tier(
        recording=recording,
        album=album,
        release_group_id="group-1",
        original_release_date=date,
        local_seconds=None,
        matches=tuple(
            _catalog(provider, album, value, title=title, artist=artist)
            for provider, value in catalogs
        ),
        musicbrainz_dated=musicbrainz_dated,
        date_sources=LEGACY_DATE_SOURCE_ORDER,
    )


def test_a_catalog_confirming_musicbrainzs_year_is_marked_despite_the_date_conflict() -> None:
    """#320 ZZ Top "Arrested for Driving While Blind": Tejas 1976-11-29 (MusicBrainz, Apple)
    against 1977 and 1977-01 elsewhere; nothing dates Tejas earlier."""

    tier = _tier(
        "Arrested for Driving While Blind",
        "ZZ Top",
        "Tejas",
        "1976-11-29",
        [("itunes", "1976-11-29"), ("wikidata", "1977-01"), ("discogs", "1977")],
    )
    assert CATALOG_DATE_CONFLICT_MARKER in tier.markers
    assert CATALOG_YEAR_CORROBORATED_MARKER in tier.markers
    assert tier.original_release_date == "1976-11-29"
    # The same catalogs cannot corroborate a date that came from a catalog itself.
    assert (
        CATALOG_YEAR_CORROBORATED_MARKER
        not in _tier(
            "Arrested for Driving While Blind",
            "ZZ Top",
            "Tejas",
            "1976-11-29",
            [("itunes", "1976-11-29"), ("wikidata", "1977-01"), ("discogs", "1977")],
            musicbrainz_dated=False,
        ).markers
    )


@pytest.mark.parametrize(
    ("title", "artist", "album", "date", "catalogs"),
    [
        # #634 Drowning Pool "Shame": Full Circle 2007-07-24 against a 2008-05-13 catalog date.
        ("Shame", "Drowning Pool", "Full Circle", "2007-07-24", [("itunes", "2008-05-13")]),
        # #828 Transister "Flow": 1997-10-21 against a 1998 catalog year.
        ("Flow", "Transister", "Transister", "1997-10-21", [("discogs", "1998")]),
        # #994 Robben Ford: 1988 confirmed twice, but a catalog dates the album 1987-09-22.
        (
            "Born Under a Bad Sign",
            "Robben Ford",
            "Talk to Your Daughter",
            "1988",
            [("wikidata", "1988"), ("discogs", "1988"), ("itunes", "1987-09-22")],
        ),
    ],
)
def test_a_disputed_year_is_not_corroborated(title, artist, album, date, catalogs) -> None:
    tier = _tier(title, artist, album, date, catalogs)
    assert CATALOG_DATE_CONFLICT_MARKER in tier.markers
    assert CATALOG_YEAR_CORROBORATED_MARKER not in tier.markers


# ---- guard 2: research titles that damage the file's own title ---------------------------------

_BAD_TITLES = [
    # (index, current title, research title, album, file path)
    (518, "Kick Out The Jams", "Kick Out the Jams (MC5 Cover clean)", "Powertrip",
     r"Soundtracks\Varsity Blues\10 Kick Out the Jams.mp3"),
    (212, "Then Came You", "Then Came You (Quad)", "New and Improved",
     r"Various Artist\Pure Disco, Vol. 3\17 Then Came You.mp3"),
    (778, "Love In This Club", "Love in This Club (remix)", "Here I Stand",
     r"Assorted\Usher ft. Young Jeezy - Make Love In This Club-Copy(1).mp3"),
    (915, "Inner City Blues (Make Me Wanna Holler)",
     "Inner City Blues (Make Me Wanna Holler) (Detroit mix)", "What\u2019s Going On",
     r"_Blues\Marvin Gaye - Inner City Blues (Make Me Wanna Holler).mp3"),
    (141, "Living In America", "Living in America (single version)", "Gravity",
     r"Various Artist\Night Magic - Rock\Living in America.mp3"),
    (281, "Do You Know?", "Do You Know?/The Pink Pong Son", "Insomniac",
     r"Assorted\Enrique Iglesias - Do You Know ( Ping Pong Song )-Copy(1).mp3"),
    (282, "Do You Know?", "Do You Know?/The Pink Pong Son", "Insomniac",
     r"Assorted\Enrique Iglesias - Do You Know ( Ping Pong Song ).mp3"),
    (47, "The \u2032\u2032In\u2032\u2032 Crowd", "The in Crowd", "The In Crowd",
     r"Billboard Top 100 of 1965\018 - Ramsey Lewis Trio - The In Crowd.mp3"),
    (999, "Just My Imagination (Running Away with Me)", "Just My Imagination",
     "Sky's The Limit", r"500 Greatest Songs\389 - The Temptations - Just My Imagination.mp3"),
    (758, "When I See U", "When I See You", "Fantasia", r"Assorted\Fantasia - When I See U.mp3"),
    (329, "Mickey And Minnie On A Moonlit Night", "Mickey and Minnie in a Moonlit Night",
     "Mickey's Rock Around The Mouse",
     r"Disney\Rock Around the Mouse\02 Micky and Minnie on a Moonlit Night.mp3"),
]  # fmt: skip

_GOOD_TITLES = [
    (10, "Break Up To Make Up", "Break Up to Make Up", "Round 2",
     r"Billboard Top 100 of 1973\088 - Stylistics - Break Up To Make Up.mp3"),
    (264, "Mas Tequila", "M\u00e1s Tequila", "Red Voodoo",
     r"Unknown Album\12 - Mas Tequila.mp3"),
    (181, "Don't Know Why", "Don\u2019t Know Why", "Come Away With Me",
     r"Norah Jones - Dont Know Why.mp3"),
    (457, "Together Again (1998)", "Together Again", "The Velvet Rope",
     r"Billboard Top 100 of 1998\1998-006-Janet_Jackson-Together_Again.mp3"),
    (818, "It\u2019s Goin\u2019 Down (Explicit Version)", "It\u2019s Goin\u2019 Down",
     "New Joc City", r"Billboard Top 100 of 2006\Yung Joc - It's Goin' Down.mp3"),
    (455, "Alright (LP Version)", "Alright", "Rhythm Nation 1814",
     r"Janet Jackson - Alright.mp3"),
    (931, "Tattoo (Main Version)", "Tattoo", "Jordin Sparks", r"Jordin Sparks - Tattoo.mp3"),
    (123, "Freedome At 21", "Freedom at 21", "Blunderbuss",
     r"_Rock & Roll\Jack White - Freedom At 21-Copy(1).mp3"),
    (341, "Everything That 'Cha Do", "Everything That \u2019cha Do (Will Come Back to You)",
     "The Wetter The Better",
     r"_Rock & Roll\Wet Willie - Everything That 'Cha Do (Will Come Back To You).mp3"),
    (267, "What\u2019s This? (Tim Burton\u2019s The Nightmare Before Christmas, 1993)",
     "What\u2019s This?", "The Nightmare Before Christmas",
     r"Nightmare\What's This- [Tim Burton's The Nightmare Before Christmas].mp3"),
    (508, "Love Sneakin' Up", "Love Sneakin\u2019 Up on You", "Longing in Their Hearts",
     r"Bonnie Raitt - Love Sneakin' Up.mp3"),
    (949, "Peace On Earth \u2044 Little Drummer Boy", "Peace on Earth / Little Drummer Boy",
     "Bing Crosby's Merrie Olde Christmas", r"Christmas\05 Peace On Earth.mp3"),
    (0, "Semi-Charred Life", "Semi-Charmed Life", "Third Eye Blind", r"Track 05.mp3"),
]  # fmt: skip


@pytest.mark.parametrize(("index", "current", "proposed", "album", "path"), _BAD_TITLES)
def test_damaging_research_titles_are_in_doubt(index, current, proposed, album, path) -> None:
    assert research_title_in_doubt(
        current, proposed, album, filename_title=filename_title_hint(Path(path))
    ), index


@pytest.mark.parametrize(("index", "current", "proposed", "album", "path"), _GOOD_TITLES)
def test_title_corrections_are_still_written(index, current, proposed, album, path) -> None:
    assert not research_title_in_doubt(
        current, proposed, album, filename_title=filename_title_hint(Path(path))
    ), index


def test_the_filename_decides_a_replaced_word() -> None:
    # Tags and filename agree on the original spelling: kept (#758) ...
    assert research_title_in_doubt(
        "Freedome At 21", "Freedom at 21", None, filename_title="Freedome At 21"
    )
    # ... the filename spells the research title: a correction (#123).
    assert not research_title_in_doubt(
        "Freedome At 21", "Freedom at 21", None, filename_title="Freedom At 21"
    )
    # An unrelated filename is no witness: a close spelling fix stands on its own.
    assert not research_title_in_doubt(
        "Freedome At 21", "Freedom at 21", None, filename_title="Track 05"
    )
    # Without a witness a different word is kept.
    assert research_title_in_doubt("When I See U", "When I See You", None)


@pytest.mark.parametrize(
    ("name", "title"),
    [
        ("Jack White - Freedom At 21-Copy(1).mp3", "Freedom At 21"),
        ("10 Kick Out the Jams.mp3", "Kick Out the Jams"),
        ("12 - Mas Tequila.mp3", "Mas Tequila"),
        ("Yung Joc - It's Goin' Down (Explicit Version).mp3", "It's Goin' Down (Explicit Version)"),
        ("Artist - Album - Song.mp3", None),
    ],
)
def test_filename_title_hint(name: str, title: str | None) -> None:
    assert filename_title_hint(Path(name)) == title


# ---- guard 3: a song first released on a soundtrack keeps it ------------------------------------


def test_soundtrack_dates_compare_at_shared_precision_and_ties_go_to_the_soundtrack() -> None:
    assert soundtrack_date_comes_first("2000-01-04", "2000-09-26")
    assert soundtrack_date_comes_first("1980-06", "1980")  # cannot be ordered: a tie
    assert not soundtrack_date_comes_first("1980-06", "1980", ties=False)
    assert not soundtrack_date_comes_first("1996-10-29", "1996-10-14")  # #402 album first
    assert not soundtrack_date_comes_first("2004", None)
    assert most_precise_album_date(("2000", "2000-09-26", "2001-02")) == "2000-09-26"
    assert most_precise_album_date(("1997", "1997-01-01")) == "1997"  # catalog placeholder
    assert album_dates_in_evidence(
        (
            "Release x date unknown; release-group first release 2000-09-26. Exact ...",
            "... The album's sourced original release date is 1997-01-01. The relationship ...",
        )
    ) == ("2000-09-26", "1997")


@pytest.mark.parametrize(
    ("title", "soundtrack"),
    [
        ("Any Given Sunday\u2236 Music From The Motion Picture", True),
        ("Saw IV\u2236 Music From And Inspired By Saw IV", True),
        ("Hannah Montana\u2236 The Movie", True),
        ("Waiting To Exhale: Original Soundtrack Album", True),
        ("Music from Big Pink", False),
        ("Country Love Songs", False),
    ],
)
def test_soundtrack_titles(title: str, soundtrack: bool) -> None:
    assert looks_like_soundtrack_title(title) is soundtrack


def _candidate(**values):
    base = {
        "album": "Let\u2019s Get Ready",
        "provider": "musicbrainz-deep-research",
        "provider_recording_id": "b4243049",
        "provider_release_id": "c6044839",
        "release_group_id": "2fb3b471",
        "confidence_score": 0.99,
        "recording_confidence_score": 0.99,
        "release_confidence_score": 0.48,
        "release_date": None,
        "original_release_date": "2000-09-26",
        "edition": "Official",
        "query_summary": (
            "Deep Research used current tags (original-album verification v18), canonical "
            "primary Album release context; exact original-era catalog album version verified "
            "v1. Human review remains required. precision-guards policy v1."
        ),
    }
    return type("Candidate", (), {**base, **values})()


def test_the_files_own_earlier_soundtrack_is_never_strong() -> None:
    """#779 Mystikal "Jump": Any Given Sunday (2000-01-04) before Let's Get Ready (2000-09-26)."""

    context = {
        "current_album": "Any Given Sunday\u2236 Music From The Motion Picture",
        "current_album_artist": "Various Artists",
        "current_date": "2000-01-04",
    }
    assert not _full_auto_candidate_has_canonical_original_release(_candidate(), **context)
    # The written date reduced to "2000" cannot order them on its own; Full Auto's selection
    # reads the dossier's 2000-09-26 (tests/unit/automation/test_v0719_quality_guards.py).
    assert soundtrack_source_predates_album(
        source_album=context["current_album"],
        source_date="2000-01-04",
        album="Let\u2019s Get Ready",
        album_dates=("2000", "2000-09-26"),
    )
    # A soundtrack that reused an older album track changes nothing.
    assert _full_auto_candidate_has_canonical_original_release(
        _candidate(original_release_date="1999-11-09"), **context
    )


def _release(release_id: str, title: str, date: str | None, group_date: str, *types: str):
    return MusicBrainzRelease(
        release_id, title, date, "US", "Official", f"group-{release_id}", title, group_date,
        types, "Album", "Various Artists" if types else "Mystikal",
    )  # fmt: skip


def _inventory(path: Path, **values: object) -> InventoryRecord:
    base: dict[str, object] = {
        "path": path,
        "title": "Jump",
        "artist": "Mystikal",
        "album_artist": "Various Artists",
        "album": "Any Given Sunday\u2236 Music From The Motion Picture",
        "year": 2000,
        "date": "2000-01-04",
        "duration_seconds": 247.1,
        "fingerprint_duration_seconds": 247.1,
    }
    return cast(InventoryRecord, SimpleNamespace(**{**base, **values}))


def test_research_marks_a_proposal_that_follows_the_files_soundtrack(tmp_path: Path) -> None:
    """#779: the proposal's recording lists only Let's Get Ready; the tags name the soundtrack.
    The written date was reduced to "2000", the release group's first release is 2000-09-26."""

    recording = MusicBrainzRecording(
        "b4243049",
        "Jump",
        "Mystikal",
        247866,
        (_release("c6044839", "Let\u2019s Get Ready", None, "2000-09-26"),),
        _NOW,
        False,
    )
    hit = MusicBrainzSearchHit("b4243049", "Jump", "Mystikal", 247866, 1.0, _NOW, False)
    cue = TrackCue("Jump", "Mystikal", "current tags")
    proposal = CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id="b4243049",
        provider_release_id="c6044839",
        title="Jump",
        artist="Mystikal",
        album="Let\u2019s Get Ready",
        release_group_id="group-c6044839",
        release_date=None,
        original_release_date="2000",
        edition="Official",
        source_url="https://musicbrainz.org/recording/b4243049",
        confidence_score=0.99,
        rank=1,
        query_summary="Deep Research used current tags. Human review remains required.",
        retrieved_at=_NOW,
    )
    inventory = _inventory(tmp_path / "12 Jump.mp3")
    marked = _with_soundtrack_debut_markers(
        inventory, [(recording, cue, hit, 1.0)], (1, 0, proposal)
    )
    assert SOUNDTRACK_DEBUT_MARKER in marked[2].query_summary
    # A file from a later soundtrack that reused the album track is not marked.
    later = _inventory(tmp_path / "12 Jump.mp3", date="2001-03-06", year=2001)
    unmarked = _with_soundtrack_debut_markers(later, [(recording, cue, hit, 1.0)], (1, 0, proposal))
    assert SOUNDTRACK_DEBUT_MARKER not in unmarked[2].query_summary


def test_research_marks_a_soundtrack_debut_on_an_unopened_recording(tmp_path: Path) -> None:
    """#814/#815 Johnny Lee "Lookin' for Love" from the 1989 compilation Country Love Songs.

    Research opened only the album recording (Lookin' for Love, 1980) and stopped there; the
    Urban Cowboy soundtrack (1980) sits on another MusicBrainz recording of the song whose
    search result names it. The album's year-only date cannot show it came first.
    """

    path = tmp_path / "Johnny Lee - 02 Lookin' for Love.mp3"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=4096, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path, status="ok", error_message=None, title="Lookin' For Love",
            artist="Johnny Lee", album="Country Love Songs", album_artist="Various Artists",
            track_number=2, track_total=10, disc_number=None, disc_total=None, year=1989,
            date="1989", genre=None, artwork_count=1, duration_seconds=218.4, bitrate=192000,
            sample_rate=44100, channels=2,
        )  # fmt: skip
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=218.4,
            generated_at=_NOW,
        )
        session.commit()

    album_recording = "265c3653-cffc-4eff-8deb-7555ad559394"
    soundtrack_recording = "11111111-2222-4333-8444-555555555555"
    opened: list[str] = []

    class Provider:
        def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
            album_hit = MusicBrainzSearchHit(
                album_recording, "Lookin\u2019 for Love", "Johnny Lee", 218000, 1.0, _NOW,
                False, original_album_hint=True,
            )  # fmt: skip
            return (
                album_hit,
                replace(
                    album_hit,
                    recording_id=soundtrack_recording,
                    duration_ms=217000,
                    original_album_hint=False,
                    soundtrack_debut=("1980-06", "Urban Cowboy"),
                ),
            )

        def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
            opened.append(recording_id)
            return MusicBrainzRecording(
                album_recording,
                "Lookin\u2019 for Love",
                "Johnny Lee",
                217000,
                (
                    MusicBrainzRelease(
                        "6eb80802",
                        "Lookin\u2019 for Love",
                        "1980",
                        "US",
                        "Official",
                        "62a3e2d7",
                        "Lookin\u2019 for Love",
                        "1980",
                        (),
                        "Album",
                        "Johnny Lee",
                    ),
                ),
                _NOW,
                False,
            )

    DeepResearchService(session_factory=factory, musicbrainz=Provider(), now=lambda: _NOW).identify(
        path
    )

    assert opened == [album_recording]  # the soundtrack recording was never opened
    with factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=5)
    assert candidates and candidates[0].album == "Lookin\u2019 for Love"
    assert SOUNDTRACK_DEBUT_MARKER in candidates[0].query_summary
    assert not _full_auto_candidate_has_canonical_original_release(
        candidates[0],
        current_album="Country Love Songs",
        current_album_artist="Various Artists",
        current_date="1989",
    )


@pytest.mark.parametrize(
    ("source_album", "album"),
    [
        ("Purple Rain (Music From the Motion Picture)", "Purple Rain"),
        ("Set It Off: Music From The New Line Cinema Motion Picture", "Set It Off"),
    ],
)
def test_the_same_album_under_a_soundtrack_title_is_not_an_earlier_release(
    source_album: str, album: str
) -> None:
    assert not soundtrack_source_predates_album(
        source_album=source_album, source_date="1984", album=album, album_dates=("1984",)
    )
