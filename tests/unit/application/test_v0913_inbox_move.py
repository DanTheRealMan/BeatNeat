"""Songs that are done leave the Inbox folder for the library (0.9.13).

Every title, artist and folder here is invented. "As before" compares every file's bytes and
modification time."""

from __future__ import annotations

import errno
import os
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from tests.inbox_fixtures import PLAIN, Box, Crash, inbox_box, stopping, two_drives
from tests.naming_fixtures import YEAR_PATTERN

from beatneat.application import exact_files, filename_rename, inbox_rules
from beatneat.application.filename_rename import FilenameRenameError, FilenameRenameService
from beatneat.application.standing_permission import PermissionRefusedError
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.models import FilenameRenameEventModel
from beatneat.domain.inbox import InboxChoices, InboxGrant

ARRIVED = "The Alders - Coastlines [FLAC]"
FILED = "Music/The Alders/Coastlines"
FILES = ("cover.jpg", "back.jpg", "rip.log", "Booklet.pdf", "Scans/page 1.png")


@pytest.fixture(params=["one drive", "two drives"])
def box(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[Box]:
    with inbox_box(tmp_path) as ready:
        if request.param == "two drives":
            two_drives(monkeypatch, ready.root, ready.inbox, ready.backups)
        yield ready


@pytest.fixture
def one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Box]:
    with inbox_box(tmp_path) as ready:
        yield ready


def album(box: Box, songs: int = 3, folder: str = ARRIVED, **tags: Any) -> list[Path]:
    paths = box.arrivals.album(folder, songs, **tags)
    for name in FILES:
        box.put(f"{folder}/{name}")
    return paths


def events(box: Box) -> int:
    with box.service.session_factory() as session:
        return session.scalar(select(func.count()).select_from(FilenameRenameEventModel)) or 0


def test_a_song_goes_to_the_library_and_its_records_follow(box: Box) -> None:
    song = box.arrivals.song(f"{ARRIVED}/one.mp3", title="Harbor", track=1)
    box.arrivals.approve(song, date="1969")
    before, record = box.tree(), box.service.get_inventory(song)

    receipt = box.file([song])
    assert box.move.settle(receipt.plan.plan_id) == receipt
    assert box.move.settle("0" * 64) is None

    assert box.names() == {f"{FILED}/01 - Harbor.mp3"}
    (target,) = (member.target_path for member in receipt.plan.members)
    after = box.service.get_inventory(target)
    changed = {"path", "filename", "modified_time_ns", "path_changed_at", "updated_at"}
    assert {key: value for key, value in after.items() if key not in changed} == {
        key: value for key, value in record.items() if key not in changed
    }
    assert box.paths_in_library() == box.names()
    box.service.scan(roots=[box.root])
    assert box.service.get_inventory(target)["id"] == record["id"]
    assert box.inbox.is_dir()
    assert not (box.inbox / ARRIVED).exists()

    box.move.undo(receipt.operation_id)

    assert box.tree() == before
    assert box.service.get_inventory(song)["id"] == record["id"]
    assert box.paths_in_library() == {f"Inbox/{ARRIVED}/one.mp3"}


def test_the_files_of_the_album_go_with_its_last_song_and_come_back(box: Box) -> None:
    songs = album(box)
    box.put(f"{ARRIVED}/01 old.lrc")
    before = box.tree()
    found = box.preview(songs)
    assert found.skipped == () and found.staying_files == ()
    assert [entry.source.name for entry in found.moving_along] == [ARRIVED]

    first = box.file(songs[:2])

    assert {f"Inbox/{ARRIVED}/{name}" for name in FILES} < box.names()
    assert f"{FILED}/01 - Song 1.lrc" in box.names()
    last = box.file(songs[2:])

    assert box.names() == {
        *(f"{FILED}/{number:02d} - Song {number}.mp3" for number in (1, 2, 3)),
        f"{FILED}/01 - Song 1.lrc",
        *(f"{FILED}/{name}" for name in FILES),
    }
    assert not (box.inbox / ARRIVED).exists() and box.inbox.is_dir()
    for name in FILES:
        assert box.tree()[f"{FILED}/{name}"] == before[f"Inbox/{ARRIVED}/{name}"]

    box.move.undo(last.operation_id)
    box.move.undo(first.operation_id)

    assert box.tree() == before


