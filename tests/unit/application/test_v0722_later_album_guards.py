"""v0.7.22 later-album guards from a library cleanup.

Reviewers had to supply the album for tracks whose Deep Research reused ("retained") a much
later album of the song, and for Earth, Wind & Fire tracks written from a 2013 deluxe edition's
bonus disc. Every case is synthetic catalog data shaped like the reviewed track; no provider is
contacted.
"""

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
    later_album_guards_may_change,
    settled_deep_research_resolver_versions,
)
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.release_policy import (
    BONUS_EDITION_TRACK_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    EARLIER_ALBUM_GUARDS_POLICY_MARKER,
    LATER_ALBUM_BONUS_TRACK_MARKER,
    LATER_ALBUM_GUARDS_POLICY_MARKER,
    MATERIALLY_EARLIER_ORIGINAL_YEARS,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    RETAINED_ORIGINAL_DATE_MARKER,
    SINGLE_KEPT_OVER_LATER_ALBUM_MARKER,
    SINGLE_MUCH_LATER_ALBUM_MARKER,
    SOUNDTRACK_DEBUT_MARKER,
    VA_ORIGINAL_MARKER,
    AlbumChoicePolicy,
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

_NOW = datetime(2026, 9, 30, tzinfo=UTC)
_REUSED = "retained canonical primary"
# What a Deep Research proposal from before 0.7.22 carries (no later-album stamp).
_SAVED_SUMMARY = (
    f"Deep Research used the filename ({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary "
    f"Album release context. Human review remains required. {PRECISION_GUARDS_POLICY_MARKER}."
)
# 0.7.23: a copy's proposal is reused only from research that also ran the earlier-album guards.
_STAMPED_SUMMARY = (
    f"{_SAVED_SUMMARY} {LATER_ALBUM_GUARDS_POLICY_MARKER}. {EARLIER_ALBUM_GUARDS_POLICY_MARKER}."
)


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
    recording_id: str, title: str, artist: str, *releases: MusicBrainzRelease
) -> MusicBrainzRecording:
    return MusicBrainzRecording(recording_id, title, artist, 200_000, releases, _NOW, False)


class _Catalog:
    """MusicBrainz stand-in: every search returns every recording; nothing else is asked."""

    def __init__(self, *recordings: MusicBrainzRecording) -> None:
        self._recordings = {recording.recording_id: recording for recording in recordings}
        self.searches = 0

    def search_recordings(self, **_kwargs: object) -> tuple[MusicBrainzSearchHit, ...]:
        self.searches += 1
        return tuple(
            MusicBrainzSearchHit(
                item.recording_id,
                item.title,
                item.artist_credit,
                item.duration_ms,
                1.0,
                _NOW,
                False,
            )
            for item in self._recordings.values()
        )

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        return self._recordings[recording_id]


class _EditionCatalog(_Catalog):
    def __init__(
        self,
        *recordings: MusicBrainzRecording,
        editions: dict[str, tuple[MusicBrainzEdition, ...]],
    ) -> None:
        super().__init__(*recordings)
        self._editions = editions

    def release_group_editions(self, group_id: str, **_kwargs: object) -> tuple[Any, ...]:
        return self._editions.get(group_id, ())


def _database(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _seed(
    factory: SessionFactory,
    path: Path,
    *,
    title: str,
    artist: str,
    album: str,
    album_artist: str,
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
            duration_seconds=200.0, bitrate=192000, sample_rate=44100, channels=2,
        )  # fmt: skip
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=200.0,
            generated_at=_NOW,
        )
        session.commit()


def _saved(recording: MusicBrainzRecording, release: MusicBrainzRelease) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=recording.recording_id,
        provider_release_id=release.release_id,
        title=recording.title,
        artist=recording.artist_credit,
        album=release.title,
        release_group_id=release.release_group_id,
        release_date=release.date,
        original_release_date=release.release_group_first_release_date,
        edition="US · Official",
        source_url=f"https://musicbrainz.org/recording/{recording.recording_id}",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=0.49,
        rank=1,
        query_summary=_SAVED_SUMMARY,
        retrieved_at=_NOW,
    )


