"""v0.7.9 research: re-recordings, live sources, edit identity, album leads, VA originals."""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application.deep_research_service import (
    DeepResearchService,
    TrackCue,
    _is_bonus_edition_track,
    _soundtrack_before_single_candidates,
    _source_is_live,
    _with_edit_identity,
    _with_later_remake_markers,
    _with_live_source_marker,
)
from beatneat.application.proposal_quality import (
    credit_differs_only_in_style,
    credit_only_changes_accompaniment,
    research_title_in_doubt,
)
from beatneat.application.release_policy import (
    ALBUM_VERSION_LEAD_SOURCE,
    EDIT_IDENTITY_MARKER,
    LATER_REMAKE_MARKER,
    LIVE_SOURCE_MARKER,
    ORIGINAL_SINGLE_MARKER,
    SOUNDTRACK_BEFORE_SINGLE_MARKER,
    VA_ORIGINAL_MARKER,
    looks_like_live_album_title,
)
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.musicbrainz import (
    MusicBrainzEdition,
    MusicBrainzEditionTrack,
    MusicBrainzRecording,
    MusicBrainzRelease,
    MusicBrainzSearchHit,
)

_NOW = datetime(2026, 9, 27, tzinfo=UTC)
_ORIGINAL = "11111111-1111-4111-8111-111111111111"
_REMAKE = "22222222-2222-4222-8222-222222222222"


def _inventory(
    tmp_path: Path, artist: str, title: str, *, album: str | None = None, seconds: float = 140.0
):
    return SimpleNamespace(
        path=tmp_path / f"{artist} - {title}.mp3",
        artist=artist,
        title=title,
        album=album,
        album_artist=None,
        duration_seconds=seconds,
        fingerprint_duration_seconds=None,
        date=None,
        year=None,
    )


def _release(
    release_id: str,
    title: str,
    date: str,
    *types: str,
    primary: str = "Album",
    credit: str | None = None,
):
    return MusicBrainzRelease(
        release_id,
        title,
        date,
        "US",
        "Official",
        "group-" + release_id,
        title,
        date,
        types,
        primary,
        credit,
    )


def _recording(
    recording_id: str,
    *releases: MusicBrainzRelease,
    title: str = "Raunchy",
    artist: str = "Bill Justis",
    ms: int = 140000,
):
    return MusicBrainzRecording(recording_id, title, artist, ms, releases, _NOW, False)


def _proposal(
    recording_id: str,
    album: str,
    date: str,
    *,
    title: str = "Raunchy",
    artist: str = "Bill Justis",
    summary: str = "Research. Human review remains required.",
    confidence: float = 0.9,
    provider: str = "musicbrainz-deep-research",
) -> CandidateProposal:
    return CandidateProposal(
        provider=provider,
        provider_recording_id=recording_id,
        provider_release_id="release",
        title=title,
        artist=artist,
        album=album,
        release_group_id="group",
        release_date=date,
        original_release_date=date,
        edition=None,
        source_url=None,
        confidence_score=confidence,
        recording_confidence_score=confidence,
        rank=1,
        query_summary=summary,
        retrieved_at=_NOW,
    )


def _hit(recording: MusicBrainzRecording, score: float = 1.0) -> MusicBrainzSearchHit:
    return MusicBrainzSearchHit(
        recording.recording_id,
        recording.title,
        recording.artist_credit,
        recording.duration_ms,
        score,
        _NOW,
        False,
    )


# ---- Q3 re-recordings ----------------------------------------------------------------------


def test_rerecording_against_the_acts_first_release_is_marked_not_demoted() -> None:
    single = _recording(_ORIGINAL, _release("s", "Raunchy", "1957", primary="Single"))
    remake = _recording(_REMAKE, _release("a", "Raunchy & Other Great Instrumentals", "1969"))
    recordings = [
        (r, TrackCue("Raunchy", "Bill Justis", "tags"), _hit(r), 0.95) for r in (single, remake)
    ]
    item = (0.9, 1, _proposal(_REMAKE, "Raunchy & Other Great Instrumentals", "1969"))

    ((score, _rank, proposal),) = _with_later_remake_markers(
        [item], recordings=recordings, fingerprint_leads=frozenset({_ORIGINAL})
    )

    assert LATER_REMAKE_MARKER in proposal.query_summary
    assert score == 0.9  # marked for review, not demoted


