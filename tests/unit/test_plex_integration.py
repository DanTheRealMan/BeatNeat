from __future__ import annotations

import json
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from beatneat.application.plex_integration import (
    MAX_PLEX_ARTWORK_UPLOAD_BYTES,
    PlexClient,
    PlexIntegrationError,
    PlexLibrary,
    PlexPathMapper,
    PlexTrack,
    discover_mapping,
)


class FakeTransport:
    def __init__(self, responses: list[dict[str, object]]) -> None:
        self.responses = list(responses)
        self.requests: list[tuple[str, str, Mapping[str, str]]] = []

    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        _timeout: float,
        _maximum: int,
    ) -> bytes:
        self.requests.append((method, url, headers))
        return json.dumps(self.responses.pop(0)).encode()


def test_path_mapper_maps_drive_and_rejects_outside_path() -> None:
    mapper = PlexPathMapper("M:\\Music", "/share/Music")

    assert mapper.to_plex("m:\\Music\\Rock\\Track.mp3") == "/share/Music/Rock/Track.mp3"
    with pytest.raises(PlexIntegrationError, match="outside"):
        mapper.to_plex("M:\\Videos\\Track.mp3")


def test_client_discovers_music_library_and_does_not_put_token_in_url() -> None:
    transport = FakeTransport(
        [
            {
                "MediaContainer": {
                    "Directory": [
                        {
                            "key": "1",
                            "title": "Music",
                            "type": "artist",
                            "Location": [{"path": "/share/Music"}],
                        },
                        {"key": "2", "title": "Films", "type": "movie"},
                    ]
                }
            }
        ]
    )
    client = PlexClient("http://192.0.2.10:32400", token="secret-token", transport=transport)

    assert client.list_music_libraries() == (
        PlexLibrary(
            key="1",
            title="Music",
            library_type="artist",
            locations=("/share/Music",),
        ),
    )
    _, url, headers = transport.requests[0]
    assert "secret-token" not in url
    assert headers["X-Plex-Token"] == "secret-token"


def test_explicit_post_rename_probe_skips_unhelpful_catalog_fallback() -> None:
    transport = FakeTransport([{"MediaContainer": {"size": 0, "Metadata": []}}])
    client = PlexClient("http://192.0.2.10:32400", transport=transport)
    renamed = "/share/Music/Artist - Renamed Track.mp3"

    tracks = client.list_tracks_for_paths(
        "1",
        path_titles={renamed: "Renamed Track"},
        allow_catalog_fallback=False,
    )

    assert tracks == ()
    assert len(transport.requests) == 1
    assert "file=" in transport.requests[0][1]


def test_client_pages_tracks_and_compares_expected_metadata() -> None:
    transport = FakeTransport(
        [
            {
                "MediaContainer": {
                    "size": 1,
                    "totalSize": 1,
                    "Metadata": [
                        {
                            "ratingKey": "42",
                            "title": "Song",
                            "grandparentTitle": "Artist",
                            "parentTitle": "Original Album",
                            "year": 1982,
                            "thumb": "/library/metadata/42/thumb",
                            "Media": [{"Part": [{"file": "/share/Music/Rock/Song.mp3"}]}],
                        }
                    ],
                }
            }
        ]
    )
    client = PlexClient("http://192.0.2.10:32400", transport=transport)
    plex_path = "/share/Music/Rock/Song.mp3"

    tracks = client.list_tracks("1", wanted_paths={plex_path})
    comparison = client.compare(
        source_path="M:\\Music\\Rock\\Song.mp3",
        plex_path=plex_path,
        expected={
            "title": "Song",
            "artist": "Artist",
            "album": "Different Album",
            "date": "1982",
            "artwork": "present",
        },
        track=tracks[0],
    )

    assert comparison.status == "different"
    assert comparison.differences == {
        "artist": ("Artist", None),
        "album": ("Different Album", "Original Album"),
    }
    _, request_url, request_headers = transport.requests[0]
    request_query = parse_qs(urlparse(request_url).query)
    assert request_query["includeElements"] == ["Media,Part"]
    assert "file" in request_query["includeFields"][0].split(",")
    assert "X-Plex-Container-Start" not in request_query
    assert request_headers["X-Plex-Container-Start"] == "0"
    assert request_headers["X-Plex-Container-Size"] == "2000"


def test_client_reads_cached_rating_keys_in_one_fresh_bounded_request() -> None:
    transport = FakeTransport(
        [
            {
                "MediaContainer": {
                    "Metadata": [
                        {
                            "ratingKey": "41",
                            "title": "First",
                            "grandparentTitle": "Artist",
                            "parentTitle": "Album",
                            "Media": [{"Part": [{"file": "/share/Music/First.mp3"}]}],
                        },
                        {
                            "ratingKey": "42",
                            "title": "Second",
                            "grandparentTitle": "Artist",
                            "parentTitle": "Album",
                            "Media": [{"Part": [{"file": "/share/Music/Second.mp3"}]}],
                        },
                    ]
                }
            }
        ]
    )
    client = PlexClient("http://192.0.2.10:32400", transport=transport)

    tracks = client.list_tracks_by_rating_keys(["41", "42", "41"])

    assert [track.rating_key for track in tracks] == ["41", "42"]
    parsed = urlparse(transport.requests[0][1])
    assert parsed.path == "/library/metadata/41,42"
    query = parse_qs(parsed.query)
    assert query["includeElements"] == ["Media,Part"]
    assert query["skipRefresh"] == ["1"]


def test_client_pages_large_cached_rating_key_revalidation_in_parallel() -> None:
    class EmptyTransport:
        def __init__(self) -> None:
            self.requests: list[str] = []

        def __call__(
            self,
            _method: str,
            url: str,
            _headers: Mapping[str, str],
            _timeout: float,
            _maximum: int,
        ) -> bytes:
            self.requests.append(url)
            return b'{"MediaContainer":{"Metadata":[]}}'

    transport = EmptyTransport()
    client = PlexClient("http://192.0.2.10:32400", transport=transport)

    tracks = client.list_tracks_by_rating_keys([str(index) for index in range(10_001)])

    assert tracks == ()
    assert len(transport.requests) == 157
    assert all(
        len(urlparse(request).path.removeprefix("/library/metadata/").split(",")) <= 64
        for request in transport.requests
    )


