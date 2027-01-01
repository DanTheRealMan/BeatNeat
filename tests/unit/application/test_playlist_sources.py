"""0.9.11: reading playlists from a made-up Plex and from files, against a small Library."""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text

from beatneat.application import gui_yield, playlist_sources
from beatneat.application.media_server_settings import KodiConnection
from beatneat.application.playlist_contract import PlaylistControls
from beatneat.application.playlist_index import (
    forget_playlist_indexes,
    playlist_index_for,
)
from beatneat.application.playlist_sources import (
    PlaylistFileSource,
    PlexPlaylistSource,
    library_facts,
)
from beatneat.application.plex_integration import (
    PlexIntegrationError,
    PlexPathMapper,
    PlexPlaylist,
    PlexPlaylistItem,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.m3u_previews import M3uPreviews, SavedArrangements
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_playlist_recipe_repository import PlaylistRecipeRepository
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.plex_playlist_recipe import PlaylistRecipeInput
from beatneat.domain.scope import ScanRoot

NOW = PlaylistControls()


class Plex:
    server_url = "https://plex.example.test"

    def __init__(self) -> None:
        self.lists = [
            PlexPlaylist("41", "Long drive", False, 4),
            PlexPlaylist("42", "Recently added", True, 4),
            PlexPlaylist("43", "Nineties", False, 4),
            PlexPlaylist("44", "Everything", False, 12_345),
        ]
        self.items = [
            self.item(1, "901", "East.mp3"),
            self.item(2, "902", "Elsewhere.mp3"),
            self.item(3, "901", "East.mp3"),
            self.item(4, "903", None),
        ]
        self.down = False
        self.item_reads = 0

    @staticmethod
    def item(entry: int, key: str, name: str | None) -> PlexPlaylistItem:
        paths = () if name is None else (f"/music/{name}",)
        return PlexPlaylistItem(
            entry, key, None, f"Plex {key}", "The Lanterns", paths, "Harbour", "The Lanterns", 200.0
        )

    def list_playlists(self) -> tuple[PlexPlaylist, ...]:
        if self.down:
            raise PlexIntegrationError("Plex did not answer in time.")
        return tuple(self.lists)

    def list_playlist_items(self, _key: str) -> tuple[PlexPlaylistItem, ...]:
        self.item_reads += 1
        return tuple(self.items)


@pytest.fixture
def case(tmp_path: Path) -> Iterator[Any]:
    forget_playlist_indexes()
    music = tmp_path / "Music"
    music.mkdir()
    factory = create_session_factory(create_database(tmp_path / "library.db"))
    songs = {}
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(music), available=True)
        for number, (name, artist, genre, year) in enumerate(
            [("East", "Ada Moss", "Folk; Rock", 1994), ("West", "The Lanterns", None, None)], 1
        ):
            path = music / f"{name}.mp3"
            path.write_bytes(b"song")
            row = InventoryRecordModel(
                path=str(path),
                normalized_path=normalize_path(path),
                filename=path.name,
                discovered_at=datetime(2026, 1, 1, tzinfo=UTC),
                size_bytes=4,
                modified_time_ns=number,
                status="ready",
                title=name,
                artist=artist,
                genre=genre,
                year=year,
                duration_seconds=100.0 * number,
            )
            session.add(row)
            session.flush()
            songs[name] = row.id
    plex = Plex()
    mapper = PlexPathMapper(str(music), "/music")
    try:
        yield SimpleNamespace(
            factory=factory,
            music=music,
            songs=songs,
            client=plex,
            plex=PlexPlaylistSource(factory, lambda: (None, plex, mapper)),
            files=PlaylistFileSource(factory),
        )
    finally:
        forget_playlist_indexes()


def _rule(case: Any, **where: Any) -> None:
    rule = PlaylistRecipeInput(name="Nineties by rule", track_ids=(case.songs["East"],), **where)
    PlaylistRecipeRepository(case.factory).save(rule, None)


