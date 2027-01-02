"""A song from an Inbox folder takes the place of its library copy, or goes itself (0.9.13).

Every title, artist and folder here is invented. "As before" compares every file's bytes and
modification time."""

from __future__ import annotations

import errno
import os
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, PCNT, POPM, TXXX
from sqlalchemy import event, func, select, text
from tests.inbox_fixtures import Box, Crash, inbox_box, stopping, two_drives
from tests.unit.automation.test_v0745_plex_playlist_carry import Mapper
from tests.unit.automation.test_v0798a_duplicate_user_data import UserDataPlex

from beatneat.application import duplicate_recycle, inbox_rules
from beatneat.application.filename_rename import FilenameRenameError, FilenameRenameService
from beatneat.application.inbox_copies import (
    CopyDecision,
    CopyReceipt,
    CopyStaysError,
    InboxCopies,
)
from beatneat.application.inbox_move import InboxMove
from beatneat.application.plex_integration import PlexClient
from beatneat.application.standing_permission import PermissionRefusedError
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.models import (
    DuplicateRecoveryEventModel,
    FilenameRenameEventModel,
    FingerprintModel,
    InventoryRecordModel,
)
from beatneat.db.plex_playlist_carry_repository import PlexPlaylistCarryStore
from beatneat.db.repositories import normalize_path

ARRIVED = "The Alders - Coastlines"
FILED = "The Alders/Coastlines"
PLAYLIST = "Lists/Evening.m3u8"
PARTS = 2


class Copies:
    """A library copy of a song, and the same recording in the Inbox folder."""

    def __init__(self, box: Box) -> None:
        self.box = box
        self.copies = InboxCopies(box.service)

    def pair(self, old: str, new: str = f"{ARRIVED}/one.mp3") -> tuple[Path, Path]:
        """The copy at ``old`` in the library, in a playlist, and the song that arrived."""

        copy = self.box.library.song(old, title="Harbor", track=1, genre="Old tags")
        other = self.box.library.song("The Alders/Other/02 - Low Tide.mp3", title="Low Tide")
        playlist = self.box.root / PLAYLIST
        playlist.parent.mkdir()
        lines = [f"../{self.box.library.below(path)}" for path in (other, copy)]
        playlist.write_bytes("\n".join(["#EXTM3U", *lines, ""]).encode())
        song = self.box.arrivals.song(new, title="Harbor", track=1, genre="New tags")
        self.same_sound(copy, song)
        return copy, song

    def same_sound(self, *paths: Path, mark: str = "a") -> None:
        with self.box.service.session_factory.begin() as session:
            model = FingerprintModel(
                algorithm="chromaprint",
                algorithm_version="2",
                duration_ms=10_000,
                fingerprint_payload=f"synthetic {mark}",
                fingerprint_digest=mark * 64,
                generated_at=datetime.now(UTC),
            )
            session.add(model)
            session.flush()
            for path in paths:
                record = session.scalars(
                    select(InventoryRecordModel).filter_by(normalized_path=normalize_path(path))
                ).one()
                record.current_fingerprint_id = model.id
                record.fingerprint_state = "ready"

    def replace(self, copy: Path, song: Path, **values: Any) -> CopyReceipt:
        return self.copies.replace(
            CopyDecision("replace", "better", copy),
            song,
            destination=self.box.root,
            grant=values.get("grant") or self.box.grant,
        )

    def leave(self, copy: Path, song: Path) -> CopyReceipt:
        return self.copies.leave(
            CopyDecision("leave", "not_better", copy), song, grant=self.box.grant
        )

    def beside(self, copy: Path, song: Path) -> CopyReceipt:
        return self.copies.beside(
            CopyDecision("both", "your_choice", copy),
            song,
            destination=self.box.root,
            grant=self.box.grant,
        )

    def playlist(self) -> list[str]:
        text = (self.box.root / PLAYLIST).read_text(encoding="utf-8").replace("\\", "/")
        return [line.removeprefix("../") for line in text.splitlines()[1:]]

    def records(self) -> tuple[int, int]:
        """How many moves and removals the journals name."""

        with self.box.service.session_factory() as session:
            moves, removals = (
                session.scalar(select(func.count()).select_from(model))
                for model in (FilenameRenameEventModel, DuplicateRecoveryEventModel)
            )
        return moves or 0, removals or 0

    def in_recovery(self) -> set[bytes]:
        return {path.read_bytes() for path in self.box.backups.rglob("*.mp3")}


@pytest.fixture(params=["one drive", "two drives"])
def shelf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[Copies]:
    with inbox_box(tmp_path, local_removal_destination="managed_recovery") as box:
        box.choose(copies="better")
        if request.param == "two drives":
            two_drives(monkeypatch, box.root, box.inbox, box.backups)
        yield Copies(box)


SAME = f"{FILED}/01 - Harbor.mp3"
OTHER = "Old Folder/harbor.mp3"


def test_a_better_song_takes_the_place_of_a_copy_with_another_name(shelf: Copies) -> None:
    copy, song = shelf.pair(OTHER)
    before, old, new = shelf.box.files(), copy.read_bytes(), song.read_bytes()

    receipt = shelf.replace(copy, song)

    target = shelf.box.root / SAME
    assert (receipt.result, receipt.path, receipt.library_path) == ("replace", target, copy)
    assert target.read_bytes() == new
    assert not copy.exists() and not song.exists()
    assert old in shelf.in_recovery()
    assert shelf.playlist() == ["The Alders/Other/02 - Low Tide.mp3", SAME]

    shelf.copies.undo(receipt)

    assert shelf.box.files() == before
    shelf.copies.undo(receipt)  # what is back stays back
    assert shelf.box.files() == before


