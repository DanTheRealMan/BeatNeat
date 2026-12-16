"""Bounded iTunes album-catalog artwork parsing and caching."""

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from beatneat.db.repositories import ProviderCacheRecord
from beatneat.providers.http import HttpRequest, ProviderResponseError
from beatneat.providers.itunes import ItunesArtworkGateway, ItunesOriginalAlbumGateway

_NOW = datetime(2026, 7, 29, tzinfo=UTC)


def test_an_explicit_cover_storefront_stays_separate_from_default_cached_results():
    cache = FakeCache()
    empty = {"resultCount": 0, "results": []}
    default_client = FakeJsonHttpClient(responses=[empty], requests_per_second=1)
    default = ItunesArtworkGateway(http_client=default_client, cache=cache, now=lambda: _NOW)
    assert default.lookup_collection(402, artist="Fixture Artist", album="First Album") == ()
    client = FakeJsonHttpClient(responses=[empty] * 3, requests_per_second=1)
    configured = ItunesArtworkGateway(
        http_client=client, cache=cache, now=lambda: _NOW, storefront_country="jp"
    )
    assert configured.lookup_collection(402, artist="Fixture Artist", album="First Album") == ()
    assert configured.lookup_collection(402, artist="Fixture Artist", album="First Album") == ()
    assert configured.search_album(artist="Fixture Artist", album="First Album") == ()
    assert len(client.requests) == 3
    assert all(
        parse_qs(urlsplit(request.url).query)["country"] == ["JP"] for request in client.requests
    )
    assert len(default_client.requests) == 1


@pytest.mark.parametrize("unrelated_first", [False, True])
def test_unrelated_search_title_cannot_poison_valid_album_with_long_artist(unrelated_first):
    from beatneat.providers.itunes import _parse_original_album_results

    valid = {
        "wrapperType": "track",
        "kind": "song",
        "trackId": 101,
        "collectionId": 201,
        "trackName": "Fixture Song",
        "artistName": "Fixture Artist",
        "collectionName": "First Album",
        "trackCount": 10,
        "discCount": 1,
        "releaseDate": "1980-01-01T00:00:00Z",
        "collectionViewUrl": "https://music.apple.com/us/album/first/201",
    }
    unrelated = dict(
        valid, trackId=102, collectionId=202, trackName="Different Song", artistName="A" * 312
    )
    rows = [unrelated, valid] if unrelated_first else [valid, unrelated]
    result = _parse_original_album_results(
        {"resultCount": 2, "results": rows},
        expected_title="Fixture Song",
        expected_artist="Fixture Artist",
        retrieved_at=_NOW,
        from_cache=False,
        limit=5,
    )
    assert len(result) == 1 and result[0].song_entity_id == "itunes-track-101"


@pytest.mark.parametrize(
    "field,value",
    [
        ("artistName", "A" * 312),
        ("trackId", True),
        ("trackCount", 0),
        ("collectionViewUrl", "http://127.0.0.1/album/201"),
    ],
)
def test_matching_search_result_still_fails_closed_on_invalid_fields(field, value):
    from beatneat.providers.itunes import _parse_original_album_results

    row = {
        "wrapperType": "track",
        "kind": "song",
        "trackId": 101,
        "collectionId": 201,
        "trackName": "Fixture Song",
        "artistName": "Fixture Artist",
        "collectionName": "First Album",
        "trackCount": 10,
        "discCount": 1,
        "releaseDate": "1980-01-01T00:00:00Z",
        "collectionViewUrl": "https://music.apple.com/us/album/first/201",
    }
    row[field] = value
    with pytest.raises(ProviderResponseError):
        _parse_original_album_results(
            {"resultCount": 1, "results": [row]},
            expected_title="Fixture Song",
            expected_artist="Fixture Artist",
            retrieved_at=_NOW,
            from_cache=False,
            limit=5,
        )


