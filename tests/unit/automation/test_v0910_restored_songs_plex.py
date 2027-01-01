"""0.9.10: a restored song gets its own stars, plays and playlist places back in Plex.

Plex drops a removed song with everything it knew of it, and lists it again as a new song once it
has read the folder. Every way to restore ends in the same step: Plex is told to read the folders,
the values wait until it lists the songs, and Activity shows that. Synthetic audio, a temporary
database and an in-process stand-in for Plex; nothing real is contacted.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from tests.unit.automation.test_v0798a_duplicate_user_data import (
    UserDataPlex,
    _Library,
    _mp3,
    make_library,
)

from beatneat.application.activity_feed import read_activity
from beatneat.application.plex_activity import close_unfinished_plex_changes
from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.automation import restored_songs_plex
from beatneat.automation.plex_check_operations import PlexCheckOperations
from beatneat.automation.plex_removed_folders import PlexFolderRescan
from beatneat.automation.restored_songs_plex import RestoredSongs
from beatneat.db.plex_repair_journal import RENAME_USER_DATA_SPEC, RepairJournal
from beatneat.db.writer_lease import WriterLease


class ReadingPlex(UserDataPlex):
    """Reads a folder when it is told to: songs that are gone leave it with all it knew of them,
    songs that are new get a new item. ``busy``: it lists them only after :meth:`read`."""

    music: Path

    def __init__(self) -> None:
        super().__init__()
        self.told: list[str] = []
        self.busy = False
        self.refuses = False
        self.guids: dict[str, str] = {}
        self.known: dict[str, dict[str, Any]] = {}
        self.next_item = 500

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float, limit: int
    ) -> bytes:
        path = unquote(urlparse(url).path)
        if path == "/library/sections/1/refresh":
            if self.refuses:
                raise PlexIntegrationError("Plex server is unavailable.")
            self.told += parse_qs(urlparse(url).query).get("path", ["/music"])
            if not self.busy:
                self.read()
            return b""
        if path == "/library/sections":
            return json.dumps(
                {"MediaContainer": {"Directory": [{"key": "1", "refreshing": False}]}}
            ).encode()
        return super().__call__(method, url, headers, timeout, limit)

    def _row(self, key: str, entry: int | None) -> dict[str, Any]:
        # A completed folder scan lists the tags of the synthetic recording,
        # not the generic playlist stand-in's placeholder title.
        row = super()._row(key, entry)
        if self.tracks[key]["path"].endswith("/High Hopes.mp3"):
            row.update(
                title="High Hopes",
                originalTitle="Panic! at the Disco",
                grandparentTitle="Panic! at the Disco",
                parentTitle="Pray for the Wicked",
            )
        return row

    def read(self) -> None:
        here = {
            "/music/" + path.relative_to(self.music).as_posix()
            for path in self.music.rglob("*.mp3")
        }
        for key, track in list(self.tracks.items()):
            if track["path"] not in here:
                self.purge(key)
                self.user.pop(key, None)
        listed = {track["path"] for track in self.tracks.values()}
        for path in sorted(here - listed):
            self.next_item += 1
            key = str(self.next_item)
            self.add_track(key, path, self.guids.get(path))
            if path in self.known:
                self.set_user(key, **self.known[path])

    def item(self, path: Path) -> dict[str, Any]:
        """What the listener sees of this song now."""

        wanted = "/music/" + path.relative_to(self.music).as_posix()
        (key,) = [key for key, track in self.tracks.items() if track["path"] == wanted]
        data = self.user.get(key, {"tags": {}})
        return {
            "key": key,
            "rating": data.get("userRating"),
            "plays": data.get("viewCount") or 0,
            "tags": {kind: values for kind, values in data["tags"].items() if values},
        }


OWN = {
    "rating": 8.0,
    "plays": 7,
    "tags": {"collection": ["Road Trip"], "label": ["Party"], "mood": ["Upbeat"]},
}


@pytest.fixture
def whole_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    monkeypatch.setattr(
        "tests.unit.automation.test_v0798a_duplicate_user_data.UserDataPlex", ReadingPlex
    )
    ReadingPlex.music = tmp_path / "Music"
    monkeypatch.setattr(RestoredSongs, "patience_seconds", 0.0)
    monkeypatch.setattr(PlexFolderRescan, "verify_delays_seconds", (0.0,))
    for each in make_library(tmp_path, monkeypatch):
        # A busy Plex is one that lists nothing new; no test needs to sit through its scan.
        monkeypatch.setattr(each.service, "_wait_for_plex_scan", lambda *_args, **_kwargs: None)
        yield each


@pytest.fixture
def library(whole_library: _Library, monkeypatch: pytest.MonkeyPatch) -> _Library:
    """Without the paced tag check that Activity's Undo makes before the step tested here."""

    monkeypatch.setattr(
        PlexCheckOperations, "resync_paths", lambda *_args, **_kwargs: {"status": "completed"}
    )
    return whole_library