def test_without_the_permission_nothing_is_recorded_and_nothing_moves(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = album(box)
    before, plan = box.tree(), box.preview(songs).plan
    grant, holds, asked = box.grant, inbox_rules.holds, []

    def ask(grant: InboxGrant, session: Any) -> bool:
        # The record of the move is in this very transaction.
        asked.append(session.scalar(select(func.count()).select_from(FilenameRenameEventModel)))
        return holds(grant, session)

    monkeypatch.setattr(inbox_rules, "holds", ask)
    box.rules.withdraw_permission(box.inbox)
    with pytest.raises(PermissionRefusedError, match="no permission"):
        box.move.execute(plan, confirmation_id=plan.plan_id, grant=grant)

    assert asked == [1]
    assert events(box) == 0
    assert box.tree() == before
    assert not list(box.backups.rglob("*.mp3"))
    # The person allows it again. The old permission still doesn't count.
    assert box.grant.id != grant.id
    with pytest.raises(FilenameRenameError):
        box.move.execute(plan, confirmation_id=plan.plan_id, grant=box.grant)
    with pytest.raises(PermissionRefusedError):
        box.move.execute(plan, confirmation_id=plan.plan_id, grant=grant)
    assert box.tree() == before
    box.file(songs)
    assert not (box.inbox / ARRIVED).exists()


def test_a_plan_counts_for_its_own_permission_only(one: Box) -> None:
    songs = album(one)
    before, plan = one.tree(), one.preview(songs).plan
    others = [
        replace(one.grant, id=one.grant.id + 1),
        replace(one.grant, folder=one.inbox.parent),
        replace(one.grant, choices=replace(one.grant.choices, move=False)),
        replace(one.grant, choices=replace(one.grant.choices, destination=one.backups)),
        replace(one.grant, choices=replace(one.grant.choices, remove_empty=False)),
    ]
    for grant in others:
        with pytest.raises(FilenameRenameError):
            one.move.execute(plan, confirmation_id=plan.plan_id, grant=grant)
    with pytest.raises(FilenameRenameError):
        one.move.execute(plan, confirmation_id="0" * 64, grant=one.grant)
    # No other way through the program takes such a plan.
    with pytest.raises(FilenameRenameError):
        FilenameRenameService(one.service.session_factory).execute(
            plan, confirmation_id=plan.plan_id
        )
    assert one.tree() == before and events(one) == 0


@pytest.mark.parametrize("place", ["unsaved", "gone", "in the Inbox", "recovery", "above recovery"])
def test_finished_songs_go_only_to_a_saved_music_folder(one: Box, place: str) -> None:
    songs = album(one)
    before = one.tree()
    folder = {
        "unsaved": one.root.parent / "Other",
        "gone": one.root.parent / "Gone",
        "in the Inbox": one.inbox / "Done",
        "recovery": one.backups,
        "above recovery": one.root.parent / "Drive",
    }[place]
    folder.mkdir(exist_ok=True)
    if place != "unsaved":
        one.service.add_root(folder)
    if place == "gone":
        folder.rmdir()
    if place == "above recovery":
        one.service.update_settings({"backup_directory": str(folder / "Recovery")})
    grant = InboxGrant(1, one.inbox, InboxChoices(destination=folder))
    with pytest.raises(FilenameRenameError):
        one.move.preview(tuple(songs), destination=folder, grant=grant)
    assert one.tree() == before


def test_a_setting_that_changes_after_the_preview_stops_the_move(one: Box) -> None:
    songs = album(one)
    grant, plan, before = one.grant, one.preview(songs).plan, one.tree()
    one.service.update_settings({"naming_template": YEAR_PATTERN})
    with pytest.raises(PermissionRefusedError):
        one.move.execute(plan, confirmation_id=plan.plan_id, grant=grant)
    assert one.tree() == before and events(one) == 0


def test_a_song_in_an_inner_inbox_folder_belongs_to_that_one(one: Box) -> None:
    inner = one.inbox / "Later"
    song = one.arrivals.song("Later/Coastlines/a.mp3", title="Harbor")
    one.service.update_settings({"intake_folders": [str(one.inbox), str(inner)]})
    before = one.tree()
    with pytest.raises(FilenameRenameError, match="in this Inbox folder"):
        one.preview([song])
    assert one.tree() == before


def test_songs_from_elsewhere_are_refused(one: Box) -> None:
    song = one.library.song("The Alders/Coastlines/x.mp3", title="Harbor")
    with pytest.raises(FilenameRenameError, match="in this Inbox folder"):
        one.preview([song])


def test_a_song_whose_name_is_taken_waits_and_the_files_wait_with_it(box: Box) -> None:
    songs = album(box)
    taken = box.library.song("The Alders/Coastlines/02 - Song 2.mp3", title="Another", track=2)
    before = box.tree()

    found = box.preview(songs)
    assert [skip.source_path for skip in found.skipped] == [songs[1]]
    box.file(songs)

    assert songs[1].exists() and taken.read_bytes() == before[f"{FILED}/02 - Song 2.mp3"][0]
    assert {f"Inbox/{ARRIVED}/{name}" for name in FILES} < box.names()
    assert not songs[0].exists() and not songs[2].exists()


def test_a_name_that_appears_after_the_preview_is_never_written_over(box: Box) -> None:
    songs = album(box)
    plan = box.preview(songs).plan
    other = box.root / "The Alders/Coastlines/02 - Song 2.mp3"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"somebody else")
    before = box.tree()
    with pytest.raises(FilenameRenameError):
        box.move.execute(plan, confirmation_id=plan.plan_id, grant=box.grant)
    assert box.tree() == before


