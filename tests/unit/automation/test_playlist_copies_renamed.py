"""0.9.12: the night after BeatNeat renamed a song. The other program, or Plex, may not know the new
file name yet, and the copy must not lose the song for that. Made-up songs and fake servers."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from threading import Lock
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import delete
from tests.fake_mcws import FakeMCWS
from tests.fake_plex_server import FakePlexServer
from tests.unit.automation import test_playlist_export_operations as exports
from tests.unit.automation import test_playlist_jriver_copies as in_jriver
from tests.unit.automation import test_plex_playlist_arrange_faults as faults

from beatneat.application import playlist_nightly_copies as nightly
from beatneat.application.playlist_contract import BLOCKS, SONG_WAITS_HELP
from beatneat.application.playlist_index import forget_playlist_indexes
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import plex_playlist_operations as repairs
from beatneat.automation.media_server_operations import MediaServerOperations
from beatneat.automation.service import AutomationService
from beatneat.db.models import ProviderCacheEntryModel
from beatneat.db.plex_playlist_carry_repository import (
    NewPlexPlaylistCarryEvent,
    PlexPlaylistCarryStore,
)
from beatneat.db.repositories import normalize_path
from beatneat.domain.plex_playlist_carry import PlaylistMembership
from beatneat.providers import media_server_jriver

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]
fake = in_jriver.fake
COPIES = "library.playlists.copies."
KODI = "smb://nas/Music"
PROGRAMS = ("jriver", "kodi", "navidrome")


class World:
    """One playlist of four entries, with one song twice, and its copy in ``program``."""

    def __init__(
        self,
        service: AutomationService,
        song: Path,
        fake: FakeMCWS,
        plex: FakePlexServer | None,
        program: str,
    ) -> None:
        self.service, self.song, self.root = service, song, song.parent
        self.fake, self.plex, self.program = fake, plex, program
        self.keys = {name: fake.add(f"M:\\Music\\{name}") for name in (song.name, "a.mp3", "b.mp3")}
        self.in_plex = {"1": song.name, "2": "a.mp3", "3": "b.mp3"}
        self.listed = fake.add_playlist("Road")
        self.playlist = self.root / "Drive.m3u8"
        self.ref = f"file:{self.playlist}"
        self.first = [song.name, "a.mp3", song.name, "b.mp3"]
        if plex is None:
            self.write_source(self.first)
        else:
            self.plex_key = plex.add("Evening Drive", ["1", "2", "1", "3"])
            self.ref = f"plex:{self.plex_key}"
        asked = {"playlist": self.ref, "program": program, "name": "Road"}
        row = service.invoke("library.playlists.export.preview", asked)
        assert row["status"] == "ready", row
        confirmed = {"confirmation_id": row["confirmation_id"]}
        done = service.invoke("library.playlists.export.execute", confirmed)
        assert done["status"] == "applied"
        self.path = None if done["path"] is None else Path(done["path"])
        (copy,) = service.invoke(COPIES + "list", {})["copies"]
        service.invoke(COPIES + "set", {"copy_id": copy["copy_id"], "every_night": True})

    def write_source(self, names: list[str]) -> None:
        self.playlist.write_text("".join(f"{name}\n" for name in names), "utf-8")

    def rename(self) -> str:
        """BeatNeat's own Rename of the song that is in the playlist twice."""

        asked = {"paths": [str(self.song)]}
        seen = self.service.invoke("library.rename.preview", asked)
        confirmed = {**asked, "confirmation_id": seen["confirmation_id"]}
        self.service.invoke("library.rename.execute", confirmed)
        target = Path(seen["changes"][0]["target"])
        assert target.is_file() and not self.song.exists()
        return target.relative_to(self.root).as_posix()

    def notes(self) -> tuple[Any, ...]:
        """What BeatNeat still has to put back into the playlist in Plex."""

        store = PlexPlaylistCarryStore(self.service.session_factory)
        return store.open_carries(self.ref.partition(":")[2])

    def dismiss(self) -> None:
        """The person gives up on that: the playlist is right as Plex has it."""

        notes = [note.carry_id for note in self.notes()]
        asked = {"carry_ids": notes, "dismiss": notes}
        seen = self.service.invoke("plex.playlists.carry.preview", asked)
        confirmed = {**asked, "confirmation_id": seen["confirmation_id"]}
        done = self.service.invoke("plex.playlists.carry.execute", confirmed)
        assert done["dismissed_count"] == len(notes) and not self.notes()

    def plex_scans(self, new: str) -> None:
        """Plex sees that the file is gone, and lists the new one under another number."""

        assert self.plex is not None
        self.take_out(self.in_plex["1"])
        del self.in_plex["1"], self.plex.library["1"]
        self.in_plex["9"], self.plex.library["9"] = new, "Song 9"

    def put_back(self) -> None:
        """BeatNeat puts the songs back that Plex took out of the playlist."""

        known = {normalize_path(self.root / self.in_plex["9"]): "9"}
        self.service._plex_playlists().apply(rating_keys_by_path=known, record_missing=False)
        assert not self.notes()

    def note(
        self,
        key: str,
        *,
        days: int = 0,
        kind: str = "rename",
        new: str | None = "",
        batch: str | None = None,
    ) -> None:
        """A song that BeatNeat has to put back into the playlist ``key`` since ``days`` days.
        ``new``: the file that takes its place."""

        place = PlaylistMembership(key, "Evening Drive", 7, 2, "8", None, (), ())
        PlexPlaylistCarryStore(self.service.session_factory).append(
            NewPlexPlaylistCarryEvent(
                uuid4().hex,
                "CAPTURED",
                "Entry 2 recorded before the file moved.",
                str(self.root / "old.mp3"),
                key,
                None if new is None else str(self.root / (new or "new.mp3")),
                {"membership": place.document(), "operation_kind": kind, "batch_id": batch},
            ),
            occurred_at=datetime.now(UTC) - timedelta(days=days),
        )

    def told(self) -> list[dict[str, Any]]:
        rows = self.service.invoke("history.activity", {})["entries"]
        return [row for row in rows if row["title"] == nightly.ACTIVITY_TITLE]

    def tell_jriver(self, new: str) -> None:
        self.fake.rename(self.keys[self.song.name], "M:\\Music\\" + new.replace("/", "\\"))

    def take_out(self, name: str) -> None:
        """The person takes a song out of the playlist."""

        if self.plex is None:
            lines = self.playlist.read_text("utf-8").splitlines()
            self.write_source([line for line in lines if line != name])
        else:
            rows = self.plex.lists[self.plex_key].rows
            rows[:] = [row for row in rows if self.in_plex[row[1]] != name]

    def held(self) -> list[Any]:
        """What the copy holds: JRiver's keys, or the files that the lines name."""

        if self.path is None:
            return list(self.fake.playlists[self.listed].keys)
        lines = exports._songs_in(self.path)
        if self.program == "kodi":
            lines = [line.removeprefix(f"{KODI}/") for line in lines]
        return [(self.root / PureWindowsPath(line)).as_posix() for line in lines]

    def names(self, *names: str) -> list[Any]:
        """The same names as :meth:`held` gives them."""

        if self.path is None:
            return [self.keys[name] for name in names]
        return [(self.root / name).as_posix() for name in names]

    def night(self) -> dict[str, Any]:
        (row,) = self.service.invoke(COPIES + "renew", {})["copies"]
        return dict(row["last"])


