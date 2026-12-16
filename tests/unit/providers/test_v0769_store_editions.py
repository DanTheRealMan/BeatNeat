"""0.7.69 (roadmap 4): Deezer and Apple say which album edition is explicit or clean, and Apple
covers are previewed at 600 px. Fake transports and caches; no network."""

from __future__ import annotations

from tests.unit.providers.test_deezer_artwork import FakeCache as DeezerCache
from tests.unit.providers.test_deezer_artwork import FakeJsonHttpClient as DeezerClient
from tests.unit.providers.test_itunes_artwork import _NOW as _ITUNES_NOW
from tests.unit.providers.test_itunes_artwork import FakeCache as ItunesCache
from tests.unit.providers.test_itunes_artwork import FakeJsonHttpClient as ItunesClient

from beatneat.providers.deezer import DeezerArtworkGateway
from beatneat.providers.itunes import ItunesArtworkGateway

_COVER = "https://cdn-images.dzcdn.net/images/cover/{}/1000x1000-000000-80-0-0.jpg"
_NOW = _ITUNES_NOW


def _deezer_album(album_id: int, explicit: bool | None) -> dict[str, object]:
    row: dict[str, object] = {
        "id": album_id,
        "title": "The Gift Of Game",
        "artist": {"id": 7, "name": "Crazy Town"},
        "cover_xl": _COVER.format(f"{album_id:032x}"),
    }
    if explicit is not None:
        row["explicit_lyrics"] = explicit
    return row


def test_deezer_marks_the_explicit_and_clean_editions_and_caches_the_flag() -> None:
    client = DeezerClient(
        [
            {
                "data": [
                    _deezer_album(1206153, True),
                    _deezer_album(1206154, False),
                    _deezer_album(1206155, None),
                ],
                "total": 3,
            }
        ]
    )
    cache = DeezerCache()
    gateway = DeezerArtworkGateway(http_client=client, cache=cache, now=lambda: _NOW)

    images = gateway.search(artist="Crazy Town", album="The Gift of Game", title=None)

    assert [(image.image_id, image.explicitness) for image in images] == [
        (1206153, "explicit"),
        (1206154, "not_explicit"),
        (1206155, None),
    ]
    assert gateway.search(artist="Crazy Town", album="The Gift of Game", title=None) == images
    assert len(client.requests) == 1


def _apple_album(collection_id: int, explicitness: str | None) -> dict[str, object]:
    row: dict[str, object] = {
        "wrapperType": "collection",
        "collectionType": "Album",
        "collectionId": collection_id,
        "artistName": "Eve",
        "collectionName": "Scorpion",
        "collectionViewUrl": f"https://music.apple.com/us/album/scorpion/{collection_id}",
        "artworkUrl100": (
            f"https://is1-ssl.mzstatic.com/image/thumb/Music/v4/{collection_id}/100x100bb.jpg"
        ),
    }
    if explicitness is not None:
        row["collectionExplicitness"] = explicitness
    return row


def test_apple_marks_editions_previews_at_600_px_and_caches_both() -> None:
    client = ItunesClient(
        responses=[
            {
                "resultCount": 4,
                "results": [
                    _apple_album(1, "explicit"),
                    _apple_album(2, "cleaned"),
                    _apple_album(3, "notExplicit"),
                    _apple_album(4, "somethingNew"),
                ],
            }
        ],
        requests_per_second=1.0,
    )
    cache = ItunesCache()
    gateway = ItunesArtworkGateway(http_client=client, cache=cache, now=lambda: _NOW)

    images = gateway.search(artist="Eve", album="Scorpion", title=None)

    assert [(image.image_id, image.explicitness) for image in images] == [
        (1, "explicit"),
        (2, "clean"),
        (3, "not_explicit"),
        (4, None),
    ]
    for image in images:
        renditions = dict(image.thumbnail_urls)
        assert renditions["100"].endswith("/100x100bb.jpg")
        assert renditions["600"].endswith("/600x600bb.jpg")
        assert image.preferred_thumbnail_url == renditions["600"]
        assert image.image_url.endswith("/3000x3000bb.jpg")
    # The cache keeps Apple's 100 px thumbnail and its explicitness terms.
    (record,) = cache.records.values()
    rows = record.payload["results"]
    assert isinstance(rows, list)
    assert [row["artworkUrl100"].rsplit("/", 1)[-1] for row in rows] == ["100x100bb.jpg"] * 4
    assert [row.get("collectionExplicitness") for row in rows] == [
        "explicit",
        "cleaned",
        "notExplicit",
        None,
    ]
    assert gateway.search(artist="Eve", album="Scorpion", title=None) == images
    assert len(client.requests) == 1