@pytest.mark.parametrize(
    "defect", [None, "id", "artist", "album", "edition", "duplicate", "url", "type", "missing"]
)
def test_exact_collection_artwork_never_widens_to_another_release(defect):
    row = {
        "wrapperType": "collection",
        "collectionType": "Album",
        "collectionId": 402,
        "artistName": "Fixture Artist",
        "collectionName": "First Album",
        "collectionViewUrl": "https://music.apple.com/us/album/first/402",
        "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/Music/cover/100x100bb.jpg",
    }
    if defect == "id":
        row["collectionId"] = 403
    if defect == "artist":
        row["artistName"] = "Unrelated Artist"
    if defect == "album":
        row["collectionName"] = "Greatest Hits"
    if defect == "edition":
        row["collectionName"] = "First Album (Deluxe)"
    if defect == "url":
        row["collectionViewUrl"] = "https://music.apple.com/us/album/first/403"
    if defect == "type":
        row["collectionType"] = "Music Video"
    rows = [] if defect == "missing" else [row, row] if defect == "duplicate" else [row]
    client = FakeJsonHttpClient(
        responses=[{"resultCount": len(rows), "results": rows}], requests_per_second=1
    )
    cache = FakeCache()
    gateway = ItunesArtworkGateway(http_client=client, cache=cache, now=lambda: _NOW)
    if defect in {"duplicate", "url", "id"}:
        with pytest.raises(ProviderResponseError):
            gateway.lookup_collection(402, artist="Fixture Artist", album="First Album")
    else:
        images = gateway.lookup_collection(402, artist="Fixture Artist", album="First Album")
        assert len(images) == (1 if defect is None else 0)
        assert (
            gateway.lookup_collection(402, artist="Fixture Artist", album="First Album") == images
        )
    assert len(client.requests) == 1
    assert client.requests[0].url == "https://itunes.apple.com/lookup?id=402&country=US"


@pytest.mark.parametrize("collection_id", [True, 0, -1, 2**63, "402"])
def test_exact_collection_artwork_rejects_invalid_ids_before_network(collection_id):
    client = FakeJsonHttpClient(responses=[], requests_per_second=1)
    gateway = ItunesArtworkGateway(http_client=client, cache=FakeCache(), now=lambda: _NOW)
    with pytest.raises(ValueError):
        gateway.lookup_collection(collection_id, artist="Fixture Artist", album="First Album")
    assert not client.requests


class FakeJsonHttpClient:
    def __init__(self, *, responses: list[dict[str, object]], requests_per_second: float) -> None:
        self._responses = responses
        self.requests_per_second = requests_per_second
        self.requests: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        return self._responses.pop(0)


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
            payload=payload,
            retrieved_at=retrieved_at or _NOW,
            expires_at=expires_at,
        )
        self.records[(provider, key)] = record
        return record


def test_exact_collection_revalidates_cached_identity_and_retries_expired_negative():
    row = {
        "wrapperType": "collection",
        "collectionType": "Album",
        "collectionId": 402,
        "artistName": "Fixture Artist",
        "collectionName": "First Album",
        "collectionViewUrl": "https://music.apple.com/us/album/first/402",
        "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/Music/cover/100x100bb.jpg",
    }
    now = [_NOW]
    client = FakeJsonHttpClient(
        responses=[
            {"resultCount": 0, "results": []},
            {"resultCount": 1, "results": [row]},
            {"resultCount": 1, "results": [row]},
        ],
        requests_per_second=1,
    )
    cache = FakeCache()
    gateway = ItunesArtworkGateway(http_client=client, cache=cache, now=lambda: now[0])
    assert gateway.lookup_collection(402, artist="Fixture Artist", album="First Album") == ()
    assert gateway.lookup_collection(402, artist="Fixture Artist", album="First Album") == ()
    assert len(client.requests) == 1
    now[0] += timedelta(hours=7)
    assert len(gateway.lookup_collection(402, artist="Fixture Artist", album="First Album")) == 1
    # Another Review context cannot reuse the positive entry for different album cues.
    assert gateway.lookup_collection(402, artist="Fixture Artist", album="Other Album") == ()
    assert len(client.requests) == 3
    # Stored payloads are untrusted and must be revalidated, even on a positive cache hit.
    row["collectionId"] = 403
    with pytest.raises(ProviderResponseError, match="ID differs"):
        gateway.lookup_collection(402, artist="Fixture Artist", album="First Album")
    assert len(client.requests) == 3


def test_itunes_artwork_album_match_ignores_optional_leading_article() -> None:
    client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": 402,
                        "artistName": "Mike + The Mechanics",
                        "collectionName": "Living Years",
                        "collectionViewUrl": "https://music.apple.com/us/album/living-years/402",
                        "artworkUrl100": (
                            "https://is1-ssl.mzstatic.com/image/thumb/Music/cover/100x100bb.jpg"
                        ),
                    }
                ],
            }
        ],
        requests_per_second=2.0,
    )

    images = ItunesArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search(
        artist="Mike and The Mechanics",
        album="The Living Years",
        title=None,
    )

    assert len(images) == 1
    assert images[0].comment == "Mike + The Mechanics · Living Years"
    assert len(client.requests) == 1