def test_client_reads_track_artist_separately_from_album_artist() -> None:
    path = "/share/Music/Various Artists/Album/Song.mp3"
    transport = FakeTransport(
        [
            {
                "MediaContainer": {
                    "size": 1,
                    "totalSize": 1,
                    "Metadata": [
                        {
                            "ratingKey": "42",
                            "title": "Song",
                            "originalTitle": "Track Performer feat. Guest",
                            "grandparentTitle": "Album Owner",
                            "parentTitle": "Original Album",
                            "Media": [{"Part": [{"file": path}]}],
                        }
                    ],
                }
            }
        ]
    )
    client = PlexClient("http://192.0.2.10:32400", transport=transport)

    track = client.list_tracks("1", wanted_paths={path})[0]
    comparison = client.compare(
        source_path=path,
        plex_path=path,
        expected={
            "artist": "Track Performer feat. Guest",
            "album_artist": "Album Owner",
        },
        track=track,
    )

    assert track.artist == "Track Performer feat. Guest"
    assert track.album_artist == "Album Owner"
    assert comparison.status == "synchronized"


def test_client_does_not_mask_an_empty_track_artist_with_album_artist() -> None:
    path = "/share/Music/Frank Sinatra/Trilogy/Theme From New York, New York.mp3"
    transport = FakeTransport(
        [
            {
                "MediaContainer": {
                    "size": 1,
                    "totalSize": 1,
                    "Metadata": [
                        {
                            "ratingKey": "42",
                            "title": "Theme From New York, New York",
                            "grandparentTitle": "Frank Sinatra",
                            "parentTitle": "Trilogy: Past Present Future",
                            "Media": [{"Part": [{"file": path}]}],
                        }
                    ],
                }
            }
        ]
    )
    client = PlexClient("http://192.0.2.10:32400", transport=transport)

    track = client.list_tracks("1", wanted_paths={path})[0]
    comparison = client.compare(
        source_path=path,
        plex_path=path,
        expected={
            "artist": "Frank Sinatra",
            "album_artist": "Frank Sinatra",
        },
        track=track,
    )

    assert track.artist is None
    assert track.album_artist == "Frank Sinatra"
    assert comparison.status == "different"
    assert comparison.differences == {"artist": ("Frank Sinatra", None)}


def test_pms_v1_allowlists_file_and_part_before_exact_path_matching() -> None:
    """Model the live PMS contract that originally made every track look absent."""

    plex_path = "/share/Music/Pavlov\u2019s Dog - Lost in America.mp3"

    class PmsV1AllowlistTransport:
        def __call__(
            self,
            _method: str,
            url: str,
            _headers: Mapping[str, str],
            _timeout: float,
            _maximum: int,
        ) -> bytes:
            query = parse_qs(urlparse(url).query)
            fields = set(query.get("includeFields", [""])[0].split(","))
            elements = set(query.get("includeElements", [""])[0].split(","))
            part = {"file": plex_path} if "file" in fields and "Part" in elements else {}
            return json.dumps(
                {
                    "MediaContainer": {
                        "size": 1,
                        "totalSize": 1,
                        "Metadata": [
                            {
                                "ratingKey": "246341",
                                "parentRatingKey": "album-991",
                                "grandparentRatingKey": "artist-77",
                                "title": "Western Standard Time",
                                "grandparentTitle": "Starlite Orchestra and Choir",
                                "parentTitle": "Western Standard Time",
                                "Media": [{"Part": [part]}],
                            }
                        ],
                    }
                }
            ).encode()

    client = PlexClient("http://192.0.2.10:32400", transport=PmsV1AllowlistTransport())

    tracks = client.list_tracks_for_paths("1", path_titles={plex_path: None})

    assert len(tracks) == 1
    assert tracks[0].rating_key == "246341"
    assert tracks[0].parent_rating_key == "album-991"
    assert tracks[0].artist_rating_key == "artist-77"
    assert tracks[0].matched_path == plex_path


def test_client_matches_secondary_media_part_with_unicode_and_case_normalization() -> None:
    expected = "/share/Music/Beyoncé/Track.MP3"
    transport = FakeTransport(
        [
            {
                "MediaContainer": {
                    "size": 1,
                    "totalSize": 1,
                    "Metadata": [
                        {
                            "ratingKey": "42",
                            "title": "Track",
                            "grandparentTitle": "Artist",
                            "parentTitle": "Album",
                            "Media": [
                                {
                                    "Part": [
                                        {"file": "/share/Music/Other/Alternate.flac"},
                                        {"file": "/SHARE/music/Beyoncé/track.mp3"},
                                    ]
                                }
                            ],
                        }
                    ],
                }
            }
        ]
    )
    client = PlexClient("http://192.0.2.10:32400", transport=transport)

    tracks = client.list_tracks_for_paths("1", path_titles={expected: "Track"})

    assert len(tracks) == 1
    assert tracks[0].matched_path == unicodedata.normalize("NFC", expected)
    assert tracks[0].match_strategy == "canonical_path"
    assert tracks[0].file_paths == (
        "/share/Music/Other/Alternate.flac",
        "/SHARE/music/Beyoncé/track.mp3",
    )