def test_a_better_song_takes_the_name_of_the_copy(shelf: Copies) -> None:
    copy, song = shelf.pair(SAME)
    before, old, new = shelf.box.tree(), copy.read_bytes(), song.read_bytes()

    receipt = shelf.replace(copy, song)

    assert (receipt.result, receipt.path) == ("replace", copy)
    assert copy.read_bytes() == new and not song.exists()
    assert old in shelf.in_recovery()
    assert shelf.box.tree()[f"Music/{PLAYLIST}"] == before[f"Music/{PLAYLIST}"]
    assert shelf.box.paths_in_library() == {
        f"Music/{SAME}",
        "Music/The Alders/Other/02 - Low Tide.mp3",
    }

    shelf.copies.undo(receipt)

    assert shelf.box.tree() == before
    shelf.copies.undo(receipt)
    assert shelf.box.tree() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_both_stay_and_the_playlist_keeps_the_old_one(shelf: Copies, place: str) -> None:
    copy, song = shelf.pair(place)
    before, new = shelf.box.tree(), song.read_bytes()

    receipt = shelf.beside(copy, song)

    assert receipt.result == "both" and receipt.path is not None and receipt.removal is None
    assert receipt.path.read_bytes() == new
    named = "01 - Harbor (2).mp3" if place == SAME else "01 - Harbor.mp3"
    assert shelf.box.library.below(receipt.path) == f"{FILED}/{named}"
    after = shelf.box.tree()
    assert after[f"Music/{place}"] == before[f"Music/{place}"]
    assert after[f"Music/{PLAYLIST}"] == before[f"Music/{PLAYLIST}"]

    shelf.copies.undo(receipt)

    assert shelf.box.tree() == before


def test_a_song_that_is_not_better_goes_to_the_recovery_folder(shelf: Copies) -> None:
    copy, song = shelf.pair(SAME)
    mine = shelf.box.root / "Lists" / "mine.m3u8"
    mine.write_bytes(f"#EXTM3U\n{song}\n".encode())
    before, new = shelf.box.files(), song.read_bytes()

    receipt = shelf.leave(copy, song)

    assert (receipt.result, receipt.path, receipt.library_path) == ("leave", None, copy)
    assert not song.exists() and not song.parent.exists() and shelf.box.inbox.is_dir()
    assert shelf.in_recovery() == {new}
    assert shelf.box.files()[f"Music/{SAME}"] == before[f"Music/{SAME}"]
    assert Path(mine.read_text(encoding="utf-8").splitlines()[1]) == copy

    shelf.copies.undo(receipt)

    assert shelf.box.files() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
@pytest.mark.parametrize("way", ["replace", "leave"])
@pytest.mark.parametrize("when", ["before", "in the record"])
def test_without_the_permission_no_copy_goes(
    shelf: Copies, monkeypatch: pytest.MonkeyPatch, place: str, way: str, when: str
) -> None:
    copy, song = shelf.pair(place)
    before, grant, holds = shelf.box.tree(), shelf.box.grant, inbox_rules.holds
    act = getattr(shelf.copies, way)
    decided = CopyDecision(way, "better", copy)  # type: ignore[arg-type]
    more = {"destination": shelf.box.root} if way == "replace" else {}
    asked: list[bool] = []
    # The move of a song with another name asks before the removal does.
    last = 3 if way == "replace" and place == OTHER else 2

    def ask(grant: Any, session: Any) -> bool:
        # Only the question in the transaction that records the removal is answered with no.
        asked.append(when != "in the record" or len(asked) + 1 < last)
        return holds(grant, session) if asked[-1] else False

    if when == "before":
        shelf.box.rules.withdraw_permission(shelf.box.inbox)
    monkeypatch.setattr(inbox_rules, "holds", ask)
    with pytest.raises(PermissionRefusedError):
        act(decided, song, grant=grant, **more)
    assert len(asked) >= (1 if when == "before" else last)
    assert shelf.box.tree() == before
    if when == "before":
        assert shelf.records() == (0, 0)


def test_a_library_copy_that_changed_since_stays(shelf: Copies) -> None:
    copy, song = shelf.pair(SAME)
    copy.write_bytes(copy.read_bytes() + b"more")
    before = shelf.box.tree()
    for act in (shelf.replace, shelf.leave, shelf.beside):
        receipt = act(copy, song)
        assert (receipt.result, receipt.path, receipt.reason) == ("ask", song, "copy_changed")
        assert receipt.message
    assert shelf.box.tree() == before
    assert shelf.records() == (0, 0)


# What comes in between -------------------------------------------------------------------------


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_a_name_another_song_takes_in_between_holds_the_song(shelf: Copies, place: str) -> None:
    copy, song = shelf.pair(place)
    if place == OTHER:
        (shelf.box.root / SAME).parent.mkdir(parents=True)
        (shelf.box.root / SAME).write_bytes(b"another song")
        before = shelf.box.files()
        receipt = shelf.replace(copy, song)
        assert (receipt.result, receipt.move, receipt.removal) == ("ask", None, None)
        assert receipt.message
        assert shelf.box.files() == before
        assert shelf.records() == (0, 0)
        return
    real, old = shelf.copies._move.preview, copy.read_bytes()

    def late(*args: Any, **named: Any) -> Any:
        if not copy.exists():  # the copy has gone, and the song hasn't come yet
            copy.write_bytes(b"another song")
        return real(*args, **named)

    shelf.copies._move.preview = late  # type: ignore[method-assign]
    receipt = shelf.replace(copy, song)

    assert receipt.result == "ask" and receipt.removal is not None and receipt.message
    assert song.exists() and copy.read_bytes() == b"another song"
    assert old in shelf.in_recovery()
    shelf.copies.recover()
    assert song.exists() and copy.read_bytes() == b"another song"
    copy.unlink()  # the person makes room
    shelf.copies.undo(receipt)
    assert copy.read_bytes() == old and song.exists()


@pytest.mark.parametrize("place", [SAME, OTHER])
@pytest.mark.parametrize("way", ["replace", "leave"])
def test_a_song_that_changes_in_between_stays(
    shelf: Copies, monkeypatch: pytest.MonkeyPatch, place: str, way: str
) -> None:
    copy, song = shelf.pair(place)
    before = shelf.box.files()
    name = "_plan_removal"
    real = getattr(shelf.copies, name)

    def late(*args: Any, **named: Any) -> Any:
        found = real(*args, **named)
        if not song.read_bytes().endswith(b"more"):
            song.write_bytes(song.read_bytes() + b"more")
        return found

    monkeypatch.setattr(shelf.copies, name, late)
    receipt = getattr(shelf, way)(copy, song)

    assert receipt.result == "ask" and receipt.path == song and receipt.message
    after = shelf.box.files()
    changed = f"Inbox/{ARRIVED}/one.mp3"
    assert after.pop(changed)[0] == before.pop(changed)[0] + b"more"
    assert after == before


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_a_copy_that_can_not_go_puts_the_song_back(
    shelf: Copies, monkeypatch: pytest.MonkeyPatch, place: str
) -> None:
    copy, song = shelf.pair(place)
    before = shelf.box.files()
    remove = duplicate_recycle._remove_beside_copy

    def refused(source: Path, *args: Any, **rest: Any) -> None:
        if source == copy:
            raise PermissionError("The file is open in another program.")
        remove(source, *args, **rest)

    monkeypatch.setattr(duplicate_recycle, "_remove_beside_copy", refused)
    receipt = shelf.replace(copy, song)

    assert (receipt.result, receipt.reason) == ("ask", "cannot_go_along")
    assert receipt.message == "The file is open in another program."
    assert shelf.box.files() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
