"""A library or Inbox folder whose drive goes away while a song moves (0.9.13).

Every title, artist and folder here is invented. The song may wait, and it may be filed. It may
never lie in a folder that BeatNeat made in place of the one that is away."""

from __future__ import annotations

import os
import shutil
import string
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.inbox_fixtures import Box, Crash, Stops, inbox_box, stopping

from beatneat.application import move_folders
from beatneat.application.filename_rename import FilenameRenameError
from beatneat.application.move_folders import AWAY, FolderAwayError, MoveFolders, is_away
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.models import FilenameRenameEventModel

ARRIVED = "The Alders - Coastlines"
FILED = "Music/The Alders/Coastlines/01 - Harbor.mp3"
WAYS = pytest.mark.parametrize("unmounted", [False, True], ids=["missing", "unmounted"])


@pytest.fixture
def box(tmp_path: Path) -> Iterator[Box]:
    with inbox_box(tmp_path) as made:
        assert made.grant
        yield made


class Drive:
    """The drive of one folder. ``unmounted``: while it is away, an empty folder is in its place,
    on the drive below."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, folder: Path, *, unmounted: bool) -> None:
        self.folder = folder
        self.kept = folder.with_name(f"{folder.name} on its drive")
        self.unmounted = unmounted
        self.away = False
        self._mkdir = os.mkdir
        real = move_folders._device

        def device(place: Path) -> int | None:
            found = real(place)
            return -1 if found is not None and self.away and place == folder else found

        monkeypatch.setattr(move_folders, "_device", device)

    def go(self) -> None:
        self.away = True
        try:
            os.rename(self.folder, self.kept)
        except PermissionError:  # Windows, while a file in it is open
            self.away = False
            return
        if self.unmounted:
            self._mkdir(self.folder)

    def back(self) -> list[str]:
        """Returns the files that the drive would hide now."""

        hidden = []
        if self.unmounted:
            hidden = [path.name for path in self.folder.rglob("*") if path.is_file()]
            shutil.rmtree(self.folder)
        assert not self.folder.exists(), "BeatNeat made the folder again"
        os.rename(self.kept, self.folder)
        self.away = False
        return hidden


class Leaves(Stops):
    """The drive goes away at the chosen step, and the program goes on."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, drive: Drive) -> None:
        super().__init__(monkeypatch)
        self.drive = drive

    def point(self) -> None:
        if self.at is None or self.drive.away:
            return
        self.count += 1
        if self.count >= self.at:
            self.drive.go()


@contextmanager
def leaving(monkeypatch: pytest.MonkeyPatch, folder: Path, *, unmounted: bool) -> Iterator[Leaves]:
    made = Leaves(monkeypatch, Drive(monkeypatch, folder, unmounted=unmounted))
    try:
        yield made
    finally:
        made.close()


def every_step(
    steps: Leaves, run: Callable[[], Any], then: Callable[[Exception | None], None]
) -> int:
    """Let the drive go away at each step of ``run`` in turn. ``then``: what has to be true once it
    is back. Returns how many steps there were."""

    at = 0
    while True:
        at += 1
        steps.arm(at)
        said: Exception | None = None
        try:
            run()
        except (FilenameRenameError, OSError, ValueError) as error:
            said = error
        steps.disarm()
        if not steps.drive.away:
            assert said is None
            return at - 1
        assert steps.drive.back() == []
        then(said)


def recover(box: Box) -> None:
    recover_media_transactions(box.service.session_factory)


def arrive(box: Box) -> Path:
    box.library.song("The Alders/Other/02 - Low Tide.mp3", title="Low Tide", track=2)
    return box.arrivals.song(f"{ARRIVED}/one.mp3", title="Harbor", track=1)


@WAYS
@pytest.mark.parametrize("taken", [False, True], ids=["new folder", "name taken"])
def test_the_song_stays_in_the_inbox_when_the_library_goes_away(
    box: Box, monkeypatch: pytest.MonkeyPatch, unmounted: bool, taken: bool
) -> None:
    song = arrive(box)
    beside = box.root.parent / FILED
    if taken:
        box.library.song("The Alders/Coastlines/01 - Harbor.mp3", title="Harbor", track=1)
    before = box.files()
    plans = []
    words = set()

    def file() -> None:
        plan = box.move.preview(
            (song,),
            destination=box.root,
            grant=box.grant,
            beside=beside if taken else None,
        ).plan
        plans.append(plan.plan_id)
        box.move.execute(plan, confirmation_id=plan.plan_id, grant=box.grant)

    def then(said: Exception | None) -> None:
        recover(box)
        if said is not None and song.exists():
            words.add(str(said))
        receipt = box.move.settle(plans[-1])
        assert receipt is not False
        if receipt is not None:
            box.move.undo(receipt.operation_id)
        assert box.files() == before

    with leaving(monkeypatch, box.root, unmounted=unmounted) as steps:
        assert every_step(steps, file, then) > 10
    assert AWAY in words
    assert not song.exists()


