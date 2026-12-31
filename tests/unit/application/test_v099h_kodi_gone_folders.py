"""0.9.9 (second review of the Media servers page): a Clean never guesses why a whole folder is
gone, and it looks once more right before Kodi is asked."""

from __future__ import annotations

import errno
import os
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.fake_kodi import FakeKodi
from tests.unit.application.test_kodi_library import SERVER_ROOT, Setup, _setup
from tests.unit.application.test_v099h_kodi_clean import _songs

from beatneat.application import kodi_follow_up
from beatneat.application.kodi_follow_up import names_in_folder
from beatneat.db.engine import create_session_factory
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.domain.scope import ScanRoot

pytestmark = pytest.mark.allow_loopback


@pytest.fixture
def fake() -> Iterator[FakeKodi]:
    server = FakeKodi().start()
    server.library.sources = [SERVER_ROOT + "/"]
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def setup(tmp_path: Path, fake: FakeKodi) -> Iterator[Setup]:
    built = _setup(tmp_path, [fake])
    try:
        yield built
    finally:
        built.engine.dispose()


def _names(result: dict[str, Any]) -> list[tuple[str, int]]:
    return [(item["folder"], item["songs"]) for item in result["gone_folders"]]


def test_clean_holds_renames_and_shows_both_paths(setup: Setup, fake: FakeKodi) -> None:
    _songs(setup, fake, "Other", 12, 5)
    for number in range(3):
        fake.library.add_many([setup.server_path("Album", f"{number} Song.mp3")])
        setup.files.add(setup.local_path("Album", f"{number} - Song.mp3"))
    setup.files.add(setup.local_path("Album", "00012.flac"))
    preview = setup.library.preview_clean(every_song=True)
    assert preview["status"] == "refused" and "confirmation_id" not in preview
    assert preview["gone_count"] == 5
    assert {line["file"]: line["candidates"] for line in preview["renamed"]} == {
        setup.local_path("Album", f"{n} Song.mp3"): [setup.local_path("Album", f"{n} - Song.mp3")]
        for n in range(3)
    }
    assert "scan" in preview["message"] and "deleted" not in preview["message"]
    check = setup.library.check()
    assert check["counts"]["files_gone"] == 5 and check["counts"]["renamed"] == 3


def test_clean_checks_playlist_history_again_before_sending(setup: Setup, fake: FakeKodi) -> None:
    _songs(setup, fake, "Album", 9, 1)
    old = setup.local / "Album" / "00009.mp3"
    preview = setup.library.preview_clean()
    assert preview["status"] == "ready"
    new = setup.local / "Another" / "New.mp3"
    new.parent.mkdir(parents=True)
    new.write_bytes(b"synthetic")
    with create_session_factory(setup.engine).begin() as session:
        RootRepository(session).upsert_root(ScanRoot(setup.local), available=True)
        track = InventoryRecordModel(
            path=str(new),
            normalized_path=normalize_path(new),
            filename=new.name,
            size_bytes=new.stat().st_size,
            modified_time_ns=new.stat().st_mtime_ns,
            status="ok",
            discovered_at=datetime.now(UTC),
        )
        session.add(track)
        session.flush()
        record_path_left(
            session, inventory_record_id=track.id, path=str(old), reason="filename_rename"
        )
    result = setup.library.clean(preview["confirmation_id"])
    assert fake.cleans == 0 and result["status"] == "refused"
    assert setup.library.preview_clean()["renamed"][0]["candidates"] == [str(new)]


def test_clean_never_picks_between_lookalikes(setup: Setup, fake: FakeKodi) -> None:
    _songs(setup, fake, "Album", 4, 1)
    paths = [setup.local_path("Album", s) for s in ("00 004.mp3", "00-004.mp3")]
    setup.files.update([*paths, setup.local_path("Album", "00004.flac")])
    result = setup.library.preview_clean()
    assert result["status"] == "refused"
    assert sorted(result["renamed"][0]["candidates"]) == paths