@pytest.mark.parametrize("way", ["replace", "beside"])
def test_a_full_drive_leaves_both_where_they_were(
    shelf: Copies, monkeypatch: pytest.MonkeyPatch, place: str, way: str
) -> None:
    copy, song = shelf.pair(place)
    before = shelf.box.files()

    def full(*_args: Any, **_rest: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(FilenameRenameService, "_move_member", full)
        receipt = getattr(shelf, way)(copy, song)
    assert (receipt.result, receipt.path, receipt.move) == ("ask", song, None)
    assert receipt.message and receipt.removal is None
    assert shelf.box.files() == before
    assert shelf.copies.recover() == ()
    assert shelf.box.files() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_a_move_that_waits_for_the_next_start_is_finished_there(
    shelf: Copies, monkeypatch: pytest.MonkeyPatch, place: str
) -> None:
    """The move can't end, and it can't be taken back now. Nothing else is touched then."""

    copy, song = shelf.pair(place)
    before, new = shelf.box.files(), song.read_bytes()

    def cut(*_args: Any, **_rest: Any) -> None:
        raise FilenameRenameError("No answer.", code="filename_rename_recovery_required")

    with monkeypatch.context() as patch:
        patch.setattr(FilenameRenameService, "_move_member", cut)
        with pytest.raises(FilenameRenameError):
            shelf.replace(copy, song)
    assert song.read_bytes() == new

    recover_media_transactions(shelf.box.service.session_factory)
    done = shelf.copies.recover()
    if place == SAME:  # the copy had gone already
        assert [receipt.result for receipt in done] == ["replace"]
        assert copy.read_bytes() == new and not song.exists()
        shelf.copies.undo(done[0])
    assert shelf.box.files() == before


def test_a_song_a_person_has_to_look_for_gets_no_answer_at_the_start(
    shelf: Copies, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The move can't end, and the song is not in its old place. Recovery asks the person."""

    copy, song = shelf.pair(SAME)

    def cut(*_args: Any, **_rest: Any) -> None:
        raise FilenameRenameError("No answer.", code="filename_rename_recovery_required")

    with monkeypatch.context() as patch:
        patch.setattr(FilenameRenameService, "_move_member", cut)
        with pytest.raises(FilenameRenameError):
            shelf.replace(copy, song)
    song.unlink()
    before = shelf.box.tree()

    recover_media_transactions(shelf.box.service.session_factory)

    assert shelf.copies.recover() == ()
    assert shelf.box.tree() == before


def test_a_song_whose_old_place_is_taken_stays_filed(
    shelf: Copies, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The copy can't go, and the song can't go back either: both are in the library."""

    copy, song = shelf.pair(OTHER)
    old, new, before = copy.read_bytes(), song.read_bytes(), shelf.box.files()

    def refused(*_args: Any, **_rest: Any) -> None:
        song.parent.mkdir(parents=True, exist_ok=True)
        song.write_bytes(b"the next one")
        raise PermissionError("The file is open in another program.")

    with monkeypatch.context() as patch:
        patch.setattr(duplicate_recycle, "_remove_beside_copy", refused)
        receipt = shelf.replace(copy, song)

    filed = shelf.box.root / SAME
    assert (receipt.result, receipt.path, receipt.removal) == ("ask", filed, None)
    assert (copy.read_bytes(), filed.read_bytes()) == (old, new)
    assert song.read_bytes() == b"the next one"
    song.unlink()
    shelf.copies.undo(receipt)
    assert shelf.box.files() == before


def test_a_long_path_is_no_obstacle(shelf: Copies) -> None:
    deep = "/".join(["A Folder With A Rather Long Name For One Song"] * 6)
    copy, song = shelf.pair(f"{deep}/harbor.mp3")
    assert len(str(copy)) > 260
    before, new = shelf.box.files(), song.read_bytes()
    receipt = shelf.replace(copy, song)
    assert receipt.result == "replace" and receipt.path is not None, receipt.message
    assert receipt.path.read_bytes() == new and not copy.exists()
    shelf.copies.undo(receipt)
    assert shelf.box.files() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_a_copy_that_is_read_only_is_never_half_gone(shelf: Copies, place: str) -> None:
    copy, song = shelf.pair(place)
    copy.chmod(0o444)
    before = shelf.box.files()
    try:
        receipt = shelf.replace(copy, song)
        if sys.platform == "win32":  # there a read-only file can't be taken away
            assert receipt.result == "ask" and receipt.message
        else:
            assert receipt.result == "replace"
            shelf.copies.undo(receipt)
        assert shelf.box.files() == before
    finally:
        copy.chmod(0o644)


@pytest.mark.parametrize("place", [SAME, OTHER])
@pytest.mark.parametrize("why", ["recycle_bin", "recovery_full"])
def test_without_undo_or_room_nothing_is_written(shelf: Copies, place: str, why: str) -> None:
    copy, song = shelf.pair(place)
    shelf.box.service.update_settings(
        {"local_removal_destination": "windows_recycle_bin"}
        if why == "recycle_bin"
        else {"recovery_limit_mode": "disk_space", "recovery_max_bytes": 1}
    )
    before = shelf.box.tree()
    for act in (shelf.replace, shelf.leave):
        receipt = act(copy, song)
        assert (receipt.result, receipt.reason) == ("ask", why) and receipt.message
    assert shelf.box.tree() == before
    assert shelf.records() == (0, 0)


def test_the_name_has_no_number_when_the_copy_goes(shelf: Copies) -> None:
    """The setting that numbers a taken name is for another song with the same name."""

    copy, song = shelf.pair(SAME)
    shelf.box.service.update_settings({"tranche_filename_collisions": "number"})
    new = song.read_bytes()
    assert shelf.replace(copy, song).path == copy
    assert copy.read_bytes() == new


@pytest.mark.skipif(sys.platform != "win32", reason="Two names that differ in case are one here")
@pytest.mark.parametrize("place", ["The Alders/Coastlines/01 - HARBOR.mp3", "The ALDERS/{}"])
def test_a_song_keeps_the_letters_of_the_name_it_gets(shelf: Copies, place: str) -> None:
    """Plex on a NAS, and a playlist file there, know "HARBOR" and "Harbor" as two songs."""

    copy, song = shelf.pair(place.format("Coastlines/01 - Harbor.mp3"))
    before, new = shelf.box.files(), song.read_bytes()
    library = {name for name in shelf.box.names() if name.startswith("Music/")}
    receipt = shelf.replace(copy, song)
    assert receipt.result == "replace" and str(receipt.path) == str(copy)
    assert copy.read_bytes() == new
    assert {name for name in shelf.box.names() if name.startswith("Music/")} == library
    shelf.copies.undo(receipt)
    assert shelf.box.files() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_an_undo_that_failed_once_can_be_done_again(
    shelf: Copies, monkeypatch: pytest.MonkeyPatch, place: str
) -> None:
    """The drive was full then, and has room now. A refusal from before is no answer for ever."""

    copy, song = shelf.pair(place)
    before = shelf.box.files()
    receipt = shelf.replace(copy, song)
    with monkeypatch.context() as patch:

        def full(*_args: Any, **_options: Any) -> Any:
            raise OSError(errno.ENOSPC, "No space left on device")

        patch.setattr(duplicate_recycle, "_copy_verified", full)
        for _ in range(2):
            with pytest.raises(CopyStaysError):
                shelf.copies.undo(receipt)
    shelf.copies.undo(receipt)
    assert shelf.box.files() == before


def rated(path: Path, *frames: Any) -> None:
    """What a player wrote into the file."""

    tags = ID3(path)
    for frame in frames:
        tags.add(frame)
    tags.save(path)


STARS = POPM(email="Windows Media Player 9 Series", rating=255, count=7)


@pytest.mark.parametrize(
    "frames",
    [(STARS,), (PCNT(count=7),), (TXXX(encoding=3, desc="FMPS_Rating", text=["0.8"]),)],
    ids=["stars", "plays", "another player"],
)
@pytest.mark.parametrize("place", [SAME, OTHER])
def test_no_star_goes_away_with_the_old_file(
    shelf: Copies, place: str, frames: tuple[Any, ...]
) -> None:
    copy, song = shelf.pair(place)
    rated(copy, *frames)
    shelf.box.service.scan(selected_files=[copy])
    shelf.same_sound(copy, song, mark="b")
    before = shelf.box.files()

    receipt = shelf.replace(copy, song)

    assert (receipt.result, receipt.path) == ("ask", song)
    reason = "old_stars" if place == SAME else "cannot_go_along"
    assert (receipt.reason, receipt.removal, receipt.move) == (reason, None, None)
    assert shelf.box.files() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_an_earlier_undo_keeps_no_later_library_copy_away(shelf: Copies, place: str) -> None:
    """The second time, the song came back and its library copy stayed in the recovery folder."""

    copy, song = shelf.pair(place)
    before = shelf.box.files()
    for _ in range(2):
        receipt = shelf.replace(copy, song)
        assert receipt.result == "replace" and receipt.move and receipt.removal
        found = shelf.copies.receipt(receipt.move)
        assert found is not None and found.removal == receipt.removal
        shelf.box.service.undo_filename_rename(receipt.move)
        assert shelf.box.files() == before


@pytest.mark.parametrize("reason", ["not_better", "your_choice"])
def test_stars_of_a_new_song_go_only_when_a_person_says_so(shelf: Copies, reason: Any) -> None:
    """Somebody who puts an old collection into the Inbox folder may have rated songs there."""

    copy, song = shelf.pair(OTHER)
    rated(song, STARS)
    shelf.box.service.scan(selected_files=[song])
    shelf.same_sound(copy, song, mark="b")
    before = shelf.box.files()
    receipt = shelf.copies.leave(CopyDecision("leave", reason, copy), song, grant=shelf.box.grant)
    if reason == "your_choice":
        assert receipt.result == "leave" and not song.exists()
        shelf.copies.undo(receipt)
    else:
        assert (receipt.result, receipt.reason) == ("ask", "new_stars")
    assert shelf.box.files() == before


@pytest.mark.parametrize(
    ("settings", "own"),
    [
        ({}, (STARS,)),  # the new file has the same stars, and as many plays
        ({"duplicate_copies_carry_user_data": "off"}, ()),
        ({"duplicate_copies_carry_user_data": "carry_best_effort"}, ()),
        ({"duplicate_copies_user_data_file_frames": "off"}, ()),
    ],
    ids=["has them", "none wanted", "as well as it can", "not from files"],
)
def test_stars_that_are_there_or_not_wanted_keep_no_song_waiting(
    shelf: Copies, settings: dict[str, str], own: tuple[Any, ...]
) -> None:
    shelf.box.service.update_settings(
        {"duplicate_copies_user_data_play_counts": "highest", **settings}
    )
    copy, song = shelf.pair(SAME)
    rated(copy, STARS)
    if own:
        rated(song, *own)
    shelf.box.service.scan(selected_files=[copy, song])
    shelf.same_sound(copy, song, mark="b")
    before, new = shelf.box.files(), song.read_bytes()

    receipt = shelf.replace(copy, song)

    assert receipt.result == "replace" and copy.read_bytes() == new
    shelf.copies.undo(receipt)
    assert shelf.box.files() == before


def test_a_rating_of_nothing_keeps_no_song_waiting(shelf: Copies) -> None:
    """Windows writes such a frame into songs that nobody gave stars."""

    copy, song = shelf.pair(SAME)
    rated(copy, POPM(email="Windows Media Player 9 Series", rating=0, count=0))
    shelf.box.service.scan(selected_files=[copy])
    shelf.same_sound(copy, song, mark="b")
    assert shelf.replace(copy, song).result == "replace"


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_the_files_of_the_album_go_with_the_song(shelf: Copies, place: str) -> None:
    copy, song = shelf.pair(place)
    for name in ("cover.jpg", "rip.log", "one.lrc"):
        shelf.box.put(f"{ARRIVED}/{name}")
    before = shelf.box.files()

    receipt = shelf.replace(copy, song)

    assert {f"Music/{FILED}/{name}" for name in ("cover.jpg", "rip.log", "01 - Harbor.lrc")} < (
        shelf.box.names()
    )
    assert not song.parent.exists()
    shelf.copies.undo(receipt)
    assert shelf.box.files() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_plex_keeps_the_stars_the_plays_and_the_place(
    shelf: Copies, monkeypatch: pytest.MonkeyPatch, place: str
) -> None:
    monkeypatch.setattr("beatneat.automation.service.is_network_path", lambda _path: True)
    copy, song = shelf.pair(place)
    root, own, plex = shelf.box.root, shelf.box.service, UserDataPlex()
    own.update_settings(
        {
            "plex_enabled": True,
            "plex_library_key": "1",
            "plex_windows_root": str(root),
            "plex_server_root": "/music",
        }
    )
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    monkeypatch.setattr(
        own, "_configured_plex", lambda **_named: (own._settings(), client, Mapper(root))
    )
    plex.add_track("1", Mapper(root).to_plex(copy))
    plex.set_user("1", userRating=8.0, viewCount=3)
    plex.add_playlist("900", "Road Trip", ["1"])
    before = shelf.box.files()

    receipt = shelf.replace(copy, song)
    if place == OTHER:
        # Plex doesn't know the new song, so its stars and plays have nowhere to go.
        assert (receipt.result, receipt.reason) == ("ask", "cannot_go_along")
        assert "not in Plex" in receipt.message
        assert shelf.box.files() == before and plex.writes() == []

        def filed(path: Path) -> None:
            plex.add_track("2", Mapper(root).to_plex(path))

        shelf.copies = InboxCopies(own, filed=filed)
        receipt = shelf.replace(copy, song)

    assert receipt.result == "replace"
    now = "2" if place == OTHER else "1"
    assert (plex.user[now]["userRating"], plex.user[now]["viewCount"]) == (8.0, 3)
    places = list(plex.playlists["900"]["entries"])
    assert [key for _entry, key in places] == [now]
    assert place == OTHER or plex.writes() == []
    if place == OTHER:
        shelf.copies.undo(receipt)
    else:  # the name stays with the library, so nothing of it follows the song to its Inbox folder
        assert receipt.move is not None
        done = own.undo_filename_rename(receipt.move)
        assert "playlist_carry" not in done and plex.playlists["900"]["entries"] == places
        assert PlexPlaylistCarryStore(own.session_factory).open_carries() == ()
        assert (plex.user["1"]["userRating"], plex.user["1"]["viewCount"]) == (8.0, 3)
        with own.session_factory() as session:
            assert session.scalars(text("SELECT * FROM rename_user_data_events")).all() == []
    assert shelf.box.files() == before


# After a stop ------------------------------------------------------------------------------------


def _stop_after_the_first_write(shelf: Copies, copy: Path, song: Path) -> None:
    """The move is done and the copy hasn't gone, or the other way round."""

    real = InboxCopies._after_move, InboxCopies._take_name

    def stop(*_args: Any) -> Any:
        raise Crash

    InboxCopies._after_move = InboxCopies._take_name = stop  # type: ignore[method-assign,assignment]
    try:
        with pytest.raises(Crash):
            shelf.replace(copy, song)
    finally:
        InboxCopies._after_move, InboxCopies._take_name = real  # type: ignore[method-assign]


@pytest.mark.parametrize("place", [SAME, OTHER])
@pytest.mark.parametrize("now", ["allowed", "withdrawn", "asks for copies"])
def test_the_next_start_finishes_only_what_is_still_allowed(
    shelf: Copies, place: str, now: str
) -> None:
    copy, song = shelf.pair(place)
    before, new = shelf.box.files(), song.read_bytes()
    _stop_after_the_first_write(shelf, copy, song)
    assert shelf.box.files() != before
    if now == "withdrawn":
        shelf.box.rules.withdraw_permission(shelf.box.inbox)
    elif now == "asks for copies":
        shelf.box.choose(copies="ask")

    recover_media_transactions(shelf.box.service.session_factory)
    (receipt,) = shelf.copies.recover()

    if now == "allowed":
        assert receipt.result == "replace"
        assert (shelf.box.root / SAME).read_bytes() == new and not song.exists()
        shelf.copies.undo(receipt)
    else:
        assert (receipt.result, receipt.path) == ("ask", song)
    assert shelf.box.files() == before
    assert shelf.copies.recover() == ()
    assert shelf.box.files() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_the_next_start_leaves_what_a_person_did_later(shelf: Copies, place: str) -> None:
    copy, song = shelf.pair(place)
    old, new, times = copy.read_bytes(), song.read_bytes(), song.stat()
    receipt = shelf.replace(copy, song)
    assert shelf.copies.recover() == ()
    assert receipt.path is not None and receipt.removal is not None
    # The person moves the song away and brings the old copy back.
    if place == SAME:
        shelf.box.service.update_settings({"naming_template": "Elsewhere/{title}.mp3"})
        shelf.box.library.rename([receipt.path])
        assert not copy.exists()
        copy.parent.mkdir(parents=True, exist_ok=True)
    plan = shelf.box.service.preview_recovery_restore(operation_ids=[receipt.removal])
    shelf.box.service.execute_recovery_restore(
        operation_ids=[receipt.removal], confirmation_id=str(plan["confirmation_id"])
    )
    assert copy.read_bytes() == old
    # The very same file arrives again.
    song.parent.mkdir(exist_ok=True)
    song.write_bytes(new)
    os.utime(song, ns=(times.st_atime_ns, times.st_mtime_ns))
    shelf.box.service.scan(selected_files=[song])
    before = shelf.box.tree()

    assert shelf.copies.recover() == ()

    copy.unlink()
    assert shelf.copies.recover() == ()
    del before[f"Music/{place}"]
    assert shelf.box.tree() == before


# Activity shows the two writes as an ordinary Rename and a removal --------------------------------


def _later(shelf: Copies) -> tuple[CopyReceipt, ...]:
    recover_media_transactions(shelf.box.service.session_factory)
    return shelf.copies.recover()


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_the_undo_in_activity_brings_the_library_copy_back_too(shelf: Copies, place: str) -> None:
    copy, song = shelf.pair(place)
    before = shelf.box.files()
    receipt = shelf.replace(copy, song)

    shelf.box.service.undo_filename_rename(receipt.move)

    assert shelf.box.files() == before
    assert _later(shelf) == ()
    assert shelf.box.files() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_a_start_ends_an_undo_that_stopped_after_the_song(shelf: Copies, place: str) -> None:
    copy, song = shelf.pair(place)
    before = shelf.box.files()
    receipt = shelf.replace(copy, song)

    shelf.box.move.undo(receipt.move)  # the program ends before the library copy is back
    assert song.exists() and not copy.exists()
    (back,) = _later(shelf)

    assert (back.result, back.path, back.library_path) == ("ask", song, copy)
    assert shelf.box.files() == before
    assert _later(shelf) == ()
    assert shelf.box.files() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_a_song_that_has_the_place_of_the_copy_now_keeps_it(shelf: Copies, place: str) -> None:
    copy, song = shelf.pair(place)
    old = copy.read_bytes()
    receipt = shelf.replace(copy, song)
    shelf.box.move.undo(receipt.move)  # the program ends before the library copy is back
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(b"another song")
    before = shelf.box.tree()

    _later(shelf)

    assert shelf.box.tree() == before and copy.read_bytes() == b"another song"
    assert old in shelf.in_recovery()
    copy.unlink()
    _later(shelf)
    assert copy.read_bytes() == old


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_a_copy_the_person_removed_after_an_undo_stays_away(shelf: Copies, place: str) -> None:
    """The first Undo brought it back. That it goes again is a decision of its own."""

    copy, song = shelf.pair(place)
    receipt = shelf.replace(copy, song)
    shelf.box.service.undo_filename_rename(receipt.move)
    _later(shelf)
    service = shelf.box.service
    plan = service.preview_library_delete([copy])
    service.execute_library_delete([copy], confirmation_id=str(plan["confirmation_id"]))
    assert not copy.exists()
    before = shelf.box.tree()

    assert _later(shelf) == ()
    assert shelf.box.tree() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_a_song_that_was_filed_once_more_stays_the_only_one(shelf: Copies, place: str) -> None:
    copy, song = shelf.pair(place)
    receipt = shelf.replace(copy, song)
    shelf.box.service.undo_filename_rename(receipt.move)
    shelf.box.service.update_settings({"naming_template": "Elsewhere/{title}.mp3"})
    shelf.box.file([song])
    before = shelf.box.tree()

    assert _later(shelf) == ()
    assert shelf.box.tree() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_an_undo_after_many_weeks_brings_the_copy_back(shelf: Copies, place: str) -> None:
    copy, song = shelf.pair(place)
    before = shelf.box.files()
    receipt = shelf.replace(copy, song)
    _weeks_ago(shelf)
    shelf.box.service.undo_filename_rename(receipt.move)

    _later(shelf)

    assert shelf.box.files() == before


def _weeks_ago(shelf: Copies) -> None:
    """Everything the two journals have so far happened 40 days earlier."""

    with shelf.box.service.session_factory.begin() as session:
        for table in ("filename_rename_events", "duplicate_recovery_events"):
            names = session.scalars(
                text("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name=:table"),
                {"table": table},
            ).all()
            made = [
                session.scalar(text("SELECT sql FROM sqlite_master WHERE name=:name"), {"name": n})
                for n in names
            ]
            for name in names:
                session.execute(text(f"DROP TRIGGER {name}"))
            session.execute(
                text(
                    f"UPDATE {table} SET occurred_at="
                    "strftime('%Y-%m-%d %H:%M:%f000', occurred_at, '-40 days')"
                )
            )
            for sql in made:
                session.connection().exec_driver_sql(str(sql))


@pytest.mark.parametrize("place", [SAME, OTHER])
@pytest.mark.parametrize("state", ["finished", "undone", "left"])
def test_a_finished_one_is_left_out_before_a_file_is_looked_at(
    shelf: Copies, monkeypatch: pytest.MonkeyPatch, place: str, state: str
) -> None:
    """A start with thousands of finished ones has to be quick."""

    copy, song = shelf.pair(place)
    receipt = shelf.leave(copy, song) if state == "left" else shelf.replace(copy, song)
    if state == "undone":
        shelf.copies.undo(receipt)
    looked: list[str] = []
    places = tuple(str(folder) for folder in (shelf.box.root, shelf.box.inbox))

    def watched(real: Any) -> Any:
        def look(path: Any, *args: Any, **named: Any) -> Any:
            if str(path).startswith(places):
                looked.append(str(path))
            return real(path, *args, **named)

        return look

    def loaded(*_args: Any) -> Any:
        looked.append("a receipt")
        raise AssertionError("A finished move was loaded.")

    with monkeypatch.context() as patch:
        patch.setattr(os, "stat", watched(os.stat))
        patch.setattr(os, "lstat", watched(os.lstat))
        patch.setattr(InboxMove, "receipt", loaded)
        assert shelf.copies.recover() == ()
    assert looked == []


def test_no_question_at_a_start_reads_the_whole_journal_for_each_song(shelf: Copies) -> None:
    """Else 10,000 finished songs take minutes: the time grows with their square."""

    shelf.replace(*shelf.pair(SAME))
    factory, asked = shelf.box.service.session_factory, []
    with factory() as session:
        engine = session.get_bind()

    def note(_c: Any, _cursor: Any, statement: str, values: Any, *_more: Any) -> None:
        if "_events" in statement:
            asked.append((statement, values))

    event.listen(engine, "before_cursor_execute", note)
    try:
        assert shelf.copies.recover() == ()
    finally:
        event.remove(engine, "before_cursor_execute", note)
    assert asked
    with factory() as session:
        for statement, values in asked:
            plan = session.connection().exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", values)
            steps = {step.id: step for step in plan}
            for step in steps.values():
                inside = steps.get(step.parent)
                often = " EXISTS " in step.detail or (
                    inside is not None and inside.detail.startswith("CORRELATED")
                )
                whole = "SCAN" in step.detail or "_type_sequence" in step.detail
                assert not (often and whole), (step.detail, statement)


def test_a_copy_comes_back_when_the_song_for_its_name_is_gone(shelf: Copies) -> None:
    """The program ends before the song has the name. Then the person deletes the song."""

    copy, song = shelf.pair(SAME)
    old = copy.read_bytes()
    _stop_after_the_first_write(shelf, copy, song)
    assert not copy.exists()
    song.unlink()

    (receipt,) = _later(shelf)

    assert receipt.result == "ask" and copy.read_bytes() == old
    assert _later(shelf) == ()


@pytest.mark.parametrize("place", [SAME, OTHER])
def test_a_copy_the_person_removed_after_a_refusal_stays_away(
    shelf: Copies, monkeypatch: pytest.MonkeyPatch, place: str
) -> None:
    """The song went back because its copy could not go. Later the person removes the copy."""

    copy, song = shelf.pair(place)

    def refused(*_args: Any, **_rest: Any) -> None:
        raise PermissionError("The file is open in another program.")

    with monkeypatch.context() as patch:
        patch.setattr(duplicate_recycle, "_remove_beside_copy", refused)
        assert shelf.replace(copy, song).result == "ask"
    service = shelf.box.service
    plan = service.preview_library_delete([copy])
    service.execute_library_delete([copy], confirmation_id=str(plan["confirmation_id"]))
    assert not copy.exists()
    before = shelf.box.tree()

    assert _later(shelf) == ()
    assert shelf.box.tree() == before


@pytest.mark.parametrize("by", ["move", "removal"])
@pytest.mark.parametrize("place", [SAME, OTHER])
def test_a_number_from_activity_is_enough_for_the_undo(shelf: Copies, place: str, by: str) -> None:
    copy, song = shelf.pair(place)
    before = shelf.box.files()
    receipt = shelf.replace(copy, song)
    number = getattr(receipt, by)

    found = shelf.copies.receipt(number)

    if place == OTHER and by == "removal":
        assert found is None  # Duplicates removed it, and that has an Undo of its own
        return
    assert found == receipt
    shelf.copies.undo(found)
    assert shelf.box.files() == before
    again = shelf.copies.receipt(number)
    assert again == receipt
    shelf.copies.undo(again)
    assert shelf.box.files() == before


def test_the_number_of_any_other_write_says_nothing(shelf: Copies) -> None:
    copy, song = shelf.pair(SAME)
    left = shelf.leave(copy, song)
    assert left.removal is not None
    assert shelf.copies.receipt(left.removal) == left
    shelf.copies.undo(left)
    filed = shelf.box.file([shelf.box.arrivals.song(f"{ARRIVED}/two.mp3", title="Ebb", track=2)])
    assert shelf.copies.receipt(filed.operation_id) is None
    service = shelf.box.service
    plan = service.preview_library_delete([copy])
    gone = service.execute_library_delete([copy], confirmation_id=str(plan["confirmation_id"]))
    assert shelf.copies.receipt(gone["completed"][0]["operation_id"]) is None
    assert shelf.copies.receipt("0" * 32) is None


def test_the_number_of_a_removal_without_its_move_brings_the_copy_back(shelf: Copies) -> None:
    copy, song = shelf.pair(SAME)
    before = shelf.box.files()
    _stop_after_the_first_write(shelf, copy, song)
    with shelf.box.service.session_factory() as session:
        removal = session.scalars(select(DuplicateRecoveryEventModel.operation_id)).first()

    receipt = shelf.copies.receipt(str(removal))

    assert receipt is not None and (receipt.result, receipt.move) == ("ask", None)
    shelf.copies.undo(receipt)
    assert shelf.box.files() == before


@pytest.mark.parametrize("place", [SAME, OTHER])
@pytest.mark.parametrize("why", ["no copy", "old place"])
def test_an_undo_that_can_not_end_changes_nothing(shelf: Copies, place: str, why: str) -> None:
    copy, song = shelf.pair(place)
    receipt = shelf.replace(copy, song)
    if why == "no copy":  # the recovery folder was emptied
        for kept in shelf.box.backups.rglob(copy.name):
            kept.chmod(0o666)
            kept.unlink()
    else:
        song.parent.mkdir(exist_ok=True)
        song.write_bytes(b"the next one")
    before, records = shelf.box.tree(), shelf.records()

    with pytest.raises((CopyStaysError, FilenameRenameError)) as refused:
        shelf.copies.undo(receipt)

    assert str(refused.value)
    assert shelf.box.tree() == before and shelf.records() == records


# The program ends at every step --------------------------------------------------------------


def _next_start(shelf: Copies) -> None:
    recover_media_transactions(shelf.box.service.session_factory)
    shelf.copies.recover()
    # A Rename leaves this hidden copy too when it ends right after its last record.
    for copy in shelf.box.root.rglob(".*playlist-prior.*"):
        copy.unlink()


@pytest.mark.parametrize("part", range(PARTS))
@pytest.mark.parametrize("undo", [False, True], ids=["do", "undo"])
@pytest.mark.parametrize("what", ["the same name", "another name", "leave"])
def test_a_stop_at_any_step_ends_as_decided(
    shelf: Copies, monkeypatch: pytest.MonkeyPatch, what: str, undo: bool, part: int
) -> None:
    """At each step a whole copy is there. After the next start both are where they were, or as it
    was decided. An Undo that was cut in two can be done again."""

    copy, song = shelf.pair(OTHER if what == "another name" else SAME)
    contents = copy.read_bytes(), song.read_bytes()
    act = shelf.leave if what == "leave" else shelf.replace
    box = shelf.box
    old = box.files(), box.paths_in_library()
    receipt = act(copy, song)
    new = box.files(), box.paths_in_library()
    if not undo:
        shelf.copies.undo(receipt)
        assert (box.files(), box.paths_in_library()) == old
    ends = set()
    with stopping(monkeypatch) as stops:
        for at in range(part + 1, 5_000, PARTS):
            stops.arm(at)
            try:
                if undo:
                    shelf.copies.undo(receipt)
                else:
                    receipt = act(copy, song)
            except Crash:
                stopped = True
            else:
                stopped = False
            stops.disarm()
            there = {content for content, _time in box.tree().values()}
            assert there.intersection(contents), f"step {at}"
            assert there.union(shelf.in_recovery()).issuperset(contents), f"step {at}"
            _next_start(shelf)
            now = box.files(), box.paths_in_library()
            if undo and now not in (old, new):
                # The library copy is back, and the song is still beside it.
                assert what == "another name" and now[1] == old[1] - _inbox(old[1]) | _new(new[1])
                shelf.copies.undo(receipt)
                now = box.files(), box.paths_in_library()
                assert now == old, f"step {at}"
            if now not in (old, new):
                pytest.fail(f"step {at}: {sorted(now[0])} {sorted(now[1])}")
            ends.add(now == new)
            if not stopped:
                assert (now == old) is undo
                break
            if now == new and not undo:
                shelf.copies.undo(_last(shelf, copy, what))
                assert (box.files(), box.paths_in_library()) == old, f"step {at}"
            elif now == old and undo:
                receipt = act(copy, song)
                assert (box.files(), box.paths_in_library()) == new, f"step {at}"
        else:
            pytest.fail("It never ended.")
    assert at > 15
    assert ends == {True, False}


def _inbox(paths: set[str]) -> set[str]:
    return {path for path in paths if path.startswith("Inbox/")}


def _new(paths: set[str]) -> set[str]:
    return {path for path in paths if path.endswith("01 - Harbor.mp3")}


def _last(shelf: Copies, copy: Path, what: str) -> CopyReceipt:
    """What the journals say of a step that a stop and the next start finished."""

    with shelf.box.service.session_factory() as session:
        move, removal = (
            session.scalars(
                select(model.operation_id)
                .where(model.event_type == kind)
                .order_by(model.sequence.desc())
            ).first()
            for model, kind in (
                (FilenameRenameEventModel, "COMMITTED"),
                (DuplicateRecoveryEventModel, "COMPLETED"),
            )
        )
    if what == "leave":
        return CopyReceipt("leave", None, copy, removal=removal)
    return CopyReceipt("replace", shelf.box.root / SAME, copy, move=move, removal=removal)


def test_replacement_does_not_remove_before_the_library_knows_the_song(shelf: Copies) -> None:
    copy, song = shelf.pair(OTHER)
    before = shelf.box.files()

    def not_listed(path: Path) -> bool:
        assert copy.exists() and path.exists()
        return False

    shelf.copies = InboxCopies(shelf.box.service, filed=not_listed)
    result = shelf.replace(copy, song)
    assert result.result == "ask"
    assert shelf.box.files() == before


def test_run_uses_the_preview_and_can_undo_both_files(shelf: Copies) -> None:
    from beatneat.automation import inbox_run as run

    copy, song = shelf.pair(OTHER)
    before = shelf.box.files()
    grant = shelf.box.grant
    decision = CopyDecision("replace", "better", copy)
    plan = shelf.copies.preview_move(decision, song, destination=shelf.box.root, grant=grant)
    assert plan.members and shelf.box.files() == before
    made = shelf.copies.replace(
        decision, song, destination=shelf.box.root, grant=grant, expected=plan
    )
    assert made.result == "replace" and made.move
    assert run._undo_file(shelf.box.service, {"operation_id": made.move, "copy": "replace"})
    assert shelf.box.files() == before


def test_preview_of_the_exact_pair_cannot_free_a_name_on_its_own(shelf: Copies) -> None:
    copy, song = shelf.pair(SAME)
    before = shelf.box.files()
    grant = shelf.box.grant
    decision = CopyDecision("replace", "better", copy)
    plan = shelf.copies.preview_move(decision, song, destination=shelf.box.root, grant=grant)
    assert [member.target_path for member in plan.members] == [copy]
    with pytest.raises(FilenameRenameError):
        shelf.copies._move.execute(plan, confirmation_id=plan.plan_id, grant=grant)
    assert shelf.records() == (0, 0)
    assert shelf.box.files() == before
    made = shelf.copies.replace(
        decision, song, destination=shelf.box.root, grant=grant, expected=plan
    )
    assert made.result == "replace" and made.move and made.removal
    shelf.copies.undo(made)
    assert shelf.box.files() == before


@pytest.mark.parametrize("change", ["old", "new"])
def test_a_preview_cannot_approve_other_bytes_with_the_same_stamp(
    shelf: Copies, change: str
) -> None:
    import os

    copy, song = shelf.pair(SAME)
    grant = shelf.box.grant
    decision = CopyDecision("replace", "better", copy)
    plan = shelf.copies.preview_move(decision, song, destination=shelf.box.root, grant=grant)
    changed = copy if change == "old" else song
    original, info = changed.read_bytes(), changed.stat()
    changed.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    os.utime(changed, ns=(info.st_atime_ns, info.st_mtime_ns))
    before = shelf.box.files()
    made = shelf.copies.replace(
        decision, song, destination=shelf.box.root, grant=grant, expected=plan
    )
    assert made.result == "ask" and shelf.records() == (0, 0)
    assert shelf.box.files() == before


def test_undo_checks_the_old_bytes_before_giving_up_the_shared_name(shelf: Copies) -> None:
    copy, song = shelf.pair(SAME)
    previous = copy.read_bytes()
    receipt = shelf.replace(copy, song)
    assert receipt.result == "replace"
    (kept,) = [path for path in shelf.box.backups.rglob("*.mp3") if path.read_bytes() == previous]
    kept.chmod(0o666)
    kept.write_bytes(previous[:-1] + bytes([previous[-1] ^ 1]))
    before = shelf.box.files()
    with pytest.raises(CopyStaysError):
        shelf.copies.undo(receipt)
    assert shelf.box.files() == before and copy.exists() and not song.exists()


def test_a_volume_that_recognizes_both_accent_spellings_keeps_one_name(
    shelf: Copies, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import filename_rename

    copy, song = shelf.pair(f"{FILED}/01 - Ha\u0301rbor.mp3")
    target = copy.with_name("01 - Hárbor.mp3")
    shelf.box.service.update_settings({"naming_template": "{album_artist}/{album}/01 - Hárbor.mp3"})
    before = shelf.box.files()
    same = filename_rename._same_existing_file

    def equivalent(first: Path, second: Path) -> bool:
        if first == target and second == copy:
            return copy.exists()
        return same(first, second)

    monkeypatch.setattr(filename_rename, "_same_existing_file", equivalent)
    receipt = shelf.replace(copy, song)
    assert receipt.result == "replace" and receipt.path == copy
    shelf.copies.undo(receipt)
    assert shelf.box.files() == before


def test_removal_obeys_a_keep_decision_made_after_comparison(shelf: Copies) -> None:
    from beatneat.application import duplicate_recycle, inbox_rules
    from beatneat.application.standing_permission import PermissionRefusedError
    from beatneat.db.duplicate_exclusion_repository import DuplicateExclusionStore, ExcludedCopy

    copy, song = shelf.pair(OTHER)
    factory = shelf.box.service.session_factory
    with inbox_rules.running(shelf.box.grant):
        check = duplicate_recycle._inbox_permission(copy)
        assert check is not None
        with factory() as session:
            check(session)
        DuplicateExclusionStore(factory).remember(
            ExcludedCopy(str(copy), copy.stat().st_size, "a" * 64),
            ExcludedCopy(str(song), song.stat().st_size, "b" * 64),
        )
        with factory() as session, pytest.raises(PermissionRefusedError):
            check(session)
    assert copy.exists() and song.exists()


def test_changed_replacement_cannot_retire_the_last_good_copy(shelf: Copies) -> None:
    import os

    copy, song = shelf.pair(OTHER)
    before = copy.read_bytes()

    def changed_after_listing(path: Path) -> bool:
        info = path.stat()
        path.write_bytes(b"x" * info.st_size)
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        return True

    shelf.copies = InboxCopies(shelf.box.service, filed=changed_after_listing)
    result = shelf.replace(copy, song)
    assert result.result == "ask"
    assert copy.read_bytes() == before