@pytest.fixture
def world(
    tmp_path: Path, fake: FakeMCWS, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[[str, str], World]]:
    monkeypatch.setattr(
        media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", frozenset({(34, 0, 31)})
    )
    monkeypatch.setattr(
        MediaServerOperations, "refresh_receipts", lambda *_a, **_k: {"status": "no_changes"}
    )
    forget_playlist_indexes()
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-nightly-copies")
    song = seeded.source_path
    for folder in ("Recovery", "Kodi"):
        (tmp_path / folder).mkdir()
    for name in ("a.mp3", "b.mp3"):
        (song.parent / name).write_bytes(b"song")
    service = AutomationService.open(seeded.app_paths)
    service.update_settings(
        {
            "path_update_mode": "standardized",
            "naming_template": "{artist}/{title}.mp3",
            "backup_directory": str(tmp_path / "Recovery"),
            "media_server_jriver": {
                "enabled": True,
                "url": fake.url,
                "mappings": [{"local_root": str(song.parent), "server_root": r"M:\Music"}],
            },
        }
    )
    follow_up = service._jriver().follow_up
    follow_up._credentials = in_jriver.Password()
    follow_up._pace = lambda _per_second: None

    def make(source: str, program: str) -> World:
        if program == "navidrome":
            exports._navidrome(service, song.parent)
        elif program == "kodi":
            names = [{"local_root": str(song.parent), "server_root": KODI}]
            exports._kodi(service, song.parent, tmp_path / "Kodi", mappings=names)
        plex = None
        if source == "plex":
            plex = FakePlexServer()
            mapper = faults.PlexPathMapper(str(song.parent), "/music")
            settings, client = service._settings(), plex.client()
            monkeypatch.setattr(service, "_configured_plex", lambda: (settings, client, mapper))
            plain = plex._song

            def told(key: str) -> dict[str, Any]:
                found = plain(key)
                found["Media"][0]["Part"][0]["file"] = f"/music/{made[0][key]}"
                return found

            made = [{"1": song.name, "2": "a.mp3", "3": "b.mp3"}]
            monkeypatch.setattr(plex, "_song", told)
            done = World(service, song, fake, plex, program)
            made[0] = done.in_plex
            return done
        return World(service, song, fake, plex, program)

    try:
        yield make
    finally:
        service.close()


