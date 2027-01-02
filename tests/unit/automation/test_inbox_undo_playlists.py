"""The listener's places in playlists when an Inbox song goes back."""

import json
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_inbox_run_real import World
from tests.unit.automation.test_inbox_run_real import world as make_world
from tests.unit.automation.test_v0745_plex_playlist_carry import FakePlex, Mapper

from beatneat.application.plex_integration import PlexClient
from beatneat.automation import inbox_run as run
from beatneat.automation.playlist_add_programs import Plex

world = make_world


@pytest.fixture
def server(world: World, monkeypatch: pytest.MonkeyPatch) -> FakePlex:
    plex = FakePlex()
    mapper = Mapper(world.music)
    plex.add_playlist("7", "Starlight", [])

    def transport(*args: Any, **kwargs: Any) -> bytes:
        reply = plex(*args, **kwargs)
        if plex.requests[-1] == ("GET", "/playlists"):
            data = json.loads(reply)
            for row in data["MediaContainer"]["Metadata"]:
                row["playlistType"] = "audio"
            return json.dumps(data).encode()
        return reply

    client = PlexClient("http://127.0.0.1:32400", transport=transport)
    settings = world.service._settings().model_copy(
        update={"plex_enabled": True, "plex_library_key": "1", "plex_playlist_carry": False}
    )
    monkeypatch.setattr(world.service, "_configured_plex", lambda: (settings, client, mapper))

    def indexed(program: Plex, paths: list[str]) -> dict[str, str]:
        for i, path in enumerate(paths, 1):
            plex.add_track(str(i), mapper.to_plex(path))
        return {p: str(i) for i, p in enumerate(paths, 1)}

    monkeypatch.setattr(Plex, "resolve", indexed)
    return plex


def filed(world: World, server: FakePlex, monkeypatch: pytest.MonkeyPatch) -> Path:
    world.rules.withdraw_permission(world.inbox)
    world.choose(
        move=True,
        destination=str(world.music),
        playlist="Starlight",
        playlist_programs=["plex"],
        playlist_ids=[["plex", "7"]],
    )
    world.give()
    song = world.song()
    world.check()
    assert server.keys("7") == ["1"], world.row(song).reason
    settings = world.service._configured_plex()[0]
    monkeypatch.setattr(world.service, "_settings", lambda: settings)
    server.requests.clear()
    return song


@pytest.mark.parametrize("one", [False, True])
def test_only_places_outside_the_confirmed_removal(world, server, monkeypatch, one):
    song = filed(world, server, monkeypatch)
    row = world.row(song)
    server.playlists["7"]["entries"].append([987321, "1"])
    server.add_playlist("8", "Waves", ["1", "1"])
    server.add_playlist("9", "By rule", ["1"], smart=True)
    args = {"run_id": row.run_id}
    if one:
        args["song"] = str(song)
    preview = world.service.invoke("library.intake.undo.preview", args)
    assert preview["status"] == "ready"
    assert preview["playlists_unchecked"] == []
    assert preview["playlist_entries"] == [
        dict(
            program="plex",
            playlist_id=key,
            playlist=name,
            path=str(row.library_path),
            title="Song 1",
            count=n,
        )
        for key, name, n in [("7", "Starlight", 1), ("8", "Waves", 2)]
    ]
    assert not server.writes() and not song.exists()
    assert server.requests.count(("GET", "/playlists/7/items")) == 1
    assert server.requests.count(("GET", "/playlists/8/items")) == 1
    assert not any("playlists/9/" in path for _, path in server.requests)
    undone = run.undo_execute(world.service, confirmation_id=preview["confirmation_id"])
    assert undone["status"] == "undone" and song.exists()
    assert server.playlists["7"]["entries"] == [[987321, "1"]]
    assert server.keys("8") == ["1", "1"]


def test_run_entry_alone_and_entry_removed_by_listener(world, server, monkeypatch):
    song = filed(world, server, monkeypatch)
    server.add_playlist("8", "Waves", [])
    preview = run.undo_preview(world.service, run_id=world.row(song).run_id)
    assert preview["playlist_entries"] == [] and preview["playlists_unchecked"] == []


def test_away_even_for_the_runs_own_playlist(world, server, monkeypatch):
    song = filed(world, server, monkeypatch)
    server.unavailable = True
    preview = run.undo_preview(world.service, run_id=world.row(song).run_id)
    assert preview["status"] == "ready"
    assert preview["playlists_unchecked"] == ["plex"] and not song.exists()
    assert not server.writes()
    undone = run.undo_execute(world.service, confirmation_id=preview["confirmation_id"])
    assert undone["status"] == "undone" and song.exists()
    assert server.keys("7") == ["1"] and not server.writes()


def test_away_without_an_addition_and_before_an_unfinished_undo(world, server, monkeypatch):
    song = filed(world, server, monkeypatch)
    server.unavailable = True
    monkeypatch.setattr(run, "_undo_open", lambda *a: True)
    number = world.row(song).run_id
    assert run.undo_preview(world.service, run_id=number)["status"] == "blocked"
    monkeypatch.setattr(run, "_taken_out", lambda *a: True)
    preview = run.undo_preview(world.service, run_id=number)
    assert preview["status"] == "ready" and preview["playlists_unchecked"] == ["plex"]
    assert not server.writes() and not song.exists()


def test_no_check_for_tags_or_a_move_inside_music(world, server, monkeypatch):
    song = world.song()
    world.check()
    settings = world.service._configured_plex()[0]
    monkeypatch.setattr(world.service, "_settings", lambda: settings)
    preview = run.undo_preview(world.service, run_id=world.row(song).run_id)
    assert preview["playlist_entries"] == [] and not server.requests
    from beatneat.automation.inbox_playlists import departing

    assert not departing(
        world.service,
        [
            dict(
                current=str(world.music / "Now.mp3"),
                original=str(world.music / "Then.mp3"),
                done={"file": {"operation_id": "one"}},
            )
        ],
    )