def _seed_history(
    factory: SessionFactory, path: Path, proposals: Sequence[CandidateProposal]
) -> None:
    """A completed resolver-20 run of this exact source with these proposals."""

    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="20-decoded-duration",
            scoring_policy_version="deep-v12-earliest_album-primary_only-feat",
            now=_NOW,
        )
        IdentificationReviewRepository(session).replace_candidates(
            path, tuple(proposals), identification_run_id=run.id
        )
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition="review_required",
            summary="Deep Research created candidates for review.",
            now=_NOW,
        )
        session.commit()


def _research(
    factory: SessionFactory,
    path: Path,
    catalog: _Catalog,
    policy: AlbumChoicePolicy | None = None,
) -> list[CandidateRecord]:
    DeepResearchService(
        session_factory=factory,
        musicbrainz=catalog,
        now=lambda: _NOW,
        album_choice_policy=policy or DEFAULT_ALBUM_CHOICE_POLICY,
    ).identify(path)
    with factory() as session:
        return IdentificationReviewRepository(session).list_current_candidates(path, limit=10)


# ---- finding 1: a reused album much later than the song's original ------------------------------

_AL_GREEN_SINGLE = _release(
    "toba-1971", "Tired of Being Alone", "1971", "Al Green", primary="Single"
)
_CASES = {
    # (title, artist, fresh recordings, reused (recording index, release), expected album, year)
    "Stevie Wonder": (
        "Send One Your Love",
        "Stevie Wonder",
        [
            _recording(
                "sw-1", "Send One Your Love", "Stevie Wonder",
                _release("jtsl", "Journey Through the Secret Life of Plants", "1979-10-30",
                         "Stevie Wonder"),
                _release("attl", "A Time to Love", "2005-10-18", "Stevie Wonder"),
            ),
        ],
        (0, 1),
        "Journey Through the Secret Life of Plants",
        "1979",
    ),
    "Arlo Guthrie": (
        "City of New Orleans",
        "Arlo Guthrie",
        [
            _recording(
                "ag-1", "City of New Orleans", "Arlo Guthrie",
                _release("hl", "Hobo's Lullaby", "1972", "Arlo Guthrie"),
                _release("aotw", "All Over the World", "1991", "Arlo Guthrie"),
            ),
        ],
        (0, 1),
        "Hobo's Lullaby",
        "1972",
    ),
    "Nine Days": (
        "Absolutely (Story of a Girl)",
        "Nine Days",
        [
            _recording(
                "nd-1", "Absolutely (Story of a Girl)", "Nine Days",
                _release("tmc", "The Madding Crowd", "2000-05-16", "Nine Days"),
            ),
            # The file's own recording: MusicBrainz files the 2016 collection's copy apart.
            _recording(
                "nd-2", "Absolutely (Story of a Girl)", "Nine Days",
                _release("snap", "Snapshots", "2016", "Nine Days"),
            ),
        ],
        (1, 0),
        "The Madding Crowd",
        "2000",
    ),
    "John Mellencamp": (
        "Ain't Even Done With the Night",
        "John Mellencamp",
        [
            _recording(
                "jm-1", "Ain't Even Done With the Night", "John Mellencamp",
                _release("nm", "Nothin' Matters and What If It Did", "1980", "John Mellencamp"),
                _release("otr", "On the Road With John Mellencamp", "2026", "John Mellencamp"),
            ),
        ],
        (0, 1),
        "Nothin' Matters and What If It Did",
        "1980",
    ),
    "Al Green": (
        "Tired of Being Alone",
        "Al Green",
        [
            _recording(
                "alg-1", "Tired of Being Alone", "Al Green",
                _AL_GREEN_SINGLE,
                _release("gnty", "Al Green Gets Next to You", "1971", "Al Green"),
                # A 2016 reissue MusicBrainz types as an album.
                _release("toba-2016", "Tired of Being Alone", "2016-12-01", "Al Green"),
            ),
        ],
        (0, 2),
        "Al Green Gets Next to You",
        "1971",
    ),
}  # fmt: skip


