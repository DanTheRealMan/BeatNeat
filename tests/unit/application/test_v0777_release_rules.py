"""0.7.77: rules (j)-(o) and research fixes from a review.

Each ruling and fix is the default of a setting (docs/album-choice-rules.md). The fixtures are
synthetic MusicBrainz data shaped like the reviewed rows: Paul Simon "Slip Slidin' Away" (a single
two months before "Greatest Hits, Etc."), Nat King Cole's 1961 "The Christmas Song" (a new
recording first released on "The Nat King Cole Story"), James and the Giant Peach, Kuch Kuch Hota
Hai, Les Miserables, Aladdin and The Bodyguard (soundtrack credits), Eminem Presents: The Re-Up, the
Green Day "Warning" single, The Honeydrippers "Sea of Love" before "Volume One", Pat Boone's 1957
EP, Paul Simon's demo on a 2004 remaster, and Seven Mary Three "Shelf Life" (another act's song).
No provider is contacted.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.temporary_inventory import temporary_inventory

from beatneat.application.deep_research_service import (
    DEEP_RESEARCH_RESOLVER_VERSION,
    DeepResearchService,
    TrackCue,
    _collection_new_recording_candidates,
    _compilation_artist_owner,
    _later_act_ep,
    _song_has_album_elsewhere,
    _soundtrack_album_artist,
    _va_original_candidates,
    _with_artist_soundtracks,
    _with_collection_new_recording,
    _with_flagged_releases_ranked,
    _with_other_act_recordings,
    _with_single_title_clash,
    curation_rules_may_change,
    deep_research_scoring_policy_version,
    release_rules_may_change,
    settled_deep_research_resolver_versions,
)
from beatneat.application.provider_runtime import album_choice_policy
from beatneat.application.release_policy import (
    ACCURACY_ENGINE_POLICY_MARKER,
    ALBUM_CHOICE_RESEARCH_FIELDS,
    ARTIST_CREDITED_COMPILATION_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    COLLECTION_NEW_RECORDING_MARKER,
    DEFAULT_ALBUM_CHOICE_POLICY,
    EP_LATER_ALBUM_MARKER,
    FILM_COMPOSER_SOUNDTRACK_MARKER,
    FLAGGED_RELEASE_ALTERNATIVE_MARKER,
    HITS_COLLECTION_DEBUT_MARKER,
    HITS_COLLECTION_MARKER,
    LATER_REMAKE_MARKER,
    ONLY_LATER_ALBUMS_MARKER,
    ORIGINAL_SINGLE_MARKER,
    OTHER_ACT_RECORDING_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    SINGLE_BEFORE_HITS_COLLECTION_MARKER,
    SINGLE_TITLE_CLASH_MARKER,
    SOUNDTRACK_CREDIT_UNVERIFIED_MARKER,
    SOUNDTRACK_STAGE_UNVERIFIED_MARKER,
    STAGE_CAST_ALBUM_MARKER,
    VA_ORIGINAL_MARKER,
    VARIOUS_ARTISTS,
    AlbumChoicePolicy,
    credit_name_count,
    soundtrack_release_credit,
    soundtrack_stage_kind,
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

_NOW = datetime(2026, 10, 19, tzinfo=UTC)
_counter = [0]


def _release(
    title: str,
    date: str | None,
    *secondary: str,
    primary: str = "Album",
    credit: str,
    group: str | None = None,
    names: tuple[str, ...] | None = None,
    group_date: str | None = None,
    group_title: str | None = None,
    status: str = "Official",
) -> MusicBrainzRelease:
    _counter[0] += 1
    return MusicBrainzRelease(
        f"00000000-0000-4000-8777-{_counter[0]:012d}",
        title,
        date,
        "US",
        status,
        group or f"group-{title}",
        group_title or title,
        group_date or date,
        secondary,
        primary,
        credit,
        artist_credit_names=names,
    )


def _recording(
    number: int,
    title: str,
    artist: str,
    *releases: MusicBrainzRelease,
    names: tuple[str, ...] | None = None,
) -> MusicBrainzRecording:
    return MusicBrainzRecording(
        f"11111111-0000-4000-8777-{number:012d}",
        title,
        artist,
        240_000,
        releases,
        _NOW,
        False,
        artist_identities=tuple(
            MusicBrainzArtistIdentity(f"22222222-0000-4000-8{index:03d}-{number:012d}", n, n, n)
            for index, n in enumerate(names or (artist,))
        ),
    )


def _opened(recording: MusicBrainzRecording, score: float = 0.97) -> tuple[Any, ...]:
    return (
        recording,
        TrackCue(recording.title, recording.artist_credit, "current tags"),
        SimpleNamespace(),
        score,
    )


def _inventory(
    artist: str,
    title: str,
    *,
    album: str = "Greatest Hits",
    album_artist: str | None = None,
    folder: str = "Music",
    name: str | None = None,
    date: str | None = "2004",
) -> Any:
    return SimpleNamespace(
        path=Path("C:/Library") / folder / (name or f"{artist} - {title}.mp3"),
        artist=artist,
        title=title,
        album=album,
        album_artist=album_artist,
        duration_seconds=240.0,
        fingerprint_duration_seconds=None,
        date=date,
        year=None,
    )


class _Catalog:
    """MusicBrainz stand-in: search returns every recording; nothing else is known."""

    def __init__(self, *recordings: MusicBrainzRecording) -> None:
        self.recordings = {item.recording_id: item for item in recordings}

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
            for item in self.recordings.values()
        )

    def recording(self, recording_id: str, **_kwargs: object) -> MusicBrainzRecording:
        return self.recordings[recording_id]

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
    title: str,
    artist: str,
    album: str,
    album_artist: str | None = "Various Artists",
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
) -> list[CandidateRecord]:
    """Research one synthetic file; its proposals in research rank order."""

    with temporary_inventory() as (folder, factory):
        path = folder / f"{artist} - {title}.mp3"
        with factory() as session:
            repository = InventoryRepository(session)
            record = repository.upsert_discovered_file(
                path=path, size_bytes=4096, modified_time_ns=1, status="ok"
            )
            repository.mark_inspected(
                path=path, status="ok", error_message=None, title=title, artist=artist, album=album,
                album_artist=album_artist, track_number=1, track_total=12, disc_number=None,
                disc_total=None, year=None, date=None, genre=None, artwork_count=1,
                duration_seconds=240.0, bitrate=192000, sample_rate=44100, channels=2,
            )  # fmt: skip
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="fingerprint",
                duration_seconds=240.0,
                generated_at=_NOW,
            )
            session.commit()
        DeepResearchService(
            session_factory=factory,
            musicbrainz=catalog,
            original_album_web=_NoCatalogs(),  # type: ignore[arg-type]
            now=lambda: _NOW,
            album_choice_policy=policy,
        ).identify(path)
        with factory() as session:
            candidates = IdentificationReviewRepository(session).list_current_candidates(
                path, limit=10
            )
        return sorted(candidates, key=lambda item: item.rank or 99)


def _proposal(
    album: str,
    date: str,
    summary: str = "Deep Research used tags. Human review remains required.",
    *,
    title: str = "Don't Forbid Me",
    artist: str = "Pat Boone",
    release: float = 0.49,
    confidence: float = 0.9,
    group: str | None = None,
    recording: str = "recording",
    release_id: str | None = None,
    release_date: str | None = None,
) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=recording,
        provider_release_id=release_id or f"release-{album}-{date}",
        title=title,
        artist=artist,
        album=album,
        release_group_id=group or f"group-{album}",
        release_date=release_date or date,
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


# ---- the settings, the stamp and resolver 30 ----------------------------------------------------


def test_the_defaults_are_the_rulings_and_keep_the_stamp() -> None:
    policy = AlbumChoicePolicy()
    assert album_choice_policy(UserSettings()) == policy == DEFAULT_ALBUM_CHOICE_POLICY
    assert (
        policy.single_before_hits_collection,
        policy.collection_new_recording,
        policy.film_composer_soundtrack_artist,
        policy.artist_credited_compilation,
        policy.single_title_clash,
        policy.ep_later_album,
        policy.flagged_release_rank,
        policy.other_act_recording,
    ) == (
        "single",
        "collection",
        "composer",
        "artist_album",
        "single_suffix",
        "ep_counts",
        "below_original",
        "review_only",
    )
    assert policy.research_stamp() == ""
    assert DEEP_RESEARCH_RESOLVER_VERSION == "42-identification-fixes"
    assert deep_research_scoring_policy_version(
        "earliest_album", "primary_only", "feat.", policy
    ) == ("deep-v12-earliest_album-primary_only-feat")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("single_before_hits_collection", "hits_collection"),
        ("collection_new_recording", "next_album"),
        ("film_composer_soundtrack_artist", "various_artists"),
        ("artist_credited_compilation", "various_artists"),
        ("single_title_clash", "exact_title"),
        ("ep_later_album", "full_albums_only"),
        ("flagged_release_rank", "research_order"),
        ("other_act_recording", "as_ranked"),
    ],
)
def test_every_research_setting_changes_the_stamp(field: str, value: str) -> None:
    assert field in ALBUM_CHOICE_RESEARCH_FIELDS
    changed = replace(AlbumChoicePolicy(), **{field: value})
    assert changed.research_stamp().startswith("ac")
    assert "ac" in deep_research_scoring_policy_version(
        "earliest_album", "primary_only", "feat.", changed
    )


_STAMPED_VA = f"x; {VA_ORIGINAL_MARKER}. {RELEASE_RULES_POLICY_MARKER}."


@pytest.mark.parametrize(
    ("saved", "record", "changes"),
    [
        # Soundtrack originals and the act's soundtrack albums (rulings f, l, m).
        ([SimpleNamespace(provider="musicbrainz-deep-research", album="Aladdin", title="Song",
                          artist="Act", rank=1, query_summary=f"x; {VA_ORIGINAL_MARKER}.")],
         None, True),
        # A single (rulings j, n, o).
        ([SimpleNamespace(provider="musicbrainz-deep-research", album="Song", title="Song",
                          artist="Act", rank=1, query_summary="Deep Research used tags.")],
         None, True),
        # A flagged release while the run proposes something else (fixes b-d).
        ([SimpleNamespace(provider="musicbrainz-deep-research", album="Later", title="Song",
                          artist="Act", rank=1,
                          query_summary=f"x; {BONUS_EDITION_TRACK_MARKER}."),
          SimpleNamespace(provider="musicbrainz-deep-research", album="First", title="Song",
                          artist="Act", rank=2, query_summary="x.")],
         None, True),
        # Another edition of the album is a hits collection ("Bo Diddley").
        ([SimpleNamespace(provider="musicbrainz-deep-research", album="Bo Diddley",
                          title="I'm a Man", artist="Bo Diddley", rank=1, query_summary="x.",
                          release_group_id="lp"),
          SimpleNamespace(provider="musicbrainz-deep-research", album="Bo Diddley",
                          title="I'm a Man", artist="Bo Diddley", rank=2,
                          query_summary=f"x; {HITS_COLLECTION_MARKER}.", release_group_id="lp")],
         None, True),
        # Another act than the file's tags (fix e).
        ([SimpleNamespace(provider="musicbrainz-deep-research", album="Album", title="Song",
                          artist="Northeast Party House", rank=1, query_summary="x.")],
         SimpleNamespace(album="The Crow", album_artist="Various Artists",
                         artist="Seven Mary Three"),
         True),
        # A plain album of the file's act, stamped research, another provider: settled.
        ([SimpleNamespace(provider="musicbrainz-deep-research", album="Album", title="Song",
                          artist="Act", rank=1, query_summary="x.")],
         SimpleNamespace(album="Hits", album_artist="Act", artist="Act"), False),
        ([SimpleNamespace(provider="musicbrainz-deep-research", album="Aladdin", title="Song",
                          artist="Act", rank=1,
                          query_summary=_STAMPED_VA)],
         None, False),
        ([SimpleNamespace(provider="acoustid+musicbrainz", album="Song", title="Song",
                          artist="Act", rank=1, query_summary="x.")], None, False),
        # A run without proposals: a soundtrack or Various Artists file only.
        ([], SimpleNamespace(album="Album", album_artist="Various Artists"), True),
        ([], SimpleNamespace(album="Album", album_artist="Act"), False),
    ],
)  # fmt: skip
def test_resolver_30_repeats_only_runs_the_rules_can_change(
    saved: list[Any], record: Any, changes: bool
) -> None:
    assert release_rules_may_change(saved, record) is changes
    versions = settled_deep_research_resolver_versions(240.0, 239.2, saved, record)
    if curation_rules_may_change(saved, record):
        # 0.7.84: resolver 33 repeats the runs rules (p)-(z) can change first.
        assert versions == (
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
        )
    elif changes:
        assert versions == (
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
    else:
        assert versions[:14] == (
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
        )


# ---- ruling j: a new song's single before the act's hits collection -----------------------------


def _slip_slidin() -> _Catalog:
    return _Catalog(
        _recording(
            1,
            "Slip Slidin' Away",
            "Paul Simon",
            _release("Slip Slidin' Away", "1977-09", primary="Single", credit="Paul Simon"),
            _release("Greatest Hits, Etc.", "1977-11", "Compilation", credit="Paul Simon"),
        )
    )


def test_the_single_before_the_hits_collection_is_the_album() -> None:
    candidates = _research(
        _slip_slidin(), title="Slip Slidin' Away", artist="Paul Simon", album="Sounds of 1977"
    )

    first = candidates[0]
    assert first.album == "Slip Slidin' Away"
    assert ORIGINAL_SINGLE_MARKER in first.query_summary
    assert SINGLE_BEFORE_HITS_COLLECTION_MARKER in first.query_summary
    assert not any(HITS_COLLECTION_DEBUT_MARKER in item.query_summary for item in candidates)


def test_under_the_hits_collection_choice_ruling_c_answers() -> None:
    candidates = _research(
        _slip_slidin(),
        title="Slip Slidin' Away",
        artist="Paul Simon",
        album="Sounds of 1977",
        policy=AlbumChoicePolicy(single_before_hits_collection="hits_collection"),
    )

    assert candidates[0].album == "Greatest Hits, Etc."
    assert HITS_COLLECTION_DEBUT_MARKER in candidates[0].query_summary


# ---- ruling k: a new recording first released on the act's collection --------------------------


def _christmas_song() -> tuple[Any, list[Any], MusicBrainzRecording]:
    inventory = _inventory("Nat King Cole", "The Christmas Song", album="Absolute Christmas")
    recording = _recording(
        2,
        "The Christmas Song",
        "Nat King Cole",
        _release("The Nat King Cole Story", "1961-09-25", "Compilation", credit="Nat King Cole"),
        _release("Christmas Hits", "1997", "Compilation", credit="Various Artists"),
    )
    return inventory, [_opened(recording)], recording


def test_a_new_recording_takes_the_collection_it_was_first_released_on() -> None:
    inventory, recordings, recording = _christmas_song()

    ((_score, _rank, proposal),) = _collection_new_recording_candidates(
        inventory,
        recordings,
        frozenset({recording.recording_id}),
        policy=AlbumChoicePolicy(),
        featured_artist_policy="primary_only",
        featured_artist_join_style="feat.",
    )

    assert (proposal.album, proposal.original_release_date) == (
        "The Nat King Cole Story",
        "1961-09-25",
    )
    assert COLLECTION_NEW_RECORDING_MARKER in proposal.query_summary


def test_only_the_fingerprints_recording_and_not_the_next_album_choice() -> None:
    inventory, recordings, recording = _christmas_song()
    options: dict[str, Any] = {
        "featured_artist_policy": "primary_only",
        "featured_artist_join_style": "feat.",
    }

    assert not _collection_new_recording_candidates(
        inventory, recordings, frozenset(), policy=AlbumChoicePolicy(), **options
    )
    assert not _collection_new_recording_candidates(
        inventory,
        recordings,
        frozenset({recording.recording_id}),
        policy=AlbumChoicePolicy(collection_new_recording="next_album"),
        **options,
    )


@pytest.mark.parametrize("choice", ["collection", "review", "next_album"])
def test_the_collection_and_the_later_album_research_also_found(choice: str) -> None:
    """Research also proposes the later album that carries the new recording: the collection
    leads (``collection``), is offered beside it with both held for Review (``review``), or is
    left out (``next_album``)."""

    inventory, recordings, recording = _christmas_song()
    policy = AlbumChoicePolicy(collection_new_recording=choice)  # type: ignore[arg-type]
    collections = _collection_new_recording_candidates(
        inventory,
        recordings,
        frozenset({recording.recording_id}),
        policy=AlbumChoicePolicy(),
        featured_artist_policy="primary_only",
        featured_artist_join_style="feat.",
    )
    album = _proposal(
        "The Christmas Song",
        "1962",
        title="The Christmas Song",
        artist="Nat King Cole",
        recording=recording.recording_id,
    )

    ranked = _with_collection_new_recording([(0.97, 1, album)], collections, policy)

    albums = [proposal.album for _score, _rank, proposal in sorted(ranked, key=lambda i: -i[0])]
    held = [
        COLLECTION_NEW_RECORDING_MARKER in proposal.query_summary for _s, _r, proposal in ranked
    ]
    if choice == "collection":
        assert albums == ["The Nat King Cole Story", "The Christmas Song"]
        assert held == [True, False]
    elif choice == "review":
        assert albums == ["The Christmas Song", "The Nat King Cole Story"]
        assert held == [True, True]
    else:
        assert albums == ["The Christmas Song"]


def test_the_songs_original_recording_or_an_earlier_album_keeps_its_place() -> None:
    """MusicBrainz links reissued originals to collections ("Elvis' Golden Records");
    research's leading proposal of another recording, or of an album before the collection, stays
    first."""

    inventory, recordings, recording = _christmas_song()
    collections = _collection_new_recording_candidates(
        inventory,
        recordings,
        frozenset({recording.recording_id}),
        policy=AlbumChoicePolicy(),
        featured_artist_policy="primary_only",
        featured_artist_join_style="feat.",
    )
    original = _proposal(
        "The Nat King Cole Trio", "1946", title="The Christmas Song", artist="Nat King Cole"
    )
    earlier = replace(original, provider_recording_id=recording.recording_id)

    for leading in (original, earlier):
        ranked = _with_collection_new_recording(
            [(0.97, 1, leading)], collections, AlbumChoicePolicy()
        )
        assert [proposal.album for _s, _r, proposal in ranked] == ["The Nat King Cole Trio"]


def test_a_collection_a_ruling_chose_is_no_flagged_release() -> None:
    collection = _proposal(
        "The Nat King Cole Story",
        "1961",
        _marked(f"{COLLECTION_NEW_RECORDING_MARKER}; {HITS_COLLECTION_MARKER}"),
        release=0.45,
    )
    album = _proposal("The Christmas Song", "1962", release=0.49, confidence=0.8)

    assert _with_flagged_releases_ranked([collection, album], AlbumChoicePolicy()) is None


# ---- rulings f and l: soundtrack credits --------------------------------------------------------


def _soundtrack_artist(
    recording: MusicBrainzRecording,
    inventory: Any,
    policy: AlbumChoicePolicy = DEFAULT_ALBUM_CHOICE_POLICY,
) -> tuple[str, str, str]:
    return _soundtrack_album_artist(recording, recording.releases[0], policy, inventory)


def test_a_film_soundtrack_credited_to_one_composer_takes_the_composer() -> None:
    recording = _recording(
        3,
        "Eating the Peach",
        "Paul Terry",
        _release(
            "James and the Giant Peach (Original Motion Picture Soundtrack)",
            "1996-04-09",
            "Soundtrack",
            credit="Randy Newman",
            names=("Randy Newman",),
        ),
    )
    inventory = _inventory("Paul Terry", "Eating the Peach", album="Classic Disney, Volume V")

    artist, _note, markers = _soundtrack_artist(recording, inventory)
    assert artist == "Randy Newman"
    assert FILM_COMPOSER_SOUNDTRACK_MARKER in markers
    assert SOUNDTRACK_STAGE_UNVERIFIED_MARKER not in markers
    various = AlbumChoicePolicy(film_composer_soundtrack_artist="various_artists")
    assert _soundtrack_artist(recording, inventory, various)[0] == VARIOUS_ARTISTS


def test_a_music_director_act_without_a_film_title_goes_to_review() -> None:
    recording = _recording(
        4,
        "Kuch To Hua Hai",
        "Shaan & Alka Yagnik",
        _release(
            "Kal Ho Naa Ho",
            "2003-09-20",
            "Soundtrack",
            credit="Shankar\N{EN DASH}Ehsaan\N{EN DASH}Loy",
        ),
        names=("Shaan", "Alka Yagnik"),
    )

    artist, _note, markers = _soundtrack_artist(
        recording, _inventory("Shaan & Alka Yagnik", "Kuch To Hua Hai", album="Kal Ho Naa Ho")
    )

    assert artist == "Shankar\N{EN DASH}Ehsaan\N{EN DASH}Loy"
    assert FILM_COMPOSER_SOUNDTRACK_MARKER in markers
    assert SOUNDTRACK_STAGE_UNVERIFIED_MARKER in markers


@pytest.mark.parametrize(
    ("title", "credit", "names", "file_album", "marker"),
    [
        # A stage show's cast album stays Various Artists (ruling f).
        ("South Pacific (Original Broadway Cast)", "Richard Rodgers", ("Richard Rodgers",),
         "Show Tunes", STAGE_CAST_ALBUM_MARKER),
        # Several names (rulings f and h).
        ("Aladdin", "Alan Menken & Howard Ashman", ("Alan Menken", "Howard Ashman"),
         "Disney", None),
        # A cast credit (the open question of High School Musical 2, kept Various Artists).
        ("High School Musical 2", "The High School Musical Cast", ("The High School Musical Cast",),
         "Disney", STAGE_CAST_ALBUM_MARKER),
        # An old cache's joined credit that may name one composer or several.
        ("Pocahontas (Original Motion Picture Soundtrack)", "Menken & Schwartz", None, "Disney",
         SOUNDTRACK_CREDIT_UNVERIFIED_MARKER),
    ],
)  # fmt: skip
def test_cast_albums_and_several_names_stay_various_artists(
    title: str, credit: str, names: tuple[str, ...] | None, file_album: str, marker: str | None
) -> None:
    recording = _recording(
        5,
        "Song",
        "A Singer",
        _release(title, "1992-11-06", "Soundtrack", credit=credit, names=names),
    )

    artist, _note, markers = _soundtrack_artist(
        recording, _inventory("A Singer", "Song", album=file_album)
    )

    assert artist == VARIOUS_ARTISTS
    if marker is not None:
        assert marker in markers


def test_a_stage_cast_album_credited_like_its_recordings_is_no_artist_album() -> None:
    """Les Miserables: MusicBrainz credits the recordings and the cast album to the composer."""

    composer = "Claude-Michel Schönberg"
    recording = _recording(
        6,
        "At the End of the Day",
        composer,
        _release(
            "Fontaine Bleue Productions presents Highlights from Les Miserables",
            "1995",
            "Soundtrack",
            credit=composer,
            group_title="Les Misérables",
            group_date="1990-05-22",
        ),
    )
    inventory = _inventory(
        composer, "At the End of the Day", album="Broadway Blockbusters", folder="Soundtracks"
    )

    ((marked, *_rest),) = _with_artist_soundtracks(
        inventory, [_opened(recording)], AlbumChoicePolicy()
    )
    assert all(release.artist_soundtrack is None for release in marked.releases)
    artist, _note, markers = _soundtrack_artist(recording, inventory)
    assert (artist, STAGE_CAST_ALBUM_MARKER in markers) == (VARIOUS_ARTISTS, True)


def test_a_recording_credited_to_several_artists_is_no_performers_soundtrack() -> None:
    """Hercules: "Alan Menken & David Zippel" on a soundtrack credited the same (ruling h)."""

    credit = "Alan Menken & David Zippel"
    release = _release("Hercules", "1997-05-27", "Soundtrack", credit=credit)

    assert soundtrack_release_credit(release, credit, performer_count=2) == "joint"
    assert soundtrack_release_credit(release, credit, performer_count=1) == "performer"


def test_the_original_editions_one_composer_wins_over_an_undated_various_artists_edition() -> None:
    """Aladdin: Alan Menken on every dated edition, Various Artists on two undated ones."""

    recording = _recording(
        7,
        "One Jump Ahead",
        "Brad Kane",
        _release("Aladdin: Original Motion Picture Soundtrack", "1992-11-06", "Soundtrack",
                 credit="Alan Menken", group="aladdin"),
        _release("Aladdin (Original Motion Picture Soundtrack)", None, "Soundtrack",
                 credit=VARIOUS_ARTISTS, group="aladdin", group_date="1992-11-06"),
    )  # fmt: skip

    artist, _note, markers = _soundtrack_artist(
        recording, _inventory("Brad Kane", "One Jump Ahead", album="Disney")
    )

    assert artist == "Alan Menken"
    assert FILM_COMPOSER_SOUNDTRACK_MARKER in markers


def test_a_dated_various_artists_edition_keeps_the_other_singers_various_artists() -> None:
    """The Bodyguard: Whitney Houston on some dated editions, Various Artists on others."""

    recording = _recording(
        8,
        "Even If My Heart Would Break",
        "Kenny G & Aaron Neville",
        _release("The Bodyguard", "1992-11-17", "Soundtrack", credit="Whitney Houston",
                 group="bodyguard"),
        _release("The Bodyguard", "1992-11-17", "Soundtrack", credit=VARIOUS_ARTISTS,
                 group="bodyguard"),
        names=("Kenny G", "Aaron Neville"),
    )  # fmt: skip

    artist, _note, _markers = _soundtrack_artist(
        recording, _inventory("Kenny G & Aaron Neville", "Even If My Heart Would Break")
    )

    assert artist == VARIOUS_ARTISTS


@pytest.mark.parametrize(
    ("titles", "source", "kind"),
    [
        (["Highlights from Les Miserables"], [], "stage"),
        (["Les Misérables"], ["Broadway Blockbusters [Deuce]"], "stage"),
        (["South Pacific (Original Broadway Cast)"], [], "stage"),
        (["The Lion King: Original Motion Picture Soundtrack"], [], "film"),
        (["Hercules: An Original Walt Disney Records Soundtrack"], [], "film"),
        (["Kuch Kuch Hota Hai"], [], "unknown"),
        # "Musical Magic" names no stage show; a file's album never says "film".
        (["Magnolia"], ["Classic Disney: 60 Years of Musical Magic"], "unknown"),
    ],
)
def test_the_stage_and_film_cues(titles: list[str], source: list[str], kind: str) -> None:
    assert soundtrack_stage_kind(titles, source_titles=source) == kind


@pytest.mark.parametrize(
    ("credit", "names", "count"),
    [
        ("Randy Newman", None, 1),
        ("Jatin\N{EN DASH}Lalit", None, 1),
        ("Menken & Ashman", None, None),
        ("Earth, Wind & Fire", ("Earth, Wind & Fire",), 1),
        (
            "Ryuichi Sakamoto, David Byrne & Cong Su",
            ("Ryuichi Sakamoto", "David Byrne", "Cong Su"),
            3,
        ),
    ],
)  # fmt: skip
def test_the_credits_name_count(
    credit: str, names: tuple[str, ...] | None, count: int | None
) -> None:
    assert credit_name_count(_release("Album", "2000", credit=credit, names=names)) == count


# ---- ruling m: a label compilation credited to one artist ---------------------------------------


def _re_up(title: str, artist: str, names: tuple[str, ...]) -> MusicBrainzRecording:
    return _recording(
        9,
        title,
        artist,
        _release("Eminem Presents: The Re-Up", "2006-12-04", "Compilation",
                 credit=VARIOUS_ARTISTS, group="re-up", group_title="The Re-Up"),
        _release("The Re-Up", "2006-12-04", "Compilation", credit="Eminem", group="re-up"),
        names=names,
    )  # fmt: skip


def test_the_artists_label_compilation_is_his_album_for_his_songs() -> None:
    recording = _re_up("The Re-Up", "Eminem & 50 Cent", ("Eminem", "50 Cent"))
    inventory = _inventory(
        "Eminem & 50 Cent", "The Re-Up", album="Eminem Presents: The Re-Up", date="2006"
    )

    ((_score, _rank, proposal),) = _va_original_candidates(inventory, [_opened(recording)])

    assert proposal.album_artist == "Eminem"
    assert ARTIST_CREDITED_COMPILATION_MARKER in proposal.query_summary
    assert VA_ORIGINAL_MARKER in proposal.query_summary  # Review confirms it
    ((_score, _rank, kept),) = _va_original_candidates(
        inventory,
        [_opened(recording)],
        policy=AlbumChoicePolicy(artist_credited_compilation="various_artists"),
    )
    assert kept.album_artist == VARIOUS_ARTISTS


def test_the_other_acts_songs_on_it_stay_various_artists() -> None:
    recording = _re_up("Cry Now", "Obie Trice", ("Obie Trice",))

    assert _compilation_artist_owner(recording, recording.releases[0]) is None


# ---- ruling n: a single titled like the act's album ---------------------------------------------


def test_a_single_titled_like_the_acts_album_is_tagged_as_the_single() -> None:
    album = _release("Warning", "2000-10-03", credit="Green Day", group="warning-album")
    recordings = [_opened(_recording(10, "Warning", "Green Day", album))]
    single = _proposal(
        "Warning",
        "2000-12-11",
        _marked(ORIGINAL_SINGLE_MARKER),
        title="Scumbag",
        artist="Green Day",
        release=0.45,
    )
    candidates = [(0.9, 0, single)]

    ((_s, _r, tagged),) = _with_single_title_clash(
        candidates, recordings, (), set(), AlbumChoicePolicy()
    )
    assert tagged.album == "Warning (single)"
    assert SINGLE_TITLE_CLASH_MARKER in tagged.query_summary
    ((_s, _r, exact),) = _with_single_title_clash(
        candidates, recordings, (), set(), AlbumChoicePolicy(single_title_clash="exact_title")
    )
    assert exact.album == "Warning"


def test_a_catalogs_single_or_a_discogs_master_is_no_album() -> None:
    single = _proposal(
        "Slip Slidin' Away", "1977-09", _marked(ORIGINAL_SINGLE_MARKER), title="Slip Slidin' Away",
        artist="Paul Simon",
    )  # fmt: skip
    catalogs = (
        SimpleNamespace(album="Slip Slidin' Away - Single", artist="Paul Simon",
                        provider_key="itunes", performer_album_verified=False),
        SimpleNamespace(album="Slip Slidin' Away", artist="Paul Simon", provider_key="discogs",
                        performer_album_verified=False),
    )  # fmt: skip

    ((_s, _r, kept),) = _with_single_title_clash(
        [(0.9, 0, single)], [], catalogs, set(), AlbumChoicePolicy()
    )

    assert kept.album == "Slip Slidin' Away"


def test_research_tags_a_single_whose_title_is_one_of_the_acts_albums() -> None:
    catalog = _Catalog(
        _recording(
            11,
            "Poetry in Motion",
            "Johnny Tillotson",
            _release("Poetry in Motion", "1960-09", primary="Single", credit="Johnny Tillotson"),
            _release(
                "Poetry in Motion",
                "1987",
                "Compilation",
                credit="Johnny Tillotson",
                group="group-poetry-in-motion-compilation",
            ),
        )
    )

    candidates = _research(
        catalog, title="Poetry in Motion", artist="Johnny Tillotson", album="Oldies Gold"
    )

    assert candidates[0].album == "Poetry in Motion (single)"
    assert ORIGINAL_SINGLE_MARKER in candidates[0].query_summary


# ---- ruling o: an EP after the single ---------------------------------------------------------


def _sea_of_love(ep_date: str = "1984-11-12", single_date: str = "1984") -> _Catalog:
    return _Catalog(
        _recording(
            12,
            "Sea of Love",
            "The Honeydrippers",
            _release("Sea of Love", single_date, primary="Single", credit="The Honeydrippers"),
            _release("Volume One", ep_date, primary="EP", credit="The Honeydrippers"),
        )
    )


def test_the_acts_later_ep_is_the_singles_album() -> None:
    candidates = _research(
        _sea_of_love(), title="Sea of Love", artist="The Honeydrippers", album="Sea of Love",
        album_artist="The Honeydrippers",
    )  # fmt: skip

    assert candidates[0].album == "Volume One"
    assert EP_LATER_ALBUM_MARKER in candidates[0].query_summary
    singles = _research(
        _sea_of_love(), title="Sea of Love", artist="The Honeydrippers", album="Sea of Love",
        album_artist="The Honeydrippers",
        policy=AlbumChoicePolicy(ep_later_album="full_albums_only"),
    )  # fmt: skip
    assert singles[0].album == "Sea of Love"


def test_an_ep_before_the_single_or_a_pre_lp_singles_ep_is_not_the_album() -> None:
    def ep(catalog: _Catalog) -> Any:
        (recording,) = catalog.recordings.values()
        contexts = [SimpleNamespace(release=release) for release in recording.releases]
        singles = [item for item in contexts if item.release.primary_type == "Single"]
        return _later_act_ep(recording, contexts, singles)  # type: ignore[arg-type]

    assert ep(_sea_of_love()) is not None
    assert ep(_sea_of_love(ep_date="1983-05")) is None
    # Pat Boone's 1957 EP repackaged the 1956 single.
    assert ep(_sea_of_love(ep_date="1957", single_date="1956-11")) is None


# ---- fixes b-d: flagged releases below an original ----------------------------------------------


def test_a_remake_album_yields_to_the_hidden_single_it_postdates() -> None:
    remake = _proposal("Our Favourites", "2020", _marked(LATER_REMAKE_MARKER), group="favourites")
    single = _proposal("Don't Forbid Me / Anastasia", "1956", release=0.37, group="single",
                       recording="single-recording")  # fmt: skip

    ranked = _with_flagged_releases_ranked([remake, single], AlbumChoicePolicy())

    assert ranked is not None
    first, second = ranked
    assert first.album == "Don't Forbid Me / Anastasia"
    assert first.release_confidence_score == pytest.approx(0.45)
    assert ONLY_LATER_ALBUMS_MARKER in first.query_summary
    assert FLAGGED_RELEASE_ALTERNATIVE_MARKER in first.query_summary
    assert second.album == "Our Favourites"
    assert second.confidence_score < first.confidence_score
    assert (
        _with_flagged_releases_ranked(
            [remake, single], AlbumChoicePolicy(flagged_release_rank="research_order")
        )
        is None
    )


def test_a_bonus_track_album_yields_only_to_another_album() -> None:
    bonus = _proposal("Caribou", "1974", _marked(BONUS_EDITION_TRACK_MARKER), group="caribou",
                      release_date="1995")  # fmt: skip
    edition = _proposal("Caribou", "1974", group="caribou", release_date="1974-06-28",
                        release_id="caribou-1974")  # fmt: skip
    other = _proposal("Step Into Christmas / Ho, Ho, Ho", "1973", group="single-1973",
                      recording="other")  # fmt: skip

    # Another edition of the bonus-track album has the same standard edition: no alternative.
    assert _with_flagged_releases_ranked([bonus, edition], AlbumChoicePolicy()) is None
    ranked = _with_flagged_releases_ranked([bonus, edition, other], AlbumChoicePolicy())
    assert ranked is not None and ranked[0].album == "Step Into Christmas / Ho, Ho, Ho"


def test_a_later_edition_yields_to_the_dated_original_edition() -> None:
    japanese = _proposal("40oz. to Freedom", "1992", group="40oz", release_date="1997",
                         release_id="jp-1997", confidence=0.95)  # fmt: skip
    original = _proposal("40oz. to Freedom", "1992", group="40oz", release_date="1992-06",
                         release_id="us-1992", confidence=0.9)  # fmt: skip

    ranked = _with_flagged_releases_ranked([japanese, original], AlbumChoicePolicy())

    assert ranked is not None
    assert ranked[0].provider_release_id == "us-1992"


# ---- fix e: another act's or song's recording ----------------------------------------------------


def test_another_acts_recording_is_dropped_or_held_below_the_files_act() -> None:
    inventory = _inventory("Seven Mary Three", "Shelf Life", album="The Crow: City of Angels",
                           album_artist=VARIOUS_ARTISTS, name="05 Shelf Life.mp3")  # fmt: skip
    other = _proposal("Shelf Life", "2020", title="Shelf Life", artist="Northeast Party House",
                      recording="other-act")  # fmt: skip
    own = _proposal("B-Sides & Rarities", "1999", title="Shelf Life", artist="Seven Mary Three",
                    recording="own", confidence=0.6)  # fmt: skip
    candidates = [(1.0, 0, other), (0.6, 1, own)]

    # The fingerprint names other recordings: the match is dropped.
    dropped = _with_other_act_recordings(
        inventory, candidates, frozenset({"fingerprint"}), AlbumChoicePolicy()
    )
    assert [item[2].artist for item in dropped] == ["Seven Mary Three"]
    # Without fingerprint leads it is marked and held below the file's own act.
    held = _with_other_act_recordings(inventory, candidates, frozenset(), AlbumChoicePolicy())
    marked = next(item[2] for item in held if item[2].artist == "Northeast Party House")
    assert OTHER_ACT_RECORDING_MARKER in marked.query_summary
    assert marked.confidence_score < own.confidence_score
    # The fingerprint naming it, or the setting, keeps it as ranked.
    assert (
        _with_other_act_recordings(
            inventory, candidates, frozenset({"other-act"}), AlbumChoicePolicy()
        )
        == candidates
    )
    assert (
        _with_other_act_recordings(
            inventory, candidates, frozenset(), AlbumChoicePolicy(other_act_recording="as_ranked")
        )
        == candidates
    )


def test_a_file_without_an_act_or_a_composers_credit_is_not_another_act() -> None:
    generic = _inventory("Various Artists", "Song")
    proposal = _proposal("Album", "1990", title="Song", artist="The Act")
    assert _with_other_act_recordings(
        generic, [(1.0, 0, proposal)], frozenset(), AlbumChoicePolicy()
    ) == [(1.0, 0, proposal)]
    composer = _inventory("Alan Menken", "Song")
    joint = _proposal("Hercules", "1997", title="Song", artist="Alan Menken & David Zippel")
    assert _with_other_act_recordings(
        composer, [(1.0, 0, joint)], frozenset(), AlbumChoicePolicy()
    ) == [(1.0, 0, joint)]


# ---- ruling a: no album elsewhere from a later edition, a demo or a live recording --------------


def test_a_demo_on_a_later_remaster_or_a_live_bonus_is_no_album_of_the_song() -> None:
    single = _recording(
        13, "Slip Slidin' Away", "Paul Simon",
        _release("Slip Slidin' Away", "1977-09", primary="Single", credit="Paul Simon"),
    )  # fmt: skip
    demo = _recording(
        14, "Slip Slidin' Away (demo)", "Paul Simon",
        _release("Still Crazy After All These Years", "2004-07-06", credit="Paul Simon",
                 group="still-crazy", group_date="1975-10-25"),
    )  # fmt: skip
    live = _recording(
        15, "Slip Slidin' Away (live at Webster Hall, NY)", "Paul Simon",
        _release("So Beautiful or So What", "2011-11-15", credit="Paul Simon",
                 group="so-beautiful", group_date="2011-04-08"),
    )  # fmt: skip
    recordings = [_opened(demo), _opened(live)]

    assert not _song_has_album_elsewhere(single, recordings, 1977, late_edition_years=1)
    # Before 0.7.77 (bonus_track_album=review keeps the old reading) both counted.
    assert _song_has_album_elsewhere(single, recordings, 1977)


def test_the_resolver_stamp_tail_names_the_release_rules() -> None:
    from beatneat.application.deep_research_service import _ranked_proposal

    ranked = _ranked_proposal(_proposal("Album", "1990"), 1, 0.0)
    assert ranked.query_summary.endswith(
        f" {RELEASE_RULES_POLICY_MARKER}. {ACCURACY_ENGINE_POLICY_MARKER}."
    )
