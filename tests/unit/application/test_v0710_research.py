"""v0.7.10 research: VA originals must provably come first; remix sources are marked."""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application.deep_research_service import (
    TrackCue,
    _source_is_remix,
    _va_original_candidates,
    _with_remix_source_marker,
)
from beatneat.application.release_policy import (
    REMIX_SOURCE_MARKER,
    SOUNDTRACK_STAGE_UNVERIFIED_MARKER,
    VARIOUS_ARTISTS,
    AlbumChoicePolicy,
    looks_like_remix_album_title,
)
from beatneat.automation.service import _full_auto_candidate_has_canonical_original_release
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.musicbrainz import MusicBrainzRecording, MusicBrainzRelease

_NOW = datetime(2026, 9, 27, tzinfo=UTC)


def _inventory(tmp_path: Path, artist: str, title: str, seconds: float = 240.0) -> Any:
    return SimpleNamespace(
        path=tmp_path / f"{artist} - {title}.mp3",
        artist=artist,
        title=title,
        album="Greatest Hits",
        album_artist=None,
        duration_seconds=seconds,
        fingerprint_duration_seconds=None,
        date="2004",
        year=None,
    )


def _release(
    release_id: str, title: str, date: str, *types: str, credit: str, primary: str = "Album"
) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        release_id=release_id,
        title=title,
        date=date,
        country="XE",
        status="Official",
        release_group_id="group-" + release_id,
        release_group_title=title,
        release_group_first_release_date=date,
        secondary_types=types,
        primary_type=primary,
        artist_credit=credit,
    )


def _recording(
    recording_id: str, title: str, artist: str, *releases: MusicBrainzRelease, score: float = 0.97
) -> tuple[Any, ...]:
    recording = MusicBrainzRecording(recording_id, title, artist, 240000, releases, _NOW, False)
    return (recording, TrackCue(title, artist, "current tags"), SimpleNamespace(), score)


def test_a_compilation_only_recording_does_not_hide_the_album_original(tmp_path: Path) -> None:
    inventory = _inventory(tmp_path, "Queen", "We Will Rock You")
    compilation_only = _recording(
        "rec-comp",
        "We Will Rock You",
        "Queen",
        _release(
            "villa", "Villa Wahnsinn, Volume 3", "1996", "Compilation", credit="Various Artists"
        ),
    )
    album = _recording(
        "rec-album",
        "We Will Rock You",
        "Queen",
        _release("notw", "News of the World", "1977-10-28", credit="Queen"),
        score=0.80,
    )

    assert _va_original_candidates(inventory, [compilation_only])  # alone it is proposed
    assert not _va_original_candidates(inventory, [compilation_only, album])


@pytest.mark.parametrize(
    ("va_date", "other_date", "kept"),
    [
        ("1983", "1983-02-28", False),  # year-only VA date: not provably first
        ("1983-06", "1983-02-28", False),
        ("1983-02-01", "1983-06-01", True),
        ("1983-02", "1983", True),  # the other release's month is unknown
        ("1983-02", "1983-02-20", True),  # same month: the VA release may be first
        ("1983-01-01", "1983-02-20", False),  # a Jan-1 store placeholder is year-only
    ],
)
def test_same_year_releases_compare_at_month_precision(
    tmp_path: Path, va_date: str, other_date: str, kept: bool
) -> None:
    inventory = _inventory(tmp_path, "U2", "New Year's Day")
    recording = _recording(
        "rec-single",
        "New Year's Day",
        "U2",
        _release("hits83", "The Hits of '83", va_date, "Compilation", credit="Various Artists"),
        _release("single", "New Year's Day", other_date, credit="U2", primary="Single"),
    )

    # 0.7.91 (ruling bj): this is the 0.7.10 rule, album_choice_unordered_single_compilation's
    # "compilation"; by default a single the VA date cannot order against counts first.
    rule = AlbumChoicePolicy(unordered_single_compilation="compilation")
    assert bool(_va_original_candidates(inventory, [recording], policy=rule)) is kept
    tied = va_date in {"1983-02"} and other_date in {"1983", "1983-02-20"}
    assert bool(_va_original_candidates(inventory, [recording])) is (kept and not tied)


def test_another_acts_or_another_songs_releases_do_not_count(tmp_path: Path) -> None:
    inventory = _inventory(tmp_path, "Kenny Loggins", "Danger Zone")
    soundtrack = _recording(
        "rec-topgun",
        "Danger Zone",
        "Kenny Loggins",
        _release("topgun", "Top Gun", "1986-05-13", "Soundtrack", credit="Various Artists"),
    )
    cover = _recording(
        "rec-cover",
        "Danger Zone",
        "Other Band",
        _release("cover", "Covers", "1980", credit="Other Band"),
    )
    other_song = _recording(
        "rec-footloose",
        "Footloose",
        "Kenny Loggins",
        _release("foot", "Footloose", "1984-01-01", "Soundtrack", credit="Various Artists"),
    )

    ((_score, _rank, proposal),) = _va_original_candidates(
        inventory, [soundtrack, cover, other_song]
    )
    assert proposal.album == "Top Gun"