# ---- a drive that is off below a mapped folder -----------------------------------------------
@pytest.mark.parametrize(("there", "gone"), [(600, 500), (300, 300), (5_000, 4_000)])
def test_a_folder_without_a_single_song_is_asked_about(
    setup: Setup, fake: FakeKodi, there: int, gone: int
) -> None:
    """One mapping, one source, two drives below it: the empty one may be off or deleted."""

    _songs(setup, fake, "DiskA", there, 0)
    _songs(setup, fake, "DiskB", 0, gone)
    ready = setup.library.preview_clean(every_song=True)
    disk = setup.local_path("DiskB")
    assert ready["status"] == "ready"
    assert _names(ready) == [(disk, gone)]
    assert disk in ready["message"] and f"{gone:,} songs" in ready["message"]

    refused = setup.library.clean(ready["confirmation_id"])
    assert (refused["status"], fake.cleans) == ("refused", 0)
    assert disk in refused["message"] and f"{gone:,} songs" in refused["message"]
    assert "deleted_folders" in refused["message"]

    # Exactly the folders of the plan, or nothing.
    for wrong in ([setup.local_path("DiskA")], [disk, setup.local_path("DiskA")], [disk + "2"]):
        refused = setup.library.clean(ready["confirmation_id"], deleted_folders=wrong)
        assert (refused["status"], fake.cleans) == ("refused", 0)
    done = setup.library.clean(ready["confirmation_id"], deleted_folders=[disk])
    assert (done["status"], done["removed"], fake.cleans) == ("completed", gone, 1)


def test_a_folder_that_was_not_asked_about_is_never_confirmed(setup: Setup, fake: FakeKodi) -> None:
    _songs(setup, fake, "A", 30, 5)
    ready = setup.library.preview_clean()
    assert ready["gone_folders"] == []
    refused = setup.library.clean(ready["confirmation_id"], deleted_folders=[setup.local_path("A")])
    assert (refused["status"], fake.cleans) == ("refused", 0)
    assert setup.library.clean(ready["confirmation_id"])["status"] == "completed"


def test_the_topmost_gone_folder_is_named_at_any_depth(setup: Setup, fake: FakeKodi) -> None:
    """Many small albums on one drive are one folder; an album of 19 songs is none."""

    _songs(setup, fake, "Kept", 200, 0)
    for number in range(30):
        _songs(setup, fake, f"Drives/DiskB/Artist {number}", 0, 3)
    _songs(setup, fake, "Drives/DiskA/Artist", 40, 0)
    _songs(setup, fake, "Kept/Album", 0, 19)
    _songs(setup, fake, "Kept/Two discs", 0, 20)
    ready = setup.library.preview_clean()
    assert _names(ready) == [
        (setup.local_path("Drives", "DiskB"), 90),
        (setup.local_path("Kept", "Two discs"), 20),
    ]


def test_a_folder_with_one_song_left_is_not_gone(setup: Setup, fake: FakeKodi) -> None:
    _songs(setup, fake, "DiskA", 100, 0)
    _songs(setup, fake, "DiskB", 1, 60)
    assert setup.library.preview_clean()["gone_folders"] == []


def test_folders_that_came_back_or_went_since_the_check_refuse(
    setup: Setup, fake: FakeKodi
) -> None:
    """The same songs are missing, but the folder isn't completely gone any more."""

    _songs(setup, fake, "DiskA", 100, 0)
    _songs(setup, fake, "DiskB", 0, 60)
    ready = setup.library.preview_clean()
    new = setup.server_path("DiskB", "new.mp3")
    fake.library.add_many([new])
    setup.files.add(setup.local_path("DiskB", "new.mp3"))
    refused = setup.library.clean(
        ready["confirmation_id"], deleted_folders=[setup.local_path("DiskB")]
    )
    assert (refused["status"], refused["reasons"], fake.cleans) == ("refused", ["changed"], 0)


# ---- the last look, once Kodi is idle ----------------------------------------------------------
def _once(setup: Setup, change: Callable[[], None], *, waiting: bool, fake: FakeKodi) -> None:
    """Make ``change`` after the job looked: while it waits for Kodi, or while it saves."""

    done: list[bool] = []

    def first() -> bool:
        if done:
            return False
        done.append(True)
        change()
        return True

    if waiting:
        wait = setup.follow_up.wait_until_idle

        def waits(*args: Any, **values: Any) -> None:
            if first():
                fake.scanning_until = time.monotonic() + 0.2
            wait(*args, **values)

        setup.follow_up.wait_until_idle = waits  # type: ignore[method-assign]
        return
    append = setup.follow_up.journal.append

    def appends(*args: Any, **values: Any) -> Any:
        if args[2] == "ENTRY_BACKUP":
            first()
        return append(*args, **values)

    setup.follow_up.journal.append = appends  # type: ignore[method-assign]