def test_plex_entries_have_library_facts_or_their_own_and_repeats_stay_apart(case: Any) -> None:
    reading = case.plex.read("41", NOW)
    assert reading.blocked is None and reading.songs == 4 and reading.name == "Long drive"
    assert [entry.entry_id for entry in reading.entries] == ["1", "2", "3", "4"]
    east = case.songs["East"]
    assert [entry.song for entry in reading.entries] == [east, "plex:902", east, "plex:903"]
    first, second, _third, last = reading.entries
    assert (first.title, first.artist, first.seconds, first.key) == ("East", "Ada Moss", 100, "901")
    assert (second.title, second.album, second.seconds) == ("Plex 902", "Harbour", 200)
    assert second.path == str(case.music / "Elsewhere.mp3") and last.path is None

    case.client.items[0], case.client.items[1] = case.client.items[1], case.client.items[0]
    assert case.plex.read("41", NOW).digest != reading.digest


def test_ambiguous_plex_files_never_choose_a_repeat_by_file_order(case: Any) -> None:
    paths = ("/music/East.mp3", "/music/West.mp3")
    for files in (paths, paths[::-1], (paths[0], "/elsewhere/song.mp3")):
        case.client.items[1] = replace(case.client.items[1], file_paths=files)
        entries = case.plex.read("41", NOW).entries
        assert entries[1].song == "plex:902" and entries[1].path is None
        assert entries[1].song != entries[0].song


def test_plex_says_why_a_playlist_or_all_of_them_are_missing(case: Any) -> None:
    _rule(case, playlist_key="43")
    listed = case.plex.listing(NOW)
    blocks = {row.name: row.blocked and row.blocked.code for row in listed.playlists}
    assert blocks["Recently added"] == "smart" and blocks["Nineties"] == "saved_rule"
    assert blocks["Long drive"] is None and listed.problem is None
    smart = case.plex.read("42", NOW)
    assert smart.blocked.copy and len(smart.entries) == 4  # the model of an ordinary copy
    assert "Nineties by rule" in case.plex.read("43", NOW).blocked.reason

    reads = case.client.item_reads
    big = case.plex.read("44", NOW)
    assert (big.blocked.code, big.songs, big.entries) == ("changed", 12_345, ())
    assert case.plex.read("99", NOW).blocked.code == "gone" and case.client.item_reads == reads + 1
    case.client.down = True
    assert case.plex.listing(NOW).problem.code == "unreachable"
    unread = case.plex.read("41", NOW).blocked
    assert unread.code == "unreadable" and unread.reason.endswith("Plex did not answer in time.")

    def nothing() -> Any:
        raise ValueError("Enable Plex integration in Settings before synchronizing.")

    assert PlexPlaylistSource(case.factory, nothing).listing(NOW).problem.code == "not_set_up"