@pytest.mark.parametrize("leads", [frozenset(), frozenset({_REMAKE})])
def test_a_later_album_the_fingerprint_confirms_is_not_a_rerecording(leads: frozenset[str]) -> None:
    single = _recording(_ORIGINAL, _release("s", "Raunchy", "1957", primary="Single"))
    album = _recording(_REMAKE, _release("a", "Raunchy & Other Great Instrumentals", "1969"))
    recordings = [
        (r, TrackCue("Raunchy", "Bill Justis", "tags"), _hit(r), 0.95) for r in (single, album)
    ]
    item = (0.9, 1, _proposal(_REMAKE, "Raunchy & Other Great Instrumentals", "1969"))

    assert _with_later_remake_markers([item], recordings=recordings, fingerprint_leads=leads) == [
        item
    ]


# ---- Q4 live sources -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "live"),
    [
        ("Woodstock 94", True),
        ("The Very Best Of MTV Unplugged", True),
        ("Dance Craze", True),
        ("Live at Example Hall", True),
        ("Frampton (Live)", True),
        ("Live Through This", False),
        ("Alive", False),
        ("Living in Oblivion: The 80's Greatest Hits", False),
        (None, False),
    ],
)
def test_live_album_titles(title: str | None, live: bool) -> None:
    assert looks_like_live_album_title(title) is live


def test_live_source_marks_a_studio_proposal(tmp_path: Path) -> None:
    by_title = _inventory(tmp_path, "Melissa Etheridge", "I'm the Only One", album="Woodstock 94")
    item = (
        0.9,
        1,
        _proposal(
            _ORIGINAL, "Yes I Am", "1993", title="I'm the Only One", artist="Melissa Etheridge"
        ),
    )

    assert LIVE_SOURCE_MARKER in _with_live_source_marker(by_title, [], item)[2].query_summary  # type: ignore[arg-type]

    typed = _inventory(tmp_path, "The Selecter", "Too Much Pressure", album="Concert Film")
    live_release = _release("c", "Concert Film", "1981", "Soundtrack", "Live")
    recordings = [(_recording(_ORIGINAL, live_release), TrackCue("x", "y", "tags"), None, 0.9)]
    assert _source_is_live(typed, recordings)  # type: ignore[arg-type]
    studio = _inventory(tmp_path, "The Selecter", "Too Much Pressure", album="Too Much Pressure")
    assert _with_live_source_marker(studio, recordings, item) == item  # type: ignore[arg-type]


# ---- Q5 later-edition bonus tracks -----------------------------------------------------------


def _edition(release_id: str, date: str, *titles: str) -> MusicBrainzEdition:
    tracks = tuple(
        MusicBrainzEditionTrack(1, len(titles), n, title, f"{n:08d}-0000-4000-8000-000000000000")
        for n, title in enumerate(titles, start=1)
    )
    return MusicBrainzEdition(release_id, date, "US", 1, tracks)


def test_a_song_that_joined_the_album_on_a_later_edition_is_a_bonus_track() -> None:
    songs = ("Nine Lives", "Falling in Love", "Hole in My Soul", "Taste of India")
    editions = (
        _edition("us", "1997-03-18", *songs),
        _edition("reissue", "1998-11", *songs, "I Don't Want to Miss a Thing"),
    )

    assert _is_bonus_edition_track(editions, None, "I Don't Want to Miss a Thing")
    assert not _is_bonus_edition_track(editions, None, "Falling in Love")
    assert not _is_bonus_edition_track(editions, None, "A Song on No Edition")


# ---- Q8 edit identity ----------------------------------------------------------------------


