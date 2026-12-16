"""0.8.37 part AC: evidence for hard tracks (application/hard_track_evidence, hard_track_runtime,
confidence_calibration) and its providers (LRCLIB, Live Music Archive, MusicBrainz tracklists).

Synthetic data and fake transports only; no network.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import confidence_calibration as cc
from beatneat.application import hard_track_evidence as hte
from beatneat.application import hard_track_runtime as runtime
from beatneat.config import UserSettings
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.http import HttpRequest, HttpResponse, JsonHttpClient, RateLimiter
from beatneat.providers.internet_archive import (
    LiveMusicArchiveGateway,
    clean_track_title,
    parse_length,
)
from beatneat.providers.lrclib import LrclibGateway
from beatneat.providers.musicbrainz_tracklists import (
    MusicBrainzTracklistGateway,
    parse_tracklist,
)

NOW = datetime(2026, 11, 21, tzinfo=UTC)
RELEASE = "11111111-2222-3333-4444-555555555555"


def proposal(**changes: Any) -> CandidateProposal:
    base = CandidateProposal(
        provider="musicbrainz-deep-research",
        provider_recording_id=None,
        provider_release_id=RELEASE,
        title="Plush",
        artist="Stone Temple Pilots",
        album="Core (Super Deluxe)",
        release_group_id=None,
        release_date="2017-09-29",
        original_release_date=None,
        edition=None,
        source_url=None,
        confidence_score=0.72,
        rank=1,
        query_summary="Deep Research",
        retrieved_at=NOW,
    )
    return replace(base, **changes)


class FrozenClock:
    """A clock whose sleeps pass instantly (the rate limiter waits without waiting)."""

    def __init__(self) -> None:
        self.now = 10.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeTransport:
    def __init__(self, routes: dict[str, object], status: int = 200) -> None:
        self.routes = routes
        self.status = status
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        for fragment, payload in self.routes.items():
            if fragment in request.url:
                return HttpResponse(
                    status=self.status,
                    headers={},
                    body=json.dumps(payload).encode(),
                    final_url=request.url,
                )
        return HttpResponse(status=404, headers={}, body=b"{}", final_url=request.url)


def client(transport: FakeTransport, rate: float = 1.0) -> JsonHttpClient:
    clock = FrozenClock()
    return JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=rate, clock=clock),
        clock=clock,
    )


class MemoryCache:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], dict[str, object]] = {}

    def get(self, *, provider: str, key: str, now: datetime | None = None) -> Any:
        payload = self.data.get((provider, key))
        if payload is None:
            return None

        @dataclass
        class Record:
            payload: dict[str, object]
            retrieved_at: datetime = NOW

        return Record(payload)

    def upsert(self, *, provider: str, key: str, payload: Any, **_: Any) -> Any:
        self.data[(provider, key)] = dict(payload)
        return None


# -- pure functions ---------------------------------------------------------------------------


def test_matching_helpers_fold_style_and_credits() -> None:
    assert hte.same_title("Plush (Remastered)", "plush")
    assert hte.same_artist("The Stone Temple Pilots", "Stone Temple Pilots feat. X")
    assert hte.same_artist("Kevin Rowland & Dexys Midnight Runners", "Dexys Midnight Runners")
    assert not hte.same_artist("Booker T. & the MG's", "Lee Dorsey")
    assert hte.durations_match(313.0, 315.5)
    assert not hte.durations_match(313.0, 330.0)
    assert not hte.durations_match(None, 300.0)
    assert hte.looks_like_compilation("The Very Best of Something")
    assert hte.same_value("date", "1992-09-29", "1992") is True
    assert hte.same_value("album", None, "Core") is None


def test_catalog_suggestions_take_the_earliest_same_length_album() -> None:
    songs = [
        hte.CatalogSong("Apple", "Plush", "Stone Temple Pilots", "Core", "1992-09-29", 313.0),
        hte.CatalogSong("Apple", "Plush", "Stone Temple Pilots", "Core (Deluxe)", "2017", 314.0),
        hte.CatalogSong("Apple", "Plush", "Stone Temple Pilots", "Greatest Hits", "1991", 313.0),
        hte.CatalogSong("Apple", "Plush", "Stone Temple Pilots", "Unplugged", "1993", 380.0),
        hte.CatalogSong("Deezer", "Plush", "Someone Else", "Core", "1992", 313.0),
    ]
    found = hte.catalog_suggestions(
        songs, title="Plush", artist="Stone Temple Pilots", duration_seconds=313.5
    )
    assert len(found) == 1
    assert found[0].album == "Core" and found[0].date == "1992-09-29"
    assert "5:13" in found[0].summary
    assert hte.catalog_suggestions(songs, title="Plush", artist="X", duration_seconds=313) == []


def test_first_edition_date_fills_an_undated_proposal_only() -> None:
    songs = [
        hte.CatalogSong("Apple", "Plush", "Stone Temple Pilots", "Core", "1992-09-29", 313.0),
    ]
    lead = proposal(album="Core", release_date="2017-09-29")
    assert hte.first_edition_date_suggestion(lead, songs) is None
    assert hte.first_edition_date_suggestion(replace(lead, release_date="1991"), songs) is None
    undated = hte.first_edition_date_suggestion(replace(lead, release_date=None), songs)
    assert undated is not None and undated.date == "1992-09-29"
    other_album = replace(lead, album="Purple", release_date=None)
    assert hte.first_edition_date_suggestion(other_album, songs) is None


def test_sequence_match_and_toc() -> None:
    folder = [
        hte.FolderTrack(1, None, 200.0),
        hte.FolderTrack(2, None, 181.0, is_subject=True),
        hte.FolderTrack(3, None, 240.0),
        hte.FolderTrack(4, None, 199.0),
        hte.FolderTrack(None, None, 100.0),
    ]
    release = [
        (1, 1, "One", "Act", 201.0),
        (1, 2, "Two", "Act", 180.0),
        (1, 3, "Three", "Act", 241.5),
        (1, 4, "Four", "Act", 199.0),
    ]
    match = hte.sequence_match(folder, release)
    assert match.strong and match.compared == 4 and match.matched == 4
    assert match.subject_position == 2 and match.subject_title == "Two"
    weak = hte.sequence_match(folder, [(1, 1, "One", "Act", 300.0), *release[1:]])
    assert weak.share == 0.75 and not weak.strong
    assert hte.toc_from_durations([2.0, 3.0]) == "1 2 525 150 300"
    assert hte.toc_from_durations([]) is None


def test_lyrics_overlap_and_title_phrases() -> None:
    lyrics = "Tell me where you going\nAnd where you have been\nWhen the dogs begin to smell her"
    heard = "where you going and where you have been when the dogs begin to smell"
    assert hte.lyric_overlap(heard, lyrics) > 0.6
    assert hte.lyric_overlap("completely different words sung here tonight", lyrics) < 0.1
    assert hte.lyric_overlap("hi", lyrics) == 0.0
    chorus = "take me home country roads " * 3 + "almost heaven west virginia"
    phrases = hte.title_phrases(chorus)
    assert phrases and "country roads" in phrases[0]


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        ("sci2003-09-26.flac16 d1t04.flac", "2003-09-26"),
        ("On the Road 12-28-02 San Francisco", "2002-12-28"),
        ("gd77-05-08d2t03.shn", "1977-05-08"),
        ("Greatest Hits 01 Plush.mp3", None),
    ],
)
def test_show_date(names: str, expected: str | None) -> None:
    assert hte.show_date(names) == expected


def test_show_track_matching_and_album() -> None:
    tracks = [("Alabama Getaway", 300.0), ("Close Your Eyes", 410.0), ("Jam", 600.0)]
    assert hte.match_show_track("Closer Your Eyes", 409.0, tracks) == 1
    assert hte.match_show_track("Search", 100.0, tracks) is None
    assert hte.show_album("2002-03-23", "Fillmore Auditorium", "Denver, CO") == (
        "2002-03-23 Fillmore Auditorium, Denver, CO"
    )


def test_backup_paths_stay_inside_the_backup_root() -> None:
    assert hte.backup_path(r"M:\Music\A\b.mp3", [r"M:\Music"], r"E:\Backup\Music") == (
        r"E:\Backup\Music\A\b.mp3"
    )
    assert hte.backup_path(r"Z:\Other\b.mp3", [r"M:\Music"], r"E:\Backup") is None
    assert hte.backup_path(r"M:\Music\..\x.mp3", [r"M:\Music"], r"E:\Backup") is None
    assert hte.backup_suggestion({"title": "Plush"}) is None
    found = hte.backup_suggestion({"title": "Plush", "artist": "STP", "album": "Core"})
    assert found is not None and "backup copy" in found.summary


def test_corroboration_needs_two_independent_sources() -> None:
    apple = hte.Suggestion("Apple", "catalog_identity", "Plush", "STP", "Core", "1992")
    apple_again = hte.Suggestion("Apple", "catalog_identity", "Plush", "STP", "Core", "1992")
    deezer = hte.Suggestion("Deezer", "catalog_identity", "Plush", "STP", "Core", "1992-09-29")
    single = hte.corroborated([apple, apple_again])
    assert single.values == {}
    both = hte.corroborated([apple, deezer])
    assert both.complete() and both.values["album"] == "Core"
    assert both.sources["album"] == ("Apple", "Deezer")
    lyrics = hte.Suggestion("Lyrics", "lyrics_match", "Plush", "STP", scope="identity")
    mixed = hte.corroborated([apple, lyrics])
    assert mixed.values.get("title") == "Plush" and "album" not in mixed.values


def test_evidence_never_changes_values_ranks_or_scores() -> None:
    lead = proposal(album="Thank You")
    second = proposal(rank=2, album="Core", release_date="1992-09-29", confidence_score=0.6)
    suggestions = [
        hte.Suggestion("Apple", "catalog_identity", "Plush", "Stone Temple Pilots", "Core", "1992"),
        hte.Suggestion(
            "Deezer", "catalog_identity", "Plush", "Stone Temple Pilots", "Core", "1992"
        ),
    ]
    out = hte.with_evidence([lead, second], suggestions, retrieved_at=NOW)
    for before, after in zip((lead, second), out, strict=True):
        assert (after.title, after.album, after.rank, after.confidence_score) == (
            before.title,
            before.album,
            before.rank,
            before.confidence_score,
        )
    lead_items = [item for item in out[0].evidence]
    assert any(item.kind == "corroborated_alternative" and not item.supports for item in lead_items)
    assert any("differs in album, date" in item.summary for item in lead_items)
    assert all(item.supports for item in out[1].evidence)
    assert hte.with_evidence([lead], [], retrieved_at=NOW) == (lead,)


# -- the service ------------------------------------------------------------------------------


class Catalog:
    def __init__(self, name: str, songs: Sequence[hte.CatalogSong]) -> None:
        self.name = name
        self._songs = songs
        self.asked = 0

    def songs(self, *, title: str, artist: str) -> Sequence[hte.CatalogSong]:
        self.asked += 1
        return self._songs


def facts(**changes: Any) -> hte.TrackFacts:
    base = hte.TrackFacts(
        path=r"M:\Music\Stone Temple Pilots\Core\02 Plush.mp3",
        title="Plush",
        artist="Stone Temple Pilots",
        duration_seconds=313.0,
        names=r"Core\02 Plush.mp3",
    )
    return replace(base, **changes)


def test_service_applies_under_the_threshold_only() -> None:
    catalog = Catalog(
        "Apple",
        [hte.CatalogSong("Apple", "Plush", "Stone Temple Pilots", "Core", "1992", 313.0)],
    )
    service = hte.HardTrackEvidence(catalogs=(catalog,), now=lambda: NOW)
    assert service.enabled
    assert service.applies([proposal(confidence_score=0.84)])
    assert not service.applies([proposal(confidence_score=0.9)])
    calibrated = replace(service, routing="calibrated")
    assert calibrated.applies([proposal(confidence_score=0.93)])
    high = [proposal(confidence_score=0.97)]
    assert service.annotate(facts(), high) == tuple(high)
    assert catalog.asked == 0
    out = service.annotate(facts(), [proposal()])
    assert catalog.asked == 1
    assert any(item.kind == "catalog_identity" for item in out[0].evidence)
    assert not hte.HardTrackEvidence().enabled


def test_service_gathers_every_enabled_source() -> None:
    @dataclass
    class Tracklists:
        def candidate_tracklists(self, *args: Any) -> Any:
            return [
                (
                    "Core",
                    "Stone Temple Pilots",
                    "1992-09-29",
                    [(1, n, f"T{n}", "Stone Temple Pilots", 200.0 + n) for n in range(1, 5)],
                )
            ]

    @dataclass
    class Shows:
        def show_tracks(self, *, artist: str, date: str) -> Any:
            assert date == "1993-05-08"
            return [("Stone Temple Pilots", "Venue", "City, ST", "stp1993", [("Plush", 313.0)])]

    @dataclass
    class Backup:
        def tags(self, path: str) -> Any:
            return {"title": "Plush", "artist": "Stone Temple Pilots", "album": "Core"}

    @dataclass
    class Lyrics:
        def transcript(self, path: str) -> str | None:
            return "and I feel that time's a wasting go where you going to now"

        def lyrics(self, *, title: str, artist: str, duration_seconds: float | None) -> str:
            return "And I feel that time's a wasting\\nWhere you going to now"

    folder = tuple(hte.FolderTrack(n, None, 200.0 + n, n == 2) for n in range(1, 5))
    service = hte.HardTrackEvidence(
        catalogs=(
            Catalog(
                "Apple",
                [hte.CatalogSong("Apple", "Plush", "Stone Temple Pilots", "Core", "1992", 313.0)],
            ),
        ),
        first_edition_dates=True,
        tracklists=Tracklists(),
        live_shows=Shows(),
        backup_tags=Backup(),
        lyrics=Lyrics(),
        now=lambda: NOW,
    )
    found = service.suggestions(
        facts(folder=folder, names=r"stp1993-05-08\d1t02 Plush.flac"),
        [proposal(album="Core", release_date=None)],
    )
    kinds = {item.kind for item in found}
    assert kinds == {
        "backup_tags",
        "catalog_identity",
        "first_edition_date",
        "album_sequence",
        "live_show",
        "lyrics_match",
    }


# -- runtime ----------------------------------------------------------------------------------


def test_runtime_is_off_by_default() -> None:
    settings = UserSettings()
    assert not runtime.any_source_enabled(settings)
    assert runtime.build_hard_track_evidence(settings, session_factory=None) is None
    assert runtime.threshold_of(settings) == 0.85
    assert runtime.threshold_of(UserSettings(research_hard_track_threshold="below_95")) == 0.95


def test_runtime_wires_catalogs_and_skips_missing_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    @dataclass
    class Match:
        title: str = "Plush"
        artist: str = "Stone Temple Pilots"
        album: str = "Core"
        release_date: str = "1992-09-29"
        duration_ms: int = 313_000
        provider_url: str | None = None
        collection_verified: bool = True

    class Gateway:
        provider_name = "Apple Music catalog"

        def search_original_albums(self, **_: Any) -> list[Match]:
            return [Match()]

    settings = UserSettings(research_catalog_identity_evidence="apple")
    monkeypatch.setattr(
        runtime, "track_facts", lambda _factory, inventory: facts(duration_seconds=313.0)
    )
    monkeypatch.setattr(runtime, "earliest_path_reader", lambda _factory: lambda path: path)
    annotate = runtime.build_hard_track_evidence(settings, None, apple=Gateway(), now=lambda: NOW)
    assert annotate is not None
    out = annotate(object(), (proposal(),))
    assert any(item.source == "Apple Music catalog" for item in out[0].evidence)
    # A source turned on without its gateway (the lyrics without a transcriber) adds nothing.
    lone = UserSettings(research_lyrics_evidence="lrclib")
    assert runtime.build_hard_track_evidence(lone, None) is None


def test_mirror_tags_read_a_backup_copy_read_only(tmp_path: Path) -> None:
    from mutagen.id3 import ID3, TALB, TIT2, TPE1

    from beatneat.audio.synthetic_media import mpeg_frames
    from beatneat.domain.genre_restore import parse_mirror_root

    library = tmp_path / "library"
    mirror = tmp_path / "mirror"
    copy = mirror / "Act" / "song.mp3"
    copy.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Plush"]))
    tags.add(TPE1(encoding=3, text=["Stone Temple Pilots"]))
    tags.add(TALB(encoding=3, text=["Core"]))
    tags.save(copy, v2_version=3)
    with copy.open("ab") as stream:
        stream.write(bytes(mpeg_frames(layer=3, frames=40, kbps=128)))
    before = copy.read_bytes()
    source = runtime.MirrorTags(
        [parse_mirror_root(f"{library}={mirror}")], earliest_path=lambda path: path
    )
    read = source.tags(str(library / "Act" / "song.mp3"))
    assert read is not None and read["album"] == "Core" and read["artist"] == "Stone Temple Pilots"
    assert copy.read_bytes() == before
    assert source.tags(str(library / "Act" / "missing.mp3")) is None


# -- calibration ------------------------------------------------------------------------------


def test_calibrated_map_is_monotone_and_routes() -> None:
    values = [cc.calibrated(score / 100) for score in range(0, 101)]
    assert values == sorted(values)
    assert cc.calibrated(0.95) == pytest.approx(0.852)
    assert cc.calibrated(0.10) == 0.0
    assert cc.routing_value(0.95, "score") == 0.95
    assert cc.routing_value(0.93, "calibrated") < 0.85
    assert cc.calibrated(0.5, ()) == 0.5


# -- providers --------------------------------------------------------------------------------


def test_lrclib_gets_searches_and_caches_text_only() -> None:
    record = {
        "id": 7,
        "trackName": "Plush",
        "artistName": "Stone Temple Pilots",
        "albumName": "Core",
        "duration": 313,
        "instrumental": False,
        "plainLyrics": "And I feel that time's a wasting",
    }
    transport = FakeTransport({"/api/get?": record, "/api/search?": [record, {"id": "x"}]})
    cache = MemoryCache()
    gateway = LrclibGateway(http_client=client(transport), now=lambda: NOW, cache=cache)
    found = gateway.lyrics(title="Plush", artist="Stone Temple Pilots", duration_seconds=313.2)
    assert found is not None and found.lyrics.startswith("And I feel")
    assert "duration=313" in transport.requests[0].url
    assert gateway.lyrics(title="Plush", artist="Stone Temple Pilots", duration_seconds=313.2)
    assert len(transport.requests) == 1
    results = gateway.search(query="time's a wasting")
    assert [item.record_id for item in results] == [7]
    assert gateway.search() == ()
    assert gateway.lyrics(title="", artist="X") is None
    missing = LrclibGateway(http_client=client(FakeTransport({})), now=lambda: NOW)
    assert missing.lyrics(title="Nothing", artist="Nobody") is None
    with pytest.raises(ValueError):
        LrclibGateway(http_client=client(FakeTransport({}), rate=2.0), now=lambda: NOW)


def test_live_music_archive_finds_a_show_and_its_tracks() -> None:
    search = {
        "response": {
            "docs": [
                {
                    "identifier": "sci2003-09-26.flac16",
                    "title": "String Cheese Incident Live at Venue on 2003-09-26",
                    "creator": "String Cheese Incident",
                    "date": "2003-09-26T00:00:00Z",
                    "venue": "Venue",
                    "coverage": "City, ST",
                },
                {"identifier": "bad id with spaces", "title": "x", "creator": "y"},
            ]
        }
    }
    files = {
        "result": [
            {
                "name": "d1t02.flac",
                "title": "Close Your Eyes >",
                "track": "2",
                "length": "410.5",
                "format": "Flac",
            },
            {
                "name": "d1t01.flac",
                "title": "Search",
                "track": "1",
                "length": "6:01",
                "format": "Flac",
            },
            {
                "name": "d1t01.mp3",
                "title": "Search",
                "track": "1",
                "length": "6:01",
                "format": "VBR MP3",
            },
            {"name": "info.txt", "format": "Text"},
        ]
    }
    transport = FakeTransport({"advancedsearch.php": search, "/metadata/": files})
    gateway = LiveMusicArchiveGateway(http_client=client(transport), now=lambda: NOW)
    shows = gateway.shows(artist="The String Cheese Incident", date="2003-09-26")
    assert [show.identifier for show in shows] == ["sci2003-09-26.flac16"]
    assert "The+String" not in transport.requests[0].url
    tracks = gateway.tracks("sci2003-09-26.flac16")
    assert [(t.title, t.track, t.length_seconds) for t in tracks] == [
        ("Search", "1", 361.0),
        ("Close Your Eyes", "2", 410.5),
    ]
    assert gateway.shows(artist="X", date="2003-9-26") == ()
    assert gateway.tracks("../etc") == ()
    assert parse_length("1:02:03") == 3723.0 and parse_length("x") is None
    assert clean_track_title("Alabama Getaway ->") == "Alabama Getaway"


def test_musicbrainz_tracklists_parse_and_search() -> None:
    release = {
        "id": RELEASE,
        "title": "Core",
        "date": "1992-09-29",
        "artist-credit": [{"name": "Stone Temple Pilots", "joinphrase": ""}],
        "release-group": {"id": "rg"},
        "media": [
            {
                "position": 1,
                "tracks": [
                    {
                        "position": 1,
                        "title": "Dead & Bloated",
                        "length": 310000,
                        "recording": {"id": "r1", "title": "Dead & Bloated"},
                    },
                    {"position": 2, "title": "Sex Type Thing", "length": None, "recording": {}},
                ],
            }
        ],
    }
    parsed = parse_tracklist(release)
    assert parsed is not None and parsed.title == "Core" and len(parsed.tracks) == 2
    assert parsed.tracks[0].length_seconds == 310.0 and parsed.tracks[1].length_seconds is None
    assert parse_tracklist({"id": "nope"}) is None
    transport = FakeTransport(
        {f"/release/{RELEASE}": release, "/release?": {"releases": [{"id": RELEASE}, {"id": "x"}]}}
    )
    gateway = MusicBrainzTracklistGateway(
        http_client=client(transport), base_url="https://musicbrainz.org/ws/2/", now=lambda: NOW
    )
    assert gateway.tracklist(RELEASE) is not None
    assert gateway.tracklist("not-an-id") is None
    assert gateway.search_release_ids(album="Core", artist="STP", track_count=12) == (RELEASE,)
    assert "tracks%3A12" in transport.requests[-1].url
    assert gateway.search_release_ids(album="", artist=None, track_count=None) == ()


def test_deep_research_seam_keeps_research_when_evidence_fails() -> None:
    from beatneat.application.deep_research_service import DeepResearchService

    service = DeepResearchService.__new__(DeepResearchService)
    proposals = (proposal(),)
    service._hard_track_evidence = None
    assert service._with_hard_track_evidence(object(), proposals) == proposals  # type: ignore[arg-type]

    def broken(*_: Any) -> Any:
        raise RuntimeError("offline")

    service._hard_track_evidence = broken
    assert service._with_hard_track_evidence(object(), proposals) == proposals  # type: ignore[arg-type]
    calls: list[int] = []

    def adds(_inventory: Any, items: tuple[CandidateProposal, ...]) -> Any:
        calls.append(len(items))
        return items

    service._hard_track_evidence = adds
    assert service._with_hard_track_evidence(object(), proposals) == proposals  # type: ignore[arg-type]
    assert service._with_hard_track_evidence(object(), ()) == ()  # type: ignore[arg-type]
    assert calls == [1]


def test_provider_runtime_builds_nothing_while_every_source_is_off() -> None:
    from beatneat.application.provider_runtime import _hard_track_evidence

    result = _hard_track_evidence(
        UserSettings(),
        session_factory=None,  # type: ignore[arg-type]
        cache=None,
        now=lambda: NOW,
        musicbrainz_base_url="https://musicbrainz.org/ws/2",
    )
    assert result is None


def test_store_song_searches_read_every_collection_kind() -> None:
    from beatneat.providers import store_songs
    from beatneat.providers.store_songs import AppleSongSearch

    # 0.8.59: Deezer is never asked to identify a song.
    assert not hasattr(store_songs, "DeezerSongSearch")

    apple_payload = {
        "results": [
            {
                "wrapperType": "track",
                "trackName": "Plush",
                "artistName": "Stone Temple Pilots",
                "collectionName": "Core",
                "releaseDate": "1992-09-29T07:00:00Z",
                "trackTimeMillis": 313000,
            },
            {"wrapperType": "collection", "collectionName": "x"},
        ]
    }
    apple = AppleSongSearch(
        http_client=client(FakeTransport({"itunes.apple.com/search": apple_payload}), rate=0.3),
        now=lambda: NOW,
    )
    songs = apple.songs(title="Plush", artist="Stone Temple Pilots")
    assert [(s.album, s.release_date, s.duration_seconds) for s in songs] == [
        ("Core", "1992-09-29", 313.0)
    ]
    with pytest.raises(ValueError):
        AppleSongSearch(http_client=client(FakeTransport({}), rate=1.0), now=lambda: NOW)
    assert apple.songs(title="", artist="x") == ()
    source = runtime.StoreSongs(apple)
    assert source.songs(title="Plush", artist="Stone Temple Pilots")[0].album == "Core"


def test_keyed_sources_plug_in_as_more_sources_with_mocks() -> None:
    """The designed options that need a key or payment (commercial recognition, Discogs search,
    an AI dossier) plug in as further sources: here mocked, two of them agreeing corroborate an
    alternative, one alone does not, and nothing changes the proposal."""

    recognition = Catalog(
        "Recognition (mock)",
        [
            hte.CatalogSong(
                "Recognition (mock)", "I Got Id", "Pearl Jam", "Merkin Ball", "1995", 313.0
            )
        ],
    )
    dossier = Catalog(
        "Web dossier (mock)",
        [
            hte.CatalogSong(
                "Web dossier (mock)", "I Got Id", "Pearl Jam", "Merkin Ball", "1995", 312.0
            )
        ],
    )
    lead = proposal(title="I Got Id", artist="Pearl Jam", album="Vs.", release_date="1993")
    one = hte.HardTrackEvidence(catalogs=(recognition,), now=lambda: NOW)
    alone = one.annotate(facts(title="I Got Id", artist="Pearl Jam"), [lead])
    assert not any(item.kind.startswith("corroborated") for item in alone[0].evidence)
    two = hte.HardTrackEvidence(catalogs=(recognition, dossier), now=lambda: NOW)
    both = two.annotate(facts(title="I Got Id", artist="Pearl Jam"), [lead])
    alternative = [item for item in both[0].evidence if item.kind == "corroborated_alternative"]
    assert alternative and "Merkin Ball" in alternative[0].summary
    assert (both[0].album, both[0].confidence_score) == (lead.album, lead.confidence_score)


def test_fingerprint_releases_suggest_the_earliest_official_album() -> None:
    rec = hte.FingerprintRecording(
        "Plush",
        "Stone Temple Pilots",
        (
            hte.ReleaseFact("Thank You", "2003", "Official", "Album", ("Compilation",), "2003"),
            hte.ReleaseFact("Core", "1992-09-29", "Official", "Album", (), "1992-09-29"),
            hte.ReleaseFact("Plush", "1993", "Official", "Single", (), "1993"),
            hte.ReleaseFact("Live", "1991", "Official", "Album", ("Live",), "1991"),
            hte.ReleaseFact("Bootleg", "1990", "Bootleg", "Album", (), "1990"),
        ),
    )
    other = hte.FingerprintRecording("Sex Type Thing", "Stone Temple Pilots", rec.releases)
    found = hte.fingerprint_release_suggestion([other, rec], title="Plush")
    assert found is not None and (found.album, found.date) == ("Core", "1992-09-29")
    assert hte.fingerprint_release_suggestion([], title="Plush") is None
    lone = hte.FingerprintRecording("Plush", "STP", (rec.releases[2],))
    assert hte.fingerprint_release_suggestion([lone], title="Plush") is None

    class Source:
        def recordings(self, path: str) -> list[hte.FingerprintRecording]:
            return [rec]

    service = hte.HardTrackEvidence(fingerprints=Source(), now=lambda: NOW)
    assert service.enabled
    kinds = {s.kind for s in service.suggestions(facts(), [proposal()])}
    assert kinds == {"fingerprint_release"}


def test_fingerprint_releases_read_stored_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    @dataclass
    class Release:
        title: str = "Core"
        date: str = "1992-09-29"
        status: str = "Official"
        primary_type: str = "Album"
        secondary_types: tuple[str, ...] = ()
        release_group_first_release_date: str = "1992-09-29"

    @dataclass
    class Recording:
        title: str = "Plush"
        artist_credit: str = "Stone Temple Pilots"
        releases: tuple[Release, ...] = (Release(),)

    class Gateway:
        def __init__(self) -> None:
            self.asked: list[str] = []

        def recording(self, recording_id: str) -> Recording:
            self.asked.append(recording_id)
            if recording_id == "bad":
                raise RuntimeError("missing")
            return Recording()

    class Session:
        def __enter__(self) -> Session:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def scalars(self, _statement: object) -> Any:
            class Result:
                def all(self) -> list[str]:
                    return [
                        json.dumps({"recording_ids": ["r1", "bad", "r1"], "score": 0.95}),
                        json.dumps({"recording_ids": ["weak"], "score": 0.5}),
                        "not json",
                    ]

            return Result()

    import beatneat.db.inventory_path_history as history

    @dataclass
    class Resolved:
        inventory_record_id: int = 7

    monkeypatch.setattr(history, "resolve_inventory_path", lambda _session, _path: Resolved())
    gateway = Gateway()
    source = runtime.FingerprintReleases(lambda: Session(), gateway)
    found = source.recordings(r"M:\Music\a.mp3")
    assert gateway.asked == ["r1", "bad"]
    assert [rec.title for rec in found] == ["Plush"]
    assert found[0].releases[0].group_first_date == "1992-09-29"


def test_runtime_store_choice_decides_which_stores_are_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    class Store:
        def __init__(self, name: str) -> None:
            self.name = name

        def songs(self, **_: Any) -> list[Any]:
            asked.append(self.name)
            return []

    monkeypatch.setattr(runtime, "track_facts", lambda _factory, inventory: facts())
    monkeypatch.setattr(runtime, "earliest_path_reader", lambda _factory: lambda path: path)
    for choice, first_edition, expected in (
        ("apple", "review", ["apple"]),
        # 0.8.59: a saved Apple and Deezer reads as Apple; Deezer is never
        # asked, and first-edition years never ask it either.
        ("apple_deezer", "off", ["apple"]),
        ("off", "review", ["apple"]),
    ):
        asked.clear()
        settings = UserSettings.model_validate(
            {
                "research_catalog_identity_evidence": choice,
                "research_catalog_first_edition_date": first_edition,
            }
        )
        annotate = runtime.build_hard_track_evidence(
            settings, None, apple=Store("apple"), now=lambda: NOW
        )
        assert annotate is not None
        annotate(object(), (proposal(),))
        assert asked == expected, choice


def test_untitled_taper_files_match_by_length_under_their_folder_act() -> None:
    assert hte.SHOW_FILE_CODE.fullmatch("gd77-05-08aud-d1t08")
    assert hte.SHOW_FILE_CODE.fullmatch("sci2016-07-16.akg481.t09")
    assert not hte.SHOW_FILE_CODE.fullmatch("Scarlet Begonias")
    tracks = [("Jam", 200.0), ("Scarlet Begonias", 301.0), ("Fire on the Mountain", 450.0)]
    assert hte.match_show_track("gd77-05-08aud-d1t08", 300.4, tracks) == 1
    assert hte.match_show_track(None, 300.4, tracks) == 1
    assert hte.match_show_track(None, 300.4, [*tracks, ("Encore", 300.9)]) is None
    assert hte.match_show_track(None, None, tracks) is None
    assert (
        hte.show_artist_from_path(
            r"M:\Music\Main Library\The String Cheese Incident\Boots\sci2004-03-13\flac16\t01.flac"
        )
        == "The String Cheese Incident"
    )
    assert hte.show_artist_from_path(
        r"M:\Music\Main Library\Grateful Dead\gd77-05-08\d1t08.shn"
    ) == ("Grateful Dead")
    assert hte.show_artist_from_path(r"M:\Music\Unsorted\gd77-05-08d1t08.shn") is None

    @dataclass
    class Shows:
        asked: list[str]

        def show_tracks(self, *, artist: str, date: str) -> Any:
            self.asked.append(artist)
            return [("Grateful Dead", "Barton Hall", "Ithaca, NY", "gd1977", tracks)]

    shows = Shows([])
    service = hte.HardTrackEvidence(live_shows=shows, now=lambda: NOW)
    found = service.suggestions(
        facts(
            path=r"M:\Music\Main Library\Grateful Dead\gd77-05-08\gd77-05-08d1t02.shn",
            title=None,
            artist=None,
            duration_seconds=300.4,
            names=r"gd77-05-08\gd77-05-08d1t02.shn",
        ),
        [],
    )
    assert shows.asked == ["Grateful Dead"]
    assert [(s.title, s.album) for s in found] == [
        ("Scarlet Begonias", "1977-05-08 Barton Hall, Ithaca, NY")
    ]