def test_refused_access_is_not_an_outage(case: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.application.plex_integration import PlexAccessRefusedError

    def denied() -> None:
        raise PlexAccessRefusedError("Denied", status=401)

    monkeypatch.setattr(case.client, "list_playlists", denied)
    assert case.plex.listing(NOW).problem.code == "access_refused"
    assert case.plex.read("41", NOW).blocked.code == "access_refused"


def test_large_file_has_every_entry(case: Any) -> None:
    drive = case.music / "Drive.m3u8"
    drive.write_bytes(b"East.mp3\nWest.mp3\n" * 50_000)
    reading = case.files.read(str(drive), NOW)
    assert reading.blocked is None and len(reading.entries) == 100_000
    assert reading.entries[-1].title == "West"


@pytest.mark.parametrize(
    "name,data",
    [
        ("Bad.xspf", b'<!DOCTYPE playlist [<!ENTITY t "North">]><playlist>&t;</playlist>'),
        ("Two.pls", b"[playlist]\\nFile1=North.mp3\\nFile1=South.mp3".replace(b"\\n", b"\n")),
        ("Few.pls", b"[playlist]\nFile1=North.mp3\nNumberOfEntries=2"),
    ],
)
def test_incomplete_import_is_not_an_order(case: Any, name: str, data: bytes) -> None:
    source = case.music / name
    source.write_bytes(data)
    reading = case.files.read(str(source), NOW)
    assert not reading.entries and reading.blocked.code == "unreadable"


def test_import_lists_both_kinds_and_names_a_bad_file(case: Any) -> None:
    pls, xml, bad = (case.music / name for name in ("One.pls", "Two.xspf", "Broken.pls"))
    pls.write_bytes(b"[playlist]\nFile1=East.mp3\nNumberOfEntries=1\nVersion=2\n")
    xml.write_bytes(
        b'<playlist xmlns="http://xspf.org/ns/0/"><trackList><track>'
        b"<location>West.mp3</location></track></trackList></playlist>"
    )
    bad.write_bytes(b"invalid")
    playlist_index_for(case.factory).refresh([ScanRoot(case.music)])
    listed = case.files.listing(NOW)
    assert {row.name for row in listed.playlists} == {"One", "Two", "Broken"}
    for path, title in ((pls, "East"), (xml, "West")):
        reading = case.files.read(str(path), NOW)
        assert reading.entries[0].title == title and reading.blocked.copy
    assert case.files.read(str(bad), NOW).blocked is not None


def test_files_are_listed_from_the_last_check_and_read_as_they_are_now(case: Any) -> None:
    assert case.files.listing(NOW).problem.code == "not_checked"
    drive = case.music / "Drive.m3u8"
    drive.write_text(
        "#EXTM3U\nEast.mp3\nhttp://radio.example.test/a\nGone.mp3\nEast.mp3\n"
        "http://radio.example.test/a\n",
        encoding="utf-8",
    )
    ruled = case.music / "Ruled.m3u"
    ruled.write_text("West.mp3\n", encoding="utf-8")
    playlist_index_for(case.factory).refresh([ScanRoot(case.music)])
    _rule(case, file_path=str(ruled))
    listed = case.files.listing(NOW)
    assert listed.problem is None
    assert [(row.name, row.place) for row in listed.playlists] == [
        ("Drive", str(case.music)),
        ("Ruled", str(case.music)),
    ]
    assert [row.blocked and row.blocked.code for row in listed.playlists] == [None, "saved_rule"]

    reading = case.files.read(str(drive), NOW)
    assert [entry.entry_id for entry in reading.entries] == ["2", "3", "4", "5", "6"]
    same = [entry.song for entry in reading.entries]
    assert same[0] == same[3] == case.songs["East"]
    assert len(set(same)) == 4  # two links of one text are never taken for one song
    assert reading.entries[2].title == "Gone" and not reading.entries[2].in_library
    # Another spelling of the path is the same playlist. Linux tells upper and lower case apart.
    longer = f"{case.music}{os.sep}..{os.sep}{case.music.name}{os.sep}{drive.name}"
    for spelled in (longer, *([str(drive).upper()] if os.name == "nt" else [])):
        assert case.files.read(spelled, NOW).ref == reading.ref

    drive.write_text("West.mp3\n", encoding="utf-8")
    assert case.files.read(str(drive), NOW).digest != reading.digest
    drive.write_text("#EXTM3U\n", encoding="utf-8")
    empty = case.files.read(str(drive), NOW)
    assert empty.blocked is None and empty.entries == () and empty.digest  # empty, not broken
    drive.unlink()
    assert case.files.read(str(drive), NOW).blocked.code == "gone"
    # A folder that can't be reached says nothing about its files.
    away = case.files.read(str(case.music / "Away" / "Drive.m3u8"), NOW)
    assert away.blocked.code == "folder_off" and str(case.music) in away.blocked.reason
    with_song = case.files.read(str(case.music / "East.mp3"), NOW)
    assert with_song.blocked.code == "unreadable" and with_song.entries == ()


def test_a_playlist_outside_the_music_folders_is_left_alone(case: Any, tmp_path: Path) -> None:
    other = tmp_path / "Other"
    other.mkdir()
    lines = f"{case.music / 'East.mp3'}\n{case.music / 'East.mp3'}\n"
    outside, inside = other / "Drive.m3u8", case.music / "Drive.m3u8"
    outside.write_text(lines, encoding="utf-8")
    inside.write_text(lines, encoding="utf-8")
    for spelled in (outside, case.music / ".." / "Other" / "Drive.m3u8", Path("Drive.m3u8")):
        found = case.files.read(str(spelled), NOW)
        assert found.blocked.code == "outside" and not found.blocked.copy
        assert found.entries == () and not found.digest
    assert case.files.read(str(inside), NOW).blocked is None
    with case.factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(case.music, recursive=False), available=False)
    assert case.files.read(str(inside), NOW).blocked is None
    deeper = case.music / "Lists"
    deeper.mkdir()
    assert case.files.read(str(deeper / "Drive.m3u8"), NOW).blocked.code == "outside"

    # Kodi keeps its playlists in a folder of its own.
    kodi = KodiConnection(name="Living room", playlist_folder=str(other))
    with case.factory.begin() as session:
        settings = UserSettingsRepository(session).load()
        UserSettingsRepository(session).save(
            settings.model_copy(update={"media_server_kodi": (kodi,)})
        )
    assert case.files.read(str(outside), NOW).blocked is None
    assert case.files.read(str(other / "Deeper" / "a.m3u8"), NOW).blocked.code == "outside"


