"""Synthetic, exact playlist edits preserve entry identity and order."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from beatneat.application.plex_integration import PlexIntegrationError, PlexPlaylistItem
from beatneat.application.static_plex_playlist import PlaylistEdit, edit_static_playlist


def entry(item_id: int, key: str) -> PlexPlaylistItem:
    return PlexPlaylistItem(item_id, key, None, f"Track {key}", None, ())


class MemoryPlaylist:
    def __init__(self, *tracks: PlexPlaylistItem) -> None:
        self.tracks = list(tracks)
        self.commands: list[tuple[str, str | int]] = []
        self.after_command: Callable[[], None] = lambda: None

    def list_playlist_items(self, _key: str) -> tuple[PlexPlaylistItem, ...]:
        return tuple(self.tracks)

    def add_playlist_item(self, _key: str, rating_key: str, *, machine_identifier: str) -> None:
        assert machine_identifier == "server-1"
        self.commands.append(("add", rating_key))
        self.tracks.append(entry(100 + len(self.commands), rating_key))
        self.after_command()

    def remove_playlist_item(self, _key: str, playlist_item_id: int) -> None:
        self.commands.append(("remove", playlist_item_id))
        self.tracks[:] = [row for row in self.tracks if row.playlist_item_id != playlist_item_id]
        self.after_command()

    def move_playlist_item(
        self, _key: str, playlist_item_id: int, *, after_item_id: int | None
    ) -> None:
        self.commands.append(("move", playlist_item_id))
        moving = next(row for row in self.tracks if row.playlist_item_id == playlist_item_id)
        self.tracks.remove(moving)
        target = next(
            (i + 1 for i, row in enumerate(self.tracks) if row.playlist_item_id == after_item_id),
            0,
        )
        self.tracks.insert(target, moving)
        self.after_command()


def test_edit_and_undo_preserve_retained_entry_ids_and_exact_order() -> None:
    before = (entry(10, "44"), entry(11, "47"), entry(12, "45"))
    plex = MemoryPlaylist(*before)
    intents: list[PlaylistEdit] = []

    def persist(edit: PlaylistEdit) -> None:
        assert len(intents) == len(plex.commands)
        assert edit.before == tuple(plex.tracks)
        intents.append(edit)

    after = edit_static_playlist(plex, "88", "server-1", before, ("45", "44", "46"), persist)
    assert [item.rating_key for item in after] == ["45", "44", "46"]
    assert [item.playlist_item_id for item in after[:2]] == [12, 10]
    assert plex.commands == [("remove", 11), ("move", 12), ("add", "46")]

    restored = edit_static_playlist(plex, "88", "server-1", after, ("44", "47", "45"), persist)
    assert [item.rating_key for item in restored] == ["44", "47", "45"]
    assert restored[0].playlist_item_id == 10
    assert restored[2].playlist_item_id == 12


def test_edit_refuses_same_tracks_with_changed_entry_identity() -> None:
    before = (entry(10, "44"),)
    plex = MemoryPlaylist(entry(11, "44"))
    with pytest.raises(PlexIntegrationError, match="changed"):
        edit_static_playlist(plex, "88", "server-1", before, ("45",), lambda _: None)
    assert plex.commands == []


@pytest.mark.parametrize(
    ("keys", "requested"),
    [(("44", "44"), ("45",)), (("44",), ("45", "45"))],
)
def test_repeated_tracks_cannot_be_guaranteed_restorable(
    keys: tuple[str, ...], requested: tuple[str, ...]
) -> None:
    before = tuple(entry(index + 1, key) for index, key in enumerate(keys))
    plex = MemoryPlaylist(*before)
    with pytest.raises(ValueError, match="repeated"):
        edit_static_playlist(plex, "88", "server-1", before, requested, lambda _: None)
    assert plex.commands == []


def test_concurrent_remote_edit_stops_before_the_next_change() -> None:
    before = (entry(10, "44"), entry(11, "45"))
    plex = MemoryPlaylist(*before)
    plex.after_command = lambda: plex.tracks.append(entry(200, "96"))
    with pytest.raises(PlexIntegrationError, match="different"):
        edit_static_playlist(plex, "88", "server-1", before, ("45", "46"), lambda _: None)
    assert plex.commands == [("remove", 10)]
    assert [item.rating_key for item in plex.tracks] == ["45", "96"]


def test_readback_recovers_acknowledgement_lost_after_write() -> None:
    plex = MemoryPlaylist(entry(10, "44"))

    def lose_reply() -> None:
        raise PlexIntegrationError("Disconnected after the command.")

    plex.after_command = lose_reply
    result = edit_static_playlist(
        plex, "88", "server-1", tuple(plex.tracks), ("44", "46"), lambda _: None
    )
    assert [item.rating_key for item in result] == ["44", "46"]


def test_plex_playlist_creation_and_removal_use_static_audio_playlist_api() -> None:
    import json
    from urllib.parse import parse_qs, urlsplit

    from beatneat.application.plex_integration import PlexClient

    calls: list[tuple[str, str, dict[str, list[str]]]] = []

    def transport(method: str, url: str, *_: object) -> bytes:
        parts = urlsplit(url)
        calls.append((method, parts.path, parse_qs(parts.query)))
        return json.dumps(
            {
                "MediaContainer": {
                    "Metadata": [
                        {
                            "ratingKey": "88",
                            "title": "Folk & Soul",
                            "playlistType": "audio",
                            "smart": False,
                        }
                    ]
                }
            }
        ).encode()

    client = PlexClient("https://plex.example.test", transport=transport)
    created = client.create_static_audio_playlist("Folk & Soul")
    assert created.rating_key == "88"
    client.delete_static_audio_playlist(created.rating_key)
    assert calls == [
        ("POST", "/playlists", {"type": ["audio"], "title": ["Folk & Soul"], "smart": ["0"]}),
        ("DELETE", "/playlists/88", {}),
    ]


def test_static_playlist_listing_refuses_a_truncated_result() -> None:
    from beatneat.application.plex_integration import PlexClient

    def transport(*_args: object) -> bytes:
        return b'{"MediaContainer":{"size":0,"totalSize":4,"Metadata":[]}}'

    client = PlexClient("https://plex.example.test", transport=transport)
    with pytest.raises(PlexIntegrationError, match="incomplete"):
        client.list_static_audio_playlists()


def test_playlist_items_continue_until_the_reported_total() -> None:
    import json

    from beatneat.application.plex_integration import PlexClient

    offsets: list[int] = []

    def transport(_method: str, _url: str, headers: dict[str, str], *_args: object) -> bytes:
        offset = int(headers["X-Plex-Container-Start"])
        offsets.append(offset)
        return json.dumps(
            {
                "MediaContainer": {
                    "size": 1,
                    "totalSize": 2,
                    "Metadata": [{"playlistItemID": offset + 1, "ratingKey": str(offset + 40)}],
                }
            }
        ).encode()

    client = PlexClient("https://plex.example.test", transport=transport)
    assert [item.rating_key for item in client.list_playlist_items("88")] == ["40", "41"]
    assert offsets == [0, 1]