@pytest.mark.parametrize("case", list(_CASES))
def test_a_reused_album_much_later_than_the_songs_original_yields_to_fresh_research(
    tmp_path: Path, case: str
) -> None:
    title, artist, recordings, (recording_index, release_index), album, year = _CASES[case]
    reused_recording = recordings[recording_index]
    reused = _saved(reused_recording, reused_recording.releases[release_index])
    path = tmp_path / f"{artist} - {title}.mp3"
    factory = _database(tmp_path)
    # The file sits in a various-artists folder, so its own snapshot's research is reusable.
    _seed(factory, path, title=title, artist=artist, album="Hits", album_artist="Various Artists")
    _seed_history(factory, path, [reused])
    # The reused proposal would qualify under the 0.7.21 rules; only the new policy removes it.
    with factory() as session:
        inventory = InventoryRepository(session).get_by_path(path)
        saved = IdentificationReviewRepository(session).list_exact_source_snapshot_candidates(
            path, limit=10
        )
    assert inventory is not None
    assert research._retained_fingerprint_proposals(inventory, saved, scope="source_snapshot")

    candidates = _research(factory, path, _Catalog(*recordings))

    assert candidates[0].album == album
    assert (candidates[0].original_release_date or "")[:4] == year
    assert not any(_REUSED in candidate.query_summary for candidate in candidates)
    assert all(LATER_ALBUM_GUARDS_POLICY_MARKER in item.query_summary for item in candidates)


def test_a_genuine_reused_original_still_outranks_fresh_research(tmp_path: Path) -> None:
    title, artist = "Absolutely (Story of a Girl)", "Nine Days"
    recording = _recording(
        "nd-1", title, artist,
        _release("tmc", "The Madding Crowd", "2000-05-16", artist),
        _release("snap", "Snapshots", "2016", artist),
    )  # fmt: skip
    path = tmp_path / f"{artist} - {title}.mp3"
    factory = _database(tmp_path)
    _seed(factory, path, title=title, artist=artist, album="Hits", album_artist="Various Artists")
    _seed_history(factory, path, [_saved(recording, recording.releases[0])])

    candidates = _research(factory, path, _Catalog(recording))

    assert candidates[0].album == "The Madding Crowd"
    assert _REUSED in candidates[0].query_summary
    assert LATER_ALBUM_GUARDS_POLICY_MARKER in candidates[0].query_summary


def test_a_reused_album_that_collected_a_recent_single_is_kept(tmp_path: Path) -> None:
    """Three years after the single is not materially later (single/later-album policy)."""

    title, artist = "Night Train", "Test Act"
    recording = _recording(
        "tr-1", title, artist,
        _release("single", title, "1977", artist, primary="Single"),
        _release("lp", "Second Wind", "1980", artist),
    )  # fmt: skip
    path = tmp_path / f"{artist} - {title}.mp3"
    factory = _database(tmp_path)
    _seed(factory, path, title=title, artist=artist, album="Hits", album_artist="Various Artists")
    _seed_history(factory, path, [_saved(recording, recording.releases[1])])

    candidates = _research(factory, path, _Catalog(recording))

    assert candidates[0].album == "Second Wind"
    assert _REUSED in candidates[0].query_summary


def test_a_soundtrack_first_song_keeps_its_reused_artist_album(tmp_path: Path) -> None:
    """A various-artists soundtrack is not the act's album or single: the existing soundtrack
    policy (first artist album, marked as a soundtrack debut) still decides."""

    title, artist = "Lookin' for Love", "Johnny Lee"
    recording = _recording(
        "jl-1", title, artist,
        _release("uc", "Urban Cowboy", "1980-06", "Various Artists", "Soundtrack"),
        _release("lp", "Later Heartaches", "1990", artist),
    )  # fmt: skip
    path = tmp_path / f"{artist} - {title}.mp3"
    factory = _database(tmp_path)
    _seed(
        factory,
        path,
        title=title,
        artist=artist,
        album="Urban Cowboy: Original Motion Picture Soundtrack",
        album_artist="Various Artists",
    )
    _seed_history(factory, path, [_saved(recording, recording.releases[1])])

    candidates = _research(factory, path, _Catalog(recording))

    assert candidates[0].album == "Later Heartaches"
    assert _REUSED in candidates[0].query_summary
    assert SOUNDTRACK_DEBUT_MARKER in candidates[0].query_summary