@pytest.mark.parametrize(
    ("expected_artist", "plex_artist"),
    (
        ("Mike + The Mechanics", "Mike & The Mechanics"),
        ("The Motels", "Motels"),
        ("The Four Seasons", "The 4 Seasons"),
        ("Gilley\u2019s \u201cUrban Cowboy\u201d Band", "Gilley's Urban Cowboy Band"),
        ("100 Proof Aged in Soul", "100 Proof (Aged in Soul)"),
        (
            "Bobby \u2018Boris\u2019 Pickett & The Crypt Kickers",
            "Bobby (Boris) Pickett and The Crypt-Kickers",
        ),
    ),
)
def test_compare_treats_conservative_artist_display_aliases_as_equivalent(
    expected_artist: str, plex_artist: str
) -> None:
    path = "/share/Music/Artist/Track.mp3"
    client = PlexClient("http://192.0.2.10:32400", transport=FakeTransport([]))
    track = PlexTrack("42", path, "Track", plex_artist, "Album", "1981", True)

    comparison = client.compare(
        source_path=path,
        plex_path=path,
        expected={
            "title": "Track",
            "artist": expected_artist,
            "album": "Album",
            "date": "1981",
            "artwork": "present",
        },
        track=track,
    )

    assert comparison.status == "synchronized"
    assert comparison.differences == {}


@pytest.mark.parametrize(
    ("expected_artist", "plex_artist"),
    (
        ("Sérgio Mendes & Brasil '66", "Sérgio Mendes & Brasil '65"),
        ("Mama Cass Elliot", "Cass Elliot"),
        ("Robert John", "Bob Gallo"),
    ),
)
def test_compare_does_not_fold_spelling_or_membership_artist_differences(
    expected_artist: str, plex_artist: str
) -> None:
    path = "/share/Music/Artist/Track.mp3"
    client = PlexClient("http://192.0.2.10:32400", transport=FakeTransport([]))
    track = PlexTrack("42", path, "Track", plex_artist, "Album", "1981", True)

    comparison = client.compare(
        source_path=path,
        plex_path=path,
        expected={"artist": expected_artist},
        track=track,
    )

    assert comparison.status == "different"
    assert comparison.differences["artist"] == (expected_artist, plex_artist)


def test_compare_ignores_only_a_catalog_year_volume_album_suffix() -> None:
    path = "/share/Music/Artist/Track.mp3"
    client = PlexClient("http://192.0.2.10:32400", transport=FakeTransport([]))
    track = PlexTrack(
        "42",
        path,
        "Track",
        "Artist",
        "High Life: 20 Original Top Hits",
        "1981",
        True,
    )

    equivalent = client.compare(
        source_path=path,
        plex_path=path,
        expected={"album": "High Life: 20 Original Top Hits [1981-1]"},
        track=track,
    )
    distinct = client.compare(
        source_path=path,
        plex_path=path,
        expected={"album": "High Life: 20 Original Top Hits [Deluxe]"},
        track=track,
    )

    assert equivalent.status == "synchronized"
    assert distinct.status == "different"


def test_compare_accepts_provider_aliases_only_for_the_album_artist() -> None:
    path = "/share/Music/Artist/Track.mp3"
    client = PlexClient("http://192.0.2.10:32400", transport=FakeTransport([]))
    track = PlexTrack(
        "42",
        path,
        "Track",
        "Provider Credit",
        "Album",
        "1981",
        True,
        album_artist="Provider Credit",
    )

    without_alias = client.compare(
        source_path=path,
        plex_path=path,
        expected={"album_artist": "Primary Artist"},
        track=track,
    )
    with_alias = client.compare(
        source_path=path,
        plex_path=path,
        expected={"album_artist": "Primary Artist"},
        track=track,
        expected_album_artist_aliases=("Provider Credit",),
    )
    # 0.7.8: the track's own credit is written verbatim ("Stairsteps" is not "The Five
    # Stairsteps"), so an alias never makes a different Track Artist synchronized.
    track_artist = client.compare(
        source_path=path,
        plex_path=path,
        expected={"artist": "Primary Artist"},
        track=track,
        expected_artist_aliases=("Provider Credit",),
    )

    assert without_alias.status == "different"
    assert with_alias.status == "synchronized"
    assert track_artist.status == "different"


def test_compare_reports_different_artwork_content_when_both_tracks_have_a_cover() -> None:
    path = "/share/Music/Artist/Track.mp3"
    client = PlexClient("http://192.0.2.10:32400", transport=FakeTransport([]))
    track = PlexTrack("42", path, "Track", "Artist", "Album", "1981", True)

    comparison = client.compare(
        source_path=path,
        plex_path=path,
        expected={"artwork": "present"},
        track=track,
        artwork_equivalent=False,
    )

    assert comparison.status == "different"
    assert comparison.differences["artwork"] == (
        "present · media image",
        "present · different Plex image",
    )


def test_client_matches_one_qnap_root_alias_by_unique_relative_suffix() -> None:
    expected = "/share/CACHEDEV1_DATA/Media/Music/Artist/Song.mp3"
    alias = "/share/Media/Music/Artist/Song.mp3"
    track = PlexTrack("42", alias, "Song", "Artist", "Album", "1982", True)

    class AliasClient(PlexClient):
        def __init__(self) -> None:
            super().__init__("http://192.0.2.10:32400", transport=FakeTransport([]))

        def list_tracks(self, *_args: object, **_kwargs: object) -> tuple[PlexTrack, ...]:
            return (track,)

    matched = AliasClient().list_tracks_for_paths(
        "1",
        path_titles={expected: "Song"},
    )

    assert len(matched) == 1
    assert matched[0].matched_path == expected
    assert matched[0].match_strategy == "unique_relative_path"