@pytest.mark.parametrize("waiting", [True, False], ids=["waiting", "saving"])
@pytest.mark.parametrize("empty_folder", [True, False], ids=["empty-folder", "no-folder"])
def test_a_share_that_goes_off_before_kodi_is_asked_stops_the_clean(
    setup: Setup, fake: FakeKodi, waiting: bool, empty_folder: bool
) -> None:
    _songs(setup, fake, "A", 300, 2)
    ready = setup.library.preview_clean()

    def off() -> None:
        setup.files.clear()
        if not empty_folder:
            setup.folders.clear()
        fake.library.offline.add(SERVER_ROOT)

    _once(setup, off, waiting=waiting, fake=fake)
    refused = setup.library.clean(ready["confirmation_id"])
    assert (refused["status"], fake.cleans, len(fake.library.songs)) == ("refused", 0, 302)
    assert refused["message"].startswith("Nothing was sent to Kodi.")
    assert "Check again" in refused["message"]
    # That check is used up: a new one is needed, also when the share comes back.
    from beatneat.application.jriver_follow_up import FollowUpRefused

    with pytest.raises(FollowUpRefused):
        setup.library.clean(ready["confirmation_id"])


def test_one_more_song_gone_while_the_clean_waits_stops_it(setup: Setup, fake: FakeKodi) -> None:
    _songs(setup, fake, "A", 300, 2)
    ready = setup.library.preview_clean()
    _once(
        setup,
        lambda: setup.files.discard(setup.local_path("A", "00000.mp3")),
        waiting=True,
        fake=fake,
    )
    refused = setup.library.clean(ready["confirmation_id"])
    assert (refused["status"], fake.cleans) == ("refused", 0)
    assert "3 songs" in refused["message"] and "2 songs" in refused["message"]


def test_a_scan_that_adds_songs_while_the_clean_waits_does_not_stop_it(
    setup: Setup, fake: FakeKodi
) -> None:
    """Kodi's own scan found new songs, and they are on disk: the plan still holds."""

    _songs(setup, fake, "A", 300, 2)
    ready = setup.library.preview_clean()

    def scanned() -> None:
        fake.library.add_many([setup.server_path("B", "new.mp3")])
        setup.files.add(setup.local_path("B", "new.mp3"))

    _once(setup, scanned, waiting=True, fake=fake)
    done = setup.library.clean(ready["confirmation_id"])
    assert (done["status"], done["removed"], done["beyond_preview"]) == ("completed", 2, 0)


def test_a_rating_given_while_the_clean_waits_is_saved_too(setup: Setup, fake: FakeKodi) -> None:
    _songs(setup, fake, "A", 30, 1)
    ready = setup.library.preview_clean()
    gone = fake.library.by_file(setup.server_path("A", "00030.mp3"))
    assert gone is not None
    _once(setup, lambda: setattr(gone, "userrating", 8), waiting=True, fake=fake)
    done = setup.library.clean(ready["confirmation_id"])
    saved = [
        song["history"]["rating"]
        for event in setup.follow_up.journal.events(done["follow_up_id"])
        if event.event_type == "ENTRY_BACKUP"
        for song in event.details["songs"]
    ]
    assert done["status"] == "completed" and saved[-1] == 8


def test_the_look_asks_one_question_per_folder(setup: Setup, fake: FakeKodi) -> None:
    """Folder listings, never one request per song: only a song that isn't in its folder's list
    is asked about by name."""

    for number in range(20):
        _songs(setup, fake, f"Album {number}", 50, 0)
    _songs(setup, fake, "Last", 50, 3)
    asked: list[str] = []
    listed: list[str] = []
    file_exists, names = setup.follow_up.file_exists, setup.follow_up.folder_names
    assert names is not None

    def ask(path: str) -> bool:
        asked.append(path)
        return file_exists(path)

    def look(folder: str) -> Any:
        listed.append(folder)
        return names(folder)

    setup.follow_up.file_exists, setup.follow_up.folder_names = ask, look
    assert setup.library.preview_clean()["count"] == 3
    assert (len(listed), len(asked)) == (21, 3)


