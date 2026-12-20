"""Strict parser behavior for optional album-art sources."""

import json
from dataclasses import replace

from beatneat.providers.album_artwork_sources import (
    _audiodb_images,
    _brave_images,
    _fanart_images,
    _lastfm_images,
)


def test_fanart_accepts_only_exact_release_group() -> None:
    group_id = "12345678-1234-4234-9234-123456789abc"
    images = _fanart_images(
        {
            "albums": [
                {
                    "release_group_id": "87654321-4321-4321-8321-cba987654321",
                    "albumcover": [{"id": "1", "url": "https://assets.fanart.tv/other.jpg"}],
                },
                {
                    "release_group_id": group_id,
                    "albumcover": [
                        {
                            "id": "2",
                            "url": "https://assets.fanart.tv/fanart/matched.jpg",
                            "width": 1500,
                            "height": 1500,
                        }
                    ],
                },
            ]
        },
        group_id,
        "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
        "Artist",
    )

    assert len(images) == 1
    assert images[0].provider_key == "fanarttv"
    assert images[0].preferred_thumbnail_dimension == 1500


def test_audiodb_and_lastfm_require_exact_artist_album() -> None:
    audiodb = _audiodb_images(
        {
            "album": [
                {
                    "idAlbum": "42",
                    "strArtist": "Artist",
                    "strAlbum": "Wrong Collection",
                    "strAlbumThumb": "https://www.theaudiodb.com/images/media/album/thumb/a.jpg",
                },
                {
                    "idAlbum": "43",
                    "strArtist": "Artist",
                    "strAlbum": "Original Album",
                    "strAlbumThumb": "https://www.theaudiodb.com/images/media/album/thumb/b.jpg",
                },
            ]
        },
        "Artist",
        "Original Album",
    )
    lastfm = _lastfm_images(
        {
            "album": {
                "artist": "Artist",
                "name": "Original Album",
                "url": "https://www.last.fm/music/Artist/Original+Album",
                "image": [
                    {
                        "#text": "https://lastfm.freetls.fastly.net/i/u/600x600/front.jpg",
                        "size": "mega",
                    }
                ],
            }
        },
        "Artist",
        "Original Album",
    )

    assert len(audiodb) == 1
    assert audiodb[0].comment == "Artist · Original Album"
    assert len(lastfm) == 1
    assert lastfm[0].provider_key == "lastfm"


def test_brave_keeps_only_relevant_square_manual_candidates() -> None:
    images = _brave_images(
        {
            "results": [
                {
                    "title": "Artist Original Album cover",
                    "description": "Official album artwork",
                    "url": "https://example.com/album",
                    "thumbnail": {"src": "https://imgs.search.brave.com/token/cover.jpg"},
                    "properties": {"width": 1000, "height": 1000},
                },
                {
                    "title": "Unrelated landscape",
                    "description": "Artist Original Album",
                    "url": "https://example.com/landscape",
                    "thumbnail": {"src": "https://imgs.search.brave.com/token/wide.jpg"},
                    "properties": {"width": 1200, "height": 300},
                },
            ]
        },
        "Artist",
        "Original Album",
    )

    assert len(images) == 1
    assert images[0].provider_key == "brave"
    assert not images[0].approved
    assert "Manual web candidate" in (images[0].comment or "")


def test_lastfm_builds_missing_album_credit_and_checks_cached_sources() -> None:
    from beatneat.providers.album_artwork_sources import _cached_images, _image_cache

    images = _lastfm_images(
        {
            "album": {
                "artist": "A/B",
                "name": "Example & More",
                "url": "https://www.last.fm/",
                "image": [
                    {
                        "#text": "https://lastfm.freetls.fastly.net/i/u/600x600/front.jpg",
                        "size": "mega",
                    }
                ],
            }
        },
        "A/B",
        "Example & More",
    )
    expected = "https://www.last.fm/music/A%2FB/Example+%26+More"
    assert images[0].provider_url == expected
    # An existing cache entry with a positive 31-bit ID, as the decoder requires.
    saved = json.loads(json.dumps(_image_cache((replace(images[0], image_id=42),))))
    assert _cached_images(saved, "lastfm")[0].provider_url == expected
    saved["images"][0]["provider_url"] = "https://elsewhere.example.org/music/A/B"
    assert _cached_images(saved, "lastfm")[0].provider_url == "https://www.last.fm/"