@pytest.mark.parametrize("program", PROGRAMS)
@pytest.mark.parametrize("source", ["file", "plex"])
@pytest.mark.parametrize("removed", [False, True], ids=["renamed", "renamed and removed"])
def test_a_rename_never_makes_the_copy_shorter(
    world: Callable[[str, str], World], source: str, program: str, removed: bool
) -> None:
    it = world(source, program)
    old = it.song.name
    assert it.held() == it.names(*it.first)
    new = it.rename()
    it.keys[new] = it.keys[old]
    if source == "plex":
        it.dismiss()
    if removed:
        it.take_out("a.mp3")
    # A copy that is a file follows BeatNeat's own Rename at once. JRiver keeps the entry's key.
    before = it.held()
    if removed:
        assert len(before) == 4
    wanted = it.names(new, "b.mp3") if removed else it.names(new, "a.mp3", new, "b.mp3")
    wanted = it.names(new, new, "b.mp3") if removed else wanted

    # Who names the new file, and who still names the old one.
    knows = source == "file" and program != "jriver"
    same = source == "plex" and program == "jriver"  # both still say the old name
    last = it.night()
    if knows or same:
        assert last["status"] in {"renewed", "current"} and last["left_out"] == 0
        assert it.held() == wanted
    else:
        # One song, although it is in the playlist twice. The page can say which one it is.
        assert last["status"] == "kept" and last["left_out"] == 1
        assert it.held() == before
        assert ": 1. The copy stays as it was." in last["message"]
        assert len(last["songs"]) == 1 and last["songs"][0]
        assert ("let Plex scan" in last["help"]) is (source == "plex" and program != "jriver")
        assert it.night()["status"] == "kept" and it.held() == before
        # It is tried again the same night.
        counts = it.service.invoke(COPIES + "list", {})["last_run"]
        assert counts["kept"] == 1

    if same:
        # Now Plex is the one that is late. The night before found JRiver's entry of that song, and
        # the playlist has it still. Without that memory the copy stays as it is too.
        it.tell_jriver(new)
        assert it.night()["status"] == "current" and it.held() == wanted
        with it.service.session_factory.begin() as session:
            session.execute(delete(ProviderCacheEntryModel))
        assert it.night()["status"] == "kept" and it.held() == wanted
    it.tell_jriver(new)
    it.in_plex["1"] = new
    last = it.night()
    assert last["status"] in {"renewed", "current"} and last["left_out"] == 0
    assert it.held() == wanted and last["songs"] == []


