"""Plex announced that it will refuse more than 1,000 entries at once (HTTP 400).

Plex Media Server 1.43.6 still answers larger requests, but logs "X-Plex-Container-Size header
exceeds limit 1000. This will fail with status code 400 in the future."
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from beatneat.application.plex_integration import (
    PLEX_MAX_PAGE_SIZE,
    PlexClient,
    PlexIntegrationError,
    _http_error,
)
from beatneat.automation import plex_poster_operations


class StrictPlex:
    """A server that already refuses large pages."""

    def __init__(self, count: int, *, totals: bool = True) -> None:
        self.keys = [str(number) for number in range(1, count + 1)]
        self.totals = totals
        self.sizes: list[int] = []
        self.before_page: Callable[[int], None] = lambda _page: None
        self.most = PLEX_MAX_PAGE_SIZE

    def client(self) -> PlexClient:
        return PlexClient("http://192.0.2.10:32400", transport=self)

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _timeout: float, _limit: int
    ) -> bytes:
        assert method == "GET"
        start = int(headers["X-Plex-Container-Start"])
        size = int(headers["X-Plex-Container-Size"])
        if size > 1_000:
            raise _http_error(400)
        self.sizes.append(size)
        self.before_page(len(self.sizes))
        kind = parse_qs(urlparse(url).query).get("type", ["10"])[0]
        page = [self._entry(key, kind) for key in self.keys[start : start + min(size, self.most)]]
        body: dict[str, Any] = {"size": len(page), "offset": start, "Metadata": page}
        if self.totals:
            body["totalSize"] = len(self.keys)
        return json.dumps({"MediaContainer": body}).encode()

    @staticmethod
    def _entry(key: str, kind: str) -> dict[str, Any]:
        if kind == "8":
            return {"ratingKey": key, "type": "artist", "title": f"Artist {key}"}
        if kind == "9":
            return {
                "ratingKey": key,
                "parentRatingKey": "7",
                "type": "album",
                "title": f"Album {key}",
                "parentTitle": "Artist",
            }
        return {
            "ratingKey": key,
            "parentRatingKey": "70",
            "grandparentRatingKey": "7",
            "type": "track",
            "title": f"Song {key}",
            "parentTitle": "Album",
            "grandparentTitle": "Artist",
            "Media": [{"Part": [{"file": f"/music/{key}.mp3"}]}],
        }


_READS: dict[str, Callable[[PlexClient], tuple[Any, ...]]] = {
    "tracks": lambda client: client.list_tracks("1"),
    "artists": lambda client: client.list_artists("1"),
    "albums": lambda client: client.list_albums("1"),
    "track membership": lambda client: client.list_track_membership("1"),
    "artist membership": lambda client: client.list_artist_membership("7"),
    "album tracks": lambda client: client.list_album_tracks("70"),
    "artist tracks": lambda client: client.list_artist_tracks("7"),
    "artist albums": lambda client: client.list_albums_of_artist("1", "7"),
}
_WHOLE = ["album tracks", "artist tracks", "artist albums"]


@pytest.mark.parametrize("totals", [True, False], ids=["with total", "without total"])
@pytest.mark.parametrize("count", [0, 1, 999, 1_000, 1_001, 1_999, 2_000, 2_345])
@pytest.mark.parametrize("read", _READS)
def test_every_listing_is_whole_within_the_limit(read: str, count: int, totals: bool) -> None:
    plex = StrictPlex(count, totals=totals)
    assert [entry.rating_key for entry in _READS[read](plex.client())] == plex.keys
    assert max(plex.sizes) <= 1_000


def test_the_cover_check_reads_albums_within_the_limit() -> None:
    assert plex_poster_operations.ALBUM_PAGE <= PLEX_MAX_PAGE_SIZE == 1_000


@pytest.mark.parametrize("totals", [True, False], ids=["with total", "without total"])
@pytest.mark.parametrize("change", ["gone", "new"])
@pytest.mark.parametrize("read", _WHOLE)
def test_a_listing_that_moves_between_two_pages_is_refused(
    read: str, change: str, totals: bool
) -> None:
    plex = StrictPlex(1_500, totals=totals)

    def move(page: int) -> None:
        if page == 2 and change == "gone":
            del plex.keys[10]
        elif page == 2:
            plex.keys.insert(10, "new")

    plex.before_page = move
    with pytest.raises(PlexIntegrationError, match="did not return the complete"):
        _READS[read](plex.client())


@pytest.mark.parametrize("read", _WHOLE)
def test_a_server_that_sends_smaller_pages_is_read_to_its_total(read: str) -> None:
    plex = StrictPlex(1_234)
    plex.most = 300
    assert [entry.rating_key for entry in _READS[read](plex.client())] == plex.keys


@pytest.mark.parametrize("read", _WHOLE)
def test_a_listing_above_the_bound_is_refused(read: str) -> None:
    plex = StrictPlex(10_001)
    with pytest.raises(PlexIntegrationError, match="did not return the complete"):
        _READS[read](plex.client())
    assert len(plex.sizes) == 1


@pytest.mark.parametrize("read", _WHOLE)
def test_a_page_that_ends_before_the_total_is_refused(read: str) -> None:
    plex = StrictPlex(1_500)
    plex.before_page = lambda page: setattr(plex, "most", 1) if page == 2 else None
    with pytest.raises(PlexIntegrationError, match="did not return the complete"):
        _READS[read](plex.client())
