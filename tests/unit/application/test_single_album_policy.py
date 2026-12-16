"""User policy: singles no album carries take the single; later albums win."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from beatneat.application.deep_research_service import (
    _album_counts_after_single,
    _artist_similarity,
    _catalog_lists_song_on_album,
    _colloquial_title,
    _has_soundtrack_album,
    _primary_artist,
    _similarity,
    _single_policy_markers,
    _tag_album_cue,
    _titles_name_same_song,
    _without_alternate_title,
    research_cues,
)
from beatneat.application.release_policy import (
    ORIGINAL_SINGLE_MARKER,
    SINGLE_LATER_ALBUM_MARKER,
    SINGLE_MUCH_LATER_ALBUM_MARKER,
    earliest_original_single_year,
)
from beatneat.providers.musicbrainz import (
    MusicBrainzArtistIdentity,
    MusicBrainzRecording,
    MusicBrainzRelease,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_NOW = datetime(2026, 9, 25, tzinfo=UTC)


def _markers(**changes: object) -> str:
    arguments = {
        "is_single": False,
        "single_only": False,
        "album": "Album",
        "album_year": 1964,
        "single_year": 1961,
        "source_year": 1962,
    } | changes
    return _single_policy_markers(**arguments)  # type: ignore[arg-type]


def test_single_only_proposal_is_marked() -> None:
    assert _markers(is_single=True, single_only=True) == f"; {ORIGINAL_SINGLE_MARKER}"
    assert _markers(is_single=True, single_only=False) == ""


@pytest.mark.parametrize(
    ("album_year", "single_year", "source_year", "expected"),
    [
        (1964, 1961, 1962, (True, False)),  # single, compilation, then the album
        (1975, 1961, 1962, (True, True)),  # more than five years: needs catalog proof
        (1962, 1961, 1962, (False, False)),  # ordinary single-then-album
        (1964, 1961, None, (True, False)),  # unknown file date
        (1964, 1963, 1961, (False, False)),  # the single itself postdates the file
        (1964, None, 1962, (False, False)),  # no single anchors the chronology
    ],
)
def test_later_album_markers(album_year, single_year, source_year, expected) -> None:
    markers = _markers(album_year=album_year, single_year=single_year, source_year=source_year)
    assert (SINGLE_LATER_ALBUM_MARKER in markers, SINGLE_MUCH_LATER_ALBUM_MARKER in markers) == (
        expected
    )


@pytest.mark.parametrize(
    ("left", "right", "same"),
    [
        ("What's My Name?", "Who Am I? (What's My Name?)", True),
        ("Orinoco Flow (Sail Away)", "Orinoco Flow", True),
        ("Girls Just Wanna Have Fun", "Girls Just Want to Have Fun", True),
        ("Hard to Handle", "Handle With Care", False),
        ("Crazy (Live)", "Crazy Train", False),
    ],
)
def test_titles_name_same_song(left, right, same) -> None:
    assert _titles_name_same_song(left, right) is same


def test_colloquial_spelling_and_alternate_titles() -> None:
    assert _colloquial_title("Girls Just Wanna Have Fun") == "Girls Just Want to Have Fun"
    assert _colloquial_title("gonna fly now") == "going to fly now"
    assert _similarity("Rock 'n' Roll Suicide", "Rock and Roll Suicide") == 1.0
    assert _without_alternate_title("Mueve La Cadera (Move Your Body)") == "Mueve La Cadera"
    assert _without_alternate_title("(I Can't Help) Falling in Love") == (
        "(I Can't Help) Falling in Love"
    )


def test_primary_and_stylized_artists() -> None:
    assert _primary_artist("Santana Featuring Chad Kroeger") == "Santana"
    assert _primary_artist("Gladys Knight & The Pips") == "Gladys Knight & The Pips"
    assert _artist_similarity("P!nk", "Pink") == 1.0
    assert _artist_similarity("Ke$ha", "Kesha") == 1.0
    assert _artist_similarity("Wham!", "Wham") == 1.0


def test_research_cues_add_standard_spelling_alternate_title_and_primary_artist() -> None:
    inventory = SimpleNamespace(
        path=__import__("pathlib").Path("M:/Music/Compilation/05 Track.mp3"),
        title="Girls Just Wanna Have Fun (Extended)",
        artist="Cyndi Lauper feat. Nobody",
    )
    cues = research_cues(inventory)  # type: ignore[arg-type]
    pairs = {(cue.title, cue.artist) for cue in cues}
    assert ("Girls Just Want to Have Fun (Extended)", "Cyndi Lauper feat. Nobody") in pairs
    assert ("Girls Just Wanna Have Fun (Extended)", "Cyndi Lauper") in pairs
    assert len(cues) <= 8


def test_tag_album_cue_uses_primary_artist_and_base_title() -> None:
    inventory = SimpleNamespace(title="Orinoco Flow (Sail Away)", artist="Enya feat. X")
    cue = _tag_album_cue(inventory)  # type: ignore[arg-type]
    assert cue is not None and (cue.title, cue.artist) == ("Orinoco Flow", "Enya")
    assert _tag_album_cue(SimpleNamespace(title="Song", artist="Various Artists")) is None  # type: ignore[arg-type]


def _release(
    title: str,
    year: str,
    *,
    primary: str = "Album",
    secondary: tuple[str, ...] = (),
    artist: str = "Bing Crosby & Grace Kelly",
) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        release_id=f"00000000-0000-4000-8000-{abs(hash((title, year))) % 10**12:012d}",
        title=title,
        date=year,
        country="US",
        status="Official",
        release_group_id=f"10000000-0000-4000-8000-{abs(hash(title)) % 10**12:012d}",
        release_group_title=title,
        release_group_first_release_date=year,
        primary_type=primary,
        secondary_types=secondary,
        artist_credit=artist,
    )


def test_soundtrack_of_the_song_era_counts_as_an_album() -> None:
    single = _release("True Love / Well Did You Evah?", "1956", primary="Single")
    film = _release("High Society", "1956", secondary=("Soundtrack",))
    reuse = _release("Some Film", "2003", secondary=("Soundtrack",))
    comp = _release("Movie Hits", "1957", secondary=("Soundtrack", "Compilation"))
    assert _has_soundtrack_album((single, film), 1956)
    assert not _has_soundtrack_album((single, reuse), 1956)
    assert not _has_soundtrack_album((single, comp), 1956)
    assert earliest_original_single_year((single, film)) == 1956


def _match(album: str, date: str, **changes: object) -> WikidataOriginalAlbumMatch:
    values: dict[str, object] = {
        "song_entity_id": "itunes-track-1",
        "title": "Just Like a Pill",
        "artist": "Pink",
        "album_entity_id": "itunes-collection-2",
        "album": album,
        "musicbrainz_release_group_id": None,
        "retrieved_at": _NOW,
        "from_cache": False,
        "release_date": date,
        "provider_key": "itunes",
        "collection_verified": True,
    } | changes
    return WikidataOriginalAlbumMatch(**values)  # type: ignore[arg-type]


def test_catalog_album_blocks_single_only_but_not_decades_later_collections() -> None:
    recording = MusicBrainzRecording(
        "20000000-0000-4000-8000-000000000001",
        "Just Like a Pill (radio edit)",
        "P!nk",
        237000,
        (),
        _NOW,
        False,
        artist_identities=(MusicBrainzArtistIdentity("a", "P!nk", "P!nk"),),
    )
    assert _catalog_lists_song_on_album(recording, (_match("Missundaztood", "2001-11-20"),), 2002)
    assert not _catalog_lists_song_on_album(
        recording, (_match("Just Like a Pill - Single", "2002"),), 2002
    )
    assert not _catalog_lists_song_on_album(
        recording, (_match("Dino's Christmas", "2013-11-12"),), 1953
    )
    assert _album_counts_after_single(_match("Later Album", "1960"), 1956)
    assert not _album_counts_after_single(_match("Much Later", "1990"), 1956)


def test_reused_proposals_follow_todays_date_rules() -> None:
    from beatneat.application.deep_research_service import (
        _carried_tier_markers,
        _retier_retained_proposal,
    )
    from beatneat.application.release_policy import (
        CATALOG_DATE_CONFLICT_MARKER,
        DATE_PRECISION_REDUCED_MARKER,
    )
    from beatneat.domain.identification import CandidateProposal

    proposal = CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id="rec",
        provider_release_id="rel",
        title="New Sensation",
        artist="INXS",
        album="Kick",
        release_group_id="group",
        release_date="1987",
        original_release_date="1987-10-02",
        edition=None,
        source_url=None,
        confidence_score=1.0,
        rank=1,
        query_summary="Deep Research retained canonical context. Human review remains required.",
        retrieved_at=_NOW,
    )
    inventory = SimpleNamespace(duration_seconds=217.0, fingerprint_duration_seconds=None)
    score, rank, retiered = _retier_retained_proposal((1.4, -1, proposal), inventory, ())  # type: ignore[arg-type]
    assert (score, rank) == (1.4, -1)
    assert retiered.original_release_date == "1987"  # no catalog confirms the day
    assert DATE_PRECISION_REDUCED_MARKER in retiered.query_summary
    assert retiered.query_summary.endswith(". Human review remains required.")
    assert _carried_tier_markers(f"x; {CATALOG_DATE_CONFLICT_MARKER}; y") == (
        f"; {CATALOG_DATE_CONFLICT_MARKER}"
    )


def test_recording_released_in_album_era() -> None:
    from beatneat.application.deep_research_service import _recording_released_in_album_era

    single = _release("Orinoco Flow", "1988", primary="Single", artist="Enya")
    late = _release("Blues Legends", "1988", secondary=("Compilation",), artist="Various Artists")
    enya = MusicBrainzRecording("r1", "Orinoco Flow", "Enya", 226000, (single,), _NOW, False)
    fuller = MusicBrainzRecording(
        "r2", "San Francisco Bay Blues", "Jesse Fuller", 165000, (late,), _NOW, False
    )
    assert _recording_released_in_album_era(enya, 1988)
    assert not _recording_released_in_album_era(fuller, 1963)
    assert not _recording_released_in_album_era(enya, None)