def _plex(library: _Library) -> ReadingPlex:
    assert isinstance(library.plex, ReadingPlex)
    return library.plex


def _remove(library: _Library) -> dict[str, Any]:
    """The copy goes to the recovery folder, and Plex notices."""

    result = library.remove()
    assert result["status"] == "completed", result
    _plex(library).read()
    return result


def _operation(result: dict[str, Any]) -> str:
    return str(result["groups"][0]["removed"][0]["operation_id"])


def _from_the_page(library: _Library, removal: dict[str, Any]) -> dict[str, Any]:
    return library.service.restore_duplicate_copies(str(removal["run_id"]))


def _from_activity(library: _Library, removal: dict[str, Any]) -> dict[str, Any]:
    ids = [_operation(removal)]
    preview = library.service.preview_recovery_restore(operation_ids=ids)
    return library.service.execute_recovery_restore(
        operation_ids=ids, confirmation_id=str(preview["confirmation_id"])
    )


def _one_song(library: _Library, removal: dict[str, Any]) -> dict[str, Any]:
    return library.service.restore_duplicate(_operation(removal))


Restore = Callable[[_Library, dict[str, Any]], dict[str, Any]]
WAYS = pytest.mark.parametrize("restore", [_from_the_page, _from_activity, _one_song])


def _rows(library: _Library) -> list[tuple[str, str]]:
    return [
        (entry.title, entry.detail)
        for entry in read_activity(library.service.session_factory, limit=50).entries
        if "Stars and plays" in entry.title or "Plex shows" in entry.detail
    ]


@WAYS
def test_every_way_to_restore_tells_plex_and_gives_the_song_its_own_values(
    whole_library: _Library, restore: Restore
) -> None:
    library = whole_library
    removal = _remove(library)
    plex = _plex(library)
    plex.told.clear()

    result = restore(library, removal)

    assert plex.told == ["/music/Device Copies/iPod-1"]
    assert plex.item(library.removed) == {"key": "501", **OWN}
    assert result["plex_songs"]["status"] == "shown"
    assert result["plex_songs"]["message"] == "Plex shows the song again with its stars and plays."
    if restore is not _one_song:  # its kept copy keeps what it was given, as before
        assert plex.item(library.kept) == {"key": "101", "rating": None, "plays": 0, "tags": {}}


@WAYS
def test_what_plex_still_knows_of_the_song_stays(library: _Library, restore: Restore) -> None:
    removal = _remove(library)
    path = "/music/Device Copies/iPod-1/High Hopes.mp3"
    _plex(library).known[path] = {"userRating": 4.0, "viewCount": 9, "collection": ["Mine"]}

    restore(library, removal)

    assert _plex(library).item(library.removed) == {
        "key": "501",
        "rating": 4.0,
        "plays": 9,
        "tags": {"collection": ["Mine"], "label": ["Party"], "mood": ["Upbeat"]},
    }