def test_client_finds_mistagged_plex_track_by_smart_punctuation_path_fallback() -> None:
    """A wrong Plex title must not hide a physically matching library file."""

    expected = "/share/Music/Unfiled/M-P/Pavlov's Dog - Lost in America.mp3"
    plex_path = "/share/Music/Unfiled/M-P/Pavlov\u2019s Dog - Lost in America.mp3"
    transport = FakeTransport(
        [
            {
                "MediaContainer": {
                    "size": 1,
                    "totalSize": 1,
                    "Metadata": [
                        {
                            "ratingKey": "8675309",
                            "title": "Western Standard Time",
                            "grandparentTitle": "Starlite Orchestra and Choir",
                            "parentTitle": "Western Standard Time",
                            "Media": [{"Part": [{"file": plex_path}]}],
                        }
                    ],
                }
            },
        ]
    )
    client = PlexClient("http://192.0.2.10:32400", transport=transport)

    matched = client.list_tracks_for_paths(
        "1",
        path_titles={expected: None},
    )

    assert len(matched) == 1
    assert matched[0].rating_key == "8675309"
    assert matched[0].matched_path == expected
    assert matched[0].match_strategy == "canonical_punctuation_path"
    assert len(transport.requests) == 1
    request_query = parse_qs(urlparse(transport.requests[0][1]).query)
    assert request_query["file"] == [expected]
    assert "file" in request_query["includeFields"][0].split(",")
    comparison = client.compare(
        source_path="M:\\Music\\Unfiled\\M-P\\Pavlov's Dog - Lost in America.mp3",
        plex_path=expected,
        expected={
            "title": "Lost in America",
            "artist": "Pavlov's Dog",
            "album": "Lost in America",
            "date": None,
            "artwork": "present",
        },
        track=matched[0],
    )
    assert comparison.status == "different"
    assert comparison.differences["artist"] == (
        "Pavlov's Dog",
        None,
    )


def test_client_pages_without_optional_total_size_until_physical_path_is_found() -> None:
    """Plex may omit totalSize; a target beyond page one must still be discovered."""

    expected = "/share/Music/Unfiled/M-P/Pavlov\u2019s Dog - Lost in America.mp3"
    transport = FakeTransport(
        [
            {"MediaContainer": {"size": 0, "Metadata": []}},
            {
                "MediaContainer": {
                    "offset": 0,
                    "size": 1,
                    "Metadata": [
                        {
                            "ratingKey": "first-page",
                            "title": "Unrelated",
                            "Media": [{"Part": [{"file": "/share/Music/A/Unrelated.mp3"}]}],
                        }
                    ],
                }
            },
            {
                "MediaContainer": {
                    "offset": 1,
                    "size": 1,
                    "Metadata": [
                        {
                            "ratingKey": "target-page",
                            "title": "Western Standard Time",
                            "grandparentTitle": "Starlite Orchestra and Choir",
                            "Media": [{"Part": [{"file": expected}]}],
                        }
                    ],
                }
            },
        ]
    )
    client = PlexClient("http://192.0.2.10:32400", transport=transport)

    matched = client.list_tracks_for_paths(
        "1",
        path_titles={expected: None},
    )

    assert [track.rating_key for track in matched] == ["target-page"]
    fallback_headers = [request[2] for request in transport.requests[1:]]
    assert [headers["X-Plex-Container-Start"] for headers in fallback_headers] == ["0", "1"]


def test_client_fails_closed_when_plex_repeats_an_unbounded_page() -> None:
    repeated_page = {
        "MediaContainer": {
            "offset": 0,
            "size": 1,
            "Metadata": [
                {
                    "ratingKey": "repeated",
                    "title": "Unrelated",
                    "Media": [{"Part": [{"file": "/share/Music/A/Unrelated.mp3"}]}],
                }
            ],
        }
    }
    client = PlexClient(
        "http://192.0.2.10:32400",
        transport=FakeTransport([repeated_page, repeated_page]),
    )

    with pytest.raises(PlexIntegrationError, match="repeated a paginated track response"):
        client.list_tracks("1", wanted_paths={"/share/Music/Z/Target.mp3"})


def test_client_refuses_ambiguous_smart_punctuation_path_matches() -> None:
    expected = "/share/Music/Artist/Pavlov\u02bcs Dog - Lost in America.mp3"
    tracks = (
        PlexTrack(
            "41",
            "/share/Music/Artist/Pavlov's Dog - Lost in America.mp3",
            "Wrong One",
            "Wrong Artist",
            "A",
            None,
            True,
        ),
        PlexTrack(
            "42",
            "/share/Music/Artist/Pavlov\u2019s Dog - Lost in America.mp3",
            "Wrong Two",
            "Wrong Artist",
            "B",
            None,
            True,
        ),
    )

    class AmbiguousPunctuationClient(PlexClient):
        def __init__(self) -> None:
            super().__init__("http://192.0.2.10:32400", transport=FakeTransport([]))

        def list_tracks(self, *_args: object, **_kwargs: object) -> tuple[PlexTrack, ...]:
            return tracks

    assert (
        AmbiguousPunctuationClient().list_tracks_for_paths(
            "1",
            path_titles={expected: "Lost in America"},
        )
        == ()
    )


def test_client_keeps_same_filename_alias_candidates_for_safe_suffix_resolution() -> None:
    expected = "/share/CACHEDEV1_DATA/Media/Music/Artist/Song.mp3"
    alias = "/share/Media/Music/Artist/Song.mp3"
    transport = FakeTransport(
        [
            {
                "MediaContainer": {
                    "size": 1,
                    "totalSize": 1,
                    "Metadata": [
                        {
                            "ratingKey": "42",
                            "title": "Song",
                            "Media": [{"Part": [{"file": alias}]}],
                        }
                    ],
                }
            }
        ]
    )
    client = PlexClient("http://192.0.2.10:32400", transport=transport)

    candidates = client.list_tracks("1", wanted_paths={expected})

    assert [track.file_path for track in candidates] == [alias]


def test_large_path_lookup_resolves_qnap_aliases_instead_of_returning_raw_candidates() -> None:
    expected_paths = tuple(
        f"/share/CACHEDEV1_DATA/Media/Music/Artist/Song-{index:02d}.mp3" for index in range(17)
    )
    candidates = tuple(
        PlexTrack(
            str(index),
            expected.replace("/CACHEDEV1_DATA", ""),
            f"Song {index}",
            "Artist",
            "Album",
            "1982",
            True,
        )
        for index, expected in enumerate(expected_paths)
    )

    class LargeAliasClient(PlexClient):
        def __init__(self) -> None:
            super().__init__("http://192.0.2.10:32400", transport=FakeTransport([]))

        def list_tracks(self, *_args: object, **_kwargs: object) -> tuple[PlexTrack, ...]:
            return candidates

    matched = LargeAliasClient().list_tracks_for_paths(
        "1",
        path_titles={path: f"Song {index}" for index, path in enumerate(expected_paths)},
    )

    assert len(matched) == 17
    assert all(track.match_strategy == "unique_relative_path" for track in matched)
    assert [track.matched_path for track in matched] == list(expected_paths)