def test_a_dated_soundtrack_outranks_a_year_only_compilation(tmp_path: Path) -> None:
    inventory = _inventory(tmp_path, "Blondie", "Call Me")
    recording = _recording(
        "rec-callme",
        "Call Me",
        "Blondie",
        _release("ktel", "Chart Explosion", "1980", "Compilation", credit="Various Artists"),
        _release("gigolo", "American Gigolo", "1980-02-01", "Soundtrack", credit="Giorgio Moroder"),
    )

    ((_score, _rank, proposal),) = _va_original_candidates(inventory, [recording])
    # 0.7.77 (ruling l): a film soundtrack credited to one composer takes that composer; nothing
    # in "American Gigolo" tells a film from a stage show, so Review confirms it.
    assert (proposal.album, proposal.album_artist) == ("American Gigolo", "Giorgio Moroder")
    assert SOUNDTRACK_STAGE_UNVERIFIED_MARKER in proposal.query_summary
    ((_score, _rank, proposal),) = _va_original_candidates(
        inventory,
        [recording],
        policy=AlbumChoicePolicy(film_composer_soundtrack_artist="various_artists"),
    )
    assert (proposal.album, proposal.album_artist) == ("American Gigolo", VARIOUS_ARTISTS)


def test_a_soundtrack_wins_a_same_date_tie(tmp_path: Path) -> None:
    inventory = _inventory(tmp_path, "John Travolta", "You're the One That I Want")
    recording = _recording(
        "rec-grease",
        "You're the One That I Want",
        "John Travolta",
        _release("highlife", "High Life", "1978", "Compilation", credit="Various Artists"),
        _release("grease", "Grease", "1978", "Soundtrack", credit="Various Artists"),
    )

    ((_score, _rank, proposal),) = _va_original_candidates(inventory, [recording])
    assert proposal.album == "Grease"


# ---- remix sources ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "remix"),
    [
        ("The Best of Thompson Twins: Greatest Mixes", True),
        ("You Can Dance", True),
        ("Remixed & Revisited", True),
        ('12" Mixes', True),
        ("The Extended Mixes", True),
        ("Dance Mix USA", True),
        ("Mixed Emotions", False),
        ("The Immaculate Collection", False),
        ("Dance", False),
        (None, False),
    ],
)
def test_remix_album_titles(title: str | None, remix: bool) -> None:
    assert looks_like_remix_album_title(title) is remix


def _album_proposal(recording_id: str) -> Any:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=recording_id,
        provider_release_id="into-the-gap",
        title="Hold Me Now",
        artist="Thompson Twins",
        album="Into the Gap",
        release_group_id="group-into-the-gap",
        release_date="1984-02-17",
        original_release_date="1984-02-17",
        edition=None,
        source_url=None,
        confidence_score=0.95,
        rank=1,
        query_summary="Research; precision-guards policy v1.",
        retrieved_at=_NOW,
    )


def test_a_longer_file_from_a_remix_album_is_marked(tmp_path: Path) -> None:
    album_recording = _recording(
        "rec-album",
        "Hold Me Now",
        "Thompson Twins",
        _release("into-the-gap", "Into the Gap", "1984-02-17", credit="Thompson Twins"),
    )
    item = (0.9, 1, _album_proposal("rec-album"))
    extended = _inventory(tmp_path, "Thompson Twins", "Hold Me Now", seconds=428.0)
    extended.album = "The Best of Thompson Twins: Greatest Mixes"

    marked = _with_remix_source_marker(extended, [album_recording], item)
    assert REMIX_SOURCE_MARKER in marked[2].query_summary

    edit = _inventory(tmp_path, "Thompson Twins", "Hold Me Now", seconds=200.0)
    edit.album = extended.album
    assert _with_remix_source_marker(edit, [album_recording], item) == item  # an edit

    studio = _inventory(tmp_path, "Thompson Twins", "Hold Me Now", seconds=428.0)
    studio.album = "Greatest Hits"
    assert _with_remix_source_marker(studio, [album_recording], item) == item


def test_musicbrainz_remix_type_marks_the_source(tmp_path: Path) -> None:
    remix_album = _release(
        "vital", "Vital Idol", "1985", "Compilation", "Remix", credit="Billy Idol"
    )
    recording = _recording("rec-mix", "Hot in the City", "Billy Idol", remix_album)
    inventory = _inventory(tmp_path, "Billy Idol", "Hot in the City", seconds=311.0)
    inventory.album = "Vital Idol"

    assert _source_is_remix(inventory, [recording])
    inventory.album = "Billy Idol"
    assert not _source_is_remix(inventory, [recording])


def test_remix_marker_keeps_a_proposal_out_of_automatic() -> None:
    candidate = SimpleNamespace(
        provider="musicbrainz-deep-research",
        provider_recording_id="rec-album",
        provider_release_id="into-the-gap",
        release_group_id="group-into-the-gap",
        album="Into the Gap",
        title="Hold Me Now",
        artist="Thompson Twins",
        edition=None,
        release_date="1984-02-17",
        original_release_date="1984-02-17",
        recording_confidence_score=0.99,
        release_confidence_score=0.99,
        confidence_score=0.99,
        query_summary=f"Research; {REMIX_SOURCE_MARKER}. precision-guards policy v1.",
        evidence=(),
    )

    assert not _full_auto_candidate_has_canonical_original_release(
        candidate,  # type: ignore[arg-type]
        current_album=None,
        current_album_artist=None,
        current_date=None,
    )
