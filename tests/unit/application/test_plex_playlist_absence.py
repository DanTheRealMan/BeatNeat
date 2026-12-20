"""Confirm a missing playlist using independent evidence from the same Plex server."""

import pytest

from beatneat.application.plex_integration import PlexIntegrationError


@pytest.mark.parametrize("answer", ["gone", "listed", "truncated", "unavailable", "exists"])
def test_playlist_absence_requires_direct_404_and_complete_inventory(answer: str) -> None:
    import json
    from urllib.parse import urlsplit

    from beatneat.application.plex_integration import PlexClient, _http_error

    seen = []

    def transport(_method: str, url: str, *_args: object) -> bytes:
        path = urlsplit(url).path
        seen.append(path)
        if path == "/playlists/88":
            if answer == "exists":
                return b'{"MediaContainer":{"Metadata":[{"ratingKey":"88"}]}}'
            raise _http_error(503 if answer == "unavailable" else 404)
        assert path == "/playlists"
        rows = [{"ratingKey": "88"}] if answer == "listed" else []
        total = 2 if answer == "truncated" else len(rows)
        return json.dumps({"MediaContainer": {"totalSize": total, "Metadata": rows}}).encode()

    client = PlexClient("https://plex.example.test", transport=transport)
    if answer in {"truncated", "unavailable"}:
        with pytest.raises(PlexIntegrationError):
            client.playlist_gone("88")
    else:
        assert client.playlist_gone("88") == (answer == "gone")
        if answer == "gone":
            assert seen == ["/playlists/88", "/playlists"]


@pytest.mark.parametrize(
    ("container", "absent"),
    [
        ({"size": 0}, True),
        ({"size": "0", "Metadata": [], "totalSize": 0}, True),
        ({}, False),
        ({"size": False}, False),
        ({"size": 0, "totalSize": 2}, False),
        ({"size": 0, "offset": 1}, False),
        ({"size": 0, "Metadata": [{}]}, False),
        ({"size": 0, "Directory": [{"ratingKey": "88"}]}, False),
    ],
)
def test_direct_absence_requires_explicitly_empty_entries_and_a_full_list(container, absent):
    import json

    from beatneat.application.plex_integration import PlexClient

    def transport(_method, url, *_args):
        reply = container if "/playlists/88" in url else {"size": 0, "Metadata": []}
        return json.dumps({"MediaContainer": reply}).encode()

    client = PlexClient("https://plex.example.test", transport=transport)
    assert client.playlist_gone("88") is absent


def test_playlist_identity_ignores_play_counts_and_dates_but_keeps_the_server_id():
    import json

    from beatneat.application.plex_integration import PlexClient

    row = {
        "ratingKey": "88",
        "title": "Night",
        "smart": False,
        "playlistType": "audio",
        "guid": "playlist:abc",
        "leafCount": 3,
    }

    def transport(*_args):
        return json.dumps({"MediaContainer": {"totalSize": 1, "Metadata": [row]}}).encode()

    client = PlexClient("https://plex.example.test", transport=transport)
    (original,) = client.playlist_inventory()
    row.update({"lastViewedAt": 20, "viewCount": 2, "addedAt": 9})
    assert client.playlist_inventory() == (original,)
    row["guid"] = "playlist:replacement"
    assert client.playlist_inventory() != (original,)