def test_client_refuses_an_ambiguous_relative_path_alias() -> None:
    expected = "/share/CACHEDEV1_DATA/Media/Music/Artist/Song.mp3"
    tracks = (
        PlexTrack("41", "/volume1/Music/Artist/Song.mp3", "Song", "Artist", "A", None, True),
        PlexTrack("42", "/volume2/Music/Artist/Song.mp3", "Song", "Artist", "B", None, True),
    )

    class AmbiguousClient(PlexClient):
        def __init__(self) -> None:
            super().__init__("http://192.0.2.10:32400", transport=FakeTransport([]))

        def list_tracks(self, *_args: object, **_kwargs: object) -> tuple[PlexTrack, ...]:
            return tracks

    assert AmbiguousClient().list_tracks_for_paths("1", path_titles={expected: "Song"}) == ()


def test_client_accepts_empty_success_bodies_for_targeted_full_scan_and_item_refresh() -> None:
    class EmptyCommandTransport:
        def __init__(self) -> None:
            self.requests: list[tuple[str, str]] = []

        def __call__(
            self,
            method: str,
            url: str,
            _headers: Mapping[str, str],
            _timeout: float,
            _maximum: int,
        ) -> bytes:
            self.requests.append((method, url))
            return b""

    transport = EmptyCommandTransport()
    client = PlexClient("http://192.0.2.10:32400", token="secret-token", transport=transport)

    client.scan_directory("1", "/share/Music/Rock")
    client.scan_library("1")
    client.refresh_item("42")

    assert transport.requests == [
        ("GET", "http://192.0.2.10:32400/library/sections/1/refresh?path=%2Fshare%2FMusic%2FRock"),
        ("GET", "http://192.0.2.10:32400/library/sections/1/refresh"),
        ("PUT", "http://192.0.2.10:32400/library/metadata/42/refresh"),
    ]


def test_client_lists_complete_album_membership_and_merges_exact_duplicate_parents() -> None:
    class AlbumTransport:
        def __init__(self) -> None:
            self.requests: list[tuple[str, str, Mapping[str, str]]] = []

        def __call__(
            self,
            method: str,
            url: str,
            headers: Mapping[str, str],
            _timeout: float,
            _maximum: int,
        ) -> bytes:
            self.requests.append((method, url, headers))
            if method == "PUT":
                return b""
            return json.dumps(
                {
                    "MediaContainer": {
                        "size": 2,
                        "totalSize": 2,
                        "Metadata": [
                            {
                                "ratingKey": "track-1",
                                "parentRatingKey": "album-1",
                                "grandparentRatingKey": "artist-1",
                                "title": "First",
                                "originalTitle": "Artist",
                                "grandparentTitle": "Artist",
                                "parentTitle": "Album",
                                "originallyAvailableAt": "1982-01-01",
                                "Media": [{"Part": [{"file": "/music/First.mp3"}]}],
                            },
                            {
                                "ratingKey": "track-2",
                                "parentRatingKey": "album-1",
                                "grandparentRatingKey": "artist-1",
                                "title": "Second",
                                "originalTitle": "Artist",
                                "grandparentTitle": "Artist",
                                "parentTitle": "Album",
                                "originallyAvailableAt": "1982-01-01",
                                "Media": [{"Part": [{"file": "/music/Second.mp3"}]}],
                            },
                        ],
                    }
                }
            ).encode()

    transport = AlbumTransport()
    client = PlexClient("http://192.0.2.10:32400", transport=transport)

    tracks = client.list_album_tracks("album-1")
    client.merge_metadata_items("album-1", ["album-2", "album-3", "album-2"])

    assert [track.rating_key for track in tracks] == ["track-1", "track-2"]
    assert transport.requests[0][2]["X-Plex-Container-Size"] == "10000"
    method, raw_url, _headers = transport.requests[1]
    parsed = urlparse(raw_url)
    assert method == "PUT"
    assert parsed.path == "/library/metadata/album-1/merge"
    assert parse_qs(parsed.query) == {"ids": ["album-2,album-3"]}


def test_client_refuses_partial_album_membership_before_merge_planning() -> None:
    client = PlexClient(
        "http://192.0.2.10:32400",
        transport=FakeTransport(
            [
                {
                    "MediaContainer": {
                        "size": 1,
                        "totalSize": 2,
                        "Metadata": [
                            {
                                "ratingKey": "track-1",
                                "Media": [{"Part": [{"file": "/music/First.mp3"}]}],
                            }
                        ],
                    }
                }
            ]
        ),
    )

    with pytest.raises(PlexIntegrationError, match="complete bounded album membership"):
        client.list_album_tracks("album-1")


def test_client_updates_exact_track_fields_and_locks_them_without_local_metadata_policy() -> None:
    class EmptyCommandTransport:
        def __init__(self) -> None:
            self.requests: list[tuple[str, str]] = []

        def __call__(
            self,
            method: str,
            url: str,
            _headers: Mapping[str, str],
            _timeout: float,
            _maximum: int,
        ) -> bytes:
            self.requests.append((method, url))
            return b""

    transport = EmptyCommandTransport()
    client = PlexClient("http://192.0.2.10:32400", token="secret-token", transport=transport)

    client.update_track_metadata(
        "1",
        "42",
        values={
            "title": "Steppin' Out",
            "artist": "Joe Jackson",
            "album_artist": "Joe Jackson",
            "album": "Night and Day",
            "date": "1982-06-25",
        },
    )

    method, raw_url = transport.requests[0]
    parsed = urlparse(raw_url)
    query = parse_qs(parsed.query)
    assert method == "PUT"
    assert parsed.path == "/library/sections/1/all"
    assert query == {
        "type": ["10"],
        "id": ["42"],
        "includeExternalMedia": ["1"],
        "title.value": ["Steppin' Out"],
        "title.locked": ["1"],
        "originalTitle.value": ["Joe Jackson"],
        "originalTitle.locked": ["1"],
        "artist.title.value": ["Joe Jackson"],
        "album.title.value": ["Night and Day"],
        "originallyAvailableAt.value": ["1982-06-25"],
        "originallyAvailableAt.locked": ["1"],
    }


