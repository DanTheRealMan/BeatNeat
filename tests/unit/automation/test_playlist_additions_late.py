"""An answer that comes too late, another person's change and BeatNeat's own Rename."""

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_playlist_additions import Program, Several, confirm, run, songs
from tests.unit.automation.test_playlist_additions import programs as programs
from tests.unit.automation.test_playlist_export_operations import service as service

import beatneat
from beatneat.application import playlist_additions
from beatneat.application.playlist_add_files import FilePlaylists
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.playlist_add_operations import recover_additions
from beatneat.automation.service import AutomationService


def test_the_package_under_test() -> None:
    assert Path(beatneat.__file__).is_relative_to(Path(__file__).parents[3])


class Late:
    """A server that adds the songs, but only after BeatNeat stopped waiting for the answer."""

    def __init__(self, server: Program) -> None:
        self.server = server
        self.append = server.append
        self.waiting: list[list[str]] = []
        server.append = self.no_answer  # type: ignore[method-assign]

    def no_answer(self, key: str, items: list[str]) -> None:
        self.waiting.append(items)
        raise TimeoutError

    def arrive(self) -> None:
        for items in self.waiting:
            self.append("1", items)
        self.server.append = self.append  # type: ignore[method-assign]


def _names(server: Program) -> list[str]:
    return [item for _entry, item in server.entries]