# ---- while BeatNeat itself puts a song back into the playlist in Plex ----------------------------
@pytest.mark.parametrize("program", PROGRAMS)
@pytest.mark.parametrize("given_up", [False, True], ids=["put back", "given up"])
def test_a_night_waits_until_the_song_is_back_in_plex(
    world: Callable[[str, str], World], program: str, given_up: bool
) -> None:
    """Plex takes a renamed song out of the playlist. That isn't the person's wish."""

    it = world("plex", program)
    assert it.plex is not None
    old, new = it.song.name, it.rename()
    it.keys[new] = it.keys[old]
    it.tell_jriver(new)
    before, asked = it.held(), len(it.plex.requests)
    last = it.night()
    assert (last["status"], last["code"]) == ("kept", "waiting_song")
    assert last["message"] == BLOCKS["waiting_song"][0] and last["help"] == SONG_WAITS_HELP
    assert it.held() == before and len(it.plex.requests) == asked, "nothing is read or written"
    it.plex_scans(new)
    assert [it.in_plex[song] for song in it.plex.lists[it.plex_key].songs] == ["a.mp3", "b.mp3"]
    assert it.night()["code"] == "waiting_song" and it.held() == before
    # One row in Activity, not one each night. The copy is tried again the same night.
    assert len(it.told()) == 1
    assert it.service.invoke(COPIES + "list", {})["last_run"]["kept"] == 1

    if given_up:
        it.dismiss()
        wanted = it.names("a.mp3", "b.mp3")
    else:
        it.put_back()
        wanted = it.names(new, "a.mp3", new, "b.mp3")
    last = it.night()
    assert last["status"] in {"renewed", "current"} and it.held() == wanted
    assert len(it.told()) == 1


def test_only_this_playlists_songs_hold_it_up(world: Callable[[str, str], World]) -> None:
    it = world("plex", "kodi")
    it.note("77")  # another playlist
    it.note(it.plex_key, kind="library.delete", new=None)  # deleted, and nothing takes its place
    it.take_out("a.mp3")
    assert it.night()["status"] == "renewed"
    it.note(it.plex_key, kind="library.delete")  # deleted, and another file takes its place
    assert it.night()["code"] == "waiting_song"


def test_a_playlist_in_a_file_waits_for_nothing_in_plex(
    world: Callable[[str, str], World], monkeypatch: pytest.MonkeyPatch
) -> None:
    it = world("file", "kodi")
    # No note under the file's own name: the database refuses one of more than 128 characters, so
    # the length of the test's folder would decide. It must not even ask.
    monkeypatch.setattr(
        nightly, "songs_to_put_back", lambda *_: pytest.fail("a file asked for Plex's notes")
    )
    it.take_out("a.mp3")
    assert it.night()["status"] == "renewed"


def test_a_file_that_moves_while_the_playlist_is_read_counts_too(
    world: Callable[[str, str], World], monkeypatch: pytest.MonkeyPatch
) -> None:
    it = world("plex", "kodi")
    it.take_out("a.mp3")
    before, looks, look = it.held(), [], nightly.songs_to_put_back

    def later(*asked: Any) -> Any:
        looks.append(asked)
        if len(looks) == 2:
            it.note(it.plex_key)
        return look(*asked)

    monkeypatch.setattr(nightly, "songs_to_put_back", later)
    assert it.night()["code"] == "waiting_song" and it.held() == before


@pytest.mark.parametrize("program", PROGRAMS)
def test_a_note_during_the_final_read_stops_the_write(
    world: Callable[[str, str], World], monkeypatch: pytest.MonkeyPatch, program: str
) -> None:
    it = world("plex", program)
    it.take_out("a.mp3")
    before, read = it.held(), nightly.PlaylistCopies.read
    reads = 0

    def later(*args: Any) -> Any:
        nonlocal reads
        reading = read(*args)
        reads += 1
        if reads == 2:  # execute reads Plex again after the preview
            it.note(it.plex_key)
        return reading

    monkeypatch.setattr(nightly.PlaylistCopies, "read", later)
    last = it.night()
    assert reads == 2 and it.notes()
    assert it.held() == before
    assert (last["status"], last["code"], last["help"]) == ("kept", "waiting_song", SONG_WAITS_HELP)