@WAYS
@pytest.mark.parametrize("place", ["library", "Inbox"])
def test_undo_stops_when_the_library_or_the_inbox_goes_away(
    box: Box, monkeypatch: pytest.MonkeyPatch, unmounted: bool, place: str
) -> None:
    song = arrive(box)
    before = box.files()
    moved = [box.file([song])]
    filed = box.files()
    words = set()

    def undo() -> None:
        box.move.undo(moved[-1].operation_id)

    def then(said: Exception | None) -> None:
        recover(box)
        if said is not None and not song.exists():
            words.add(str(said))
        if song.exists():
            assert box.files() == before
            moved.append(box.file([song]))
        assert box.files() == filed

    folder = box.root if place == "library" else box.inbox
    with leaving(monkeypatch, folder, unmounted=unmounted) as steps:
        assert every_step(steps, undo, then) > 10
    assert AWAY in words
    assert box.files() == before


@WAYS
def test_an_ordinary_rename_stops_when_the_library_goes_away(
    box: Box, monkeypatch: pytest.MonkeyPatch, unmounted: bool
) -> None:
    songs = [
        box.library.song(f"Unsorted/{number}.mp3", title=f"Song {number}", track=number)
        for number in (1, 2)
    ]
    before = box.files()
    done: list[dict[str, Any]] = []
    words = set()

    def rename() -> None:
        done.append(box.library.rename(songs))

    def then(said: Exception | None) -> None:
        recover(box)
        if said is not None:
            words.add(str(said))
        there = {song.exists() for song in songs}
        assert len(there) == 1
        if there == {False}:
            with box.service.session_factory() as session:
                operation = session.scalars(
                    select(FilenameRenameEventModel.operation_id)
                    .where(FilenameRenameEventModel.transaction_kind == "filename_apply")
                    .order_by(FilenameRenameEventModel.sequence.desc())
                ).first()
            box.service.undo_filename_rename(str(operation))
        assert box.files() == before

    with leaving(monkeypatch, box.root, unmounted=unmounted) as steps:
        assert every_step(steps, rename, then) > 10
    assert any(AWAY in said for said in words)


@WAYS
def test_a_move_that_was_cut_off_waits_until_the_library_is_back(
    box: Box, monkeypatch: pytest.MonkeyPatch, unmounted: bool
) -> None:
    """The program ended in the middle, and the drive is away at the next start."""

    song = arrive(box)
    before = box.files()
    drive = Drive(monkeypatch, box.root, unmounted=unmounted)
    with stopping(monkeypatch) as steps:
        at = 0
        while True:
            at += 1
            plan = box.preview([song]).plan
            steps.arm(at)
            try:
                box.move.execute(plan, confirmation_id=plan.plan_id, grant=box.grant)
                ended = True
            except Crash:
                ended = False
            steps.disarm()
            if ended:
                break
            drive.go()
            recover(box)
            assert drive.back() == []
            recover(box)
            receipt = box.move.settle(plan.plan_id)
            assert receipt is not False, at
            if receipt is not None:
                box.move.undo(receipt.operation_id)
            assert box.files() == before, at
    assert at > 10


@WAYS
def test_nothing_begins_while_the_library_is_away(
    box: Box, monkeypatch: pytest.MonkeyPatch, unmounted: bool
) -> None:
    song = arrive(box)
    new = box.library.song("Unsorted/3.mp3", title="Ferry", track=3)
    moved = box.file([song])
    filed = box.files()
    later = box.arrivals.song(f"{ARRIVED}/two.mp3", title="Ferry Lights", track=4)
    plan = box.preview([later]).plan
    change = box.service.preview_filename_rename([new])
    drive = Drive(monkeypatch, box.root, unmounted=unmounted)
    drive.go()
    drive.away = False  # the numbers are those of now: this run never saw the drive

    with pytest.raises(FilenameRenameError) as said:
        box.move.execute(plan, confirmation_id=plan.plan_id, grant=box.grant)
    # The Inbox has a sentence of its own for a folder that is missing.
    assert unmounted is (str(said.value) == AWAY)
    for undo in (box.move.undo, box.move.require_undo):
        with pytest.raises(FilenameRenameError, match=AWAY):
            undo(moved.operation_id)
    for call in (
        lambda: box.service.preview_filename_rename([new]),
        lambda: box.service.execute_filename_rename(
            [new], confirmation_id=change["confirmation_id"]
        ),
    ):
        with pytest.raises(FilenameRenameError, match=AWAY):
            call()

    assert later.exists()
    assert drive.back() == []
    later.unlink()
    assert box.files() == filed