# ---- there, gone or not known -------------------------------------------------------------------
_NOT_KNOWN = {
    "denied": PermissionError(errno.EACCES, "denied"),
    "input-output": OSError(errno.EIO, "input/output error"),
    "timeout": TimeoutError(errno.ETIMEDOUT, "timed out"),
    "bad-name": OSError(errno.EINVAL, "syntax", None, 123),
}
if os.name == "nt":
    # Windows calls a server that isn't there "not found" too. Only its own number tells, and
    # Python has that number on Windows only.
    _NOT_KNOWN |= {
        "network-path": FileNotFoundError(errno.ENOENT, "network path", None, 53),
        "network-name": FileNotFoundError(errno.ENOENT, "network name", None, 67),
        "no-drive": FileNotFoundError(errno.ENOENT, "drive", None, 15),
    }
_GONE = {
    "not-found": FileNotFoundError(errno.ENOENT, "no such file"),
    "no-file": FileNotFoundError(errno.ENOENT, "file", None, 2),
    "no-folder": FileNotFoundError(errno.ENOENT, "path", None, 3),
    "a-file-now": NotADirectoryError(errno.ENOTDIR, "not a folder"),
}


class _FakeOs:
    """``os``, with places that answer with an error."""

    def __init__(self, below: str, error: OSError, *, files_only: bool) -> None:
        self._below, self._error, self._files_only = below, error, files_only
        self.on = True

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)

    def _look(self, path: str) -> None:
        if self.on and str(path).startswith(self._below):
            raise self._error

    def scandir(self, path: str) -> Any:
        if not self._files_only:
            self._look(path)
        return os.scandir(path)

    def stat(self, path: str) -> Any:
        self._look(path)
        return os.stat(path)


def _on_disk(setup: Setup, fake: FakeKodi, folder: str, songs: int) -> None:
    place = setup.local / folder
    place.mkdir(parents=True)
    names = [f"{number:03}.mp3" for number in range(songs)]
    for name in names:
        (place / name).write_bytes(b"")
    fake.library.add_many([setup.server_path(folder, name) for name in names])


def _answers(
    setup: Setup, monkeypatch: pytest.MonkeyPatch, place: str, error: OSError, *, files_only: bool
) -> _FakeOs:
    """Real folders, and everything at ``place`` (a name in the mapped folder) answers with
    ``error``."""

    setup.follow_up.folder_exists = os.path.isdir
    setup.follow_up.file_exists = os.path.exists
    setup.follow_up.folder_names = names_in_folder
    fake_os = _FakeOs(str(setup.local / place), error, files_only=files_only)
    monkeypatch.setattr(kodi_follow_up, "os", fake_os)
    return fake_os


@pytest.mark.parametrize("songs", [1, 12, 30])
@pytest.mark.parametrize("answer", [*_NOT_KNOWN, *_GONE])
@pytest.mark.parametrize("when", ["preview", "job", "last look"])
def test_only_a_clear_not_found_means_deleted(
    setup: Setup,
    fake: FakeKodi,
    monkeypatch: pytest.MonkeyPatch,
    when: str,
    answer: str,
    songs: int,
) -> None:
    _on_disk(setup, fake, "Good", 60)
    _on_disk(setup, fake, "Odd", songs)
    (setup.local / "Good" / "000.mp3").unlink()
    odd = _answers(setup, monkeypatch, "Odd", {**_NOT_KNOWN, **_GONE}[answer], files_only=False)
    folder = str(setup.local / "Odd")
    if when == "preview":
        result = setup.library.preview_clean(every_song=True)
        if answer in _GONE:
            assert (result["status"], result["count"]) == ("ready", songs + 1)
            return
    else:
        odd.on = False
        ready = setup.library.preview_clean()
        assert (ready["status"], ready["count"]) == ("ready", 1)
        if when == "job":
            odd.on = True
        else:
            _once(setup, lambda: setattr(odd, "on", True), waiting=True, fake=fake)
        result = setup.library.clean(ready["confirmation_id"])
    # Whatever the folder answers, no song goes that the person didn't see.
    assert (result["status"], fake.cleans) == ("refused", 0)
    assert len(fake.library.songs) == 60 + songs
    if answer in _NOT_KNOWN and when != "last look":
        assert folder in result["message"]
        assert f"{songs} song" in result["message"]