def test_a_song_that_changes_after_the_preview_stays(box: Box) -> None:
    songs = album(box)
    plan = box.preview(songs).plan
    songs[1].write_bytes(songs[1].read_bytes() + b"more")
    before = box.tree()
    with pytest.raises(FilenameRenameError):
        box.move.execute(plan, confirmation_id=plan.plan_id, grant=box.grant)
    assert box.tree() == before


def test_a_new_file_in_the_album_folder_keeps_the_other_files_there(box: Box) -> None:
    songs = album(box)
    plan = box.preview(songs).plan
    box.put(f"{ARRIVED}/late.pdf")
    box.move.execute(plan, confirmation_id=plan.plan_id, grant=box.grant)
    assert {f"Inbox/{ARRIVED}/{name}" for name in ("late.pdf", "rip.log")} < box.names()
    assert not any(song.exists() for song in songs)


def test_loose_songs_leave_and_the_inbox_folder_stays_with_its_other_files(box: Box) -> None:
    songs = box.arrivals.album(".", 2)
    box.put("rip.log")
    box.put("notes.txt")
    receipt = box.file(songs)
    assert box.names() == {
        f"{FILED}/01 - Song 1.mp3",
        f"{FILED}/02 - Song 2.mp3",
        "Inbox/rip.log",
        "Inbox/notes.txt",
    }
    found = [name for entry in box.preview([]).staying_files for name in entry.names]
    assert found == []
    box.move.undo(receipt.operation_id)
    assert all(song.exists() for song in songs)
    for name in ("rip.log", "notes.txt"):
        (box.inbox / name).unlink()
    box.file(songs)
    assert box.inbox.is_dir() and not list(box.inbox.iterdir())