def test_genre_decade_and_mood_come_from_the_library(case: Any) -> None:
    case.client.items[1] = case.client.item(2, "904", "West.mp3")
    reading = case.plex.read("41", NOW)
    facts = library_facts(case.factory)
    genre = facts(reading, "genre")
    assert [song.group for song in genre.songs] == ["Folk", None, "Folk", None]
    assert genre.unknown == 2
    assert [song.group for song in facts(reading, "decade").songs] == ["1990s", None, "1990s", None]
    assert facts(reading, "mood").unknown == 4
    assert facts(reading, "artist").songs[0].group == "Ada Moss"


def test_a_saved_arrangement_is_used_once_and_never_as_another_preview(case: Any) -> None:
    previews = SavedArrangements(case.factory)
    old = previews.issue("arrange\0plex:41", lambda change: {"change": change})
    new = previews.issue("arrange\0plex:41", lambda change: {"change": change})
    with pytest.raises(ValueError, match="replaced, used or expired"):
        previews.get(old)
    assert previews.get(new)["change"] == new[:32]
    with pytest.raises(ValueError, match="keeping a playlist"):
        M3uPreviews(case.factory).get(new)
    file = M3uPreviews(case.factory).issue({"path": "C:\\Music\\Drive.m3u", "status": "ready"})
    with pytest.raises(ValueError, match="Preview the playlist again"):
        previews.get(file)

    with pytest.raises(RuntimeError), case.factory.begin() as session:
        previews.claim(new)(session)
        raise RuntimeError("The change's first record failed.")
    with case.factory.begin() as session:
        previews.claim(new)(session)
    with pytest.raises(ValueError, match="used"), case.factory.begin() as session:
        previews.claim(new)(session)
    late = previews.issue("arrange\0plex:41", lambda _change: {})
    with case.factory.begin() as session:
        session.execute(text("UPDATE plex_m3u_previews SET expires_at = 1"))
    with pytest.raises(ValueError, match="expired"):
        previews.get(late)


def test_a_long_playlist_leaves_the_window_free_while_it_is_read(
    case: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each loop over the songs pauses for a busy window: 10,000 songs held it for 0.3 s."""

    paused: list[int] = []
    for module in (gui_yield, playlist_sources):
        monkeypatch.setattr(module, "pause_for_gui", lambda: paused.append(1))
    drive = case.music / "Drive.m3u"
    drive.write_text("East.mp3\nWest.mp3\n" * 20, encoding="utf-8")
    # The lines, their places in the Library, and the entries made of them.
    assert case.files.read(str(drive), NOW).songs == 40 and len(paused) >= 3 * 40
    paused.clear()
    case.client.items *= 10
    case.client.lists[0] = PlexPlaylist("41", "Long drive", False, 40)
    assert case.plex.read("41", NOW).songs == 40 and len(paused) >= 2 * 40 + 30