@WAYS
def test_a_busy_plex_gets_the_values_later_and_activity_says_so(
    library: _Library, restore: Restore
) -> None:
    removal = _remove(library)
    plex = _plex(library)
    plex.busy = True

    result = restore(library, removal)

    assert result["plex_songs"]["status"] == "waiting"
    assert result["plex_songs"]["message"] == (
        "1 song still waits for Plex. The stars, plays and playlist places follow by themselves; "
        "Activity says when."
    )
    assert [title for title, _detail in _rows(library)] == [
        "Stars and plays for restored songs running"
    ]

    # The program ends, and the next one goes on: its start leaves the row open.
    assert close_unfinished_plex_changes(library.service.session_factory) == 0
    songs = library.service._restored_songs()
    follower = restored_songs_plex._Follower(songs, first=True)
    plex.told.clear()
    songs.settle_unfinished()
    assert songs.work(follower) is True
    assert songs.work(follower) is True
    assert plex.told == ["/music/Device Copies/iPod-1"]  # told once more, not at every look

    plex.read()
    assert songs.work(follower) is False

    assert plex.item(library.removed) == {"key": "501", **OWN}
    ((title, detail),) = _rows(library)
    assert title == "Stars and plays for restored songs finished"
    assert detail.startswith("Plex shows the song again with its stars and plays.")