@pytest.mark.parametrize("restore", [False, True])
def test_a_new_wait_for_a_removed_file_cannot_start_inside_a_copy_write(
    world: Callable[[str, str], World], monkeypatch: pytest.MonkeyPatch, restore: bool
) -> None:
    it = world("plex", "kodi")
    it.note(it.plex_key, kind="library.delete", new=None)
    (note,) = it.notes()
    operations = it.service._plex_playlists()
    lock = Lock()
    monkeypatch.setattr(repairs, "_APPLY_LOCK", lock)
    append = PlexPlaylistCarryStore.append_many
    locked = []

    def record(*args: Any, **kwargs: Any) -> Any:
        locked.append(lock.locked())
        return append(*args, **kwargs)

    monkeypatch.setattr(PlexPlaylistCarryStore, "append_many", record)
    if restore:
        settings = SimpleNamespace(plex_enabled=True, plex_playlist_carry=True)
        monkeypatch.setattr(it.service, "_settings", lambda: settings)
        operations.bring_back([Path(note.source_path)], run_id=uuid4().hex)
    else:
        monkeypatch.setattr(operations, "apply", lambda **_kwargs: {})
        asked = {note.source_path: str(it.song)}
        seen = operations.preview_run(successors=asked)
        operations.execute_run(confirmation_id=seen["confirmation_id"], successors=asked)
    assert locked == [True]
    assert nightly.songs_to_put_back(it.service.session_factory, it.plex_key)


def test_the_person_can_still_copy_it_now(world: Callable[[str, str], World]) -> None:
    it = world("plex", "kodi")
    it.note(it.plex_key)
    it.take_out("a.mp3")
    asked = {"playlist": it.ref, "program": "kodi", "name": "Road"}
    row = it.service.invoke("library.playlists.export.preview", asked)
    assert row["status"] == "ready" and row["replaces"] is not None
    assert "nightly" in row["waiting_song"] and row["waiting_song"] in row["message"]
    confirmed = {"confirmation_id": row["confirmation_id"], "replace": True}
    assert it.service.invoke("library.playlists.export.execute", confirmed)["status"] == "applied"
    assert it.held() == it.names(it.song.name, it.song.name, "b.mp3")
    assert it.night()["code"] == "waiting_song"


def test_a_manual_copy_needs_a_fresh_preview_if_a_song_now_waits(
    world: Callable[[str, str], World],
) -> None:
    it = world("plex", "kodi")
    it.take_out("a.mp3")
    before = it.held()
    asked = {"playlist": it.ref, "program": "kodi", "name": "Road"}
    row = it.service.invoke("library.playlists.export.preview", asked)
    assert not row.get("waiting_song")
    it.note(it.plex_key)
    confirmed = {"confirmation_id": row["confirmation_id"], "replace": True}
    done = it.service.invoke("library.playlists.export.execute", confirmed)
    assert done["status"] == "refused" and it.held() == before


def test_a_stopped_repair_that_needs_a_choice_says_so_now(
    world: Callable[[str, str], World],
) -> None:
    it = world("plex", "kodi")
    it.note(it.plex_key)
    (note,) = it.notes()
    it.take_out("a.mp3")
    before = it.held()
    store = PlexPlaylistCarryStore(it.service.session_factory)
    store.append(
        NewPlexPlaylistCarryEvent(
            note.carry_id, "FAILED", "Paused", details={"place": {"before": []}}
        )
    )
    assert it.night()["code"] == "waiting_song"
    store.append(
        NewPlexPlaylistCarryEvent(note.carry_id, "FAILED", "Choose", details={"choice": True})
    )
    assert it.night()["code"] == "song_overdue" and it.held() == before
    assert it.service._plex_playlists().recovery_rows()[0]["choices"] == ["restore", "leave"]