def test_an_edit_takes_its_identity_from_its_own_recording(tmp_path: Path) -> None:
    inventory = _inventory(tmp_path, "Gary Wright", "Dream Weaver", seconds=207.0)
    album_version = _recording(_ORIGINAL, title="Dream Weaver", artist="Gary Wright", ms=256000)
    edit = _recording(_REMAKE, title="Dream Weaver", artist="Gary Wright", ms=207000)
    proposable = [
        (album_version, None, None, 0.9, None, 0.70, ()),
        (edit, None, None, 0.9, None, 0.93, ()),
    ]
    item = (
        0.70,
        1,
        _proposal(
            _ORIGINAL,
            "The Dream Weaver",
            "1975",
            title="Dream Weaver",
            artist="Gary Wright",
            confidence=0.70,
        ),
    )

    ((_score, _rank, proposal),) = _with_edit_identity(inventory, [item], proposable)  # type: ignore[arg-type]

    assert proposal.recording_confidence_score == 0.93
    assert proposal.confidence_score == 0.70  # ranking unchanged
    assert EDIT_IDENTITY_MARKER in proposal.query_summary
    assert proposal.album == "The Dream Weaver"


# ---- Q7 soundtrack before single, album-version leads --------------------------------------


def test_a_soundtrack_released_before_the_single_ranks_above_it(tmp_path: Path) -> None:
    inventory = _inventory(tmp_path, "Patrick Swayze", "She's Like the Wind", seconds=233.0)
    recording = _recording(
        _ORIGINAL,
        _release("dd", "Dirty Dancing", "1987-08-17", "Soundtrack", credit="Various Artists"),
        _release(
            "single", "She's Like the Wind", "1987-12", primary="Single", credit="Patrick Swayze"
        ),
        title="She's Like the Wind",
        artist="Patrick Swayze",
        ms=233000,
    )
    recordings = [
        (
            recording,
            TrackCue("She's Like the Wind", "Patrick Swayze", "tags"),
            _hit(recording),
            0.97,
        )
    ]
    single = (
        0.8,
        1,
        _proposal(
            _ORIGINAL,
            "She's Like the Wind",
            "1987-12",
            title="She's Like the Wind",
            artist="Patrick Swayze",
            summary=f"Single; {ORIGINAL_SINGLE_MARKER}.",
        ),
    )

    ((score, _rank, proposal),) = _soundtrack_before_single_candidates(
        inventory,
        recordings,
        [single],
        album_matches=(),  # type: ignore[arg-type]
        featured_artist_policy="primary_only",
        featured_artist_join_style="feat.",
    )

    assert score > single[0]
    assert (proposal.album, proposal.album_artist) == ("Dirty Dancing", "Various Artists")
    assert SOUNDTRACK_BEFORE_SINGLE_MARKER in proposal.query_summary
    assert VA_ORIGINAL_MARKER in proposal.query_summary


def test_a_same_year_compilation_without_a_month_never_outranks_the_single(tmp_path: Path) -> None:
    inventory = _inventory(tmp_path, "Act", "Hit", seconds=200.0)
    recording = _recording(
        _ORIGINAL,
        _release("now", "Hits of 1985", "1985", "Compilation", credit="Various Artists"),
        title="Hit",
        artist="Act",
        ms=200000,
    )
    recordings = [(recording, TrackCue("Hit", "Act", "tags"), _hit(recording), 0.97)]
    single = (
        0.8,
        1,
        _proposal(
            _ORIGINAL,
            "Hit",
            "1985-03",
            title="Hit",
            artist="Act",
            summary=f"Single; {ORIGINAL_SINGLE_MARKER}.",
        ),
    )

    assert not _soundtrack_before_single_candidates(
        inventory,
        recordings,
        [single],
        album_matches=(),  # type: ignore[arg-type]
        featured_artist_policy="primary_only",
        featured_artist_join_style="feat.",
    )


class _AlbumLeadProvider:
    def __init__(self, album_recording: MusicBrainzRecording) -> None:
        self.album_recording = album_recording
        self.searches: list[dict[str, Any]] = []

    def search_recordings(self, **kwargs: Any) -> tuple[MusicBrainzSearchHit, ...]:
        self.searches.append(kwargs)
        return (_hit(self.album_recording),)

    def recording(self, recording_id: str, **_kwargs: Any) -> MusicBrainzRecording:
        assert recording_id == self.album_recording.recording_id
        return self.album_recording


