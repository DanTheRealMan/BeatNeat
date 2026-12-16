"""0.7.70 (roadmap 13): Discogs search for a single's own 7-inch, 10-inch, 45 and 78 rpm releases.

A review of cover holds: 7 holds had only label scans, 3
only modern store graphics, 24 no front at all; the linked Discogs release was asked in 95 of 628
discoveries, and the Discogs master search skips singles (it asks album masters). A pre-LP
single's sleeve or label is on its Discogs release, found by artist and song title. Fake HTTP
client and cache; no network.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from tests.unit.providers.test_v0730_reviewer_album_providers import (
    _NOW,
    _TOKEN,
    FakeCache,
    FakeJsonHttpClient,
    _query,
)

import beatneat.application.provider_runtime as runtime
from beatneat.application.provider_runtime import create_artwork_discovery_service
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers.discogs import (
    SINGLE_SEARCH_IMAGE_SUFFIX,
    DiscogsSingleArtworkGateway,
    discogs_searched_image,
)
from beatneat.providers.http import ProviderResponseError


def _release_row(
    release_id: int, combined: str, year: object, *formats: str, image: bool = True
) -> dict[str, object]:
    return {
        "id": release_id,
        "type": "release",
        "title": combined,
        "year": year,
        "format": list(formats),
        "cover_image": (
            f"https://i.discogs.com/{release_id}/label.jpeg"
            if image
            else "https://st.discogs.com/images/spacer.gif"
        ),
        "thumb": f"https://i.discogs.com/{release_id}/thumb.jpeg",
    }


def _gateway(
    client: FakeJsonHttpClient, cache: FakeCache | None = None
) -> DiscogsSingleArtworkGateway:
    return DiscogsSingleArtworkGateway(
        http_client=client,  # type: ignore[arg-type]
        cache=cache or FakeCache(),  # type: ignore[arg-type]
        now=lambda: _NOW,
        token=_TOKEN,
    )


def test_a_singles_45_and_78_releases_are_found_by_its_song_title() -> None:
    client = FakeJsonHttpClient(
        [
            {
                "results": [
                    # Billy Bland's 1960 Old Town single: the A-side names the song.
                    _release_row(
                        8160036,
                        "Billy Bland - Let The Little Girl Dance / Busy Busy",
                        "1960",
                        "Vinyl",
                        '7"',
                        "45 RPM",
                        "Single",
                    ),
                    # The 78 of the same single (shellac, 10-inch).
                    _release_row(
                        9001,
                        "Billy Bland - Let The Little Girl Dance / Busy Busy",
                        "1960",
                        "Shellac",
                        '10"',
                        "78 RPM",
                    ),
                    # An LP that carries the song is not the single.
                    _release_row(
                        7, "Billy Bland - Let The Little Girl Dance", "1961", "Vinyl", "LP", "Album"
                    ),
                    # A much later reissue single.
                    _release_row(
                        8, "Billy Bland - Let The Little Girl Dance", "1975", "Vinyl", '7"'
                    ),
                    # Another song of the act.
                    _release_row(9, "Billy Bland - Chicken Hop / Uh-Huh", "1959", "Vinyl", '7"'),
                    # No image (Discogs answers its spacer).
                    _release_row(
                        10,
                        "Billy Bland - Let The Little Girl Dance",
                        "1960",
                        "Vinyl",
                        '7"',
                        image=False,
                    ),
                ]
            }
        ]
    )
    cache = FakeCache()
    gateway = _gateway(client, cache)

    images = gateway.search_single(
        artist="Billy Bland", title="Let the Little Girl Dance", year=1960
    )

    assert [image.image_id // 100 for image in images] == [9001, 8160036]
    assert {image.image_id % 100 for image in images} == {SINGLE_SEARCH_IMAGE_SUFFIX}
    first = images[0]
    assert first.provider_key == "discogs" and first.front and first.types == ("Front",)
    assert first.provider_url == "https://www.discogs.com/release/9001"
    assert first.comment == (
        'Billy Bland · Let The Little Girl Dance / Busy Busy (1960, Shellac, 10", 78 RPM)'
    )
    assert all(discogs_searched_image(image) for image in images)
    request = client.requests[0]
    assert request.headers["Authorization"] == f"Discogs token={_TOKEN}"
    query = _query(request)
    assert (query["type"], query["artist"], query["release_title"]) == (
        ["release"],
        ["Billy Bland"],
        ["Let the Little Girl Dance"],
    )
    # 0.7.71: the singles of the original year are asked first (a 1960 single is no 78); the
    # answer holds the original, so no other query is made.
    assert (query["format"], query["year"]) == (["Single"], ["1960"])
    # Every single release with an image is cached and matched again on reading.
    again = gateway.search_single(
        artist="Billy Bland", title="Let the Little Girl Dance", year=1960
    )
    assert [image.image_id // 100 for image in again] == [9001, 8160036]
    assert len(client.requests) == 1
    assert _TOKEN not in json.dumps([record.payload for record in cache.records.values()])


def test_a_b_side_names_the_song_too() -> None:
    client = FakeJsonHttpClient(
        [
            {
                "results": [
                    _release_row(42, "Act - Other Song / The Song", "1964", "Vinyl", '7"', "Single")
                ]
            }
        ]
    )

    images = _gateway(client).search_single(artist="Act", title="The Song", year=1964)

    assert [image.image_id // 100 for image in images] == [42]


def test_a_negative_answer_is_kept_briefly_and_bad_answers_are_refused() -> None:
    cache = FakeCache()
    # 0.7.71: without a year the unfiltered query and then the 78s of any year are asked.
    assert (
        _gateway(FakeJsonHttpClient([{"results": []}, {"results": []}]), cache).search_single(
            artist="Act", title="Song"
        )
        == ()
    )
    assert len(cache.records) == 2
    assert all(record.expires_at == _NOW + timedelta(hours=12) for record in cache.records.values())
    with pytest.raises(ProviderResponseError):
        _gateway(FakeJsonHttpClient([{"results": "nope"}])).search_single(
            artist="Act", title="Song"
        )
    with pytest.raises(ValueError):
        DiscogsSingleArtworkGateway(
            http_client=FakeJsonHttpClient([]),  # type: ignore[arg-type]
            cache=FakeCache(),  # type: ignore[arg-type]
            now=lambda: _NOW,
            token=" ",
        )
    with pytest.raises(ValueError):
        _gateway(FakeJsonHttpClient([], requests_per_second=2.0))


def test_the_single_search_is_wired_with_the_discogs_catalog_its_token_and_the_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    monkeypatch.setattr(runtime, "_discogs_token", lambda _settings: _TOKEN)
    catalog = {
        "online_lookup_enabled": True,
        "discogs_search_enabled": True,
        "discogs_credential_ref": "keyring:mp3-cleaner/discogs",
    }

    enabled = create_artwork_discovery_service(session_factory, UserSettings(**catalog))
    off = create_artwork_discovery_service(
        session_factory, UserSettings(**catalog, artwork_discogs_single_search=False)
    )
    no_catalog = create_artwork_discovery_service(
        session_factory, UserSettings(online_lookup_enabled=True)
    )

    assert [gateway.provider_name for gateway in enabled._single_release_gateways] == [  # type: ignore[attr-defined]
        "Discogs single release"
    ]
    assert off._single_release_gateways == ()  # type: ignore[attr-defined]
    assert no_catalog._single_release_gateways == ()  # type: ignore[attr-defined]
    # The linked releases of singles are asked by default (artwork_linked_discogs_for_singles).
    assert enabled._linked_discogs_for_singles is True  # type: ignore[attr-defined]
    singles_off = create_artwork_discovery_service(
        session_factory,
        UserSettings(online_lookup_enabled=True, artwork_linked_discogs_for_singles=False),
    )
    assert singles_off._linked_discogs_for_singles is False  # type: ignore[attr-defined]
