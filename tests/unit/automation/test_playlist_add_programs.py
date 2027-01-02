"""Exercise the real adapters against bounded, invented answers only."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.automation.test_playlist_additions import confirm, run
from tests.unit.automation.test_playlist_export_operations import service as service

from beatneat.application.media_server_refresh import MediaServerRefresh
from beatneat.automation.service import AutomationService
from beatneat.providers.media_server_http import MediaServerRequester


class Answers:
    def __init__(self) -> None:
        self.ids: list[str] = []
        self.exists = False
        self.bad = False

    def send(self, method: str, path: str, **kw: Any) -> Any:
        query = kw.get("query", {})
        body: Any = {}
        if method == "GET":
            if path == "/System/Info":
                body = {"Id": "machine"}
            elif path == "/Playlists/8/Items":
                assert query["UserId"] == "person"
                rows = [{"Id": item, "PlaylistItemId": f"e{item}"} for item in self.ids]
                body = dict(Items=rows, TotalRecordCount=len(rows))
            else:
                assert path == "/Users/person/Items"
                if query["IncludeItemTypes"] == "Playlist":
                    rows = [{"Id": "8", "Name": "Set", "MediaType": "Audio"}] if self.exists else []
                else:
                    rows = [{"Path": f"/music/{n}.flac", "Id": str(n)} for n in [1, 2, 3]]
                body = dict(Items=rows, TotalRecordCount=len(rows) + int(self.bad))
        elif method == "DELETE":
            assert path == "/Playlists/8/Items"
            entries = query["EntryIds"].split(",")
            self.ids = [item for item in self.ids if f"e{item}" not in entries]
        elif path == "/Playlists":
            self.exists = True
            body = {"Id": "8"}
        else:
            assert method == "POST" and path == "/Playlists/8/Items"
            self.ids.extend(query["Ids"].split(","))
        return SimpleNamespace(body=json.dumps(body).encode(), status=200)


@pytest.mark.parametrize("program", ["jellyfin", "emby"])
def test_user_mapping_and_entry_ids(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, program: str
) -> None:
    args = dict(program=program, paths=[str(tmp_path / f"{n}.flac") for n in (2, 1, 4)], name="Set")
    server = Answers()
    settings = {
        "enabled": True,
        "url": "https://media.invalid",
        "playlist_user_id": "person",
        "mappings": [dict(local_root=str(tmp_path), server_root="/music")],
    }
    service.update_settings({f"media_server_{program}": settings})
    monkeypatch.setattr(MediaServerRefresh, "_credential", lambda *args: None)
    assert run(service, "preview", **args)["status"] == "missing_key"
    monkeypatch.setattr(MediaServerRefresh, "_requester_for_playlists", lambda *args: server)
    server.bad = True
    assert run(service, "preview", **args)["status"] == "unavailable"
    server.bad = False
    preview = run(service, "preview", **args)
    assert preview["unknown"] == 1
    added = confirm(service, preview)
    assert server.ids == ["2", "1"]
    server.ids.insert(1, "3")
    undo = run(service, "undo.preview", addition_id=added["addition_id"])
    assert confirm(service, undo, True)["status"] == "undone" and server.ids == ["3"]


def test_delete_only_for_playlist_entries() -> None:
    from beatneat.providers.media_server_http import MediaServerRequestError

    requester = MediaServerRequester("https://media.invalid")
    for path in ("/Items/1", "/Playlists/../Items", "/Playlists/2/Items"):
        with pytest.raises(MediaServerRequestError):
            requester.send("DELETE", path, query={"Ids": "1"})  # type: ignore[arg-type]


def test_jriver_precreated_only(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.media_server_settings import NetworkPathMapping
    from beatneat.application.playlist_jriver_copies import JRiverCopies
    from beatneat.providers.media_server_jriver import JRiverPlaylist

    mapping = NetworkPathMapping(local_root=str(tmp_path), server_root="/music")
    keys = [2]

    class Client:
        def playlist_keys(self, key: int) -> tuple[int, ...]:
            return tuple(keys)

        def playlists(self) -> list[Any]:
            return [JRiverPlaylist(4, "Set", "Set", "Playlist")]

        def entry_by_path(self, path: str, *args: Any, **kwargs: Any) -> Any:
            return SimpleNamespace(key=int(Path(path).stem), filename=path)

        def rebuild_playlist(
            self, key: int, items: list[int], support: Any, *, clear: bool = True
        ) -> None:
            if clear:
                keys.clear()
            keys.extend(items)

    session = SimpleNamespace(
        client=Client(),
        support=object(),
        library="music",
        view=SimpleNamespace(scope="here", connection=SimpleNamespace(mappings=[mapping])),
    )
    monkeypatch.setattr(JRiverCopies, "_connect", lambda self: session)
    args = dict(program="jriver", paths=[str(tmp_path / f"{n}.flac") for n in (3, 2, 1)])
    assert run(service, "preview", **args, name="Set")["status"] == "blocked"
    added = confirm(service, run(service, "preview", **args, playlist_id="4"))
    assert keys == [2, 3, 1]
    undo = run(service, "undo.preview", addition_id=added["addition_id"])
    assert confirm(service, undo, True)["status"] == "undone" and keys == [2]

    # The tested JRiver API clears before restoring old keys. A lost reply just
    # after Clear must still leave a reviewed way to finish the interrupted Undo.
    from tests.unit.automation.test_playlist_additions import Stop

    from beatneat.automation.playlist_add_operations import recover_additions

    addition = confirm(service, run(service, "preview", **args, playlist_id="4"))
    undo_args = dict(addition_id=addition["addition_id"])
    undo = run(service, "undo.preview", **undo_args)

    def cut(*args: Any, **kwargs: Any) -> None:
        keys.clear()
        raise Stop

    with monkeypatch.context() as patch:
        patch.setattr(Client, "rebuild_playlist", cut)
        with pytest.raises(Stop):
            confirm(service, undo, True)
    assert recover_additions(service) == 1 and keys == []
    finish = run(service, "undo.preview", **undo_args)
    assert finish["restore"] == 1 and finish["remove"] == 0
    assert confirm(service, finish, True)["status"] == "undone" and keys == [2]


def test_entry_requests_are_scoped_to_playlist_parameters() -> None:
    from tests.unit.providers.test_media_server_http import FakeTransport

    from beatneat.providers.media_server_http import MediaServerRequestError

    transport = FakeTransport()
    ordinary = MediaServerRequester("https://media.invalid", transport=transport)
    requester = ordinary.for_playlists()
    requester.send(
        "GET", "/Users/person/Items", query={"IncludeItemTypes": "Audio", "Limit": "250"}
    )
    requester.send("POST", "/Playlists/4/Items", query={"Ids": "8,9", "UserId": "person"})
    requester.send("DELETE", "/Playlists/4/Items", query={"EntryIds": "e1,e2"})
    assert len(transport.requests) == 3
    with pytest.raises(MediaServerRequestError):
        ordinary.send("GET", "/Users/person/Items", query={"Limit": "250"})
    with pytest.raises(MediaServerRequestError):
        requester.send("DELETE", "/Items/4", query={"EntryIds": "e1"})
    assert len(transport.requests) == 3


@pytest.mark.parametrize("name", ["kodi", "navidrome"])
def test_device_paths(service: AutomationService, tmp_path: Path, name: str) -> None:
    from tests.unit.automation.test_playlist_export_operations import _kodi, _navidrome

    music = tmp_path / "Music"
    (music / "Jazz").mkdir(parents=True, exist_ok=True)
    path = music / "Jazz" / "A.flac"
    path.write_bytes(b"music")
    if name == "kodi":
        _kodi(service, music, music)
    else:
        _navidrome(service, music)
    preview = run(service, "preview", program=name, name="Set", paths=[str(path)])
    added = confirm(service, preview)
    target = music / "Set.m3u8"
    assert added["status"] == "added"
    assert ("smb://nas/jazz/A.flac" if name == "kodi" else "Jazz/A.flac") in target.read_text()
    if name == "navidrome":
        assert service.scans == [added["addition_id"]]
    undo = run(service, "undo.preview", addition_id=added["addition_id"])
    assert confirm(service, undo, True)["status"] == "undone"
    assert not target.exists()


def test_plex_pages_and_new_playlist(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.plex_integration import PlexPathMapper, PlexPlaylist

    entries: list[Any] = []
    playlists: list[Any] = []

    class Client:
        def status(self) -> Any:
            return SimpleNamespace(machine_identifier="machine")

        def playlist_inventory(self) -> list[Any]:
            return [
                SimpleNamespace(
                    rating_key=p.rating_key,
                    title=p.title,
                    count=len(entries),
                    static_audio=not p.smart,
                    stable_digest="stable",
                )
                for p in playlists
            ]

        def list_tracks(self, library: str, *, catalog_page: Any) -> None:
            catalog_page([SimpleNamespace(file_paths=("/music/A.flac",), rating_key="7")], True)

        def create_static_audio_playlist(self, name: str) -> Any:
            playlists.append(PlexPlaylist("9", name, False))
            return playlists[0]

        def list_playlist_items(self, key: str) -> list[Any]:
            return entries

        def add_playlist_items(
            self, key: str, items: tuple[str, ...], *, machine_identifier: str
        ) -> None:
            assert (key, items, machine_identifier) == ("9", ("7",), "machine")
            entries.append(SimpleNamespace(playlist_item_id=33, rating_key="7"))

        def remove_playlist_item(self, key: str, entry: int) -> None:
            assert entry == 33
            entries.clear()

    client = Client()
    monkeypatch.setattr(
        service,
        "_configured_plex",
        lambda: (
            SimpleNamespace(plex_library_key="1"),
            client,
            PlexPathMapper(str(tmp_path), "/music"),
        ),
    )
    preview = run(service, "preview", program="plex", name="Set", paths=[str(tmp_path / "A.flac")])
    result = confirm(service, preview)
    assert result["status"] == "added" and len(entries) == 1
    undo = run(service, "undo.preview", addition_id=result["addition_id"])
    assert confirm(service, undo, True)["status"] == "undone" and not entries


def test_restart_cannot_claim_another_playlist_with_the_same_name(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_playlist_additions import Program, Stop

    from beatneat.application.playlist_additions import Target
    from beatneat.automation import playlist_add_operations as operations

    class Created(Program):
        key = ""

        def playlists(self) -> list[Any]:
            return [Target(self.key, "Set", len(self.entries))] if self.key else []

        def create(self, name: str) -> str:
            self.key = "1"
            return self.key

        def read(self, key: str) -> list[tuple[str, str]]:
            if key != self.key:
                raise OSError
            return self.entries.copy()

    dest = Created("plex")
    dest.entries = []
    dest.stop = "after"
    monkeypatch.setattr(operations, "program", lambda *args: dest)
    preview = run(service, "preview", program="plex", name="Set", paths=[str(tmp_path / "9.flac")])
    with pytest.raises(Stop):
        confirm(service, preview)
    dest.key = "other"
    assert operations.recover_additions(service) == 0
    assert "confirmation_id" not in run(service, "undo.preview", addition_id=preview["addition_id"])
    dest.key = "1"
    assert operations.recover_additions(service) == 1


def test_stop_while_checking_says_only_that_it_stopped(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.playlist_add_operations import AddPreview, call

    body = AddPreview(program="plex", playlist_id="1", paths=[str(tmp_path / "1.flac")])
    asked = dict(is_cancelled=lambda: True)
    assert call(service, "preview", body, asked) == {"status": "stopped"}


class Pages:
    """A Plex playlist, and what goes wrong with a page of new songs."""

    def __init__(self) -> None:
        self.rows = [SimpleNamespace(playlist_item_id=1, rating_key="900")]
        self.sent: list[tuple[str, ...]] = []
        self.without: set[str] = set()
        self.between = False

    def status(self) -> Any:
        return SimpleNamespace(machine_identifier="machine")

    def playlist_inventory(self) -> list[Any]:
        return [
            SimpleNamespace(
                rating_key="9", title="Set", count=1, static_audio=True, stable_digest="stable"
            )
        ]

    def list_tracks(self, library: str, *, catalog_page: Any) -> None:
        rows = [
            SimpleNamespace(file_paths=(f"/music/{n}.flac",), rating_key=str(n))
            for n in range(1, 601)
        ]
        catalog_page(rows, True)

    def list_playlist_items(self, key: str) -> list[Any]:
        return self.rows.copy()

    def _add(self, song: str) -> None:
        number = self.rows[-1].playlist_item_id + 1
        self.rows.append(SimpleNamespace(playlist_item_id=number, rating_key=song))

    def add_playlist_items(
        self, key: str, items: tuple[str, ...], *, machine_identifier: str
    ) -> None:
        self.sent.append(items)
        for item in items:
            if item not in self.without:
                self._add(item)
        if self.between:
            self._add("901")

    def remove_playlist_item(self, key: str, entry: int) -> None:
        self.rows = [row for row in self.rows if row.playlist_item_id != entry]


@pytest.fixture
def pages(service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Pages:
    from beatneat.application.plex_integration import PlexPathMapper

    client = Pages()
    settings = SimpleNamespace(plex_library_key="1")
    monkeypatch.setattr(
        service,
        "_configured_plex",
        lambda: (settings, client, PlexPathMapper(str(tmp_path), "/music")),
    )
    return client


def _six_hundred(service: AutomationService, tmp_path: Path) -> dict[str, Any]:
    paths = [str(tmp_path / f"{n}.flac") for n in range(1, 601)]
    preview = run(service, "preview", program="plex", playlist_id="9", paths=paths)
    return confirm(service, preview)


def test_songs_that_plex_no_longer_has_do_not_keep_the_other_pages_back(
    service: AutomationService, tmp_path: Path, pages: Pages
) -> None:
    pages.without = {"7", "300"}
    added = _six_hundred(service, tmp_path)
    assert len(pages.sent) == 3
    assert (added["status"], added["added"]) == ("partial", 598)
    undo = run(service, "undo.preview", addition_id=added["addition_id"])
    assert confirm(service, undo, True)["status"] == "undone"
    assert [row.rating_key for row in pages.rows] == ["900"]


def test_nothing_more_is_sent_to_a_plex_playlist_that_somebody_else_changes_meanwhile(
    service: AutomationService, tmp_path: Path, pages: Pages
) -> None:
    """The first page arrived, and another song came right behind it. That is said at once, and
    not at the next start."""

    pages.between = True
    added = _six_hundred(service, tmp_path)
    assert len(pages.sent) == 1
    assert (added["status"], added["added"]) == ("partial", 250)
    undo = run(service, "undo.preview", addition_id=added["addition_id"])
    assert confirm(service, undo, True)["status"] == "undone"
    assert [row.rating_key for row in pages.rows] == ["900", "901"]