def test_client_normalizes_year_dates_and_smart_punctuation_for_plex_edits() -> None:
    class EmptyCommandTransport:
        def __init__(self) -> None:
            self.url = ""

        def __call__(
            self,
            _method: str,
            url: str,
            _headers: Mapping[str, str],
            _timeout: float,
            _maximum: int,
        ) -> bytes:
            self.url = url
            return b""

    transport = EmptyCommandTransport()
    client = PlexClient("http://192.0.2.10:32400", transport=transport)

    client.update_track_metadata(
        "1",
        "42",
        values={
            "artist": "Pavlov\u2019s Dog",
            "album_artist": "Pavlov\u2019s Dog",
            "album": "Lost in America",
            "date": "1993",
        },
    )

    query = parse_qs(urlparse(transport.url).query)
    # 0.7.46: the track Artist keeps the tag's exact punctuation; reparenting stays ASCII.
    assert query["originalTitle.value"] == ["Pavlov\u2019s Dog"]
    assert query["artist.title.value"] == ["Pavlov's Dog"]
    assert query["album.title.value"] == ["Lost in America"]
    assert query["originallyAvailableAt.value"] == ["1993-01-01"]
    assert "artist.title.locked" not in query
    assert "album.title.locked" not in query


def test_client_treats_smart_punctuation_and_year_precision_as_synchronized() -> None:
    client = PlexClient("http://192.0.2.10:32400", transport=FakeTransport([]))
    track = PlexTrack(
        "42",
        "/music/Pavlov's Dog.mp3",
        "Lost in America",
        "Pavlov's Dog",
        "Lost in America",
        "1993-01-01",
        True,
    )

    comparison = client.compare(
        source_path="M:\\Music\\Pavlov\u2019s Dog.mp3",
        plex_path="/music/Pavlov's Dog.mp3",
        expected={
            "title": "Lost in America",
            "artist": "Pavlov\u2019s Dog",
            "album": "Lost in America",
            "date": "1993",
            "artwork": "present",
        },
        track=track,
    )

    assert comparison.status == "synchronized"
    assert comparison.differences == {}


def test_client_updates_track_artist_without_reparenting_album() -> None:
    class EmptyCommandTransport:
        def __init__(self) -> None:
            self.url = ""

        def __call__(
            self,
            _method: str,
            url: str,
            _headers: Mapping[str, str],
            _timeout: float,
            _maximum: int,
        ) -> bytes:
            self.url = url
            return b""

    transport = EmptyCommandTransport()
    client = PlexClient("http://192.0.2.10:32400", transport=transport)

    client.update_track_metadata("1", "42", values={"artist": "Track Performer"})

    query = parse_qs(urlparse(transport.url).query)
    assert query["originalTitle.value"] == ["Track Performer"]
    assert query["originalTitle.locked"] == ["1"]
    assert query["includeExternalMedia"] == ["1"]
    assert "artist.title.value" not in query
    assert "album.title.value" not in query


@pytest.mark.parametrize(
    ("values", "error_type", "message"),
    [
        ({"genre": "Rock"}, ValueError, "Unsupported Plex metadata fields"),
        ({}, ValueError, "at least one changed field"),
        ({"album_artist": "Artist"}, ValueError, "must include both values"),
        ({"title": "   "}, ValueError, "empty or exceeds"),
        ({"title": 1982}, TypeError, "must be text"),
        ({"date": "1993/01/01"}, ValueError, "release date"),
    ],
)
def test_client_rejects_unsafe_or_incomplete_metadata_updates(
    values: Mapping[str, object],
    error_type: type[Exception],
    message: str,
) -> None:
    client = PlexClient("http://192.0.2.10:32400", transport=FakeTransport([]))

    with pytest.raises(error_type, match=message):
        client.update_track_metadata("1", "42", values=values)  # type: ignore[arg-type]


def test_client_reads_official_library_refreshing_state() -> None:
    transport = FakeTransport(
        [
            {
                "MediaContainer": {
                    "Directory": [
                        {"key": "1", "type": "artist", "refreshing": True},
                        {"key": "2", "type": "artist", "refreshing": False},
                    ]
                }
            }
        ]
    )
    client = PlexClient("http://192.0.2.10:32400", token="secret-token", transport=transport)

    assert client.library_is_scanning("1") is True


@pytest.mark.parametrize(
    ("refreshing", "expected"),
    [(1, True), (0, False), (" yes ", True), ("false", False), (None, False)],
)
def test_client_normalizes_library_refreshing_representations(
    refreshing: object,
    expected: bool,
) -> None:
    transport = FakeTransport(
        [{"MediaContainer": {"Directory": [{"key": "1", "refreshing": refreshing}]}}]
    )

    assert (
        PlexClient("http://192.0.2.10:32400", transport=transport).library_is_scanning("1")
        is expected
    )


def test_client_rejects_invalid_or_missing_library_refreshing_state() -> None:
    invalid = PlexClient(
        "http://192.0.2.10:32400",
        transport=FakeTransport([{"MediaContainer": {"Directory": "invalid"}}]),
    )
    missing = PlexClient(
        "http://192.0.2.10:32400",
        transport=FakeTransport(
            [{"MediaContainer": {"Directory": [{"key": "2", "refreshing": False}]}}]
        ),
    )

    with pytest.raises(PlexIntegrationError, match="invalid library response"):
        invalid.library_is_scanning("1")
    with pytest.raises(PlexIntegrationError, match="no longer available"):
        missing.library_is_scanning("1")


