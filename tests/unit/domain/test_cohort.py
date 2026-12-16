"""Read-only album cohort inference tests."""

from pathlib import Path

from beatneat.domain.cohort import CohortTrack, infer_album_cohorts


def test_album_cohort_infers_supported_totals_and_shared_metadata() -> None:
    tracks = (
        _track("01.mp3", track=1, track_total=3, genre="Rock"),
        _track("02.mp3", track=2, track_total=3, genre="Rock"),
        _track("03.mp3", track=3, track_total=None, genre=None),
        _track(
            "other.mp3",
            album="Other Album",
            track=1,
            track_total=1,
            genre="Jazz",
        ),
    )

    cohorts = infer_album_cohorts(tracks, minimum_members=2)

    assert len(cohorts) == 1
    cohort = cohorts[0]
    assert tuple(member.path.name for member in cohort.members) == (
        "01.mp3",
        "02.mp3",
        "03.mp3",
    )
    assert cohort.album_artist is not None
    assert cohort.album_artist.value == "The Band"
    assert cohort.track_total is not None
    assert cohort.track_total.value == 3
    assert cohort.track_total.support == 2
    assert cohort.track_total.observations == 3
    assert cohort.disc_total is not None
    assert cohort.disc_total.value == 1
    assert cohort.date is not None
    assert cohort.date.value == "2001"
    assert cohort.genre is not None
    assert cohort.genre.value == "Rock"
    assert cohort.issues == ()


def test_album_cohort_derives_missing_totals_only_from_complete_unique_sequences() -> None:
    tracks = (
        _track("01.mp3", track=1, track_total=None, genre="Rock"),
        _track("02.mp3", track=2, track_total=None, genre="Rock"),
        _track("03.mp3", track=3, track_total=None, genre="Rock"),
    )
    tracks = tuple(
        CohortTrack(
            path=track.path,
            album_artist=track.album_artist,
            album=track.album,
            artist=track.artist,
            track_number=track.track_number,
            track_total=None,
            disc_number=1,
            disc_total=None,
            date=track.date,
            genre=track.genre,
        )
        for track in tracks
    )

    cohort = infer_album_cohorts(tracks)[0]

    assert cohort.track_total is not None
    assert cohort.track_total.value == 3
    assert cohort.track_total.method == "contiguous_sequence"
    assert cohort.disc_total is not None
    assert cohort.disc_total.value == 1
    assert cohort.disc_total.method == "observed_disc_range"


def test_album_cohort_reports_duplicate_conflicting_and_out_of_range_positions() -> None:
    first = _track("01-a.mp3", track=1, track_total=3, genre="Rock")
    duplicate = _track("01-b.mp3", track=1, track_total=4, genre="Rock")
    out_of_range = _track("04.mp3", track=4, track_total=3, genre="Rock")

    cohort = infer_album_cohorts((first, duplicate, out_of_range))[0]

    assert {issue.code for issue in cohort.issues} == {
        "conflicting_track_total",
        "duplicate_position",
        "track_out_of_range",
    }
    assert cohort.track_total is not None
    assert cohort.track_total.value == 3
    assert cohort.track_total.confidence == 2 / 3


def _track(
    filename: str,
    *,
    album: str = "Test Album",
    track: int,
    track_total: int | None,
    genre: str | None,
) -> CohortTrack:
    return CohortTrack(
        path=Path("C:/Music/The Band") / album / filename,
        album_artist="The Band",
        album=album,
        artist="The Band",
        track_number=track,
        track_total=track_total,
        disc_number=1,
        disc_total=1,
        date="2001",
        genre=genre,
    )