def test_itunes_search_returns_normalized_provider_owned_front_artwork() -> None:
    client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": 1440833098,
                        "artistName": "Nirvana",
                        "collectionName": "Nevermind",
                        "collectionViewUrl": "https://music.apple.com/us/album/nevermind/1440833098?uo=4",
                        "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/Music125/v4/a/b/c/cover/100x100bb.jpg",
                    }
                ],
            }
        ],
        requests_per_second=1.0,
    )
    gateway = ItunesArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    )

    images = gateway.search(artist="Nirvana", album="Nevermind", title=None)

    assert len(images) == 1
    image = images[0]
    assert image.image_id == 1440833098
    assert image.provider_name == "Apple iTunes"
    assert image.provider_url == "https://music.apple.com/us/album/nevermind/1440833098"
    assert image.image_url.endswith("/3000x3000bb.jpg")
    # 0.7.69: previewed at 600 px (the true size up to 600), the 100 px thumbnail kept.
    assert image.preferred_thumbnail_url.endswith("/600x600bb.jpg")
    assert image.preferred_thumbnail_dimension == 600
    assert dict(image.thumbnail_urls)["100"].endswith("/100x100bb.jpg")
    assert client.requests[0].url.startswith("https://itunes.apple.com/search?")
    assert "Nirvana" in client.requests[0].url


def test_itunes_search_rechecks_a_stale_negative_when_catalog_artwork_appears() -> None:
    cache = FakeCache()
    empty_client = FakeJsonHttpClient(
        responses=[{"resultCount": 0, "results": []} for _ in range(4)],
        requests_per_second=2.0,
    )
    ItunesArtworkGateway(
        http_client=empty_client,
        cache=cache,
        now=lambda: _NOW,
    ).search(artist="Afterhere", album="Addict", title="All Along the Watchtower")

    refreshed_client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": 1838305991,
                        "artistName": "Afterhere, Berenice Scott & Glenn Gregory",
                        "collectionName": "Addict",
                        "collectionViewUrl": ("https://music.apple.com/us/album/addict/1838305991"),
                        "artworkUrl100": (
                            "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/a/b/c/100x100bb.jpg"
                        ),
                    }
                ],
            }
        ],
        requests_per_second=2.0,
    )
    images = ItunesArtworkGateway(
        http_client=refreshed_client,
        cache=cache,
        now=lambda: _NOW + timedelta(hours=7),
    ).search(artist="Afterhere", album="Addict", title="All Along the Watchtower")

    assert [image.image_id for image in images] == [1838305991]
    assert len(refreshed_client.requests) == 1


@pytest.mark.parametrize(
    ("expected_artist", "catalog_artist"),
    [
        ("Afterhere", "Afterhere, Berenice Scott & Glenn Gregory"),
        ("Tom Morello", "Tom Morello feat. Portugal. The Man"),
    ],
)
def test_itunes_search_accepts_catalog_collaborators_after_the_primary_artist(
    expected_artist: str, catalog_artist: str
) -> None:
    client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": 1838305991,
                        "artistName": catalog_artist,
                        "collectionName": "Addict",
                        "collectionViewUrl": "https://music.apple.com/us/album/addict/1838305991",
                        "artworkUrl100": (
                            "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/a/b/c/100x100bb.jpg"
                        ),
                    }
                ],
            }
        ],
        requests_per_second=2.0,
    )

    images = ItunesArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search(artist=expected_artist, album="Addict", title="Track")

    assert [image.image_id for image in images] == [1838305991]


def test_itunes_album_only_fallback_rejects_unrelated_generic_one_word_album() -> None:
    unrelated = {
        "resultCount": 1,
        "results": [
            {
                "wrapperType": "collection",
                "collectionType": "Album",
                "collectionId": 1780000001,
                "artistName": "Unrelated Artist",
                "collectionName": "Addict",
                "collectionViewUrl": "https://music.apple.com/us/album/addict/1780000001",
                "artworkUrl100": (
                    "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/x/y/z/100x100bb.jpg"
                ),
            }
        ],
    }
    client = FakeJsonHttpClient(
        responses=[{"resultCount": 0, "results": []}, unrelated, unrelated],
        requests_per_second=2.0,
    )

    images = ItunesArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search(artist="Afterhere", album="Addict", title=None)

    assert images == ()
    assert len(client.requests) == 3


def test_itunes_search_returns_michael_kiwanuka_love_and_hate_artwork() -> None:
    client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": 1440832200,
                        "artistName": "Michael Kiwanuka",
                        "collectionName": "Love & Hate",
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/love-hate/1440832200?uo=4"
                        ),
                        "artworkUrl100": (
                            "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/a/b/c/100x100bb.jpg"
                        ),
                    }
                ],
            }
        ],
        requests_per_second=1.0,
    )

    images = ItunesArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search(artist="Michael Kiwanuka", album="Love & Hate", title="Love & Hate")

    assert [image.image_id for image in images] == [1440832200]
    assert images[0].image_url.endswith("/3000x3000bb.jpg")