@pytest.mark.parametrize("answer", [*_NOT_KNOWN, *_GONE])
def test_one_file_that_answers_with_an_error_is_not_gone(
    setup: Setup, fake: FakeKodi, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    """The folder's list is read; a name that isn't in it is asked about, and errs."""

    _on_disk(setup, fake, "Good", 60)
    fake.library.add_many([setup.server_path("Good", "odd.mp3")])
    _answers(setup, monkeypatch, "Good", {**_NOT_KNOWN, **_GONE}[answer], files_only=True)
    result = setup.library.preview_clean()
    if answer in _GONE:
        assert (result["status"], result["count"]) == ("ready", 1)
        return
    assert (result["status"], result["listed"]) == ("refused", 61)
    assert str(setup.local / "Good") in result["message"]


def test_the_reason_names_the_folders_that_were_not_read(
    setup: Setup, fake: FakeKodi, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(8):
        _on_disk(setup, fake, f"Odd {number}", 10 + number)
    _answers(setup, monkeypatch, "Odd", _NOT_KNOWN["denied"], files_only=False)
    (reason,) = setup.library.preview_clean()["reasons"]
    for number in range(3, 8):  # the largest five
        assert f"{setup.local / f'Odd {number}'} ({10 + number} songs, access denied)" in reason
    assert "and 3 more" in reason and "108 songs in 8 folders" in reason


@pytest.mark.parametrize("answer", list(_NOT_KNOWN))
def test_the_check_does_not_call_an_unread_file_gone(
    setup: Setup, fake: FakeKodi, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    _on_disk(setup, fake, "Odd", 12)
    _answers(setup, monkeypatch, "Odd", _NOT_KNOWN[answer], files_only=False)
    result = setup.library.check()
    assert (result["counts"]["files_gone"], result["counts"]["files_not_read"]) == (0, 12)
    assert result["status"] == "warning" and "12 songs" in result["message"]


# ---- small folders ------------------------------------------------------------------------------
_REACHABLE = "no music source looks missing"


@pytest.mark.parametrize(
    ("large", "small", "songs"), [(0, 0, 0), (0, 1, 1), (0, 1, 12), (0, 40, 12), (2, 40, 12)]
)
def test_small_folders_are_counted_and_listed(
    setup: Setup, fake: FakeKodi, large: int, small: int, songs: int
) -> None:
    _songs(setup, fake, "Kept", 100, 1)
    for number in range(large):
        _songs(setup, fake, f"Large {number}", 0, 20 + number)
    for number in range(small):
        _songs(setup, fake, f"Artist {number:02}/On", 14, 0)
        _songs(setup, fake, f"Artist {number:02}/Off", 0, songs)
    ready = setup.library.preview_clean()
    assert ready["status"] == "ready" and len(ready["gone_folders"]) == large
    assert ready["small_folders"] == {
        "count": small,
        "songs": small * songs,
        "folders": [
            {"folder": setup.local_path(f"Artist {number:02}", "Off"), "songs": songs}
            for number in range(small)
        ],
    }
    message = ready["message"]
    assert (_REACHABLE in message) == (not large and not small)
    if small:
        said = "1 smaller folder with" if small == 1 else f"{small} smaller folders with"
        assert (said if large else said.replace("smaller", "small")) in message
        assert f"{small * songs} song" in message
    assert "can't put removed songs back" in message


def test_the_clean_can_be_paused_while_it_looks(setup: Setup, fake: FakeKodi) -> None:
    _songs(setup, fake, "A", 300, 2)
    ready = setup.library.preview_clean()
    stopped = setup.library.clean(ready["confirmation_id"], is_cancelled=lambda: True)
    assert (stopped["status"], fake.cleans) == ("stopped", 0)
    assert setup.library.clean(ready["confirmation_id"])["status"] == "completed"