def test_the_program_that_writes_goes_on_by_itself(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(restored_songs_plex._Follower, "pauses", (0.02,))
    removal = _remove(library)
    plex = _plex(library)
    plex.busy = True
    engine = library.service.session_factory.kw["bind"]
    lease = WriterLease(engine, kind="desktop", acquire_in_background=False)
    assert lease.start() is not False
    songs = library.service._restored_songs()
    try:
        _from_the_page(library, removal)
        plex.read()
        until = time.monotonic() + 20
        while engine in restored_songs_plex._FOLLOWERS and time.monotonic() < until:
            if restored_songs_plex._FOLLOWERS[engine].over:
                break
            time.sleep(0.02)
        assert plex.item(library.removed) == {"key": "501", **OWN}
        assert [title for title, _detail in _rows(library)] == [
            "Stars and plays for restored songs finished"
        ]
    finally:
        assert songs.stop() is True
        lease.stop()


def test_a_restore_that_broke_off_after_the_song_was_back_goes_on(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    removal = _remove(library)
    monkeypatch.setattr(RestoredSongs, "finish", lambda *_args, **_kwargs: {})
    _from_the_page(library, removal)
    journal = RepairJournal(library.service.session_factory, RENAME_USER_DATA_SPEC)
    ((entry,), plex) = journal.head_entries(("MOVED",)), _plex(library)
    assert entry.scope == str(library.removed)

    songs = library.service._restored_songs()
    songs.settle_unfinished()
    songs.work(restored_songs_plex._Follower(songs, first=True))  # tells Plex, which reads
    songs.work(restored_songs_plex._Follower(songs, first=False))

    assert plex.item(library.removed) == {"key": "501", **OWN}


@pytest.mark.parametrize("during_read", [False, True])
def test_reused_path_never_receives_waiting_values(
    library: _Library, monkeypatch: pytest.MonkeyPatch, during_read: bool
) -> None:
    _playlist(_plex(library), ["a", "104", "b"])
    removal = _remove(library)
    plex = _plex(library)
    plex.busy = True
    result = _from_the_page(library, removal)
    songs = library.service._restored_songs()
    path = library.removed
    before = path.stat()

    def reuse() -> None:
        data = bytearray(path.read_bytes())
        data[-21] ^= 1
        path.write_bytes(data)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

    if during_read:
        from beatneat.automation.rename_user_data import RenameUserDataOperations

        read = RenameUserDataOperations._shared_with_kept

        def replace_after_read(*args: Any) -> frozenset[str]:
            answer = read(*args)
            reuse()
            return answer

        monkeypatch.setattr(
            RenameUserDataOperations, "_shared_with_kept", staticmethod(replace_after_read)
        )
    else:
        reuse()
    plex.read()
    assert songs.work(restored_songs_plex._Follower(songs, first=False)) is False
    assert plex.item(path) == {"key": "501", "rating": None, "plays": 0, "tags": {}}
    assert plex.keys("9") == ["a", "101", "b"]
    (entry,) = songs._journal.run_entries(result["plex_songs"]["run_id"])
    assert entry.outcome["reason"] == "restore_changed"
    assert "no longer matches" in _rows(library)[0][1]


def test_a_song_that_leaves_again_waits_for_nothing(library: _Library) -> None:
    removal = _remove(library)
    _plex(library).busy = True
    _from_the_page(library, removal)
    library.removed.unlink()
    songs = library.service._restored_songs()
    follower = restored_songs_plex._Follower(songs, first=False)

    assert songs.work(follower) is True
    assert songs.work(follower) is False

    ((title, detail),) = [
        (entry.title, entry.detail)
        for entry in read_activity(library.service.session_factory, limit=50).entries
        if "restored songs" in entry.title
    ]
    assert title == "Stars and plays for restored songs finished"
    assert "left their folders again before Plex showed them" in detail


def test_plex_switched_off_ends_the_waiting_with_a_reason(library: _Library) -> None:
    removal = _remove(library)
    _plex(library).busy = True
    _from_the_page(library, removal)
    library.service.update_settings({"plex_enabled": False})
    songs = library.service._restored_songs()

    assert songs.work(restored_songs_plex._Follower(songs, first=False)) is False

    ((title, detail),) = [
        (entry.title, entry.detail)
        for entry in read_activity(library.service.session_factory, limit=50).entries
        if "restored songs" in entry.title
    ]
    assert title == "Stars and plays for restored songs failed"
    assert "stay recorded and follow when the songs next go to Plex" in detail


def test_a_second_removal_and_restore_doubles_nothing(library: _Library) -> None:
    plex = _plex(library)
    for _round in range(2):
        _from_the_page(library, _remove(library))
        assert {**plex.item(library.removed), "key": ""} == {"key": "", **OWN}
        assert plex.item(library.kept)["plays"] == 0


def test_a_song_removed_again_before_plex_lists_it_keeps_its_values(library: _Library) -> None:
    plex = _plex(library)
    first = _remove(library)
    plex.busy = True
    _from_the_page(library, first)
    second = library.remove()

    assert plex.item(library.kept) == {"key": "101", **OWN}

    plex.busy = False
    _from_the_page(library, second)
    assert {**plex.item(library.removed), "key": ""} == {"key": "", **OWN}
    assert plex.item(library.kept) == {"key": "101", "rating": None, "plays": 0, "tags": {}}


def test_undo_of_the_restore_gives_the_kept_copy_everything_once(library: _Library) -> None:
    plex = _plex(library)
    removal = _remove(library)
    restored = _from_activity(library, removal)
    preview = library.service.preview_recovery_restore_undo(
        restore_run_id=str(restored["restore_run_id"])
    )
    assert preview["confirmation_id"], preview["refused"]

    library.service.execute_recovery_restore_undo(
        restore_run_id=str(restored["restore_run_id"]),
        confirmation_id=str(preview["confirmation_id"]),
    )

    assert not library.removed.exists()
    assert plex.item(library.kept) == {"key": "101", **OWN}


def _playlist(plex: ReadingPlex, keys: list[str]) -> None:
    for key in ("a", "b", "c"):
        song = ReadingPlex.music / "Main Library" / "Others" / f"{key}.mp3"
        if not song.exists():
            _mp3(song)
            plex.add_track(key, f"/music/Main Library/Others/{key}.mp3")
    plex.add_playlist("9", "Mix", keys)


@WAYS
def test_the_song_takes_its_place_back_from_its_kept_copy(
    library: _Library, restore: Restore
) -> None:
    plex = _plex(library)
    _playlist(plex, ["a", "104", "b", "c"])
    removal = _remove(library)
    assert plex.keys("9") == ["a", "101", "b", "c"]

    restore(library, removal)

    assert plex.keys("9") == ["a", "501", "b", "c"]


def test_a_place_beside_the_kept_copy_comes_back_too(library: _Library) -> None:
    plex = _plex(library)
    _playlist(plex, ["101", "a", "104", "b"])
    removal = _remove(library)
    assert plex.keys("9") == ["101", "a", "b"]

    _from_the_page(library, removal)

    assert plex.keys("9") == ["101", "a", "501", "b"]


def test_a_place_that_somebody_emptied_since_stays_empty(library: _Library) -> None:
    plex = _plex(library)
    _playlist(plex, ["a", "104", "b"])
    removal = _remove(library)
    entries = plex.playlists["9"]["entries"]
    plex.playlists["9"]["entries"] = [entry for entry in entries if entry[1] != "101"]

    _from_the_page(library, removal)

    assert plex.keys("9") == ["a", "b"]


def test_with_plex_off_nothing_is_noted_or_said(library: _Library) -> None:
    removal = _remove(library)
    library.service.update_settings({"plex_enabled": False})

    result = _from_the_page(library, removal)

    assert "plex_songs" not in result and "plex_rescan" not in result
    journal = RepairJournal(library.service.session_factory, RENAME_USER_DATA_SPEC)
    assert journal.list_recent() == ()


def test_a_plex_that_does_not_answer_is_named_and_asked_again(library: _Library) -> None:
    removal = _remove(library)
    plex = _plex(library)
    plex.refuses = plex.busy = True

    result = _from_the_page(library, removal)

    assert result["restored_count"] == 1
    assert result["plex_songs"]["status"] == "waiting"
    plex.refuses = plex.busy = False
    songs = library.service._restored_songs()
    follower = restored_songs_plex._Follower(songs, first=False)
    songs.work(follower)
    assert songs.work(follower) is False
    assert plex.item(library.removed) == {"key": "501", **OWN}


def test_a_song_that_shares_its_kept_copys_plex_identity_gets_no_plays_twice(
    library: _Library,
) -> None:
    """Plex holds one rating and one play count for all files of one track."""

    plex = _plex(library)
    path = "/music/Device Copies/iPod-1/High Hopes.mp3"
    plex.tracks["101"]["guid"] = plex.tracks["104"]["guid"] = "plex://track/1"
    plex.guids[path] = "plex://track/1"
    plex.set_user("101", userRating=8.0, viewCount=7)
    removal = _remove(library)
    plex.known[path] = {"userRating": 8.0, "viewCount": 7}

    _from_the_page(library, removal)

    assert plex.item(library.removed)["plays"] == 7
    assert plex.item(library.kept)["plays"] == 7


def test_a_song_plex_never_knew_is_only_shown(library: _Library) -> None:
    plex = _plex(library)
    plex.user.pop("104")
    removal = _remove(library)

    result = _from_the_page(library, removal)

    assert result["plex_songs"]["message"] == "Plex shows the song again."
    assert _rows(library) == []


def test_undo_of_the_restore_gives_the_place_to_the_kept_copy_again(library: _Library) -> None:
    plex = _plex(library)
    _playlist(plex, ["a", "104", "b", "c"])
    restored = _from_activity(library, _remove(library))
    run = {"restore_run_id": str(restored["restore_run_id"])}
    preview = library.service.preview_recovery_restore_undo(**run)

    undone = library.service.execute_recovery_restore_undo(
        **run, confirmation_id=str(preview["confirmation_id"])
    )

    assert plex.keys("9") == ["a", "101", "b", "c"]
    ids = [str(each) for each in undone["operation_ids"]]
    again = library.service.preview_recovery_restore(operation_ids=ids)
    library.service.execute_recovery_restore(
        operation_ids=ids, confirmation_id=str(again["confirmation_id"])
    )
    assert plex.keys("9") == ["a", "502", "b", "c"]