def test_one_playlist_read_for_a_thousand_songs(world, server, monkeypatch):
    from beatneat.automation.inbox_playlists import playlist_warnings

    settings = world.service._configured_plex()[0]
    monkeypatch.setattr(world.service, "_settings", lambda: settings)
    songs = {world.music / f"{i}.mp3": f"Song {i}" for i in range(1000)}
    for i in range(1000):
        server.add_track(str(i), f"/music/{i}.mp3")
    for i in range(300):
        server.add_playlist(str(i + 10), f"Set {i}", [str(i), str(999)])
    result = playlist_warnings(world.service, songs, [])
    assert len(result["playlist_entries"]) == 600
    assert len(server.requests) <= 303


def test_no_later_replay_when_a_listener_may_have_removed_the_entry(world, server, monkeypatch):
    from beatneat.db.plex_playlist_carry_repository import PlexPlaylistCarryStore

    song = filed(world, server, monkeypatch)
    settings = world.service._settings().model_copy(update={"plex_playlist_carry": True})
    monkeypatch.setattr(world.service, "_settings", lambda: settings)
    server.add_playlist("8", "Waves", ["1"])
    preview = run.undo_preview(world.service, run_id=world.row(song).run_id)
    assert preview["playlist_entries"][0]["playlist"] == "Waves"
    undone = run.undo_execute(world.service, confirmation_id=preview["confirmation_id"])
    assert undone["status"] == "undone" and song.exists()
    # A later move from the Inbox can chain any open carry at this path. Plex cannot
    # distinguish a purge from the listener taking the song out while it was away.
    assert server.keys("8") == ["1"]
    server.playlists["8"]["entries"].clear()
    assert not PlexPlaylistCarryStore(world.service.session_factory).open_carries()


def test_other_servers_share_one_path_lookup_and_keep_independent_results(world, monkeypatch):
    from tests.unit.automation.test_playlist_additions import Program

    from beatneat.automation import playlist_add_operations
    from beatneat.automation.inbox_playlists import playlist_warnings

    class Lists(Program):
        lookups = 0

        def resolve(self, paths):
            self.lookups += 1
            return super().resolve(paths)

    servers = {name: Lists(name) for name in ("emby", "jellyfin", "jriver")}
    servers["jriver"].stop = "offline"
    settings = world.service._settings()
    settings = settings.model_copy(
        update={
            key: getattr(settings, key).model_copy(update={"enabled": True})
            for key in (f"media_server_{name}" for name in servers)
        }
    )
    monkeypatch.setattr(world.service, "_settings", lambda: settings)
    monkeypatch.setattr(playlist_add_operations, "program", lambda s, r, c: servers[r["program"]])
    songs = {world.music / f"{i}.flac": f"Song {i}" for i in range(10)}
    result = playlist_warnings(world.service, songs, [])
    assert result["playlists_unchecked"] == ["jriver"]
    assert sorted(
        (e["program"], e["playlist"], e["title"]) for e in result["playlist_entries"]
    ) == [("emby", "Set", "Song 2"), ("jellyfin", "Set", "Song 2")]
    assert all(s.lookups <= 1 and not s.calls for s in servers.values())


def test_local_kodi_and_navidrome_files_and_unknown_server_lists(world, monkeypatch):
    from beatneat.application.media_server_settings import (
        KodiConnection,
        NavidromeConnection,
        NavidromePathMapping,
        NetworkPathMapping,
    )
    from beatneat.automation.inbox_playlists import playlist_warnings

    kodi = world.base / "Lists"
    kodi.mkdir()
    settings = world.service._settings().model_copy(
        update={
            "media_server_kodi": [
                KodiConnection(
                    enabled=True,
                    name="Room",
                    playlist_folder=str(kodi),
                    mappings=(
                        NetworkPathMapping(local_root=str(world.music), server_root="/music"),
                    ),
                )
            ],
            "media_server_navidrome": NavidromeConnection(
                enabled=True,
                mappings=(NavidromePathMapping(local_root=str(world.music), library_id=1),),
            ),
        }
    )
    monkeypatch.setattr(world.service, "_settings", lambda: settings)
    (kodi / "Travel.m3u").write_text("/music/Track.mp3\n", encoding="utf-8")
    (world.music / "Evening.m3u8").write_text("Track.mp3\nTrack.mp3\n", encoding="utf-8")
    songs = {world.music / "Track.mp3": "Morning"}
    result = playlist_warnings(world.service, songs, [])
    assert sorted(
        (r["program"], r["playlist"], r["count"]) for r in result["playlist_entries"]
    ) == [("kodi", "Travel", 1), ("navidrome", "Evening", 2)]
    assert result["playlists_unchecked"] == ["navidrome"]


def test_playlist_file_outside_music_only_counts_other_lines(world):
    from tests.unit.automation.test_inbox_run_real import into_a_file

    world.rules.withdraw_permission(world.inbox)
    world.choose(move=True, destination=str(world.music))
    own = into_a_file(world)
    song = world.song()
    world.check()
    row = world.row(song)
    assert own.is_file() and row.library_path
    other = own.with_name("Evening.m3u8")
    other.write_text(f"#EXTM3U\n{row.library_path}\n", encoding="utf-8")
    preview = run.undo_preview(world.service, run_id=row.run_id)
    assert [(e["program"], e["playlist"], e["count"]) for e in preview["playlist_entries"]] == [
        ("playlist_file", "Evening", 1)
    ]
    assert not preview["playlists_unchecked"]