def test_itunes_original_album_search_keeps_artist_album_and_rejects_various_artists() -> None:
    client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 3,
                "results": [
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "trackId": 101,
                        "collectionId": 201,
                        "trackName": "Steppin' Out",
                        "artistName": "Joe Jackson",
                        "collectionArtistName": "Various Artists",
                        "collectionName": "New Wave Hits of the 80s",
                        "collectionViewUrl": "https://music.apple.com/us/album/new-wave/201?i=101&uo=4",
                        "releaseDate": "1982-06-01T12:00:00Z",
                        "trackCount": 23,
                        "primaryGenreName": "Pop",
                    },
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "trackId": 102,
                        "collectionId": 202,
                        "trackName": "Steppin' Out",
                        "artistName": "Joe Jackson",
                        "collectionName": "Night and Day",
                        "collectionViewUrl": "https://music.apple.com/us/album/night-and-day/202?i=102&uo=4",
                        "releaseDate": "1982-06-25T07:00:00Z",
                        "trackCount": 9,
                        "primaryGenreName": "Pop",
                    },
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "trackId": 103,
                        "collectionId": 203,
                        "trackName": "Steppin' Out",
                        "artistName": "Joe Jackson",
                        "collectionName": "Steppin' Out",
                        "collectionViewUrl": "https://music.apple.com/us/album/steppin-out/203?i=103&uo=4",
                        "releaseDate": "1982-06-01T12:00:00Z",
                        "trackCount": 2,
                        "primaryGenreName": "Pop",
                    },
                ],
            }
        ],
        requests_per_second=2.0,
    )
    cache = FakeCache()
    gateway = ItunesOriginalAlbumGateway(
        http_client=client,
        cache=cache,
        now=lambda: _NOW,
    )

    matches = gateway.search_original_albums(title="Steppin' Out", artist="Joe Jackson", limit=5)

    assert [match.album for match in matches] == ["Night and Day"]
    assert matches[0].release_date == "1982-06-25"
    assert matches[0].provider_key == "itunes"
    assert matches[0].source_url == "https://music.apple.com/us/album/night-and-day/202"
    cached = gateway.search_original_albums(title="Steppin' Out", artist="Joe Jackson", limit=5)
    assert cached[0].from_cache
    assert cached[0].album == "Night and Day"
    assert len(client.requests) == 1


def test_itunes_original_album_search_prefers_the_living_years_over_later_collection() -> None:
    client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 3,
                "results": [
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "trackId": 301,
                        "collectionId": 401,
                        "trackName": "The Living Years",
                        "artistName": "Mike + The Mechanics",
                        "collectionArtistName": "Mike + The Mechanics",
                        "collectionName": "Hits (Remastered)",
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/the-singles/401?i=301&uo=4"
                        ),
                        "releaseDate": "2014-01-01T12:00:00Z",
                        "trackCount": 18,
                        "primaryGenreName": "Rock",
                    },
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "trackId": 302,
                        "collectionId": 402,
                        "trackName": "The Living Years",
                        "artistName": "Mike + The Mechanics",
                        "collectionArtistName": "Mike + The Mechanics",
                        "collectionName": "Living Years",
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/living-years/402?i=302&uo=4"
                        ),
                        "releaseDate": "1988-10-28T12:00:00Z",
                        "trackCount": 10,
                        "primaryGenreName": "Rock",
                    },
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "trackId": 303,
                        "collectionId": 403,
                        "trackName": "The Living Years",
                        "artistName": "Mike + The Mechanics",
                        "collectionArtistName": "Mike + The Mechanics",
                        "collectionName": "Looking Back - The Living Years",
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/looking-back/403?i=303&uo=4"
                        ),
                        "releaseDate": "1988-10-28T12:00:00Z",
                        "trackCount": 16,
                        "primaryGenreName": "Rock",
                    },
                ],
            }
        ],
        requests_per_second=2.0,
    )

    matches = ItunesOriginalAlbumGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search_original_albums(
        title="The Living Years",
        artist="Mike and the Mechanics",
        limit=5,
    )

    assert [match.album for match in matches] == ["Living Years"]
    assert matches[0].release_date == "1988-10-28"