def test_a_reused_later_edition_yields_even_to_a_recent_original(tmp_path: Path) -> None:
    """MusicBrainz now types the reused release Live: four years after the studio album."""

    title, artist = "Small Town Nights", "Test Act"
    recording = _recording(
        "st-1", title, artist,
        _release("lp", "Studio Record", "1980", artist),
        _release("tour", "Tour Souvenir", "1984", artist, "Live"),
    )  # fmt: skip
    path = tmp_path / f"{artist} - {title}.mp3"
    factory = _database(tmp_path)
    _seed(factory, path, title=title, artist=artist, album="Hits", album_artist="Various Artists")
    _seed_history(factory, path, [_saved(recording, recording.releases[1])])

    candidates = _research(factory, path, _Catalog(recording))

    assert candidates[0].album == "Studio Record"
    assert not any(_REUSED in candidate.query_summary for candidate in candidates)


def test_a_reused_reissue_date_becomes_the_albums_original_year(tmp_path: Path) -> None:
    """Carla Thomas "Gee Whiz": the reused album carried a 2007 reissue's date."""

    title, artist = "Gee Whiz", "Carla Thomas"
    recording = _recording(
        "ct-1", title, artist,
        _release("gw-1961", "Gee Whiz", "1961", artist),
        _release("gw-2007", "Gee Whiz", "2007", artist),
    )  # fmt: skip
    path = tmp_path / f"{artist} - {title}.mp3"
    factory = _database(tmp_path)
    _seed(factory, path, title=title, artist=artist, album="Hits", album_artist="Various Artists")
    _seed_history(factory, path, [_saved(recording, recording.releases[1])])

    candidates = _research(factory, path, _Catalog(recording))

    assert candidates[0].album == "Gee Whiz"
    assert candidates[0].original_release_date == "1961"
    assert _REUSED in candidates[0].query_summary
    assert RETAINED_ORIGINAL_DATE_MARKER in candidates[0].query_summary


def test_a_reused_album_decades_after_the_songs_single_is_researched_afresh(
    tmp_path: Path,
) -> None:
    """Without the 1961 album in MusicBrainz the single shows the song is 46 years older: the
    album is proposed by the single/later-album policy, held for Review, not reused (0.7.84:
    under ``album_choice_single_much_later_album=later_album``; ruling r keeps the single by
    default, ``test_a_single_decades_before_the_acts_album_stays_the_album``)."""

    title, artist = "Gee Whiz", "Carla Thomas"
    recording = _recording(
        "ct-1", title, artist,
        _release("gw-single", "Gee Whiz", "1961", artist, primary="Single"),
        _release("gw-2007", "Gee Whiz", "2007", artist),
    )  # fmt: skip
    path = tmp_path / f"{artist} - {title}.mp3"
    factory = _database(tmp_path)
    _seed(factory, path, title=title, artist=artist, album="Hits", album_artist="Various Artists")
    _seed_history(factory, path, [_saved(recording, recording.releases[1])])

    candidates = _research(
        factory,
        path,
        _Catalog(recording),
        AlbumChoicePolicy(single_much_later_album="later_album"),
    )

    assert candidates[0].album == "Gee Whiz"
    assert _REUSED not in candidates[0].query_summary
    assert SINGLE_MUCH_LATER_ALBUM_MARKER in candidates[0].query_summary


def test_a_single_decades_before_the_acts_album_stays_the_album(tmp_path: Path) -> None:
    """0.7.84 (ruling r): the 2007 album came 46 years after the 1961 single of the same
    recording, so the single stays the album; its title is the album's too (ruling n)."""

    title, artist = "Gee Whiz", "Carla Thomas"
    recording = _recording(
        "ct-1", title, artist,
        _release("gw-single", "Gee Whiz", "1961", artist, primary="Single"),
        _release("gw-2007", "Gee Whiz", "2007", artist),
    )  # fmt: skip
    path = tmp_path / f"{artist} - {title}.mp3"
    factory = _database(tmp_path)
    _seed(factory, path, title=title, artist=artist, album="Hits", album_artist="Various Artists")
    _seed_history(factory, path, [_saved(recording, recording.releases[1])])

    candidates = _research(factory, path, _Catalog(recording))

    assert candidates[0].album == "Gee Whiz (single)"
    assert candidates[0].original_release_date == "1961"
    assert SINGLE_KEPT_OVER_LATER_ALBUM_MARKER in candidates[0].query_summary
    assert all(candidate.album != "Gee Whiz" for candidate in candidates)


# ---- finding 1 on a copy of the audio (fingerprint cohort) --------------------------------------