def test_client_compares_missing_and_already_synchronized_tracks() -> None:
    client = PlexClient("http://192.0.2.10:32400", transport=FakeTransport([]))
    expected = {
        "title": " Song ",
        "artist": "Artist",
        "album": "Album",
        "date": "1981",
        "artwork": "present",
    }

    missing = client.compare(
        source_path="M:\\Music\\Song.mp3",
        plex_path="/share/Music/Song.mp3",
        expected=expected,
        track=None,
    )
    synchronized = client.compare(
        source_path="M:\\Music\\Song.mp3",
        plex_path="/share/Music/Song.mp3",
        expected=expected,
        track=PlexTrack(
            "42",
            "/share/Music/Song.mp3",
            "song",
            "Artist",
            "Album",
            "1981",
            True,
        ),
    )

    assert missing.status == "not_in_plex"
    assert missing.rating_key is None
    assert synchronized.status == "synchronized"
    assert synchronized.differences == {}


def test_client_validates_and_fetches_same_origin_artwork() -> None:
    class ArtworkTransport:
        def __init__(self) -> None:
            self.request: tuple[str, str, Mapping[str, str], int] | None = None

        def __call__(
            self,
            method: str,
            url: str,
            headers: Mapping[str, str],
            _timeout: float,
            maximum: int,
        ) -> bytes:
            self.request = (method, url, headers, maximum)
            return b"image"

    transport = ArtworkTransport()
    client = PlexClient("http://192.0.2.10:32400", token="token", transport=transport)

    assert client.artwork_bytes("/library/metadata/42/thumb", maximum_bytes=1024) == b"image"
    assert transport.request is not None
    assert transport.request[0:2] == (
        "GET",
        "http://192.0.2.10:32400/library/metadata/42/thumb",
    )
    assert transport.request[2]["X-Plex-Token"] == "token"
    assert transport.request[3] == 1024
    with pytest.raises(PlexIntegrationError, match="reference is invalid"):
        client.artwork_bytes("https://example.test/cover.jpg", maximum_bytes=1024)
    with pytest.raises(ValueError, match="size limit"):
        client.artwork_bytes("/library/metadata/42/thumb", maximum_bytes=0)


def test_client_uploads_embedded_artwork_to_the_exact_plex_item() -> None:
    requests: list[tuple[str, str, Mapping[str, str], bytes]] = []

    def upload(
        method: str,
        url: str,
        headers: Mapping[str, str],
        _timeout: float,
        _maximum: int,
        body: bytes,
    ) -> bytes:
        requests.append((method, url, headers, body))
        return b""

    client = PlexClient(
        "http://192.0.2.10:32400",
        token="token",
        transport=FakeTransport([]),
        upload_transport=upload,
    )

    client.set_item_artwork("42", b"jpeg-bytes", "image/jpeg")

    assert len(requests) == 1
    method, url, headers, body = requests[0]
    assert method == "POST"
    assert url == "http://192.0.2.10:32400/library/metadata/42/posters"
    assert headers["Content-Type"] == "image/jpeg"
    assert headers["Content-Length"] == str(len(body))
    assert headers["X-Plex-Token"] == "token"
    assert body == b"jpeg-bytes"
    with pytest.raises(ValueError, match="JPEG, PNG, or WebP"):
        client.set_item_artwork("42", b"gif", "image/gif")
    with pytest.raises(ValueError, match="between 1 byte"):
        client.set_item_artwork("42", b"", "image/jpeg")
    with pytest.raises(ValueError, match="10 MB"):
        client.set_item_artwork("42", b"x" * (MAX_PLEX_ARTWORK_UPLOAD_BYTES + 1), "image/jpeg")


def test_client_clears_only_supported_plex_metadata_fields() -> None:
    class EmptyCommandTransport:
        def __init__(self) -> None:
            self.url = ""

        def __call__(
            self,
            _method: str,
            url: str,
            _headers: Mapping[str, str],
            _timeout: float,
            _maximum: int,
        ) -> bytes:
            self.url = url
            return b""

    transport = EmptyCommandTransport()
    client = PlexClient("http://192.0.2.10:32400", transport=transport)

    client.clear_track_metadata("1", "42", fields=["album", "date"])

    query = parse_qs(urlparse(transport.url).query, keep_blank_values=True)
    assert query["album.title.value"] == [""]
    assert query["originallyAvailableAt.value"] == [""]
    assert query["originallyAvailableAt.locked"] == ["1"]
    with pytest.raises(ValueError, match="Only Plex album and date"):
        client.clear_track_metadata("1", "42", fields=["artist"])


def test_discover_mapping_uses_first_matching_reachable_root(tmp_path: Path) -> None:
    music_root = tmp_path / "Music"
    music_root.mkdir()
    library = PlexLibrary(
        key="1",
        title="Music",
        library_type="artist",
        locations=("/share/Other", "/share/Music"),
    )

    assert discover_mapping(
        library,
        candidate_windows_roots=(str(tmp_path / "missing"), str(music_root)),
    ) == (str(music_root), "/share/Music")


def test_small_path_lookup_uses_parallel_title_filters_and_exact_paths() -> None:
    first_path = "/share/Music/Artist/First.mp3"
    second_path = "/share/Music/Artist/Second.mp3"
    tracks = {
        "First": PlexTrack("1", first_path, "First", "Artist", "Album", "1981", True),
        "Second": PlexTrack("2", second_path, "Second", "Artist", "Album", "1981", True),
    }

    class RecordingClient(PlexClient):
        def __init__(self) -> None:
            super().__init__("http://192.0.2.10:32400", transport=FakeTransport([]))
            self.titles: list[str | None] = []

        def list_tracks(
            self,
            _library_key: str,
            *,
            wanted_paths: set[str] | None = None,
            title: str | None = None,
            file_path: str | None = None,
            is_cancelled: object = None,
        ) -> tuple[PlexTrack, ...]:
            self.titles.append(title or file_path)
            track = next(
                (candidate for candidate in tracks.values() if candidate.file_path == file_path),
                None,
            )
            return (track,) if track is not None else ()

    client = RecordingClient()

    progress: list[tuple[int, int | None, str]] = []
    # The per-file exact-path queries (0.7.58: what a folder lookup leaves unresolved).
    found = client.list_tracks_for_paths(
        "1",
        path_titles={first_path: "First", second_path: "Second"},
        progress=lambda completed, total, strategy: progress.append((completed, total, strategy)),
        group_by_folder=False,
    )

    assert [track.rating_key for track in found] == ["1", "2"]
    assert [track.match_strategy for track in found] == ["exact_path", "exact_path"]
    assert set(client.titles) == {first_path, second_path}
    assert progress[-1] == (2, 2, "exact_path")