def test_album_version_lead_opens_the_album_recording(tmp_path: Path) -> None:
    inventory = _inventory(tmp_path, "After The Fire", "Der Kommissar", seconds=248.0)
    single = _recording(
        _ORIGINAL,
        _release("s", "Der Kommissar", "1982", primary="Single"),
        title="Der Kommissar",
        artist="After The Fire",
        ms=248000,
    )
    album = _recording(
        _REMAKE,
        _release("atf", "ATF", "1982"),
        title="Der Kommissar",
        artist="After The Fire",
        ms=250000,
    )
    provider = _AlbumLeadProvider(album)
    service = DeepResearchService.__new__(DeepResearchService)
    service._musicbrainz = provider  # type: ignore[attr-defined]
    service._musicbrainz_call = lambda call, *args, **kwargs: call(*args, **kwargs)  # type: ignore[attr-defined]
    service._report_progress = lambda _message: None  # type: ignore[method-assign]
    recordings = [(single, TrackCue("Der Kommissar", "After The Fire", "tags"), _hit(single), 0.95)]

    added = service._add_album_version_leads(
        inventory=inventory, recordings=recordings, cancelled=lambda: False
    )  # type: ignore[arg-type]

    assert added == 1
    assert provider.searches[0]["release_primary_type"] == "album"
    assert recordings[-1][0] is album and recordings[-1][1].source == ALBUM_VERSION_LEAD_SOURCE
    # An album context already present needs no extra search.
    assert (
        service._add_album_version_leads(
            inventory=inventory, recordings=recordings, cancelled=lambda: False
        )
        == 0
    )  # type: ignore[arg-type]
    assert len(provider.searches) == 1


# ---- Q6 titles and credits -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "proposed", "doubt"),
    [
        ("Oh, Pretty Woman", "Oh Pretty Woman", True),
        ("Girls & Boys", "Girls and Boys", True),
        ("Macho Man", "Macho man", True),
        ("Take On Me", "Take on Me", False),
        ("You're The First, The Last", "You\u2019re The First,The Last", True),
        ("Honky Tonk Man", "Honky\u2010Tonk Man", True),
        ("Nowhere Girl", "Nowhere Girl (softmix)", True),
        ("Rhythm Is a Dancer", "Rhythm Is a Dancer (original 12″)", True),
        ("It's Raining Men", "It's Raining Men*", True),
        ("Black Magic", "Black Magic (2020)", True),
        ("Lets Get It Started", "Let\u2019s Get It Started", False),
        ("Mr Vain", "Mr. Vain", False),
        ("Ring Out Solstice Bells", "Ring Out, Solstice Bells", False),
        ("Head Sprung", "Headsprung", False),
    ],
)
def test_title_restyles(current: str, proposed: str, doubt: bool) -> None:
    assert research_title_in_doubt(current, proposed, None) is doubt


@pytest.mark.parametrize(
    ("current", "proposed"),
    [
        ("Booker T. & the MG's", "Booker T. & the M.G.s"),
        ("blink 182", "blink\u2010182"),
        ("P!nk", "Pink"),
        ("Stereo MCs", "Stereo MC\u2019s"),
        ("DJ Jazzy Jeff & The Fresh Prince", "D.J. Jazzy Jeff & the Fresh Prince"),
    ],
)
def test_credit_restyles_are_style_only(current: str, proposed: str) -> None:
    assert credit_differs_only_in_style(current, proposed)


@pytest.mark.parametrize(
    ("current", "proposed", "accompaniment"),
    [
        ("Louis Armstrong", "Louis Armstrong with Gordon Jenkins & His Orchestra", True),
        ("Bill Monroe", "Bill Monroe and the Bluegrass Boys", True),
        ("Arthur Fiedler & The Boston Pops", "Arthur Fiedler", True),
        ("Busta Rhymes feat. P. Diddy", "Busta Rhymes", False),
        ("Hall & Oates", "Daryl Hall & John Oates", False),
    ],
)
def test_accompaniment_credit_changes(current: str, proposed: str, accompaniment: bool) -> None:
    assert credit_only_changes_accompaniment(current, proposed) is accompaniment