def test_original_album_retains_duration_and_separate_collection_proof_in_cache() -> None:
    track = {
        "wrapperType": "track",
        "kind": "song",
        "trackId": 1,
        "collectionId": 2,
        "trackName": "Song",
        "artistName": "Artist",
        "collectionName": "Album",
        "collectionViewUrl": "https://music.apple.com/us/album/example/2",
        "releaseDate": "1984-01-01",
        "trackCount": 10,
        "trackTimeMillis": 201000,
    }
    collection = {**track, "wrapperType": "collection", "collectionType": "Album"}
    client = FakeJsonHttpClient(
        responses=[
            {"resultCount": 1, "results": [track]},
            {"resultCount": 1, "results": [collection]},
        ],
        requests_per_second=1,
    )
    gateway = ItunesOriginalAlbumGateway(http_client=client, cache=FakeCache(), now=lambda: _NOW)
    first = gateway.search_original_albums(title="Song", artist="Artist")
    second = gateway.search_original_albums(title="Song", artist="Artist")
    assert len(client.requests) == 2
    assert first[0].duration_ms == second[0].duration_ms == 201000
    assert first[0].collection_verified and second[0].collection_verified
    assert second[0].from_cache


def test_itunes_original_album_search_uses_collection_chronology_for_song_titled_lp() -> None:
    """A later package's track date must not outrank the legitimate song-titled album."""

    client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 2,
                "results": [
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "trackId": 40285897,
                        "collectionId": 40285896,
                        "trackName": "Mony Mony",
                        "artistName": "Tommy James & The Shondells",
                        "collectionArtistName": "Tommy James & The Shondells",
                        "collectionName": "Mony Mony",
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/mony-mony/40285896?i=40285897"
                        ),
                        "releaseDate": "1968-07-04T12:00:00Z",
                        "trackCount": 11,
                        "primaryGenreName": "Rock",
                    },
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "trackId": 1215596495,
                        "collectionId": 1215596334,
                        "trackName": "Mony Mony",
                        "artistName": "Tommy James & The Shondells",
                        "collectionArtistName": "Tommy James & The Shondells",
                        "collectionName": "Crimson and Clover",
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/crimson-and-clover/1215596334"
                            "?i=1215596495"
                        ),
                        # Apple attaches the recording date to this track even though the
                        # collection itself is a much later catalog package.
                        "releaseDate": "1968-07-04T12:00:00Z",
                        "trackCount": 30,
                        "primaryGenreName": "Rock",
                    },
                ],
            },
            {
                "resultCount": 2,
                "results": [
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": 40285896,
                        "artistName": "Tommy James & The Shondells",
                        "collectionName": "Mony Mony",
                        "collectionViewUrl": "https://music.apple.com/us/album/mony-mony/40285896",
                        "releaseDate": "1968-07-04T12:00:00Z",
                        "trackCount": 11,
                    },
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": 1215596334,
                        "artistName": "Tommy James & The Shondells",
                        "collectionName": "Crimson and Clover",
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/crimson-and-clover/1215596334"
                        ),
                        "releaseDate": "2015-10-23T12:00:00Z",
                        "trackCount": 30,
                    },
                ],
            },
        ],
        requests_per_second=2.0,
    )

    matches = ItunesOriginalAlbumGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search_original_albums(
        title="Mony Mony",
        artist="Tommy James & the Shondells",
        limit=5,
    )

    assert [(match.album, match.release_date) for match in matches] == [
        ("Mony Mony", "1968-07-04"),
        ("Crimson and Clover", "2015-10-23"),
    ]
    assert len(client.requests) == 2
    assert client.requests[1].url.startswith("https://itunes.apple.com/lookup?")


def test_itunes_original_album_search_rejects_opaque_multidisc_retrospective() -> None:
    """Recording-era dates cannot disguise a modern box set as the originating album."""

    client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "trackId": 6796761362,
                        "collectionId": 6796760741,
                        "trackName": "Hit the Road Jack",
                        "artistName": "Ray Charles",
                        "collectionArtistName": "Ray Charles",
                        "collectionName": "True Genius",
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/hit-the-road-jack/6796760741"
                            "?i=6796761362&uo=4"
                        ),
                        "releaseDate": "1961-01-01T12:00:00Z",
                        "discCount": 5,
                        "trackCount": 22,
                        "primaryGenreName": "R&B/Soul",
                    }
                ],
            }
        ],
        requests_per_second=2.0,
    )

    matches = ItunesOriginalAlbumGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search_original_albums(title="Hit the Road Jack", artist="Ray Charles", limit=5)

    assert matches == ()