def test_two_albums_in_one_folder_leave_its_other_files_there(box: Box) -> None:
    first = box.arrivals.song("Mixed/a.mp3", title="Harbor", album="Coastlines")
    second = box.arrivals.song("Mixed/b.mp3", title="Tram", album="Piers")
    box.put("Mixed/rip.log")
    box.put("Mixed/cover.jpg")
    before = box.tree()
    one = box.file([first])
    two = box.file([second])
    assert box.names() == {
        f"{FILED}/01 - Harbor.mp3",
        "Music/The Alders/Piers/01 - Tram.mp3",
        "Inbox/Mixed/rip.log",
        "Inbox/Mixed/cover.jpg",
    }
    box.move.undo(two.operation_id)
    box.move.undo(one.operation_id)
    assert box.tree() == before


def test_an_album_in_disc_folders_goes_whole(box: Box) -> None:
    songs = [
        box.arrivals.song(
            f"{ARRIVED}/CD{disc}/{number}.mp3",
            title=f"Song {disc}{number}",
            track=number,
            disc=f"{disc}/2",
        )
        for disc in (1, 2)
        for number in (1, 2)
    ]
    box.put(f"{ARRIVED}/rip.log")
    box.put(f"{ARRIVED}/CD2/rip.log")
    before = box.tree()
    receipt = box.file(songs)
    assert not (box.inbox / ARRIVED).exists()
    assert {name for name in box.names() if name.endswith(".log")} == {
        f"{FILED}/rip.log",
        f"{FILED}/CD2/rip.log",
    }
    box.move.undo(receipt.operation_id)
    assert box.tree() == before


def test_a_cue_sheet_holds_the_whole_album_unless_full_auto_may_go_on(box: Box) -> None:
    songs = album(box)
    box.put(f"{ARRIVED}/album.cue", b'FILE "02 old.mp3" MP3\r\n  TRACK 01 AUDIO\r\n')
    before = box.tree()
    found = box.preview(songs)
    assert found.plan.members == ()
    assert [skip.source_path for skip in found.skipped] == songs
    assert all("cue" in skip.reason for skip in found.skipped)
    assert box.tree() == before

    box.service.update_settings({"full_auto_cue_sheets": "change_anyway"})
    receipt = box.file(songs)
    assert f"{FILED}/album.cue" in box.names()
    assert not (box.inbox / ARRIVED).exists()
    box.move.undo(receipt.operation_id)
    assert box.tree() == before


def test_a_cue_sheet_that_appears_after_the_preview_holds_the_album(one: Box) -> None:
    songs = album(one)
    plan = one.preview(songs).plan
    one.put(f"{ARRIVED}/album.cue", b'FILE "02 old.mp3" MP3\r\n  TRACK 01 AUDIO\r\n')
    before = one.tree()
    with pytest.raises(FilenameRenameError, match="cue"):
        one.move.execute(plan, confirmation_id=plan.plan_id, grant=one.grant)
    assert one.tree() == before


def test_an_empty_album_folder_can_stay(box: Box) -> None:
    songs = album(box)
    before = box.tree()
    grant = replace(box.grant, choices=replace(box.grant.choices, remove_empty=False))
    plan = box.move.preview(tuple(songs), destination=box.root, grant=grant).plan
    receipt = box.move.execute(plan, confirmation_id=plan.plan_id, grant=grant)
    assert (box.inbox / ARRIVED).is_dir()
    assert not [path for path in (box.inbox / ARRIVED).rglob("*") if path.is_file()]
    box.move.undo(receipt.operation_id)
    assert box.tree() == before


def test_other_files_stay_when_rename_leaves_them_too(box: Box) -> None:
    box.service.update_settings({"move_folder_rest": False})
    songs = album(box)
    box.file(songs)
    assert {f"Inbox/{ARRIVED}/{name}" for name in ("rip.log", "Booklet.pdf")} < box.names()
    assert f"{FILED}/cover.jpg" in box.names()
    # An album folder with nothing else in it still goes.
    song = box.arrivals.song("Piers/a.mp3", title="Tram", album="Piers")
    box.file([song])
    assert not (box.inbox / "Piers").exists()


