"""0.7.59: the tracks Plex created after a rating key, newest first, and the exact binding.

Example (read-only): all 519 renamed files of five artist-name unification batches got Plex
rating keys above the batch's start, so one ``sort=id:desc`` listing (the sort Plex accepts
for albums since 0.7.49) finds every renamed file Plex indexed, where
the sync sent one ``file=`` query (a pass over Plex's 187,820 media parts) per file.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from urllib.parse import parse_qs, urlparse

import pytest

from beatneat.application.plex_integration import (
    PlexClient,
    PlexTrack,
    resolve_new_item_tracks,
)


class _SortedPlex:
    """Section 1's tracks for ``type=10&sort=id:desc`` pages; records every request."""

    def __init__(self, keys: list[int], *, descending: bool = True) -> None:
        self.keys = sorted(keys, reverse=descending)
        self.requests: list[tuple[dict[str, list[str]], dict[str, str]]] = []

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        assert method == "GET" and parsed.path == "/library/sections/1/all", (method, url)
        assert query["type"] == ["10"] and query["sort"] == ["id:desc"]
        self.requests.append((query, dict(headers)))
        start = int(headers["X-Plex-Container-Start"])
        size = int(headers["X-Plex-Container-Size"])
        items = [
            {
                "ratingKey": str(key),
                "title": f"Track {key}",
                "Media": [{"Part": [{"file": f"/music/Album/{key}.mp3"}]}],
            }
            for key in self.keys[start : start + size]
        ]
        return json.dumps({"MediaContainer": {"Metadata": items}}).encode()


def _client(plex: _SortedPlex) -> PlexClient:
    return PlexClient("http://127.0.0.1:32400", transport=plex)


def test_the_listing_reads_newest_first_until_the_watermark() -> None:
    plex = _SortedPlex(list(range(1, 1_201)))
    listing = _client(plex).list_tracks_added_after("1", after_rating_key="400")

    assert [track.rating_key for track in listing.tracks] == [
        str(key) for key in range(1_200, 400, -1)
    ]
    assert listing.complete is True
    # 800 new tracks: two pages of 500 (the second reaches the watermark).
    assert listing.pages == 2
    assert [request[1]["X-Plex-Container-Start"] for request in plex.requests] == ["0", "500"]
    assert all("Media,Part" in request[0]["includeElements"] for request in plex.requests)


def test_a_short_page_is_the_end_of_the_library() -> None:
    plex = _SortedPlex([5, 6, 7])
    listing = _client(plex).list_tracks_added_after("1", after_rating_key="1")

    assert [track.rating_key for track in listing.tracks] == ["7", "6", "5"]
    assert (listing.complete, listing.pages) == (True, 1)


def test_the_listing_stops_at_its_bound_without_claiming_completeness() -> None:
    plex = _SortedPlex(list(range(1, 2_001)))
    listing = _client(plex).list_tracks_added_after("1", after_rating_key="10", max_tracks=600)

    assert len(listing.tracks) == 600
    assert listing.complete is False
    assert listing.pages == 2


def test_a_server_that_ignores_the_sort_proves_nothing_and_stops() -> None:
    plex = _SortedPlex([3, 9, 4, 12], descending=False)
    listing = _client(plex).list_tracks_added_after("1", after_rating_key="1")

    # Ascending keys: only the first one is taken, the listing is not complete.
    assert [track.rating_key for track in listing.tracks] == ["3"]
    assert (listing.complete, listing.pages) == (False, 1)


def test_the_watermark_and_the_bound_are_validated() -> None:
    client = _client(_SortedPlex([1]))
    with pytest.raises(ValueError, match="decimal"):
        client.list_tracks_added_after("1", after_rating_key="12a")
    with pytest.raises(ValueError, match="between"):
        client.list_tracks_added_after("1", after_rating_key="1", max_tracks=0)


def test_the_latest_track_key_is_one_row_of_the_same_sort() -> None:
    seen: list[str] = []

    def transport(method: str, url: str, headers: Mapping[str, str], _t: float, _m: int) -> bytes:
        seen.append(url)
        assert headers["X-Plex-Container-Size"] == "1"
        return json.dumps({"MediaContainer": {"Metadata": [{"ratingKey": "293773"}]}}).encode()

    client = PlexClient("http://127.0.0.1:32400", transport=transport)
    assert client.latest_track_rating_key("1") == "293773"
    query = parse_qs(urlparse(seen[0]).query)
    assert (query["type"], query["sort"]) == (["10"], ["id:desc"])


def _track(key: str, *paths: str) -> PlexTrack:
    return PlexTrack(
        rating_key=key,
        file_path=paths[0],
        title="Song",
        artist="Artist",
        album="Album",
        date=None,
        has_artwork=False,
        file_paths=paths,
    )


def test_a_path_binds_only_to_the_one_new_item_with_exactly_its_spelling() -> None:
    tracks = [
        _track("10", "/music/A/Artist - Song.mp3"),
        _track("11", "/music/A/artist - song.mp3"),
        _track("12", "/music/B/Twice.mp3"),
        _track("13", "/music/B/Twice.mp3"),
        _track("14", "/music/C/The B\u2010Kays - Hit.mp3"),
    ]
    bound = resolve_new_item_tracks(
        [
            "/music/A/Artist - Song.mp3",
            "/music/A/ARTIST - SONG.mp3",
            "/music/B/Twice.mp3",
            "/music/C/The B-Kays - Hit.mp3",
            "/music/D/Missing.mp3",
        ],
        tracks,
    )

    # Exact spelling only: no case or punctuation folding, never two holders.
    assert set(bound) == {"/music/A/Artist - Song.mp3"}
    track = bound["/music/A/Artist - Song.mp3"]
    assert (track.rating_key, track.match_strategy, track.matched_path) == (
        "10",
        "new_item",
        "/music/A/Artist - Song.mp3",
    )