@pytest.mark.parametrize(
    "album",
    (
        "10 From 6",
        "16 Biggest Hits",
        "From the Original Master Tapes",
        "Golden Oldies",
        "Smashes, Thrashes & Hits",
        "Portrait of a Legend",
        "For Collectors Only",
        "A Man and His Music",
        "Ultimate Survivor",
        "100 Years of Bill Haley",
        "Here You Are: The Music of My Life",
        "Hank Williams 100",
        "Reflection - EP",
        "Original Brunswick Hit Recordings",
        "The Great Rock & Roll Time Machine Volume 3",
        "Everything in Place (Bonus Track)",
        "Duets (20th Anniversary Deluxe Edition)",
    ),
)
def test_itunes_original_album_search_rejects_artist_owned_collections(album: str) -> None:
    client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "trackId": 701,
                        "collectionId": 801,
                        "trackName": "Known Song",
                        "artistName": "Known Artist",
                        "collectionArtistName": "Known Artist",
                        "collectionName": album,
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/collection/801?i=701&uo=4"
                        ),
                        "releaseDate": "1985-01-01T12:00:00Z",
                        "trackCount": 12,
                        "primaryGenreName": "Rock",
                    }
                ],
            }
        ],
        requests_per_second=2.0,
    )

    matches = ItunesOriginalAlbumGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search_original_albums(title="Known Song", artist="Known Artist", limit=5)

    assert matches == ()


def test_itunes_original_album_search_accepts_legitimate_bare_gold_album() -> None:
    client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "trackId": 702,
                        "collectionId": 802,
                        "trackName": "New York, New York",
                        "artistName": "Ryan Adams",
                        "collectionArtistName": "Ryan Adams",
                        "collectionName": "Gold",
                        "collectionViewUrl": "https://music.apple.com/us/album/gold/802?i=702&uo=4",
                        "releaseDate": "2001-09-25T12:00:00Z",
                        "trackCount": 16,
                        "primaryGenreName": "Rock",
                    }
                ],
            }
        ],
        requests_per_second=2.0,
    )

    matches = ItunesOriginalAlbumGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search_original_albums(title="New York, New York", artist="Ryan Adams", limit=5)

    assert [match.album for match in matches] == ["Gold"]


@pytest.mark.parametrize(
    ("title", "artist", "album", "release_date", "track_count"),
    (
        (
            "You'll Never Find Another Love Like Mine",
            "Lou Rawls",
            "All Things In Time",
            "1976-06-07",
            9,
        ),
        ("The Dead Dance", "Lady Gaga", "MAYHEM", "2025-09-01", 17),
    ),
)
def test_itunes_original_album_search_supports_exact_filename_fallback_catalog_matches(
    title: str,
    artist: str,
    album: str,
    release_date: str,
    track_count: int,
) -> None:
    """Known tracks with no fingerprint match still receive structured album evidence."""

    client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "trackId": 501,
                        "collectionId": 601,
                        "trackName": title,
                        "artistName": artist,
                        "collectionArtistName": artist,
                        "collectionName": album,
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/original-album/601?i=501&uo=4"
                        ),
                        "releaseDate": f"{release_date}T12:00:00Z",
                        "trackCount": track_count,
                        "primaryGenreName": "Pop",
                    }
                ],
            }
        ],
        requests_per_second=2.0,
    )

    matches = ItunesOriginalAlbumGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search_original_albums(title=title, artist=artist, limit=5)

    assert [(match.album, match.release_date) for match in matches] == [(album, release_date)]


def test_itunes_search_filters_wrong_artist_and_album_matches() -> None:
    client = FakeJsonHttpClient(
        requests_per_second=2.0,
        responses=[
            {
                "resultCount": 2,
                "results": [
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": 1,
                        "artistName": "Tribute Players",
                        "collectionName": "A Tribute to Nevermind",
                        "collectionViewUrl": "https://music.apple.com/us/album/tribute/1?uo=4",
                        "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/Music/a/100x100bb.jpg",
                    },
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": 2,
                        "artistName": "Nirvana",
                        "collectionName": "Nevermind",
                        "collectionViewUrl": "https://music.apple.com/us/album/nevermind/2?uo=4",
                        "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/Music/b/100x100bb.jpg",
                    },
                ],
            }
        ],
    )

    images = ItunesArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: datetime(2026, 7, 29, tzinfo=UTC),
    ).search(artist="Nirvana", album="Nevermind", title=None)

    assert [image.image_id for image in images] == [2]


def test_itunes_search_rejects_duplicate_collection_identity_with_changed_url() -> None:
    base = {
        "wrapperType": "collection",
        "collectionType": "Album",
        "collectionId": 7,
        "artistName": "Artist",
        "collectionName": "Album",
        "collectionViewUrl": "https://music.apple.com/us/album/album/7?uo=4",
    }
    client = FakeJsonHttpClient(
        requests_per_second=1.0,
        responses=[
            {
                "resultCount": 2,
                "results": [
                    {
                        **base,
                        "artworkUrl100": "https://is1-ssl.mzstatic.com/image/a/one.jpg",
                    },
                    {
                        **base,
                        "artworkUrl100": "https://is2-ssl.mzstatic.com/image/b/two.jpg",
                    },
                ],
            }
        ],
    )

    with pytest.raises(ProviderResponseError, match="repeated a collection"):
        ItunesArtworkGateway(
            http_client=client,
            cache=FakeCache(),
            now=lambda: _NOW,
        ).search(artist="Artist", album="Album", title=None)


