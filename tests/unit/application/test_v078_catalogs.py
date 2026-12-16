"""v0.7.8: release positions, bonus/remake guards, soundtrack originals and catalog fallbacks."""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application.deep_research_service import (
    TrackCue,
    _catalog_fallback_proposal,
    _established_catalogs,
    _is_bonus_edition_track,
    _lead_credited_artist,
    _release_position,
    _va_original_candidates,
    _with_later_remake_markers,
)
from beatneat.application.release_policy import (
    BONUS_EDITION_TRACK_MARKER,
    CATALOG_ONLY_MARKER,
    CATALOG_ONLY_PROVIDER,
    LATER_REMAKE_MARKER,
    SOUNDTRACK_DEBUT_MARKER,
    VA_ORIGINAL_MARKER,
    VARIOUS_ARTISTS,
)
from beatneat.automation.service import (
    _full_auto_candidate_has_canonical_original_release,
    _full_auto_release_position_review,
    _written_positions,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.repositories import InventoryRepository, ProviderCacheRecord, normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.catalog_search import (
    DeezerOriginalAlbumGateway,
    DiscogsOriginalAlbumGateway,
)
from beatneat.providers.http import HttpRequest
from beatneat.providers.musicbrainz import (
    MusicBrainzEdition,
    MusicBrainzEditionTrack,
    MusicBrainzGateway,
    MusicBrainzRecording,
    MusicBrainzRelease,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_NOW = datetime(2026, 9, 26, tzinfo=UTC)
_SONG = "11111111-1111-4111-8111-111111111111"
_OTHER = "22222222-2222-4222-8222-222222222222"
_GROUP = "33333333-3333-4333-8333-333333333333"


class FakeJsonHttpClient:
    def __init__(self, responses: list[dict[str, object]]) -> None:
        self.responses = responses
        self.requests: list[HttpRequest] = []
        self.requests_per_second = 1.0

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        return self.responses.pop(0)


class FakeCache:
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


def _track(position: int, recording_id: str, title: str, *, disc: int = 1, count: int = 10):
    return MusicBrainzEditionTrack(disc, count, position, title, recording_id)


def _filler(count: int) -> tuple[MusicBrainzEditionTrack, ...]:
    return tuple(
        _track(number, f"{number:08d}-0000-4000-8000-000000000000", f"Song {number}")
        for number in range(1, count + 1)
    )


def _edition(release_id: str, date: str | None, *tracks: MusicBrainzEditionTrack, discs: int = 1):
    return MusicBrainzEdition(release_id, date, "US", discs, tracks)


# ---- release positions -------------------------------------------------------------------


def test_release_position_prefers_the_proposed_edition() -> None:
    editions = (
        _edition("early", "1985", *_filler(4), _track(5, _SONG, "Corpus Delecti")),
        _edition("proposed", "1986", _track(7, _SONG, "Corpus Delecti", disc=2, count=12), discs=2),
    )

    assert _release_position(editions, "proposed", _SONG, "Corpus Delecti") == (7, 12, 2, 2)


def test_release_position_falls_back_to_the_earliest_edition_and_title() -> None:
    editions = (
        _edition("later", "1999", _track(9, _OTHER, "Corpus Delecti (Remaster)")),
        _edition("first", "1985", *_filler(3), _track(4, _OTHER, "Corpus Delecti", count=9)),
    )

    # The proposed edition does not list the song; the earliest edition does by title.
    assert _release_position(editions, "missing", None, "Corpus Delecti") == (4, 9, 1, 1)
    assert _release_position(editions, "missing", None, "Another Song") is None


def test_bonus_track_on_some_first_year_editions_is_marked() -> None:
    editions = (
        _edition("us", "1994-05", *_filler(9)),
        _edition("eu", "1994-06", *_filler(9), _track(10, _SONG, "Corpus Delecti")),
    )

    assert _is_bonus_edition_track(editions, _SONG, "Corpus Delecti")


@pytest.mark.parametrize(
    "editions",
    [
        # every first-year edition carries it
        (
            _edition("us", "1994", *_filler(9), _track(10, _SONG, "Song")),
            _edition("eu", "1994", *_filler(9), _track(10, _SONG, "Song")),
        ),
        # only a later edition lacks it
        (
            _edition("us", "1994", *_filler(9), _track(10, _SONG, "Song")),
            _edition("re", "2004", *_filler(9)),
        ),
        # a one-track promo is not an edition of the album
        (
            _edition("us", "1994", *_filler(9), _track(10, _SONG, "Song")),
            _edition("promo", "1994", *_filler(2)),
        ),
    ],
)
def test_album_track_is_not_a_bonus_track(editions: tuple[MusicBrainzEdition, ...]) -> None:
    assert not _is_bonus_edition_track(editions, _SONG, "Song")


def test_release_group_editions_parse_and_cache() -> None:
    payload = {
        "release-count": 1,
        "releases": [
            {
                "id": "44444444-4444-4444-8444-444444444444",
                "date": "1985-03-01",
                "country": "GB",
                "media": [
                    {
                        "position": 1,
                        "track-count": 2,
                        "tracks": [
                            {"position": 1, "title": "Intro", "recording": {"id": _OTHER}},
                            {"position": 2, "title": "Song", "recording": {"id": _SONG}},
                        ],
                    }
                ],
            },
            {"id": "55555555-5555-4555-8555-555555555555", "media": []},  # no tracks: skipped
        ],
    }
    client = FakeJsonHttpClient([payload])
    cache = FakeCache()
    gateway = MusicBrainzGateway(http_client=client, cache=cache, now=lambda: _NOW)

    editions = gateway.release_group_editions(_GROUP)
    again = gateway.release_group_editions(_GROUP)

    assert len(client.requests) == 1
    assert "release-group=" + _GROUP in client.requests[0].url
    assert editions == again
    (edition,) = editions
    assert (edition.year, edition.country, edition.disc_count) == (1985, "GB", 1)
    assert edition.tracks[1] == MusicBrainzEditionTrack(1, 2, 2, "Song", _SONG)


# ---- written positions -------------------------------------------------------------------


_RESEARCHED = SimpleNamespace(track_number=3, track_total=11, disc_number=1, disc_total=1)
_NONE_FOUND = SimpleNamespace(
    track_number=None, track_total=None, disc_number=None, disc_total=None
)
_CURRENT = (14, 20, 2, 2)


@pytest.mark.parametrize(
    ("policy", "changed", "researched", "expected"),
    [
        ("release_or_clear", False, _RESEARCHED, ((14, 20, 2, 2), False)),
        ("release_or_clear", True, _RESEARCHED, ((3, 11, 1, 1), True)),
        ("release_or_clear", True, _NONE_FOUND, ((None, None, None, None), True)),
        ("release_or_keep", True, _NONE_FOUND, ((14, 20, 2, 2), False)),
        ("release_or_keep", True, _RESEARCHED, ((3, 11, 1, 1), True)),
        ("keep", True, _RESEARCHED, ((14, 20, 2, 2), False)),
        ("release_or_clear", True, None, ((None, None, None, None), True)),
    ],
)
def test_written_positions_follow_the_setting(
    policy: str, changed: bool, researched: object, expected: object
) -> None:
    assert (
        _written_positions(policy, album_changed=changed, researched=researched, current=_CURRENT)
        == expected
    )


def test_verified_positions_need_no_release_position_review() -> None:
    current = {"album": "Now 12", "track_number": 14}
    proposed = {"album": "Cleansing", "track_number": 3}

    assert _full_auto_release_position_review(current, proposed, positions_verified=True) is None


# ---- remakes, soundtrack debuts and soundtrack originals ----------------------------------


def _proposal(
    recording_id: str, year: str, *, summary: str = "Research. Human review remains required."
) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=recording_id,
        provider_release_id="release-" + recording_id[:4],
        title="Ride Like the Wind",
        artist="Christopher Cross",
        album="Album " + year,
        release_group_id="group-" + year,
        release_date=year,
        original_release_date=year,
        edition=None,
        source_url=None,
        confidence_score=0.9,
        rank=1,
        query_summary=summary,
        retrieved_at=_NOW,
    )


def test_much_later_remake_is_marked_and_demoted() -> None:
    original = (0.9, 1, _proposal(_SONG, "1979"))
    remake = (0.95, 1, _proposal(_OTHER, "2002"))

    (kept, demoted) = _with_later_remake_markers([original, remake])

    assert kept == original
    assert LATER_REMAKE_MARKER in demoted[2].query_summary
    assert demoted[2].query_summary.endswith("Human review remains required.")
    assert demoted[0] == pytest.approx(0.60)


def test_nearby_rerecording_is_not_a_remake() -> None:
    items = [(0.9, 1, _proposal(_SONG, "1979")), (0.9, 1, _proposal(_OTHER, "1983"))]

    assert _with_later_remake_markers(items) == items


def _inventory(tmp_path: Path, artist: str, title: str, seconds: float = 240.0):
    return SimpleNamespace(
        path=tmp_path / f"{artist} - {title}.mp3",
        artist=artist,
        title=title,
        album=None,
        album_artist=None,
        duration_seconds=seconds,
        fingerprint_duration_seconds=None,
        date=None,
        year=None,
    )


def _release(release_id: str, title: str, date: str, *types: str, credit: str | None = None):
    return MusicBrainzRelease(
        release_id=release_id,
        title=title,
        date=date,
        country="US",
        status="Official",
        release_group_id="group-" + release_id,
        release_group_title=title,
        release_group_first_release_date=date,
        secondary_types=types,
        primary_type="Album",
        artist_credit=credit,
    )


def test_soundtrack_original_becomes_a_various_artists_proposal(tmp_path: Path) -> None:
    recording = MusicBrainzRecording(
        _SONG,
        "Danger Zone",
        "Kenny Loggins",
        215000,
        (
            _release("hits", "Greatest Hits", "1997", "Compilation", credit="Kenny Loggins"),
            _release("topgun", "Top Gun", "1986-05-13", "Soundtrack", credit="Various Artists"),
        ),
        _NOW,
        False,
    )
    cue = TrackCue("Danger Zone", "Kenny Loggins", "current tags")
    inventory = _inventory(tmp_path, "Kenny Loggins", "Danger Zone", 216.0)

    ((score, _rank, proposal),) = _va_original_candidates(
        inventory,  # type: ignore[arg-type]
        [(recording, cue, SimpleNamespace(), 0.97)],  # type: ignore[list-item]
    )

    assert score == 0.97
    assert (proposal.album, proposal.album_artist) == ("Top Gun", VARIOUS_ARTISTS)
    assert proposal.original_release_date == "1986-05-13"
    assert VA_ORIGINAL_MARKER in proposal.query_summary
    assert proposal.release_confidence_score == 0.45


def test_soundtrack_original_needs_agreeing_length_and_identity(tmp_path: Path) -> None:
    recording = MusicBrainzRecording(
        _SONG,
        "Danger Zone",
        "Kenny Loggins",
        215000,
        (_release("topgun", "Top Gun", "1986", "Soundtrack"),),
        _NOW,
        False,
    )
    cue = TrackCue("Danger Zone", "Kenny Loggins", "current tags")

    too_long = _inventory(tmp_path, "Kenny Loggins", "Danger Zone", 300.0)
    other_song = _inventory(tmp_path, "Kenny Loggins", "Footloose", 216.0)
    for inventory in (too_long, other_song):
        assert not _va_original_candidates(
            inventory,  # type: ignore[arg-type]
            [(recording, cue, SimpleNamespace(), 0.97)],  # type: ignore[list-item]
        )


@pytest.mark.parametrize(
    "marker", [VA_ORIGINAL_MARKER, SOUNDTRACK_DEBUT_MARKER, BONUS_EDITION_TRACK_MARKER]
)
def test_policy_markers_keep_a_proposal_out_of_automatic(marker: str) -> None:
    candidate = SimpleNamespace(
        provider="musicbrainz-deep-research",
        provider_recording_id=_SONG,
        provider_release_id="release",
        release_group_id="group",
        album="Top Gun",
        title="Danger Zone",
        artist="Kenny Loggins",
        edition=None,
        release_date="1986",
        original_release_date="1986",
        recording_confidence_score=0.99,
        release_confidence_score=0.99,
        confidence_score=0.99,
        query_summary=f"Research; {marker}. precision-guards policy v1.",
        evidence=(),
    )

    assert not _full_auto_candidate_has_canonical_original_release(
        candidate,  # type: ignore[arg-type]
        current_album=None,
        current_album_artist=None,
        current_date=None,
    )


# ---- catalog-only fallback ---------------------------------------------------------------


def _catalog(
    provider: str,
    album: str,
    date: str | None,
    *,
    duration_ms: int | None = None,
    kind: str | None = "album",
    title: str = "Tennessee Waltz",
    artist: str = "Patti Page",
) -> WikidataOriginalAlbumMatch:
    return WikidataOriginalAlbumMatch(
        f"{provider}-track-{album}",
        title,
        artist,
        f"{provider}-album-{album}",
        album,
        None,
        _NOW,
        False,
        release_date=date,
        provider_key=provider,
        provider_name=provider.title(),
        duration_ms=duration_ms,
        album_kind=kind,
    )


def _fallback(tmp_path: Path, *matches: WikidataOriginalAlbumMatch, seconds: float = 180.0):
    return _catalog_fallback_proposal(
        inventory=_inventory(tmp_path, "Patti Page", "Tennessee Waltz", seconds),  # type: ignore[arg-type]
        matches=matches,
        timestamp=_NOW,
        featured_artist_policy="primary_only",
        featured_artist_join_style="feat.",
    )


def test_catalog_fallback_prefers_the_earliest_confirmed_album(tmp_path: Path) -> None:
    proposal = _fallback(
        tmp_path,
        _catalog("deezer", "Tennessee Waltz", "1951-01-01", duration_ms=181000),
        _catalog("deezer", "Tennessee Waltz", "1950-11-01", duration_ms=181000, kind="single"),
        _catalog("discogs", "Patti Page Sings", "1959"),  # unconfirmed: one catalog, untimed
    )

    assert proposal is not None
    assert proposal.provider == CATALOG_ONLY_PROVIDER
    assert (proposal.album, proposal.original_release_date) == ("Tennessee Waltz", "1951-01-01")
    assert proposal.provider_recording_id is None
    assert CATALOG_ONLY_MARKER in proposal.query_summary
    assert proposal.confidence_score == pytest.approx(0.56)


def test_catalog_fallback_accepts_two_catalogs_without_a_length(tmp_path: Path) -> None:
    proposal = _fallback(
        tmp_path,
        _catalog("discogs", "Tennessee Waltz", "1951"),
        _catalog("deezer", "Tennessee Waltz", "1951-01-01"),
    )

    assert proposal is not None
    assert proposal.confidence_score == pytest.approx(0.56)


@pytest.mark.parametrize(
    "matches",
    [
        (_catalog("discogs", "Tennessee Waltz", "1951"),),  # one untimed catalog
        (_catalog("deezer", "Tennessee Waltz", "1951", duration_ms=240000),),  # wrong length
        (_catalog("deezer", "Greatest Hits", "1961", duration_ms=181000),),  # a compilation
        (
            _catalog(
                "deezer", "Tennessee Waltz", "1951", duration_ms=181000, title="Mockingbird Hill"
            ),
        ),
    ],
)
def test_catalog_fallback_refuses_weak_matches(
    tmp_path: Path, matches: tuple[WikidataOriginalAlbumMatch, ...]
) -> None:
    assert _fallback(tmp_path, *matches) is None


def test_search_only_catalogs_do_not_steer_the_established_query_flow() -> None:
    kept = _catalog("itunes", "Tennessee Waltz", "1951")
    matches = (
        kept,
        _catalog("deezer", "Tennessee Waltz", "1951"),
        _catalog("discogs", "X", "1951"),
    )

    assert _established_catalogs(matches) == (kept,)


@pytest.mark.parametrize(
    ("credit", "lead"),
    [
        ("Bing Crosby & Grace Kelly", "Bing Crosby"),
        ("Brooks & Dunn", "Brooks"),
        ("Crosby, Stills & Nash", "Crosby"),
        ("Queen/David Bowie", "Queen"),
        ("Lil Nas X", "Lil Nas X"),
        ("The Band", "The Band"),
        ("Hall and Oates", "Hall"),
        (None, None),
    ],
)
def test_lead_credited_artist(credit: str | None, lead: str | None) -> None:
    assert _lead_credited_artist(credit) == lead


# ---- Deezer and Discogs catalogs ---------------------------------------------------------


def test_deezer_catalog_confirms_the_album_and_skips_compilations() -> None:
    client = FakeJsonHttpClient(
        [
            {
                "data": [
                    {
                        "id": 1,
                        "title": "Tennessee Waltz",
                        "duration": 181,
                        "artist": {"name": "Patti Page"},
                        "album": {"id": 10},
                    },
                    {
                        "id": 2,
                        "title": "Tennessee Waltz",
                        "duration": 181,
                        "artist": {"name": "Patti Page"},
                        "album": {"id": 20},
                    },
                    {
                        "id": 3,
                        "title": "Tennessee Waltz",
                        "artist": {"name": "Someone Else"},
                        "album": {"id": 30},
                    },
                ]
            },
            {
                "title": "Tennessee Waltz",
                "record_type": "album",
                "release_date": "1951-01-01",
                "artist": {"name": "Patti Page"},
            },
            {
                "title": "Greatest Hits",
                "record_type": "compile",
                "release_date": "1961-01-01",
                "artist": {"name": "Patti Page"},
            },
        ]
    )
    cache = FakeCache()
    gateway = DeezerOriginalAlbumGateway(http_client=client, cache=cache, now=lambda: _NOW)

    matches = gateway.search_original_albums(title="Tennessee Waltz", artist="Patti Page")
    cached = gateway.search_original_albums(title="Tennessee Waltz", artist="Patti Page")

    assert len(client.requests) == 3  # one search and two album lookups, then the cache
    ((match,), (again,)) = (matches, cached)
    assert (match.album, match.release_date, match.duration_ms) == (
        "Tennessee Waltz",
        "1951-01-01",
        181000,
    )
    assert (match.provider_key, match.album_kind, match.performer_album_verified) == (
        "deezer",
        "album",
        True,
    )
    assert again.album == match.album and again.from_cache


def test_discogs_catalog_sends_the_token_and_skips_compilations() -> None:
    client = FakeJsonHttpClient(
        [
            {
                "results": [
                    {
                        "title": "Patti Page - Tennessee Waltz",
                        "year": "1951",
                        "master_id": 7,
                        "format": ["Vinyl", "LP"],
                    },
                    {
                        "title": "Patti Page - Golden Hits",
                        "year": "1960",
                        "master_id": 8,
                        "format": ["Vinyl", "Comp"],
                    },
                    {"title": "Various - Hits Of 1950", "year": "1950", "master_id": 9},
                ]
            },
            {"tracklist": [{"position": "A1", "type_": "track", "title": "Other Song"}]},
        ]
    )
    gateway = DiscogsOriginalAlbumGateway(
        token=" secret-token ", http_client=client, cache=FakeCache(), now=lambda: _NOW
    )

    (match,) = gateway.search_original_albums(title="Tennessee Waltz", artist="Patti Page")

    assert client.requests[0].headers["Authorization"] == "Discogs token=secret-token"
    assert (match.album, match.release_date, match.provider_key) == (
        "Tennessee Waltz",
        "1951",
        "discogs",
    )


def test_discogs_catalog_requires_a_token() -> None:
    with pytest.raises(ValueError, match="personal access token"):
        DiscogsOriginalAlbumGateway(
            token=" ", http_client=FakeJsonHttpClient([]), cache=FakeCache(), now=lambda: _NOW
        )


# ---- repository helpers ------------------------------------------------------------------


def test_applied_marker_lookup_and_folder_listing(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    folder = tmp_path / "Top Gun"
    paths = (folder / "01.mp3", folder / "02.mp3", folder / "Disc 2" / "03.mp3")
    with session_factory.begin() as session:
        repository = InventoryRepository(session)
        records = [
            repository.upsert_discovered_file(
                path=path, size_bytes=1, modified_time_ns=1, status="ok"
            )
            for path in paths
        ]
        for index, (record, status, summary) in enumerate(
            (
                (records[0], "applied", f"Research; {VA_ORIGINAL_MARKER}."),
                (records[1], "proposed", f"Research; {VA_ORIGINAL_MARKER}."),
                (records[2], "applied", "Research."),
            )
        ):
            session.add(
                IdentificationCandidateModel(
                    id=f"candidate-{index}",
                    inventory_record_id=record.id,
                    provider="musicbrainz-deep-research",
                    title="Danger Zone",
                    artist="Kenny Loggins",
                    confidence_score=0.9,
                    rank=1,
                    status=status,
                    query_summary=summary,
                    retrieved_at=_NOW,
                )
            )

    with session_factory() as session:
        marked = IdentificationReviewRepository(session).paths_with_applied_marker(
            paths, VA_ORIGINAL_MARKER
        )
        listed = InventoryRepository(session).list_by_directory(folder)

    assert marked == {normalize_path(paths[0])}
    assert sorted(record.path for record in listed) == sorted(paths[:2])


def _loggins(*releases: MusicBrainzRelease) -> list[Any]:
    recording = MusicBrainzRecording(
        _SONG, "Danger Zone", "Kenny Loggins", 215000, releases, _NOW, False
    )
    return [(recording, TrackCue("Danger Zone", "Kenny Loggins", "tags"), SimpleNamespace(), 0.97)]


def test_the_acts_own_compilation_is_not_a_various_artists_original(tmp_path: Path) -> None:
    inventory = _inventory(tmp_path, "Kenny Loggins", "Danger Zone", 216.0)

    for credit in ("Kenny Loggins", None):
        recordings = _loggins(
            _release("hits", "Yesterday, Today", "1997", "Compilation", credit=credit)
        )
        assert not _va_original_candidates(inventory, recordings)  # type: ignore[arg-type]
    various = _loggins(
        _release("now", "Hits of 1986", "1986", "Compilation", credit="Various Artists")
    )
    ((_score, _rank, proposal),) = _va_original_candidates(inventory, various)  # type: ignore[arg-type]
    assert (proposal.album, proposal.album_artist) == ("Hits of 1986", VARIOUS_ARTISTS)


def test_an_earlier_dated_song_is_not_given_a_later_soundtrack(tmp_path: Path) -> None:
    recordings = _loggins(
        _release("topgun", "Top Gun", "1986", "Soundtrack", credit="Various Artists")
    )
    tagged = _inventory(tmp_path, "Kenny Loggins", "Danger Zone", 216.0)
    tagged.date = "1983"
    untagged = _inventory(tmp_path, "Kenny Loggins", "Danger Zone", 216.0)

    assert not _va_original_candidates(tagged, recordings)  # type: ignore[arg-type]
    assert not _va_original_candidates(
        untagged,  # type: ignore[arg-type]
        recordings,
        album_matches=(
            _catalog("itunes", "Nightwatch", "1978", title="Danger Zone", artist="Kenny Loggins"),
        ),
    )
    assert _va_original_candidates(
        untagged,  # type: ignore[arg-type]
        recordings,
        album_matches=(
            _catalog("itunes", "Hits", "1980", title="Danger Zone", artist="Kenny Loggins"),
            _catalog("deezer", "Vox", "1988", title="Danger Zone", artist="Kenny Loggins"),
        ),
    )