def test_keep_current_path_keeps_the_name_and_its_folder(box: Box) -> None:
    box.service.update_settings({"path_update_mode": "keep_current"})
    songs = album(box)
    loose = box.arrivals.song("x y.mp3", title="Tram", album="Piers")
    before = box.tree()
    receipt = box.file([*songs, loose])
    assert box.names() == {"Music/" + name.removeprefix("Inbox/") for name in before}
    box.move.undo(receipt.operation_id)
    assert box.tree() == before


def test_the_tenth_song_lands_beside_the_others_under_the_same_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with inbox_box(tmp_path, naming_template=YEAR_PATTERN) as box:
        songs = box.arrivals.album(ARRIVED, 3, years=["1969", "1969", "2004"])
        box.put(f"{ARRIVED}/rip.log")
        box.file(songs[:2])
        assert (box.inbox / ARRIVED / "rip.log").exists()
        box.file(songs[2:])
        assert box.names() == {
            f"{FILED} (1969)/{name}"
            for name in ("01 - Song 1.mp3", "02 - Song 2.mp3", "03 - Song 3.mp3", "rip.log")
        }
        assert not (box.inbox / ARRIVED).exists()


@pytest.mark.parametrize("pattern", [PLAIN, YEAR_PATTERN])
def test_an_inbox_inside_the_library_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pattern: str
) -> None:
    with inbox_box(tmp_path, naming_template=pattern) as outer:
        inbox = outer.root / "Inbox"
        inbox.mkdir()
        outer.service.update_settings({"intake_folders": [str(inbox)]})
        box = Box(outer.library, inbox, outer.backups)
        songs = album(box, year="1969")
        before = box.tree()
        receipt = box.file(songs)
        folder = FILED if pattern == PLAIN else f"{FILED} (1969)"
        assert box.names() == {
            *(f"{folder}/{number:02d} - Song {number}.mp3" for number in (1, 2, 3)),
            *(f"{folder}/{name}" for name in FILES),
        }
        assert inbox.is_dir() and not list(inbox.iterdir())
        box.move.undo(receipt.operation_id)
        assert box.tree() == before


def test_a_playlist_that_names_the_song_follows_it_and_comes_back(box: Box) -> None:
    songs = album(box)
    box.put(f"{ARRIVED}/list.m3u8", b"01 old.mp3\n03 old.mp3\n")
    outside = box.root / "Lists" / "mine.m3u8"
    outside.parent.mkdir()
    outside.write_bytes(f"#EXTM3U\n{songs[1]}\n".encode())
    before = {name: data for name, (data, _time) in box.tree().items()}
    receipt = box.file(songs)
    after = {name: data for name, (data, _time) in box.tree().items()}
    assert after["Music/Lists/mine.m3u8"].decode().splitlines()[1] == str(
        box.root / "The Alders/Coastlines/02 - Song 2.mp3"
    )
    assert not (box.inbox / ARRIVED).exists()
    assert after[f"{FILED}/list.m3u8"].decode().splitlines() == [
        "01 - Song 1.mp3",
        "03 - Song 3.mp3",
    ]
    box.move.undo(receipt.operation_id)
    assert {name: data for name, (data, _time) in box.tree().items()} == before


def test_undo_makes_the_folders_again_and_refuses_a_taken_name(box: Box) -> None:
    songs = album(box)
    before = box.tree()
    receipt = box.file(songs)
    assert not any(box.inbox.iterdir())
    filed = box.tree()
    box.inbox.rmdir()  # It could be on a drive that is away, so Undo makes only what is in it.
    with pytest.raises(FilenameRenameError, match="not reachable"):
        box.move.undo(receipt.operation_id)
    assert box.tree() == filed and not box.inbox.exists()
    box.inbox.mkdir()
    box.move.undo(receipt.operation_id)
    assert box.tree() == before
    receipt = box.file(songs)
    box.put(f"{ARRIVED}/02 old.mp3", b"a newer arrival")
    held = box.tree()
    with pytest.raises(FilenameRenameError, match="in use"):
        box.move.undo(receipt.operation_id)
    assert box.tree() == held