def test_itunes_search_rejects_untrusted_artwork_and_provider_urls() -> None:
    client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": 1,
                        "artistName": "Artist",
                        "collectionName": "Album",
                        "collectionViewUrl": "https://evil.example/album/1",
                        "artworkUrl100": "https://evil.example/image/100x100bb.jpg",
                    }
                ],
            }
        ],
        requests_per_second=1.0,
    )
    gateway = ItunesArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    )

    with pytest.raises(ProviderResponseError, match="iTunes artwork"):
        gateway.search(artist="Artist", album="Album", title=None)


def test_itunes_search_rejects_double_encoded_artwork_path() -> None:
    client = FakeJsonHttpClient(
        responses=[
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": 1,
                        "artistName": "Artist",
                        "collectionName": "Album",
                        "collectionViewUrl": "https://music.apple.com/us/album/album/1",
                        "artworkUrl100": (
                            "https://is1-ssl.mzstatic.com/image/thumb/Music/"
                            "%252e%252e/private/100x100bb.jpg"
                        ),
                    }
                ],
            }
        ],
        requests_per_second=1.0,
    )

    with pytest.raises(ProviderResponseError, match="iTunes artwork"):
        ItunesArtworkGateway(
            http_client=client,
            cache=FakeCache(),
            now=lambda: _NOW,
        ).search(artist="Artist", album="Album", title=None)


def test_itunes_search_is_bounded_and_cacheable() -> None:
    cache = FakeCache()
    response = {"resultCount": 0, "results": []}
    client = FakeJsonHttpClient(responses=[response, response, response], requests_per_second=1.0)
    gateway = ItunesArtworkGateway(http_client=client, cache=cache, now=lambda: _NOW)

    assert gateway.search(artist="Artist", album="Album", title=None) == ()
    assert gateway.search(artist="Artist", album="Album", title=None) == ()
    assert len(client.requests) == 3

    oversized = FakeJsonHttpClient(
        responses=[{"resultCount": 65, "results": [{} for _ in range(65)]}],
        requests_per_second=1.0,
    )
    with pytest.raises(ProviderResponseError, match="too many"):
        ItunesArtworkGateway(
            http_client=oversized,
            cache=FakeCache(),
            now=lambda: _NOW,
        ).search(artist="Artist", album="Album", title=None)


def test_itunes_search_uses_one_bounded_song_fallback_for_exact_album_artwork() -> None:
    client = FakeJsonHttpClient(
        requests_per_second=2.0,
        responses=[
            {"resultCount": 0, "results": []},
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "collectionId": 1440783617,
                        "artistName": "Nirvana",
                        "trackName": "Smells Like Teen Spirit",
                        "collectionName": "Nevermind",
                        "trackCount": 13,
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/nevermind/1440783617"
                            "?i=1440783625&uo=4"
                        ),
                        "artworkUrl100": (
                            "https://is1-ssl.mzstatic.com/image/thumb/Music115/v4/a/b/c/"
                            "100x100bb.jpg"
                        ),
                    }
                ],
            },
        ],
    )

    images = ItunesArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search(
        artist="Nirvana",
        album="Nevermind",
        title="Smells Like Teen Spirit",
    )

    assert [image.image_id for image in images] == [1440783617]
    assert len(client.requests) == 2
    assert "entity=album" in client.requests[0].url
    assert "entity=song" in client.requests[1].url
    assert "Smells+Like+Teen+Spirit" in client.requests[1].url


def test_itunes_song_fallback_recovers_california_dreamin_original_album_artwork() -> None:
    client = FakeJsonHttpClient(
        requests_per_second=2.0,
        responses=[
            {"resultCount": 0, "results": []},
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "collectionId": 1440764791,
                        "artistName": "The Mamas & The Papas",
                        "collectionArtistName": "The Mamas & The Papas",
                        "trackName": "California Dreamin' (Single)",
                        "collectionName": "If You Can Believe Your Eyes and Ears",
                        "trackCount": 12,
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/if-you-can-believe/1440764791"
                            "?i=1440765038&uo=4"
                        ),
                        "artworkUrl100": (
                            "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/c/a/d/100x100bb.jpg"
                        ),
                    }
                ],
            },
        ],
    )

    images = ItunesArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search(
        artist="Mamas and the Papas",
        album=None,
        title="California Dreaming",
    )

    assert [image.image_id for image in images] == [1440764791]
    assert "If You Can Believe Your Eyes and Ears" in (images[0].comment or "")
    assert len(client.requests) == 2