def test_a_song_that_waits_too_long_needs_the_person(world: Callable[[str, str], World]) -> None:
    """The reason names a place, and what the person chooses there helps."""

    it = world("plex", "kodi")
    page = it.service._plex_playlists()
    for _song in range(2):
        it.note(it.plex_key, days=6)
    it.take_out("a.mp3")
    assert it.night()["code"] == "waiting_song" and page.recovery_rows() == []
    batch = uuid4().hex
    for _song in range(2):
        it.note(it.plex_key, days=8, batch=batch)
    last = it.night()
    assert (last["status"], last["code"]) == ("kept", "song_overdue")
    assert "needs your attention" in last["message"]
    assert "under Build on the Playlists page" in last["help"]
    assert it.night()["code"] == "song_overdue" and len(it.told()) == 2

    # Build has one row for them, and only for a playlist whose copy waits.
    it.note("77", days=8)
    (row,) = page.recovery_rows()
    assert (row["choices"], row["waiting"], row["name"]) == (["leave"], 2, "Evening Drive")
    asked = {"carry_ids": [row["carry_id"]], "settle": "leave"}
    requests = len(it.plex.requests) if it.plex else 0
    seen = it.service.invoke("plex.playlists.carry.preview", asked)
    assert seen["waiting"] == 2 and len(seen["entries"]) == 2
    assert "cannot be undone" in seen["message"]
    confirmed = {**asked, "confirmation_id": seen["confirmation_id"]}
    done = it.service.invoke("plex.playlists.carry.execute", confirmed)
    assert done["status"] == "settled" and set(done["carry_ids"]) == set(seen["closing"])
    assert it.plex is not None and len(it.plex.requests) == requests, "the list stays as it is"
    assert len(it.notes()) == 2 and page.recovery_rows() == []
    assert it.night()["code"] == "waiting_song"
    it.dismiss()
    assert it.night()["status"] == "renewed"


@pytest.mark.parametrize("legacy", [False, True])
def test_leave_does_not_give_up_another_servers_matching_playlist(
    world: Callable[[str, str], World], legacy: bool
) -> None:
    it = world("plex", "kodi")
    # The same number and name can belong to different servers. Only one capture is certain.
    for _server in range(2):
        it.note(it.plex_key, days=8, batch=None if legacy else uuid4().hex)
    first, second = it.notes()
    page = it.service._plex_playlists()
    assert [row["waiting"] for row in page.recovery_rows()] == [1, 1]
    asked = {"carry_ids": [first.carry_id], "settle": "leave"}
    seen = it.service.invoke("plex.playlists.carry.preview", asked)
    assert seen["closing"] == {first.carry_id: first.event_count}
    confirmed = {**asked, "confirmation_id": seen["confirmation_id"]}
    it.service.invoke("plex.playlists.carry.execute", confirmed)
    assert it.notes() == (second,)
    assert it.night()["code"] == "song_overdue"


def test_leave_cannot_close_a_wait_after_the_copy_is_unticked(
    world: Callable[[str, str], World],
) -> None:
    it = world("plex", "kodi")
    it.note(it.plex_key, days=8)
    (note,) = it.notes()
    asked = {"carry_ids": [note.carry_id], "settle": "leave"}
    seen = it.service.invoke("plex.playlists.carry.preview", asked)
    (copy,) = it.service.invoke(COPIES + "list", {})["copies"]
    it.service.invoke(COPIES + "set", {"copy_id": copy["copy_id"], "every_night": False})
    with pytest.raises(ValueError):
        it.service.invoke(
            "plex.playlists.carry.execute", {**asked, "confirmation_id": seen["confirmation_id"]}
        )
    assert it.notes() == (note,)


@pytest.mark.parametrize("settle", ["restore", "undo", "leave"])
def test_a_song_that_may_still_come_back_has_no_such_choice(
    world: Callable[[str, str], World], settle: str
) -> None:
    it = world("plex", "kodi")
    it.note(it.plex_key, days=6 if settle == "leave" else 8)
    (note,) = it.notes()
    with pytest.raises(ValueError):
        it.service.invoke(
            "plex.playlists.carry.preview", {"carry_ids": [note.carry_id], "settle": settle}
        )
    assert it.notes() == (note,)


@pytest.mark.parametrize("program", PROGRAMS)
def test_a_song_that_left_the_playlist_leaves_the_copy(
    world: Callable[[str, str], World], program: str
) -> None:
    it = world("file", program)
    it.take_out("a.mp3")
    last = it.night()
    assert (last["status"], last["written"], last["left_out"]) == ("renewed", 3, 0)
    assert it.held() == it.names(it.song.name, it.song.name, "b.mp3")