def test_a_late_answer_never_adds_a_song_twice(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    server, args = programs["plex"], songs(tmp_path)
    first = run(service, "preview", **args)
    late = Late(server)
    assert confirm(service, first)["status"] == "pending"
    again = run(service, "preview", **args)
    if "confirmation_id" in again:
        confirm(service, again)
    late.arrive()
    assert _names(server) == ["2", "3", "4"]
    assert (again["status"], "confirmation_id" in again) == ("blocked", False)
    # Another program and another playlist are free meanwhile.
    assert run(service, "preview", **{**args, "program": "emby"})["status"] == "ready"


def test_a_preview_from_before_the_unclear_answer_waits_too(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    server, args = programs["plex"], songs(tmp_path)
    late = Late(server)
    first = run(service, "preview", **args)
    assert confirm(service, first)["status"] == "pending"
    late.server.append = late.append  # type: ignore[method-assign]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(playlist_additions, "LATE", 0)
        second = run(service, "preview", **args)
    assert second["status"] == "ready"
    assert confirm(service, second)["status"] == "changed"
    late.arrive()
    assert _names(server) == ["2", "3", "4"]


def test_the_next_addition_settles_an_old_unclear_one_and_both_can_be_undone(
    service: AutomationService,
    tmp_path: Path,
    programs: dict[str, Program],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, args = programs["plex"], songs(tmp_path)
    first = run(service, "preview", **args)
    late = Late(server)
    assert confirm(service, first)["status"] == "pending"
    late.arrive()
    monkeypatch.setattr(playlist_additions, "LATE", 0)
    second = run(service, "preview", **{**args, "paths": [str(tmp_path / "7.flac")]})
    assert confirm(service, second)["status"] == "added"
    assert _names(server) == ["2", "3", "4", "7"]
    undo = run(service, "undo.preview", addition_id=first["addition_id"])
    assert undo["remove"] == 2
    assert confirm(service, undo, True)["status"] == "undone"
    assert _names(server) == ["2", "7"]


def test_a_song_that_the_person_adds_meanwhile_stays_and_ours_can_be_undone(
    service: AutomationService,
    tmp_path: Path,
    programs: dict[str, Program],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, args = programs["plex"], songs(tmp_path)
    append = server.append

    def both(key: str, items: list[str]) -> None:
        append(key, items)
        server.entries.append(("theirs", "9"))

    monkeypatch.setattr(server, "append", both)
    added = confirm(service, run(service, "preview", **args))
    assert (added["status"], added["added"]) == ("added", 2)
    undo = run(service, "undo.preview", addition_id=added["addition_id"])
    assert confirm(service, undo, True)["status"] == "undone"
    assert _names(server) == ["2", "9"]


def test_one_playlist_without_a_sensible_answer_keeps_no_other_waiting(
    service: AutomationService,
    tmp_path: Path,
    programs: dict[str, Program],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = programs["plex"] = Several("plex")
    late = Late(server)
    for key in ("1", "3"):
        args = dict(program="plex", playlist_id=key, paths=[str(tmp_path / f"1{key}.flac")])
        assert confirm(service, run(service, "preview", **args))["status"] == "pending"
    late.arrive()
    read = server.read

    def twice(key: str) -> list[tuple[str, str]]:
        if key == "1":
            raise ValueError("The program repeated part of the list.")
        return read(key)

    monkeypatch.setattr(server, "read", twice)
    assert recover_additions(service) == 1


class Rebuilt(Program):
    """JRiver takes songs out by clearing the playlist and filling it again."""

    cut = False

    def read(self, key: str) -> list[tuple[str, str]]:
        return [(str(n), item) for n, item in enumerate(_names(self))]

    def remove(self, key: str, entries: list[tuple[str, str]]) -> None:
        removed = {entry for entry, _item in entries}
        kept = [("", item) for n, item in enumerate(_names(self)) if str(n) not in removed]
        self.entries = [] if self.cut else kept
        if self.cut:
            raise OSError


def test_a_playlist_that_an_undo_left_short_gets_no_new_song(
    service: AutomationService, tmp_path: Path, programs: dict[str, Program]
) -> None:
    server = programs["jriver"] = Rebuilt("jriver")
    args = {**songs(tmp_path), "program": "jriver"}
    added = confirm(service, run(service, "preview", **args))
    undo = run(service, "undo.preview", addition_id=added["addition_id"])
    server.cut = True
    assert confirm(service, undo, True)["status"] == "pending"
    server.cut = False
    # The playlist's old song is only in BeatNeat's journal now.
    more = {**args, "paths": [str(tmp_path / "7.flac")]}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(playlist_additions, "LATE", 0)
        found = run(service, "preview", **more)
        if "confirmation_id" in found:
            confirm(service, found)
    assert recover_additions(service) == 1
    assert (found["status"], _names(server)) == ("blocked", [])
    assert run(service, "preview", **more)["status"] == "blocked"
    rest = run(service, "undo.preview", addition_id=added["addition_id"])
    assert confirm(service, rest, True)["status"] == "undone"
    assert _names(server) == ["2"]
    assert confirm(service, run(service, "preview", **more))["status"] == "added"


def test_a_file_that_beatneat_renamed_a_song_in_is_still_ours(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlist-additions")
    song = seeded.source_path
    (tmp_path / "Recovery").mkdir()
    service = AutomationService.open(seeded.app_paths)
    try:
        naming = {"path_update_mode": "standardized", "naming_template": "{artist}/{title}.mp3"}
        service.update_settings({**naming, "backup_directory": str(tmp_path / "Recovery")})
        other = song.with_name("later.mp3")
        other.write_bytes(b"song")
        args: dict[str, Any] = dict(program="file", folder=str(song.parent))
        new = confirm(service, run(service, "preview", **args, name="Set", paths=[str(song)]))
        assert new["status"] == "added"
        asked = {"paths": [str(song)]}
        renamed = service.invoke("library.rename.preview", asked)
        service.invoke(
            "library.rename.execute", {**asked, "confirmation_id": renamed["confirmation_id"]}
        )
        target = str(Path(renamed["changes"][0]["target"]))
        playlist = song.parent / "Set.m3u8"
        assert Path(target).name in playlist.read_text("utf-8")
        args.update(playlist_id="Set")
        more = run(service, "preview", **args, paths=[target, str(other)])
        assert (more["status"], more.get("already"), more.get("new")) == ("ready", 1, 1)
        assert confirm(service, more)["status"] == "added"
        # What the Rename left is not what the first addition wrote: its Undo stays away.
        assert run(service, "undo.preview", addition_id=new["addition_id"])["status"] == "changed"
        playlist.write_bytes(playlist.read_bytes() + b"another.mp3\r\n")
        assert run(service, "preview", **args, paths=[str(other)])["status"] == "blocked"
    finally:
        service.close()


def test_a_song_named_from_the_folder_above_is_already_there(
    service: AutomationService, tmp_path: Path
) -> None:
    folder = tmp_path / "Music" / "Lists"
    folder.mkdir(parents=True)
    files = FilePlaylists.__new__(FilePlaylists)
    files.program, files.folder = "file", folder
    wanted = files._item(str(tmp_path / "Music" / "A.flac"))
    assert files._item("../A.flac") == files._item("..\\A.flac") == wanted