def test_undo_of_a_plain_rename_is_not_taken(one: Box) -> None:
    song = one.library.song("The Alders/x.mp3", title="Harbor")
    renamed = one.library.rename([song])
    with pytest.raises(FilenameRenameError, match="did not come from"):
        one.move.undo(renamed["operation_id"])


def test_a_full_drive_leaves_everything_as_it_was(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = album(box)
    before, plan = box.tree(), box.preview(songs).plan
    copies = filename_rename._copy_from_stable_handle

    def full(source: Path, target: Path, **named: Any) -> Any:
        if target.is_relative_to(box.root) and source.name.startswith("02"):
            target.write_bytes(source.read_bytes()[:100])
            target.unlink()
            raise OSError(errno.ENOSPC, "No room", str(target))
        return copies(source, target, **named)

    monkeypatch.setattr(filename_rename, "_copy_from_stable_handle", full)
    with pytest.raises(FilenameRenameError):
        box.move.execute(plan, confirmation_id=plan.plan_id, grant=box.grant)
    assert box.tree() == before
    monkeypatch.setattr(filename_rename, "_copy_from_stable_handle", copies)
    box.file(songs)
    assert not (box.inbox / ARRIVED).exists()


def test_a_read_only_song_is_moved_whole_or_stays(box: Box) -> None:
    songs = album(box)
    before, plan = box.tree(), box.preview(songs).plan
    os.chmod(songs[1], 0o444)
    if sys.platform != "win32":
        # Elsewhere the mark doesn't hold a file in its folder.
        box.move.execute(plan, confirmation_id=plan.plan_id, grant=box.grant)
        assert not (box.inbox / ARRIVED).exists()
        return
    with pytest.raises(FilenameRenameError, match="read-only"):
        box.move.execute(plan, confirmation_id=plan.plan_id, grant=box.grant)
    assert box.tree() == before
    found = box.preview(songs)
    assert [(skip.source_path, skip.reason) for skip in found.skipped] == [
        (songs[1], "02 old.mp3 is read-only.")
    ]
    box.file(songs)
    assert songs[1].exists() and not songs[0].exists()
    assert box.preview(songs[1:2]).plan.members == ()
    os.chmod(songs[1], 0o666)
    box.file(songs[1:2])
    assert not (box.inbox / ARRIVED).exists()


def test_a_read_only_cover_or_booklet_is_never_in_two_places(box: Box) -> None:
    if sys.platform != "win32":
        pytest.skip("Elsewhere the mark doesn't hold a file in its folder.")
    songs = album(box)
    before = box.tree()
    (box.inbox / ARRIVED / "cover.jpg").chmod(0o444)
    found = box.preview(songs)
    assert [skip.reason for skip in found.skipped] == ["cover.jpg is read-only."]
    (box.inbox / ARRIVED / "cover.jpg").chmod(0o666)
    (box.inbox / ARRIVED / "Booklet.pdf").chmod(0o444)
    receipt = box.file(songs)
    assert sorted(name for name in box.names() if name.endswith(".pdf")) in (
        [f"{FILED}/Booklet.pdf"],
        [f"Inbox/{ARRIVED}/Booklet.pdf"],
    )
    box.move.undo(receipt.operation_id)
    assert box.tree() == before


def test_a_long_name_is_shortened_and_goes_back(box: Box) -> None:
    title = "A very long title " * 20
    song = box.arrivals.song("Long/a.mp3", title=title, album="Coastlines " * 30)
    before = box.tree()
    receipt = box.file([song])
    (member,) = receipt.plan.members
    assert len(str(member.target_path.relative_to(box.root))) <= 240
    assert member.target_path.is_file()
    box.move.undo(receipt.operation_id)
    assert box.tree() == before


def test_a_folder_in_other_letters_is_the_same_album_folder(box: Box) -> None:
    box.library.song("The Alders/Coastlines/04 - Song 4.mp3", title="Song 4", track=4)
    song = box.arrivals.song(
        "COASTLINES/A.MP3",
        title="Song 5",
        track=5,
        album="coastlines",
        artist="the alders",
        album_artist="the alders",
    )
    receipt = box.file([song])
    (member,) = receipt.plan.members
    if sys.platform == "win32":
        assert sorted(path.name for path in (box.root / "The Alders/Coastlines").iterdir()) == [
            "04 - Song 4.mp3",
            member.target_path.name,
        ]
    assert member.target_path.is_file() and not song.exists()


def test_a_long_running_other_program_keeps_its_file(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A booklet that can't be moved stays, and nothing else is held up."""

    songs = album(box)
    before = box.tree()
    real_number, real_move = exact_files.move_by_number, exact_files.move

    def busy(function: Any) -> Any:
        def called(source: Path, *rest: Any, **named: Any) -> Any:
            if source.name == "Booklet.pdf":
                raise PermissionError(errno.EACCES, "In use", str(source))
            return function(source, *rest, **named)

        return called

    monkeypatch.setattr(exact_files, "move_by_number", busy(real_number))
    monkeypatch.setattr(exact_files, "move", busy(real_move))
    receipt = box.file(songs)
    assert f"Inbox/{ARRIVED}/Booklet.pdf" in box.names()
    assert not any(song.exists() for song in songs)
    monkeypatch.setattr(exact_files, "move_by_number", real_number)
    monkeypatch.setattr(exact_files, "move", real_move)
    box.move.undo(receipt.operation_id)
    assert box.tree() == before


def test_a_song_another_program_still_writes_waits(box: Box) -> None:
    song = box.arrivals.song(f"{ARRIVED}/one.mp3", title="Harbor", track=1)
    song.write_bytes(song.read_bytes() + b"more")
    before, found = box.tree(), box.preview([song])
    assert found.plan.members == ()
    assert [skip.changed_since_scan for skip in found.skipped] == [True]
    box.service.scan(selected_files=[song])
    box.file([song])
    assert box.tree() == {f"{FILED}/01 - Harbor.mp3": before[f"Inbox/{ARRIVED}/one.mp3"]}


def test_a_cover_the_library_album_has_already_holds_no_song_back(box: Box) -> None:
    box.library.song(f"{FILED[6:]}/02 - Low Tide.mp3", title="Low Tide", track=2)
    (box.root / FILED[6:] / "cover.jpg").write_bytes(b"the library's cover")
    song = box.arrivals.song(f"{ARRIVED}/one.mp3", title="Harbor", track=1)
    box.put(f"{ARRIVED}/cover.jpg", b"another cover")
    box.put(f"{ARRIVED}/rip.log")
    before = box.tree()

    found = box.preview([song])
    assert found.skipped == ()
    receipt = box.file([song])

    after = box.tree()
    assert after[f"{FILED}/01 - Harbor.mp3"] == before[f"Inbox/{ARRIVED}/one.mp3"]
    # The library's own cover stays, and so does the other one where it is.
    for name in (f"{FILED}/cover.jpg", f"Inbox/{ARRIVED}/cover.jpg"):
        assert after[name] == before[name]
    box.move.undo(receipt.operation_id)
    assert box.tree() == before


def test_two_discs_with_a_cover_each_go_together(box: Box) -> None:
    songs = [
        box.arrivals.song(f"{ARRIVED}/CD{disc}/one.mp3", title=title, track=1, disc=f"{disc}/2")
        for disc, title in ((1, "Harbor"), (2, "Low Tide"))
    ]
    for disc in (1, 2):
        box.put(f"{ARRIVED}/CD{disc}/cover.jpg")
    before = box.tree()

    found = box.preview(songs)
    assert found.skipped == ()
    receipt = box.file(songs)

    after = box.tree()
    assert len([name for name in after if name.startswith(FILED) and name.endswith(".mp3")]) == 2
    assert after[f"{FILED}/cover.jpg"] == before[f"Inbox/{ARRIVED}/CD1/cover.jpg"]
    # The album has one cover. The other disc's stays in a folder of its own.
    assert after[f"{FILED}/CD2/cover.jpg"] == before[f"Inbox/{ARRIVED}/CD2/cover.jpg"]
    box.move.undo(receipt.operation_id)
    assert box.tree() == before


# The program ends at every step --------------------------------------------------------------


def _last_move(box: Box) -> str:
    with box.service.session_factory() as session:
        operation = session.scalars(
            select(FilenameRenameEventModel.operation_id)
            .where(FilenameRenameEventModel.event_type == "COMMITTED")
            .order_by(FilenameRenameEventModel.sequence.desc())
        ).first()
    assert operation is not None
    return operation


def _whole_songs(box: Box, songs: set[bytes]) -> None:
    """Between the stop and the next start: a whole copy of each song is under a name."""

    there = {
        path.read_bytes()
        for place in (box.root, box.inbox)
        for path in place.rglob("*")
        if path.is_file()
    }
    assert songs <= there


@pytest.mark.parametrize("way", ["move", "undo"])
@pytest.mark.parametrize("part", range(4))
@pytest.mark.parametrize("what", ["files", "playlists"])
def test_a_stop_at_any_step_leaves_one_good_copy(
    box: Box, monkeypatch: pytest.MonkeyPatch, way: str, part: int, what: str
) -> None:
    """After the next start each file is where it was, or where the plan put it, and once."""

    if what == "files":
        songs = box.arrivals.album(ARRIVED, 2)
        for name in ("cover.jpg", "rip.log", "01 old.lrc"):
            box.put(f"{ARRIVED}/{name}")
    else:
        songs = box.arrivals.album(ARRIVED, 1)
        box.put(f"{ARRIVED}/list.m3u8", b"01 old.mp3\n")
        mine = box.root / "Lists" / "mine.m3u8"
        mine.parent.mkdir()
        mine.write_bytes(f"#EXTM3U\n{songs[0]}\n".encode())
    content = {song.read_bytes() for song in songs}
    old, old_paths = box.files(), box.paths_in_library()
    receipt = box.file(songs)
    new, new_paths = box.files(), box.paths_in_library()
    if way == "move":
        box.move.undo(receipt.operation_id)
        assert box.files() == old
    ends = set()
    with stopping(monkeypatch) as stops:
        for at in range(part + 1, 5_000, 4):
            plan = box.preview(songs).plan if way == "move" else None
            operation = None if way == "move" else _last_move(box)
            stops.arm(at)
            try:
                if plan is not None:
                    box.move.execute(plan, confirmation_id=plan.plan_id, grant=box.grant)
                else:
                    box.move.undo(str(operation))
            except Crash:
                stopped = True
            else:
                stopped = False
            stops.disarm()
            _whole_songs(box, content)
            recover_media_transactions(box.service.session_factory)
            # A Rename leaves this hidden copy too when it ends right after its last record.
            for copy in (*box.root.rglob("*"), *box.inbox.rglob("*")):
                if ".playlist-prior." in copy.name:
                    copy.unlink()
            tree, paths = box.files(), box.paths_in_library()
            if (tree, paths) not in ((old, old_paths), (new, new_paths)):
                goal = old if len(tree.keys() ^ old.keys()) < len(tree.keys() ^ new.keys()) else new
                other = sorted(tree.items() ^ goal.items(), key=lambda item: item[0])
                pytest.fail(f"step {at}: {[(name, facts[1]) for name, facts in other]} {paths}")
            done = tree == new
            ends.add(done)
            if not stopped:
                assert done is (way == "move")
                break
            if done and way == "move":
                box.move.undo(_last_move(box))
                assert (box.files(), box.paths_in_library()) == (old, old_paths)
            elif not done and way == "undo":
                box.file(songs)
                assert (box.files(), box.paths_in_library()) == (new, new_paths)
        else:
            pytest.fail("The move never ended.")
    assert at > 40
    assert ends == {True, False}