def test_large_path_lookup_uses_bounded_indexed_path_batches() -> None:
    paths = tuple(f"/share/Music/Artist/Song-{index:03d}.mp3" for index in range(130))

    class RecordingClient(PlexClient):
        def __init__(self) -> None:
            super().__init__("http://192.0.2.10:32400", transport=FakeTransport([]))
            self.file_queries: list[str] = []
            self.catalog_queries = 0

        def list_tracks(
            self,
            _library_key: str,
            *,
            wanted_paths: set[str] | None = None,
            title: str | None = None,
            file_path: str | None = None,
            is_cancelled: object = None,
        ) -> tuple[PlexTrack, ...]:
            if file_path is None:
                self.catalog_queries += 1
                return ()
            self.file_queries.append(file_path)
            index = paths.index(file_path)
            return (
                PlexTrack(
                    str(index),
                    file_path,
                    f"Song {index}",
                    "Artist",
                    "Album",
                    "1981",
                    True,
                ),
            )

    client = RecordingClient()
    progress: list[tuple[int, int | None, str]] = []

    # The per-file exact-path batches (0.7.58: what a folder lookup leaves unresolved).
    found = client.list_tracks_for_paths(
        "1",
        path_titles={path: f"Song {index}" for index, path in enumerate(paths)},
        progress=lambda completed, total, strategy: progress.append((completed, total, strategy)),
        group_by_folder=False,
    )

    assert [track.matched_path for track in found] == list(paths)
    assert set(client.file_queries) == set(paths)
    assert client.catalog_queries == 0
    assert progress[-1] == (len(paths), len(paths), "exact_path")


def test_targeted_path_lookup_falls_back_to_full_exact_path_scan() -> None:
    path = "/share/Music/Artist/Renamed In Plex.mp3"
    track = PlexTrack("1", path, "Different Plex Title", "Artist", "Album", "1981", True)

    class FallbackClient(PlexClient):
        def __init__(self) -> None:
            super().__init__("http://192.0.2.10:32400", transport=FakeTransport([]))
            self.titles: list[str | None] = []

        def list_tracks(
            self,
            _library_key: str,
            *,
            wanted_paths: set[str] | None = None,
            title: str | None = None,
            file_path: str | None = None,
            is_cancelled: object = None,
        ) -> tuple[PlexTrack, ...]:
            self.titles.append(title or file_path)
            if file_path is not None:
                return ()
            return (track,) if title is None and track.file_path in (wanted_paths or set()) else ()

    client = FallbackClient()

    found = client.list_tracks_for_paths("1", path_titles={path: "Old MP3 Title"})

    assert len(found) == 1
    assert found[0].rating_key == track.rating_key
    assert found[0].matched_path == path
    assert found[0].match_strategy == "exact_path"
    assert client.titles == [path, "Old MP3 Title", None]


def test_client_allows_https_but_rejects_public_plain_http() -> None:
    PlexClient("https://plex.example.test", transport=FakeTransport([]))
    with pytest.raises(ValueError, match="private network"):
        PlexClient("http://8.8.8.8:32400", transport=FakeTransport([]))


def test_track_title_and_artist_keep_the_tags_exact_punctuation_in_plex() -> None:
    """0.7.46: "Bachman<U+2013>Turner Overdrive" reached Plex as "Bachman-Turner Overdrive" on 7
    tracks and split the artist's spelling again."""

    class EmptyCommandTransport:
        def __init__(self) -> None:
            self.urls: list[str] = []

        def __call__(
            self,
            _method: str,
            url: str,
            _headers: Mapping[str, str],
            _timeout: float,
            _maximum: int,
        ) -> bytes:
            self.urls.append(url)
            return b""

    transport = EmptyCommandTransport()
    client = PlexClient("http://192.0.2.10:32400", transport=transport)
    bto = "Bachman\u2013Turner Overdrive"
    title = "Takin\u2019 Care of Business"

    client.update_track_metadata("1", "288839", values={"title": title, "artist": bto})
    client.update_track_metadata(
        "1",
        "288840",
        values={"artist": bto, "album_artist": bto, "album": "Bachman\u2013Turner Overdrive II"},
    )

    scalar = parse_qs(urlparse(transport.urls[0]).query)
    assert scalar["title.value"] == [title]
    assert scalar["originalTitle.value"] == [bto]
    assert scalar["title.locked"] == ["1"] and scalar["originalTitle.locked"] == ["1"]
    assert "artist.title.value" not in scalar
    reparent = parse_qs(urlparse(transport.urls[1]).query)
    assert reparent["originalTitle.value"] == [bto]
    # The reparenting fields keep the ASCII display punctuation of the 0.6.11 route.
    assert reparent["artist.title.value"] == ["Bachman-Turner Overdrive"]
    assert reparent["album.title.value"] == ["Bachman-Turner Overdrive II"]
    assert "artist.title.locked" not in reparent and "album.title.locked" not in reparent

    # Plex now shows the exact spelling, and the folded comparison calls it synchronized;
    # an ASCII credit written before 0.7.46 is no false difference either.
    for shown in (bto, "Bachman-Turner Overdrive"):
        comparison = client.compare(
            source_path=r"M:\Music\BTO\Takin.mp3",
            plex_path="/music/BTO/Takin.mp3",
            expected={"title": title, "artist": bto, "album_artist": bto},
            track=PlexTrack(
                "288839",
                "/music/BTO/Takin.mp3",
                title,
                shown,
                None,
                None,
                True,
                album_artist=bto,
            ),
        )
        assert comparison.status == "synchronized", shown
        assert comparison.differences == {}