def test_a_new_library_folder_without_songs_takes_the_first_one(box: Box) -> None:
    song = box.arrivals.song(f"{ARRIVED}/one.mp3", title="Harbor", track=1)
    assert not any(box.root.iterdir())

    box.file([song])

    assert box.names() == {FILED}


def test_a_library_folder_is_empty_on_purpose_after_its_songs_were_found_gone(box: Box) -> None:
    old = box.library.song("The Alders/Other/02 - Low Tide.mp3", title="Low Tide", track=2)
    factory = box.service.session_factory
    shutil.rmtree(old.parent.parent)
    with pytest.raises(FolderAwayError):
        MoveFolders.now(factory, [box.root / "The Alders"])

    box.service.scan(roots=[box.root])
    if os.name == "posix":  # an empty folder is no answer there, for a scan either
        with pytest.raises(FolderAwayError):
            MoveFolders.now(factory, [box.root / "The Alders"])
    else:
        MoveFolders.now(factory, [box.root / "The Alders"]).make(box.root / "The Alders")
        assert (box.root / "The Alders").is_dir()


def test_folders_are_made_only_below_the_nearest_saved_one(box: Box, tmp_path: Path) -> None:
    inner = box.root / "Classical"
    inner.mkdir()
    box.service.add_root(inner)
    factory = box.service.session_factory
    place = inner / "Ann Example" / "Sonatas"
    folders = MoveFolders.now(factory, [place, box.root / "The Alders"])

    assert folders.make(place) == [place, place.parent]
    assert folders.make(place) == []
    shutil.rmtree(inner)
    with pytest.raises(FolderAwayError) as said:
        folders.make(place)
    assert (str(said.value), said.value.filename) == (AWAY, str(inner))
    assert folders.make(box.root / "The Alders") == [box.root / "The Alders"]
    with pytest.raises(FolderAwayError):
        MoveFolders.now(factory, [place])

    # A place the person chose has no saved folder: the deepest one that is there counts.
    chosen = tmp_path / "Chosen"
    chosen.mkdir()
    elsewhere = MoveFolders.now(factory, [chosen / "One" / "Two"])
    chosen.rmdir()
    with pytest.raises(FolderAwayError):
        elsewhere.make(chosen / "One" / "Two")
    assert not chosen.exists()


def test_a_folder_that_goes_away_between_two_levels_is_not_made_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "Music"
    root.mkdir()
    folders = MoveFolders([root])
    make = os.mkdir

    def once(path: Path, *rest: Any) -> None:
        make(path, *rest)
        shutil.rmtree(root)

    monkeypatch.setattr(os, "mkdir", once)
    with pytest.raises(FolderAwayError):
        folders.make(root / "The Alders" / "Coastlines")
    assert not root.exists()


def test_a_library_folder_can_be_a_link_or_the_root_of_a_drive(tmp_path: Path) -> None:
    there = tmp_path / "drive"
    there.mkdir()
    link = tmp_path / "Music"
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(there), str(link))
    else:
        link.symlink_to(there, target_is_directory=True)
    folders = MoveFolders([link])

    assert folders.make(link / "The Alders") == [link / "The Alders"]
    assert (there / "The Alders").is_dir()
    top = Path(tmp_path.anchor)
    assert MoveFolders([top]).make(tmp_path / "Other") == [tmp_path / "Other"]
    there.rename(tmp_path / "gone")
    with pytest.raises(FolderAwayError):
        folders.make(link / "The Birches")


def test_a_drive_that_is_mounted_when_it_is_needed_is_mounted_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Linux answers a plain ``stat`` of such a folder with the number of the waiting place."""

    asked = []
    look = os.stat

    def stat(path: Any, *rest: Any, **options: Any) -> os.stat_result:
        asked.append(str(path))
        return look(path, *rest, **options)

    with monkeypatch.context() as patch:
        patch.setattr(os, "stat", stat)
        assert not MoveFolders([tmp_path]).away()
    assert asked == [os.path.join(tmp_path, "")] * 2


@pytest.mark.skipif(sys.platform != "win32", reason="Drive letters are Windows")
def test_a_drive_letter_that_is_gone_is_away() -> None:
    free = next(
        Path(f"{letter}:\\")
        for letter in reversed(string.ascii_uppercase)
        if not Path(f"{letter}:\\").exists()
    )
    for folder in (free, free / "Music"):
        with pytest.raises(FolderAwayError) as said:
            MoveFolders([folder]).make(folder / "The Alders")
        assert is_away(said.value)