def _cohort_candidate(album: str, date: str, *, rank: int, summary: str = _STAMPED_SUMMARY) -> Any:
    return SimpleNamespace(
        provider="musicbrainz-deep-research",
        provider_recording_id="nelly-1",
        provider_release_id=f"release-{album}",
        release_group_id=f"group-{album}",
        title="Ride Wit Me",
        artist="Nelly",
        album=album,
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_confidence_score=0.49,
        query_summary=summary,
        edition="US · Official",
        release_date=date,
        original_release_date=date,
        source_url="https://musicbrainz.org/recording/nelly-1",
        rank=rank,
        retrieved_at=_NOW,
        genre=None,
        composer=None,
        producer=None,
        publisher=None,
    )


def _nelly(album: str) -> Any:
    return SimpleNamespace(
        path=Path("Nelly - Ride Wit Me.mp3"),
        title="Ride Wit Me",
        artist="Nelly",
        album=album,
        album_artist="Nelly",
    )


def test_a_copys_later_album_is_not_reused_over_the_original_it_ranked_below() -> None:
    """Nelly "Ride Wit Me": the copy's research ranked Country Grammar (2000) first and the 2022
    compilation Still Hot In Herre second; a file tagged with the compilation reused it."""

    copy = [
        _cohort_candidate("Country Grammar", "2000-06-27", rank=1),
        _cohort_candidate("Still Hot In Herre", "2022", rank=2),
    ]

    assert not research._retained_fingerprint_proposals(
        _nelly("Still Hot In Herre"), copy, scope="audio_cohort"
    )
    kept = research._retained_fingerprint_proposals(
        _nelly("Country Grammar"), copy, scope="audio_cohort"
    )
    assert [item[2].album for item in kept] == ["Country Grammar"]
    assert LATER_ALBUM_GUARDS_POLICY_MARKER in kept[0][2].query_summary


def test_a_copys_soundtrack_original_does_not_disqualify_its_artist_album() -> None:
    copy = [
        _cohort_candidate(
            "Urban Cowboy", "1980", rank=1,
            summary=f"{ORIGINAL_ALBUM_VERIFICATION_MARKER}; {VA_ORIGINAL_MARKER}.",
        ),
        _cohort_candidate("Later Heartaches", "1990", rank=2),
    ]  # fmt: skip

    kept = research._retained_fingerprint_proposals(
        _nelly("Later Heartaches"), copy, scope="audio_cohort"
    )
    assert [item[2].album for item in kept] == ["Later Heartaches"]


def test_a_copys_research_from_before_the_guards_is_researched_afresh(tmp_path: Path) -> None:
    title, artist = "Ride Wit Me", "Nelly"
    recording = _recording(
        "nelly-1", title, artist,
        _release("cg", "Country Grammar", "2000-06-27", artist),
        _release("shih", "Still Hot In Herre", "2022", artist),
    )  # fmt: skip
    factory = _database(tmp_path)
    copy = tmp_path / "copy" / f"{artist} - {title}.mp3"
    path = tmp_path / f"{artist} - {title}.mp3"
    for item in (copy, path):
        _seed(factory, item, title=title, artist=artist, album="Still Hot In Herre",
              album_artist=artist)  # fmt: skip
    # 0.7.21 research of the copy: only the compilation, which a copy used to reuse unasked.
    _seed_history(factory, copy, [_saved(recording, recording.releases[1])])
    catalog = _Catalog(recording)

    candidates = _research(factory, path, catalog)

    assert catalog.searches  # the providers were asked
    assert candidates[0].album == "Country Grammar"


# ---- the policy itself --------------------------------------------------------------------------


def _original(year: int, kind: str = "album", title: str = "First LP", group: str = "g-first"):
    return research._SongOriginal(str(year), year, kind, title, group)  # type: ignore[arg-type]


def _proposal(album: str = "Later LP", date: str = "1990", group: str = "g-later"):
    return CandidateProposal(
        provider="musicbrainz-deep-research", provider_recording_id="r", provider_release_id="x",
        title="Song", artist="Act", album=album, release_group_id=group, release_date=date,
        original_release_date=date, edition=None, source_url=None, confidence_score=1.0, rank=1,
        query_summary="Reused. Human review remains required.", retrieved_at=_NOW,
    )  # fmt: skip


