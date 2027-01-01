"""Synthetic, exact playlist edits preserve entry identity and order."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import nullcontext

import pytest

from beatneat.application.plex_integration import PlexClient, PlexIntegrationError, PlexPlaylistItem
from beatneat.application.plex_playlist_writer import append_verified
from beatneat.application.static_plex_playlist import PlaylistEdit, edit_static_playlist


def entry(item_id: int, key: str) -> PlexPlaylistItem:
    return PlexPlaylistItem(item_id, key, None, f"Track {key}", None, ())


class MemoryPlaylist:
    def __init__(self, *tracks: PlexPlaylistItem) -> None:
        self.tracks = list(tracks)
        self.after_command: Callable[[], None] = lambda: None
        self.commands: list[tuple[str, str | int]] = []
        self.receipts = []
        self.append_page: Callable[[tuple[str, ...]], None] = lambda _: pytest.fail(
            "unexpected page"
        )

    def observed(self, edit, rows):
        self.receipts.extend(row.playlist_item_id for row in rows[len(edit.before) :])

    def add_playlist_items(self, _key, page, *, machine_identifier):
        assert machine_identifier == "server-1"
        self.append_page(page)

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

    after = edit_static_playlist(
        plex, "88", "server-1", before, ("45", "44", "46"), persist, observed=plex.observed
    )
    assert [item.rating_key for item in after] == ["45", "44", "46"]
    assert [item.playlist_item_id for item in after[:2]] == [12, 10]
    assert plex.commands == [("remove", 11), ("move", 12), ("add", "46")]

    restored = edit_static_playlist(
        plex, "88", "server-1", after, ("44", "47", "45"), persist, observed=plex.observed
    )
    assert [item.rating_key for item in restored] == ["44", "47", "45"]
    assert restored[0].playlist_item_id == 10
    assert restored[2].playlist_item_id == 12
    assert plex.receipts == [after[-1].playlist_item_id, restored[1].playlist_item_id]


@pytest.mark.parametrize("size", [501, 10_000, 100_000])
def test_long_edit_moves_only_the_displaced_entry_and_keeps_other_ids(size):
    before = tuple(entry(i + 1000, str(i)) for i in range(1, size + 1))
    plex = MemoryPlaylist(*before)
    target = (*(row.rating_key for row in before[1:-1]), "1", str(size + 1))
    intents = []
    after = edit_static_playlist(
        plex, "88", "server-1", before, target, intents.append, observed=plex.observed
    )
    assert tuple(row.rating_key for row in after) == target
    assert after[:-1] == (*before[1:-1], before[0])
    assert len(intents) == len(plex.commands) == 3
    assert ("move", before[0].playlist_item_id) in plex.commands
    assert plex.receipts == [after[-1].playlist_item_id]


def test_edit_refuses_same_tracks_with_changed_entry_identity() -> None:
    before = (entry(10, "44"),)
    plex = MemoryPlaylist(entry(11, "44"))
    with pytest.raises(PlexIntegrationError, match="changed"):
        edit_static_playlist(
            plex, "88", "server-1", before, ("45",), lambda _: None, observed=plex.observed
        )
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
        edit_static_playlist(
            plex, "88", "server-1", before, requested, lambda _: None, observed=plex.observed
        )
    assert plex.commands == []


def test_concurrent_remote_edit_stops_before_the_next_change() -> None:
    before = (entry(10, "44"), entry(11, "45"))
    plex = MemoryPlaylist(*before)
    plex.after_command = lambda: plex.tracks.append(entry(200, "96"))
    with pytest.raises(PlexIntegrationError, match="different"):
        edit_static_playlist(
            plex, "88", "server-1", before, ("45", "46"), lambda _: None, observed=plex.observed
        )
    assert plex.commands == [("remove", 10)]
    assert [item.rating_key for item in plex.tracks] == ["45", "96"]


def test_lost_acknowledgement_never_supplies_an_entry_id() -> None:
    plex = MemoryPlaylist(entry(10, "44"))

    def lose_reply() -> None:
        raise PlexIntegrationError("Disconnected after the command.")

    plex.after_command = lose_reply
    with pytest.raises(PlexIntegrationError, match="Disconnected"):
        edit_static_playlist(
            plex,
            "88",
            "server-1",
            tuple(plex.tracks),
            ("44", "46"),
            lambda _: None,
            observed=plex.observed,
        )
    assert [item.rating_key for item in plex.tracks] == ["44", "46"]
    assert not plex.receipts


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


def test_playlist_readback_refuses_a_wrong_offset() -> None:
    from beatneat.application.plex_integration import PlexClient

    def transport(*_args: object) -> bytes:
        return b'{"MediaContainer":{"offset":500,"size":0,"totalSize":0,"Metadata":[]}}'

    client = PlexClient("https://plex.example.test", transport=transport)
    with pytest.raises(PlexIntegrationError):
        client.list_playlist_items("88")


@pytest.mark.parametrize("fault", ["duplicate", "truncated", "total", "invalid", "none"])
def test_verify_music_paths_counts_pages_and_refuses_unproven_rows(fault: str) -> None:
    import json

    from beatneat.application.plex_integration import PlexClient

    def transport(_method: str, _url: str, headers: dict[str, str], *_args: object) -> bytes:
        offset = int(headers["X-Plex-Container-Start"])
        first = {"ratingKey": str(offset + 1), "Media": [{"Part": [{"file": "/music/a.mp3"}]}]}
        last = {**first, "ratingKey": str(offset + 2)}
        page = {"size": 2, "offset": offset, "totalSize": 4, "Metadata": [first, last]}
        if offset:
            if fault == "duplicate":
                first["ratingKey"] = "1"
            elif fault == "truncated":
                page["size"] = 3
            elif fault == "total":
                page["totalSize"] = 3
            elif fault == "invalid":
                first.pop("ratingKey")
        return json.dumps({"MediaContainer": page}).encode()

    client = PlexClient("https://plex.example.test", transport=transport)
    counts = []
    pages = client.iter_track_plays(
        "7",
        page_size=2,
        verify_paths=True,
        page_progress=lambda done, total: counts.append((done, total)),
    )
    if fault == "none":
        assert len(list(pages)) == 2 and counts == [(2, 4), (4, 4)]
    elif fault in {"total", "duplicate"}:
        from beatneat.application.plex_integration import PlexListingChangedError

        with pytest.raises(PlexListingChangedError):
            list(pages)
    else:
        with pytest.raises(PlexIntegrationError):
            list(pages)


def test_read_after_page_keeps_the_prefix_when_a_later_window_is_too_large():
    reads = []
    expected = tuple(entry(i, str(i)) for i in range(1, 10_001))

    class Client(PlexClient):
        def _playlist_window(self, key, offset, limit):
            reads.append((offset, limit))
            if offset == 5000 and limit == 5000:
                raise PlexIntegrationError("Plex response exceeded the safe size limit.")
            return expected[offset : offset + limit], len(expected)

    client = Client("https://plex.example.test")
    assert client.read_after_playlist_page("88") == expected
    assert reads == [(0, 5000), (5000, 5000), (5000, 2500), (7500, 2500)]


@pytest.mark.parametrize("fault", ["length", "body", "short", "cut", "changed", "single"])
def test_read_back_large_songs_never_sends_the_add_twice(monkeypatch, fault):
    from beatneat.application import plex_integration as plex

    writes = []
    reads = []
    saved = []
    before = tuple((i, str(i)) for i in range(1, 4751))
    songs = tuple(str(i) for i in range(4751, 5001))

    class Reply:
        status = 200

        def __init__(self, request):
            self.url = request.full_url
            self.headers = {}
            self.body = b""
            if request.get_method() == "PUT":
                writes.append(self.url)
                return
            assert request.get_method() == "GET"
            start = int(request.get_header("X-plex-container-start"))
            limit = int(request.get_header("X-plex-container-size"))
            reads.append((start, limit))
            count = min(5000 - start, limit)
            if fault == "single" or (
                fault not in {"short", "cut"} and count * 3400 > plex._MAX_RESPONSE_BYTES
            ):
                length = max(count * 3400, plex._MAX_RESPONSE_BYTES + 1)
                if fault == "body":
                    self.body = b"x" * length
                else:
                    self.headers["Content-Length"] = str(length)
                return
            if fault in {"short", "cut"} and start == 0:
                count = 4750
            items = [
                {"playlistItemID": i, "ratingKey": str(i)}
                for i in range(start + 1, start + count + 1)
            ]
            page = {"offset": start, "size": count, "Metadata": items}
            if fault != "short":
                page["totalSize"] = 5001 if fault == "changed" and start else 5000
            self.body = json.dumps({"MediaContainer": page}).encode()

        def read(self, size):
            return self.body[:size]

        def geturl(self):
            return self.url

    class Opener:
        def open(self, request, timeout):
            return nullcontext(Reply(request))

    monkeypatch.setattr(plex, "build_opener", lambda *_: Opener())
    client = PlexClient("https://plex.example.test")
    if fault in {"changed", "single"}:
        with pytest.raises(PlexIntegrationError, match=r"count changed|safe size"):
            append_verified(client, "88", "server", before, songs, saved.append, page=True)
        assert not saved
        if fault == "single":
            assert reads[-1] == (0, 1) and len(reads) <= 14
        else:
            assert reads[-1][0] > 0
    else:
        result = append_verified(client, "88", "server", before, songs, saved.append, page=True)
        assert saved == [result] and len(result) == 5000
        assert reads[1] == ((4750, 2500) if fault in {"short", "cut"} else (0, 2500))
    assert len(writes) == 1


def test_append_ten_thousand_to_a_new_list_in_verified_pages() -> None:
    class CountingClient(PlexClient):
        def __init__(self):
            self.tracks = []
            self.requests = 0

        def _playlist_window(self, key, offset, limit):
            self.requests += 1
            return tuple(self.tracks[offset : offset + limit]), len(self.tracks)

        def add_playlist_items(self, key, page, *, machine_identifier):
            self.requests += 1
            append(page)

    plex = CountingClient()
    target = tuple(str(i) for i in range(1, 10_001))
    pending: list[PlaylistEdit] = []
    written = 0

    def remember(edit: PlaylistEdit) -> None:
        assert edit.before == tuple(plex.tracks)
        assert not pending
        pending.append(edit)

    def append(page: tuple[str, ...]) -> None:
        nonlocal written
        assert len(pending) == 1
        assert 0 < len(page) < 1000
        assert page == target[written : written + len(page)]
        for key in page:
            written += 1
            plex.tracks.append(entry(written, key))

    def observed(edit: PlaylistEdit, rows: tuple[PlexPlaylistItem, ...]) -> None:
        assert pending.pop() == edit
        assert rows == tuple(plex.tracks)
        assert tuple(row.rating_key for row in rows[len(edit.before) :]) == edit.page

    result = edit_static_playlist(
        plex, "88", "server-1", (), target, remember, pages=True, observed=observed
    )
    assert not pending
    assert tuple(row.rating_key for row in result) == target
    # Previously one empty read, forty PUTs and tail reads, then twenty final windows.
    assert plex.requests == 121
    assert plex.requests <= 1.3 * (1 + 40 + 40 + 20)


def test_append_refuses_too_many_or_existing_entries_before_writing() -> None:
    plex = MemoryPlaylist()
    for before, target in [
        ((), tuple(str(i) for i in range(1, 1_000_002))),
        ((entry(9, "33"),), ("22", "11")),
    ]:
        with pytest.raises(ValueError):
            edit_static_playlist(
                plex,
                "88",
                "server-1",
                before,
                target,
                lambda _: pytest.fail("intent"),
                pages=True,
                observed=plex.observed,
            )
    assert not plex.commands


@pytest.mark.parametrize("failure", ["short", "reordered", "reused-id", "unrelated"])
def test_append_stops_after_the_first_unverified_page(failure: str) -> None:
    plex = MemoryPlaylist()
    pages = 0

    def append(page: tuple[str, ...]) -> None:
        nonlocal pages
        pages += 1
        plex.tracks.extend(entry(i, key) for i, key in enumerate(page, 1))
        if failure == "short":
            plex.tracks.pop()
        elif failure == "reordered":
            plex.tracks.reverse()
        elif failure == "reused-id":
            plex.tracks[1] = entry(1, page[1])
        else:
            plex.tracks.append(entry(1001, "75555"))

    plex.append_page = append
    with pytest.raises(PlexIntegrationError):
        edit_static_playlist(
            plex,
            "88",
            "server-1",
            (),
            tuple(str(i) for i in range(1, 1501)),
            lambda _: None,
            pages=True,
            observed=plex.observed,
        )
    assert pages == 1 and not plex.receipts


def test_static_page_transport_and_complete_name_check() -> None:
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
                            "ratingKey": "41",
                            "title": "Other",
                            "playlistType": "video",
                            "smart": False,
                        },
                        {
                            "ratingKey": "42",
                            "title": "Existing",
                            "playlistType": "audio",
                            "smart": True,
                        },
                        {
                            "ratingKey": "43",
                            "title": "New",
                            "playlistType": "audio",
                            "smart": False,
                            "guid": "playlist-43",
                            "leafCount": 0,
                            "summary": "New list",
                        },
                    ]
                }
            }
        ).encode()

    client = PlexClient("https://plex.example.test", transport=transport)
    all_lists = client.playlist_inventory()
    assert [row.title for row in all_lists] == ["Other", "Existing", "New"]
    assert [row.static_audio for row in all_lists] == [False, False, True]
    client.add_playlist_items("43", ("251", "6", "11"), machine_identifier="server-1")
    for bad in [(), ("2,3",), ("4", "4"), ("bad",), ("0",), ("11",) * 1000]:
        with pytest.raises(ValueError):
            client.add_playlist_items("43", bad, machine_identifier="server-1")
    assert calls == [
        ("GET", "/playlists", {}),
        (
            "PUT",
            "/playlists/43/items",
            {"uri": ["server://server-1/com.plexapp.plugins.library/library/metadata/251,6,11"]},
        ),
    ]


def test_untitled_foreign_playlist_and_track_without_file_do_not_block_imports():
    import json

    from beatneat.application.plex_integration import PlexClient

    def transport(_method, url, *_args):
        items = (
            [{"ratingKey": "2"}, {"ratingKey": "3", "title": "Sky"}]
            if url.endswith("/playlists")
            else [
                {"ratingKey": "10"},
                {"ratingKey": "11", "Media": [{"Part": [{"file": "/x.mp3"}]}]},
            ]
        )
        return json.dumps(
            {"MediaContainer": {"size": 2, "totalSize": 2, "Metadata": items}}
        ).encode()

    client = PlexClient("https://plex.example.test", transport=transport)
    assert [p.title for p in client.playlist_inventory() if p.title] == ["Sky"]
    assert [
        item.rating_key for page in client.iter_track_plays("3", verify_paths=True) for item in page
    ] == ["11"]


def test_incomplete_or_duplicated_playlist_inventory_fails_closed() -> None:
    import json

    from beatneat.application.plex_integration import PlexClient

    row = {"ratingKey": "4", "title": "Reserved"}
    for bad in [
        {"size": 1, "totalSize": 2, "Metadata": [row]},
        {"Metadata": [row, row]},
        {"Metadata": [{"ratingKey": "n/a", "title": "Other"}]},
    ]:

        def transport(*_args: object, container=bad) -> bytes:
            return json.dumps({"MediaContainer": container}).encode()

        client = PlexClient("https://plex.example.test", transport=transport)
        with pytest.raises(PlexIntegrationError):
            client.playlist_inventory()


@pytest.mark.parametrize("fault", ["ok", "partial", "offset", "count", "more", "id", "duplicate"])
def test_append_readback_requests_only_the_new_entries_and_proves_the_count(fault):
    import json

    from beatneat.application.plex_integration import PlexClient

    def transport(method, url, headers, *_args):
        assert method == "GET" and url.endswith("/playlists/12/items")
        assert headers["X-Plex-Container-Start"] == "500"
        assert headers["X-Plex-Container-Size"] == "2"
        items = [
            {"ratingKey": "52", "playlistItemID": 501},
            {"ratingKey": "53", "playlistItemID": 502},
        ]
        if fault == "id":
            items[1].pop("playlistItemID")
        elif fault == "duplicate":
            items[1]["playlistItemID"] = 501
        elif fault == "partial":
            items.pop()
        elif fault == "more":
            items.append({"ratingKey": "54", "playlistItemID": 503})
        page = {
            "offset": 0 if fault == "offset" else 500,
            "totalSize": 503 if fault == "count" else 500 + len(items),
            "size": len(items),
            "Metadata": items,
        }
        return json.dumps({"MediaContainer": page}).encode()

    client = PlexClient("https://plex.example.test", transport=transport)
    if fault in {"ok", "partial"}:
        rows = client.playlist_item_page("12", offset=500, limit=2)
        assert [r.playlist_item_id for r in rows] == ([501, 502] if fault == "ok" else [501])
    else:
        with pytest.raises(PlexIntegrationError):
            client.playlist_item_page("12", offset=500, limit=2)