def test_itunes_song_fallback_recovers_michael_franks_blue_pacific_before_broad_searches() -> None:
    client = FakeJsonHttpClient(
        requests_per_second=2.0,
        responses=[
            {"resultCount": 0, "results": []},
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "track",
                        "kind": "song",
                        "collectionId": 358158666,
                        "artistName": "Michael Franks",
                        "collectionArtistName": "Michael Franks",
                        "trackName": "The Art of Love",
                        "collectionName": "Blue Pacific",
                        "trackCount": 10,
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/blue-pacific/358158666"
                            "?i=358158685&uo=4"
                        ),
                        "artworkUrl100": (
                            "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/m/f/a/100x100bb.jpg"
                        ),
                    }
                ],
            },
        ],
    )

    images = ItunesArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search(
        artist="Michael Franks",
        album="The Michael Franks Anthology: The Art of Love",
        title="The Art of Love",
    )

    assert [image.image_id for image in images] == [358158666]
    assert "Blue Pacific" in (images[0].comment or "")
    assert len(client.requests) == 2
    assert "entity=song" in client.requests[1].url


def test_itunes_search_checks_one_international_storefront_for_exact_tribute_album() -> None:
    client = FakeJsonHttpClient(
        requests_per_second=2.0,
        responses=[
            {"resultCount": 0, "results": []},
            {"resultCount": 0, "results": []},
            {"resultCount": 0, "results": []},
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": 1730000002,
                        "artistName": "Garden Party",
                        "collectionName": "No Static at All: An Instrumental Tribute to Steely Dan",
                        "collectionViewUrl": (
                            "https://music.apple.com/gb/album/no-static-at-all/1730000002"
                        ),
                        "artworkUrl100": (
                            "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/d/e/f/100x100bb.jpg"
                        ),
                    }
                ],
            },
        ],
    )

    images = ItunesArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search(
        artist="Chieli Minucci",
        album="No Static at All: An Instrumental Tribute to Steely Dan",
        title="Josie",
    )

    assert [image.image_id for image in images] == [1730000002]
    assert "country=GB" in client.requests[3].url


def test_itunes_search_widens_to_exact_album_project_when_artist_credit_differs() -> None:
    client = FakeJsonHttpClient(
        requests_per_second=2.0,
        responses=[
            {"resultCount": 0, "results": []},
            {"resultCount": 0, "results": []},
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": 1730000001,
                        "artistName": "Various Artists",
                        "collectionName": "Green Bullfrog",
                        "collectionViewUrl": (
                            "https://music.apple.com/us/album/green-bullfrog/1730000001"
                        ),
                        "artworkUrl100": (
                            "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/a/b/c/100x100bb.jpg"
                        ),
                    }
                ],
            },
        ],
    )

    images = ItunesArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search(artist="Green Bullfrog", album="Green Bullfrog", title="Bullfrog")

    assert [image.image_id for image in images] == [1730000001]
    assert "term=Green+Bullfrog" in client.requests[2].url
    assert "attribute=albumTerm" in client.requests[2].url


@pytest.mark.parametrize(
    ("artist", "album", "catalog_album", "collection_id"),
    (
        ("Genesis", "We Can't Dance", "We Can't Dance (Remastered)", 268026782),
        ("Boz Scaggs", "Silk Degrees", "Silk Degrees (2023 Remaster)", 1696326925),
    ),
)
def test_itunes_deep_album_match_accepts_governed_reissue_qualifiers_and_keeps_full_artwork(
    artist: str,
    album: str,
    catalog_album: str,
    collection_id: int,
) -> None:
    client = FakeJsonHttpClient(
        requests_per_second=2.0,
        responses=[
            {
                "resultCount": 1,
                "results": [
                    {
                        "wrapperType": "collection",
                        "collectionType": "Album",
                        "collectionId": collection_id,
                        "artistName": artist,
                        "collectionName": catalog_album,
                        "collectionViewUrl": (
                            f"https://music.apple.com/us/album/catalog/{collection_id}"
                        ),
                        "artworkUrl100": (
                            "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/a/b/c/100x100bb.jpg"
                        ),
                    }
                ],
            }
        ],
    )

    images = ItunesArtworkGateway(
        http_client=client,
        cache=FakeCache(),
        now=lambda: _NOW,
    ).search(artist=artist, album=album, title=None)

    assert [image.image_id for image in images] == [collection_id]
    assert images[0].preferred_thumbnail_url.endswith("/600x600bb.jpg")
    assert dict(images[0].thumbnail_urls)["100"].endswith("/100x100bb.jpg")
    assert images[0].image_url.endswith("/3000x3000bb.jpg")