def test_materially_earlier_starts_at_eight_years() -> None:
    assert MATERIALLY_EARLIER_ORIGINAL_YEARS == 8
    policy = research._reused_under_original_album_policy
    assert policy(_proposal(), [_original(1983)], later_edition=False) is not None  # 7 years
    assert policy(_proposal(), [_original(1982)], later_edition=False) is None  # 8 years
    assert policy(_proposal(), [_original(1982, "single", "Song")], later_edition=False) is None
    assert policy(_proposal(), [_original(1989)], later_edition=True) is None  # a later edition
    assert policy(_proposal(), [_original(1990)], later_edition=True) is not None  # same year
    assert policy(_proposal(), [], later_edition=True) is not None


def test_the_same_album_dated_earlier_corrects_only_the_date() -> None:
    policy = research._reused_under_original_album_policy
    same_group = policy(_proposal(), [_original(1961, group="g-later")], later_edition=False)
    assert same_group is not None
    assert same_group.album == "Later LP" and same_group.original_release_date == "1961"
    assert RETAINED_ORIGINAL_DATE_MARKER in same_group.query_summary
    # The album's anniversary edition is the same album too.
    edition = policy(
        _proposal("Later LP (Anniversary Edition)"),
        [_original(1970, title="Later LP", group="g-other")],
        later_edition=True,
    )
    assert edition is not None and edition.original_release_date == "1970"


# ---- finding 2: a much later album's bonus disc -------------------------------------------------


def _edition(release_id: str, date: str, *discs: Sequence[tuple[str, str]]) -> MusicBrainzEdition:
    tracks = tuple(
        MusicBrainzEditionTrack(disc_index, len(disc), position, title, recording_id)
        for disc_index, disc in enumerate(discs, start=1)
        for position, (title, recording_id) in enumerate(disc, start=1)
    )
    return MusicBrainzEdition(release_id, date, "US", len(discs), tracks)


_NEW_SONGS = [(f"New Song {number}", f"new-{number}") for number in range(1, 12)]
_BOOGIE = ("Boogie Wonderland", "ewf-bw")
_EWF = "Earth, Wind & Fire"


def _ewf_proposal(album: str, group: str, date: str, *, rank: int) -> CandidateProposal:
    summary = (
        f"Deep Research used the filename ({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical "
        "primary Album release context; exact original-era catalog album version verified v1. "
        f"Human review remains required. {PRECISION_GUARDS_POLICY_MARKER}."
    )
    return CandidateProposal(
        provider="musicbrainz-deep-research", provider_recording_id="ewf-bw",
        provider_release_id=f"{group}-release", title="Boogie Wonderland", artist=_EWF,
        album=album, release_group_id=group, release_date=date, original_release_date=date,
        edition="US · Official", source_url=None, confidence_score=0.99,
        recording_confidence_score=0.99, release_confidence_score=0.49, rank=rank,
        query_summary=summary, retrieved_at=_NOW,
    )  # fmt: skip


_EWF_EDITIONS = {
    # The 2013 album's deluxe edition carries the 1979 hit on its second disc.
    "ntf": (_edition("ntf-release", "2013-09-10", _NEW_SONGS, [_BOOGIE, ("Shining Star", "ss")]),),
    "iam": (_edition("iam-release", "1979-06-01", [_BOOGIE, ("After the Love Has Gone", "a")]),),
}


def _positions(
    proposals: Sequence[CandidateProposal], first_releases: Sequence[tuple[str, str, int]]
) -> tuple[CandidateProposal, ...]:
    service = DeepResearchService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type,return-value]
        musicbrainz=_EditionCatalog(editions=_EWF_EDITIONS),
        now=lambda: _NOW,
    )
    return service._with_release_positions(tuple(proposals), song_first_releases=first_releases)


def test_a_bonus_disc_of_a_much_later_album_ranks_below_the_songs_album() -> None:
    later = _ewf_proposal("Now, Then & Forever", "ntf", "2013-09-10", rank=1)
    original = _ewf_proposal("I Am", "iam", "1979-06-01", rank=2)

    result = _positions([later, original], [("Boogie Wonderland", _EWF, 1979)])

    assert [item.album for item in result] == ["I Am", "Now, Then & Forever"]
    assert [item.rank for item in result] == [1, 2]
    assert LATER_ALBUM_BONUS_TRACK_MARKER in result[1].query_summary
    assert result[1].release_disc_number == 2 and result[1].release_disc_total == 2
    assert result[1].confidence_score == pytest.approx(0.64)
    assert result[1].recording_confidence_score == 0.99
    assert LATER_ALBUM_BONUS_TRACK_MARKER not in result[0].query_summary
    assert result[0].release_disc_number == 1