@pytest.mark.parametrize("program", PROGRAMS)
def test_new_songs_come_in_while_one_of_them_waits(
    world: Callable[[str, str], World], program: str
) -> None:
    """A song that was never in the copy can't be lost, so it holds nothing up."""

    it = world("file", program)
    (it.root / "c.mp3").write_bytes(b"song")
    it.keys["c.mp3"] = it.fake.add("M:\\Music\\c.mp3")
    it.write_source([*it.first, "c.mp3", "Later.mp3"])
    last = it.night()
    assert (last["status"], last["written"], last["left_out"]) == ("renewed", 5, 1)
    assert it.held() == it.names(*it.first, "c.mp3") and last["songs"] == ["Later"]
    # That one still waits. A song that leaves the playlist now leaves the copy all the same.
    it.write_source([it.song.name, "c.mp3", "Later.mp3"])
    last = it.night()
    assert (last["status"], last["written"], last["left_out"]) == ("renewed", 2, 1)
    assert it.held() == it.names(it.song.name, "c.mp3")
    # As many came in as were lost: the copy stays all the same.
    it.write_source([it.song.name, "Gone.mp3", "a.mp3", "Later.mp3"])
    last = it.night()
    assert last["status"] == "kept" and it.held() == it.names(it.song.name, "c.mp3")
    assert last["songs"] == ["Gone"] and last["left_out"] == 1


def test_a_song_the_person_copied_without_holds_nothing_up(
    world: Callable[[str, str], World],
) -> None:
    """The person saw in the preview that JRiver doesn't list it, and copied all the same."""

    it = world("file", "jriver")
    it.write_source([*it.first, "Later.mp3"])
    row = it.service.invoke(
        "library.playlists.export.preview",
        {"playlist": it.ref, "program": "jriver", "name": "Road"},
    )
    assert row["status"] == "unchanged" and len(row["left_out"]) == 1
    it.write_source([*it.first[:3], "Later.mp3"])
    asked = {"playlist": it.ref, "program": "jriver", "name": "Road"}
    row = it.service.invoke("library.playlists.export.preview", asked)
    confirmed = {"confirmation_id": row["confirmation_id"], "replace": True}
    assert it.service.invoke("library.playlists.export.execute", confirmed)["status"] == "applied"
    it.write_source([*it.first[:2], "Later.mp3"])
    assert it.night()["status"] == "renewed" and it.held() == it.names(*it.first[:2])


@pytest.mark.parametrize("program", PROGRAMS)
def test_a_song_that_waits_does_not_speak_for_another_place(
    world: Callable[[str, str], World], program: str
) -> None:
    """The playlist has two files of one song, and only one is in the copy. A duplicate removal
    then gives both places the other file."""

    it = world("file", program)
    it.write_source([*it.first, "Later.mp3"])
    last = it.night()
    assert (last["status"], last["left_out"]) == ("current", 1)
    before = it.held()
    it.write_source([it.song.name, "Later.mp3", it.song.name, "b.mp3", "Later.mp3"])
    last = it.night()
    assert last["status"] == "kept" and it.held() == before and last["songs"] == ["Later"]


@pytest.mark.parametrize("program", PROGRAMS)
def test_a_night_that_writes_nothing_learns_which_songs_wait(
    world: Callable[[str, str], World], program: str
) -> None:
    """The copy is from a version that kept no look, and one song of its playlist was never there.
    When another song leaves the playlist, that one is no reason to keep the old copy."""

    it = world("file", program)
    it.write_source([*it.first, "Later.mp3"])
    with it.service.session_factory.begin() as session:
        session.execute(delete(ProviderCacheEntryModel))
    last = it.night()
    assert (last["status"], last["left_out"]) == ("current", 1)
    it.write_source([it.song.name, it.song.name, "b.mp3", "Later.mp3"])
    last = it.night()
    assert (last["status"], last["written"], last["left_out"]) == ("renewed", 3, 1)
    assert it.held() == it.names(it.song.name, it.song.name, "b.mp3")
