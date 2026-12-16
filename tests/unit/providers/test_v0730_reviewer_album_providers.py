"""v0.7.30: provider searches for a reviewer-supplied album (MusicBrainz, Apple, Deezer, Discogs).

Answers are synthetic but shaped like the provider responses a sandbox measurement read for
the reviewed cases; nothing is contacted.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

import beatneat.application.provider_runtime as runtime
from beatneat.application.provider_runtime import create_artwork_discovery_service
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import ProviderCacheRecord
from beatneat.providers.deezer import DeezerArtworkGateway
from beatneat.providers.discogs import DiscogsMasterArtworkGateway
from beatneat.providers.http import HttpRequest, ProviderResponseError
from beatneat.providers.itunes import ItunesArtworkGateway
from beatneat.providers.musicbrainz import MusicBrainzGateway

_NOW = datetime(2026, 9, 30, tzinfo=UTC)
_APOSTROPHE = chr(0x2019)
_TOKEN = "fixture-token-not-a-secret"


class FakeJsonHttpClient:
    def __init__(self, responses: list[dict[str, object]], requests_per_second: float = 1.0):
        self.responses = responses
        self.requests: list[HttpRequest] = []
        self.requests_per_second = requests_per_second

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        return self.responses.pop(0)


class FakeCache:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str], ProviderCacheRecord] = {}

    def get(
        self, *, provider: str, key: str, now: datetime | None = None
    ) -> ProviderCacheRecord | None:
        record = self.records.get((provider, key))
        if record is not None and record.expires_at is not None and now is not None:
            return record if record.expires_at > now else None
        return record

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
            payload=json.loads(json.dumps(payload)),
            retrieved_at=retrieved_at or _NOW,
            expires_at=expires_at,
        )
        self.records[(provider, key)] = record
        return record


def _query(request: HttpRequest) -> dict[str, list[str]]:
    return parse_qs(urlsplit(request.url).query)


# ---- MusicBrainz ----------------------------------------------------------------------------


def _group(group_id: str, title: str, credit: str, date: str | None, *types: str) -> Any:
    return {
        "id": group_id,
        "title": title,
        "primary-type": types[0] if types else "Album",
        "secondary-types": list(types[1:]),
        "first-release-date": date,
        "artist-credit": [
            {
                "name": credit,
                "artist": {"id": "4a536dbf-8632-4cfd-b9ea-cdb35cb47c44", "name": credit},
            }
        ],
    }


def test_musicbrainz_album_search_returns_every_group_unfiltered() -> None:
    client = FakeJsonHttpClient(
        [
            {"release-groups": []},
            {
                "release-groups": [
                    _group(
                        "61015383-1bbb-3333-82c4-30e56a6e059d",
                        "No Quarter",
                        "The Jolly Rogers",
                        None,
                    ),
                    _group(
                        "96223279-d70a-3e8b-be19-3cddd9a772a8",
                        "No Quarter",
                        "Jimmy Page & Robert Plant",
                        "1994-11-07",
                        "Album",
                        "Live",
                    ),
                ]
            },
        ]
    )
    gateway = MusicBrainzGateway(http_client=client, cache=FakeCache(), now=lambda: _NOW)  # type: ignore[arg-type]

    assert gateway.search_album_release_groups(album="No Quarter", artist="Page & Plant") == ()
    hits = gateway.search_album_release_groups(album="No Quarter", limit=25)

    assert _query(client.requests[0])["query"] == [
        'releasegroup:"No Quarter" AND artist:"Page and Plant"'
    ]
    assert _query(client.requests[1])["query"] == ['releasegroup:"No Quarter"']
    assert _query(client.requests[1])["limit"] == ["25"]
    assert [(hit.title, hit.artist_credit, hit.year, hit.secondary_types) for hit in hits] == [
        ("No Quarter", "The Jolly Rogers", None, ()),
        ("No Quarter", "Jimmy Page & Robert Plant", 1994, ("Live",)),
    ]
    with pytest.raises(ValueError):
        gateway.search_album_release_groups(album="No Quarter", artist="Page & Plant", limit=25)


def test_musicbrainz_album_search_sends_typographic_apostrophes_as_ascii() -> None:
    client = FakeJsonHttpClient([{"release-groups": []}])
    gateway = MusicBrainzGateway(http_client=client, cache=FakeCache(), now=lambda: _NOW)  # type: ignore[arg-type]

    gateway.search_album_release_groups(
        album=f"He Ain{_APOSTROPHE}t Heavy, He{_APOSTROPHE}s My Brother", artist="The Hollies"
    )

    assert _query(client.requests[0])["query"] == [
        'releasegroup:"He Ain\'t Heavy, He\'s My Brother" AND artist:"The Hollies"'
    ]


def test_musicbrainz_dated_releases_carry_the_cover_art_archive_front_flag() -> None:
    group = "950c1bba-2855-3901-861a-82e5b5951f58"
    client = FakeJsonHttpClient(
        [
            {
                "release-count": 4,
                "releases": [
                    {
                        "id": "05257676-8a40-443f-9ca7-2e98f9a5458b",
                        "title": "The Kings Are Here and More",
                        "date": "2000-09-19",
                        "country": "CA",
                        "cover-art-archive": {"front": True, "artwork": True, "count": 4},
                    },
                    {
                        "id": "2a97fe41-c883-4a57-a610-463de5154d03",
                        "title": "The Kings Are Here and More",
                        "date": "",
                        "country": "US",
                        "cover-art-archive": {"front": True},
                    },
                    {
                        "id": "643c66b4-e90b-4f42-b44b-2814c83e19af",
                        "title": "The Kings Are Here",
                        "date": "1980",
                        "country": "CA",
                        "cover-art-archive": {"front": True, "count": 1},
                    },
                    {"id": "not-a-uuid", "title": "Broken", "date": "1980"},
                ],
            }
        ]
    )
    cache = FakeCache()
    gateway = MusicBrainzGateway(http_client=client, cache=cache, now=lambda: _NOW)  # type: ignore[arg-type]

    releases = gateway.release_group_dated_releases(group)
    again = gateway.release_group_dated_releases(group)

    assert len(client.requests) == 1
    query = _query(client.requests[0])
    assert query["release-group"] == [group] and query["status"] == ["official"]
    assert "inc" not in query
    assert releases == again
    assert [(item.release_id[:8], item.date, item.year, item.has_front) for item in releases] == [
        ("05257676", "2000-09-19", 2000, True),
        ("2a97fe41", None, None, True),
        ("643c66b4", "1980", 1980, True),
    ]


# ---- Apple and Deezer -----------------------------------------------------------------------


def _apple_album(collection_id: int, artist: str, album: str) -> dict[str, object]:
    return {
        "wrapperType": "collection",
        "collectionType": "Album",
        "collectionId": collection_id,
        "artistName": artist,
        "collectionName": album,
        "collectionViewUrl": f"https://music.apple.com/us/album/x/{collection_id}",
        "artworkUrl100": f"https://is1-ssl.mzstatic.com/image/thumb/Music/{collection_id}/100x100bb.jpg",
    }


def test_apple_searches_the_reviewers_album_without_a_song_fallback() -> None:
    client = FakeJsonHttpClient(
        [
            {
                "resultCount": 2,
                "results": [
                    _apple_album(
                        304323,
                        "John Barry",
                        "The Man With the Golden Gun (Original Motion Picture Soundtrack)",
                    ),
                    _apple_album(9, "John Barry", "Goldfinger"),
                ],
            }
        ],
        requests_per_second=2,
    )
    gateway = ItunesArtworkGateway(http_client=client, cache=FakeCache(), now=lambda: _NOW)  # type: ignore[arg-type]

    images = gateway.search_album(artist="John Barry", album="The Man With the Golden Gun")

    assert [image.image_id for image in images] == [304323]
    assert len(client.requests) == 1
    query = _query(client.requests[0])
    assert query["term"] == ["John Barry The Man With the Golden Gun"]
    assert query["entity"] == ["album"]
    assert gateway.search_album(artist="John Barry", album="The Man With the Golden Gun") == images
    assert len(client.requests) == 1  # cached


def test_apple_album_title_search_lists_the_acts_likeliest_album_first() -> None:
    client = FakeJsonHttpClient(
        [
            {"resultCount": 0, "results": []},
            {
                "resultCount": 3,
                "results": [
                    _apple_album(194633802, "NO_QUARTER", "No Quarter"),
                    _apple_album(
                        418819725, "Jimmy Page & Robert Plant", "No Quarter (2004 Reissue Version)"
                    ),
                    _apple_album(5, "Somebody", "No Quarter Given"),
                ],
            },
        ],
        requests_per_second=2,
    )
    gateway = ItunesArtworkGateway(http_client=client, cache=FakeCache(), now=lambda: _NOW)  # type: ignore[arg-type]

    images = gateway.search_album(artist="Page & Plant", album="No Quarter")

    assert [image.image_id for image in images] == [418819725, 194633802]
    assert _query(client.requests[1])["attribute"] == ["albumTerm"]
    assert _query(client.requests[1])["country"] == ["US"]


def test_apple_never_widens_a_one_word_album_to_other_acts() -> None:
    client = FakeJsonHttpClient(
        [
            {"resultCount": 0, "results": []},
            {"resultCount": 1, "results": [_apple_album(1, "Another Act", "Addict")]},
            {"resultCount": 0, "results": []},
        ],
        requests_per_second=2,
    )
    gateway = ItunesArtworkGateway(http_client=client, cache=FakeCache(), now=lambda: _NOW)  # type: ignore[arg-type]

    assert gateway.search_album(artist="The Act", album="Addict") == ()
    assert len(client.requests) == 3


def _deezer_album(album_id: int, artist: str, title: str) -> dict[str, object]:
    return {
        "id": album_id,
        "title": title,
        "artist": {"name": artist},
        "cover_xl": f"https://cdn-images.dzcdn.net/images/cover/{album_id:032x}/1000x1000-000000-80-0-0.jpg",
    }


def test_deezer_searches_the_reviewers_album_then_the_title_alone() -> None:
    client = FakeJsonHttpClient(
        [
            {"data": []},
            {
                "data": [
                    _deezer_album(1004532011, "Mission Range", "No Quarter"),
                    _deezer_album(7, "Jimmy Page & Robert Plant", "No Quarter: Unledded"),
                    _deezer_album(8, "Somebody", "No Quarter Given"),
                ]
            },
        ]
    )
    gateway = DeezerArtworkGateway(http_client=client, cache=FakeCache(), now=lambda: _NOW)  # type: ignore[arg-type]

    images = gateway.search_album(artist="Page & Plant", album="No Quarter")

    assert [image.image_id for image in images] == [7, 1004532011]
    # 0.8.36 (part RC): plain words (Deezer's artist filter finds nothing); the album filter
    # alone still works.
    assert _query(client.requests[0])["q"] == ["Page & Plant No Quarter"]
    assert _query(client.requests[1])["q"] == ['album:"No Quarter"']


def test_deezer_keeps_an_acts_album_and_skips_the_title_search() -> None:
    client = FakeJsonHttpClient(
        [{"data": [_deezer_album(365365, "The Kings", "The Kings Are Here")]}]
    )
    gateway = DeezerArtworkGateway(http_client=client, cache=FakeCache(), now=lambda: _NOW)  # type: ignore[arg-type]

    images = gateway.search_album(artist="The Kings", album="The Kings Are Here")

    assert [image.comment for image in images] == ["The Kings · The Kings Are Here"]
    assert len(client.requests) == 1


# ---- Discogs album masters ------------------------------------------------------------------


def _master_row(
    master_id: int, combined: str, year: object, *formats: str, image: bool = True
) -> dict[str, object]:
    return {
        "id": master_id,
        "master_id": master_id,
        "type": "master",
        "title": combined,
        "year": year,
        "format": list(formats or ("Vinyl", "LP", "Album")),
        "cover_image": (
            f"https://i.discogs.com/{master_id}/cover.jpeg"
            if image
            else "https://st.discogs.com/images/spacer.gif"
        ),
        "thumb": f"https://i.discogs.com/{master_id}/thumb.jpeg",
    }


def test_discogs_master_search_finds_the_album_named_for_its_hit() -> None:
    client = FakeJsonHttpClient(
        [
            {
                "results": [
                    _master_row(
                        688544, 'Sandy Posey - Sandy Posey Featuring "I Take It Back"', "1967"
                    ),
                    _master_row(
                        438471,
                        "Sandy Posey - I Take It Back / The Boy I Love",
                        "1967",
                        "Vinyl",
                        '7"',
                    ),
                    _master_row(
                        1954318, "Sandy Posey - I Take It Back", None, "Vinyl", '7"', "45 RPM"
                    ),
                    _master_row(9, "Sandy Posey - I Take It Back", "1967", image=False),
                ]
            }
        ]
    )
    cache = FakeCache()
    gateway = DiscogsMasterArtworkGateway(
        http_client=client,  # type: ignore[arg-type]
        cache=cache,  # type: ignore[arg-type]
        now=lambda: _NOW,
        token=_TOKEN,
    )

    images = gateway.search_album(artist="Sandy Posey", album="I Take It Back", year=1967)

    assert [image.image_id for image in images] == [688544 * 100 + 99]
    image = images[0]
    assert image.provider_url == "https://www.discogs.com/master/688544"
    assert image.comment == 'Sandy Posey · Sandy Posey Featuring "I Take It Back"'
    assert image.front and image.types == ("Front",)
    request = client.requests[0]
    assert request.headers["Authorization"] == f"Discogs token={_TOKEN}"
    query = _query(request)
    assert (query["type"], query["artist"], query["release_title"]) == (
        ["master"],
        ["Sandy Posey"],
        ["I Take It Back"],
    )
    # Every album master is cached; a second call (another album of the act) asks nothing new.
    assert gateway.search_album(artist="Sandy Posey", album="I Take It Back") == images
    assert len(client.requests) == 1
    assert _TOKEN not in json.dumps([record.payload for record in cache.records.values()])


def test_discogs_masters_nearest_year_first_and_a_much_later_one_is_another_album() -> None:
    client = FakeJsonHttpClient(
        [
            {
                "results": [
                    _master_row(
                        2035003,
                        "The Hollies - He Ain't Heavy ... He's My Brother (And Other Great Hits !)",
                        "1971",
                    ),
                    _master_row(407705, "The Hollies - He Ain't Heavy, He's My Brother", 1969),
                    _master_row(
                        5,
                        "The Hollies - He Ain't Heavy, He's My Brother",
                        "1992",
                        "CD",
                        "Compilation",
                    ),
                ]
            }
        ]
    )
    gateway = DiscogsMasterArtworkGateway(
        http_client=client,  # type: ignore[arg-type]
        cache=FakeCache(),  # type: ignore[arg-type]
        now=lambda: _NOW,
        token=_TOKEN,
    )

    album = f"He Ain{_APOSTROPHE}t Heavy, He{_APOSTROPHE}s My Brother"
    images = gateway.search_album(artist="The Hollies", album=album, year=1969)

    # The 1971 hits album is within two years and ranks after; the 1992 CD is another album.
    assert [image.image_id // 100 for image in images] == [407705, 2035003]
    assert _query(client.requests[0])["release_title"] == ["He Ain't Heavy, He's My Brother"]
    without_year = gateway.search_album(artist="The Hollies", album=album)
    assert [image.image_id // 100 for image in without_year] == [407705, 2035003, 5]


def test_discogs_master_search_requires_a_token_and_rejects_bad_answers() -> None:
    with pytest.raises(ValueError):
        DiscogsMasterArtworkGateway(
            http_client=FakeJsonHttpClient([]),  # type: ignore[arg-type]
            cache=FakeCache(),  # type: ignore[arg-type]
            now=lambda: _NOW,
            token=" ",
        )
    gateway = DiscogsMasterArtworkGateway(
        http_client=FakeJsonHttpClient([{"results": "nope"}]),  # type: ignore[arg-type]
        cache=FakeCache(),  # type: ignore[arg-type]
        now=lambda: _NOW,
        token=_TOKEN,
    )
    with pytest.raises(ProviderResponseError):
        gateway.search_album(artist="Act", album="Album")


def test_a_negative_master_answer_is_kept_only_briefly() -> None:
    client = FakeJsonHttpClient([{"results": []}])
    cache = FakeCache()
    gateway = DiscogsMasterArtworkGateway(
        http_client=client,  # type: ignore[arg-type]
        cache=cache,  # type: ignore[arg-type]
        now=lambda: _NOW,
        token=_TOKEN,
    )

    assert gateway.search_album(artist="Act", album="Album") == ()
    (record,) = cache.records.values()
    assert record.expires_at == _NOW + timedelta(hours=12)


# ---- runtime ---------------------------------------------------------------------------------


def test_the_master_search_is_wired_only_with_the_discogs_catalog_and_a_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    monkeypatch.setattr(runtime, "_discogs_token", lambda _settings: _TOKEN)

    enabled = create_artwork_discovery_service(
        session_factory,
        UserSettings(
            online_lookup_enabled=True,
            discogs_search_enabled=True,
            discogs_credential_ref="keyring:mp3-cleaner/discogs",
        ),
    )
    disabled = create_artwork_discovery_service(
        session_factory, UserSettings(online_lookup_enabled=True, discogs_search_enabled=False)
    )
    monkeypatch.setattr(runtime, "_discogs_token", lambda _settings: None)
    tokenless = create_artwork_discovery_service(
        session_factory, UserSettings(online_lookup_enabled=True, discogs_search_enabled=True)
    )

    assert [gateway.provider_name for gateway in enabled._album_master_gateways] == [  # type: ignore[attr-defined]
        "Discogs album master"
    ]
    assert disabled._album_master_gateways == ()  # type: ignore[attr-defined]
    assert tokenless._album_master_gateways == ()  # type: ignore[attr-defined]