def test_without_an_earlier_album_the_bonus_disc_proposal_is_held_not_moved() -> None:
    later = _ewf_proposal("Now, Then & Forever", "ntf", "2013-09-10", rank=1)

    (result,) = _positions([later], [("Boogie Wonderland", _EWF, 1979)])

    assert LATER_ALBUM_BONUS_TRACK_MARKER in result.query_summary
    assert result.confidence_score == 0.99
    context = {
        "current_album": "Disco Fever",
        "current_album_artist": "Various Artists",
        "current_date": "2014",
    }
    unmarked = _positions([later], [])[0]
    assert LATER_ALBUM_BONUS_TRACK_MARKER not in unmarked.query_summary
    assert _full_auto_candidate_has_canonical_original_release(unmarked, **context)
    assert not _full_auto_candidate_has_canonical_original_release(result, **context)


def test_a_second_disc_of_the_songs_own_album_is_not_marked() -> None:
    """A double album that introduced the song (Songs in the Key of Life, disc 2)."""

    own = _ewf_proposal("Now, Then & Forever", "ntf", "2013-09-10", rank=1)

    (result,) = _positions([own], [("Boogie Wonderland", _EWF, 2013)])

    assert result.release_disc_number == 2
    assert LATER_ALBUM_BONUS_TRACK_MARKER not in result.query_summary


def test_research_marks_a_much_later_albums_bonus_disc(tmp_path: Path) -> None:
    """The recording's release list shows the 1979 single and a 1988 compilation but not I Am
    (MusicBrainz lists hundreds of its releases): research proposes the 2013 album and holds it."""

    recording = _recording(
        "ewf-bw", "Boogie Wonderland", _EWF,
        _release("bw-single", "Boogie Wonderland", "1979-04", _EWF, primary="Single"),
        _release("best-2", "The Best of Earth, Wind & Fire, Vol. 2", "1988", _EWF,
                 "Compilation"),
        _release("ntf-release", "Now, Then & Forever", "2013-09-10", _EWF, group="ntf"),
    )  # fmt: skip
    path = tmp_path / "Earth, Wind & Fire - Boogie Wonderland.mp3"
    factory = _database(tmp_path)
    _seed(
        factory,
        path,
        title="Boogie Wonderland",
        artist=_EWF,
        album="Disco Fever",
        album_artist="Various Artists",
    )

    candidates = _research(
        factory,
        path,
        _EditionCatalog(recording, editions={"ntf": _EWF_EDITIONS["ntf"]}),
        # 0.7.84: the 0.7.73 rule; ruling r would keep the 1979 single.
        AlbumChoicePolicy(single_much_later_album="later_album"),
    )

    assert candidates[0].album == "Now, Then & Forever"
    assert candidates[0].release_disc_number == 2
    assert LATER_ALBUM_BONUS_TRACK_MARKER in candidates[0].query_summary


def test_a_bonus_edition_track_decades_later_is_marked_too() -> None:
    standard = _edition("ntf-standard", "2013-09-10", _NEW_SONGS)
    deluxe = _edition("ntf-release", "2013-09-10", [*_NEW_SONGS, _BOOGIE])
    service = DeepResearchService(
        session_factory=lambda: nullcontext(object()),  # type: ignore[arg-type,return-value]
        musicbrainz=_EditionCatalog(editions={"ntf": (standard, deluxe)}),
        now=lambda: _NOW,
    )
    later = _ewf_proposal("Now, Then & Forever", "ntf", "2013-09-10", rank=1)

    (result,) = service._with_release_positions(
        (later,), song_first_releases=[("Boogie Wonderland", _EWF, 1979)]
    )

    assert BONUS_EDITION_TRACK_MARKER in result.query_summary
    assert LATER_ALBUM_BONUS_TRACK_MARKER in result.query_summary


# ---- targeted re-research (resolver 21) ---------------------------------------------------------


def _saved_record(summary: str, disc: int | None = None) -> Any:
    return SimpleNamespace(query_summary=summary, release_disc_number=disc)


def test_resolver_21_repeats_only_research_the_guards_can_change() -> None:
    # 0.7.23 bumped the resolver to 22, which keeps resolver-21 runs settled unless the
    # earlier-album guards can change them (test_v0723_later_album_same_song.py); 0.7.24 bumped
    # it to 23, which re-researches a bonus-track proposal (test_v0724_standard_edition_bonus.py);
    # 0.7.25 bumped it to 24 (test_v0725_album_before_single.py) and 0.7.26 to 25
    # (test_v0726_hits_collection.py).
    # 0.7.31 bumped it to 26 (test_v0731_same_year_albums.py).
    # 0.7.32 bumped it to 27 (test_v0732_official_first_release.py).
    # 0.7.33 bumped it to 28 (test_v0733_tagged_live_album.py).
    # 0.7.73 bumped it to 29 (test_v0773_album_choice_rules.py).
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    reused = _saved_record(f"Deep Research {_REUSED} Album release context from ...")
    disc_two = _saved_record(_SAVED_SUMMARY, disc=2)
    bonus = _saved_record(f"{_SAVED_SUMMARY}; {BONUS_EDITION_TRACK_MARKER}")
    plain = _saved_record(_SAVED_SUMMARY, disc=1)
    for changed in (reused, disc_two, bonus):
        assert later_album_guards_may_change(changed)
        assert settled_deep_research_resolver_versions(240.0, 239.2, [plain, changed]) == (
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
                "24-album-before-single",
                "23-standard-edition-bonus",
            )
            if changed is bonus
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
                "21-later-album-guards",
            )
        )
    assert not later_album_guards_may_change(plain)
    assert not later_album_guards_may_change(
        _saved_record(f"{reused.query_summary} {LATER_ALBUM_GUARDS_POLICY_MARKER}.", disc=2)
    )
    assert settled_deep_research_resolver_versions(240.0, 239.2, [plain]) == (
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

        def current_run_discogs_answers(self, _record_id: int) -> tuple[object, ...]:
            # 0.7.79: the run's stored Discogs catalog answers (none here).
            return ()

        def current_run_is_settled_research(
            self, _record_id: int, *, resolver_version: str, scoring_policy_version: str
        ) -> bool:
            return resolver_version == "20-decoded-duration"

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


def _library_record(tmp_path: Path, state: IdentificationState) -> Any:
    return SimpleNamespace(
        id=1,
        path=tmp_path / "Stevie Wonder - Send One Your Love.mp3",
        candidate_count=2,
        identification_state=state,
        review_state=ReviewState.REQUIRED,
        confidence_score=0.99,
        album="Hits",
        album_artist="Various Artists",
        artist="Stevie Wonder",
        title="Send One Your Love",
        duration_seconds=200.0,
        fingerprint_duration_seconds=200.0,
    )


def _library_candidate(summary: str) -> Any:
    return SimpleNamespace(
        status="proposed",
        provider="musicbrainz-deep-research",
        title="Send One Your Love",
        artist="Stevie Wonder",
        album="A Time to Love",
        confidence_score=0.99,
        recording_confidence_score=0.99,
        release_disc_number=None,
        query_summary=summary,
    )


@pytest.mark.parametrize("state", [IdentificationState.AMBIGUOUS, IdentificationState.IDENTIFIED])
def test_library_processing_researches_a_reused_proposal_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: IdentificationState
) -> None:
    reused = (
        f"Deep Research {_REUSED} Album release context from the exact current source snapshot "
        f"({ORIGINAL_ALBUM_VERIFICATION_MARKER}). Human review remains required. "
        "corroborating-catalog policy v1. performer-priority policy v1. "
        f"{PRECISION_GUARDS_POLICY_MARKER}."
    )
    record = _library_record(tmp_path, state)

    service = _library(monkeypatch, _library_candidate(reused))
    assert service._research_is_settled(record) is False
    assert service._needs_deep_research(record) is True

    stamped = _library(
        monkeypatch, _library_candidate(f"{reused} {LATER_ALBUM_GUARDS_POLICY_MARKER}.")
    )
    assert stamped._research_is_settled(record) is True  # resolver 20 still settles it
    assert stamped._needs_deep_research(record) is False

    manual = _library(
        monkeypatch, _library_candidate(reused), SimpleNamespace(origin="manual", decision="kept")
    )
    if state is IdentificationState.IDENTIFIED:
        assert manual._needs_deep_research(record) is False
