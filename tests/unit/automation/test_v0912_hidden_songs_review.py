"""Hidden songs, after its review: stops, later changes, Undo and what a check may read.

Synthetic files in the test's own folder only. ``Stopped`` ends the program at one step: no
``except Exception`` catches it.
"""

from __future__ import annotations

import ctypes
import os
import stat
import subprocess
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2
from tests.unit.automation.test_v08xd_audio_repairs import _service
from tests.unit.automation.test_v0912_hidden_songs import (
    CHECK,
    HIDDEN,
    WINDOWS,
    _mark,
    _song,
)

from beatneat import writing_authority
from beatneat.application import exact_files, gui_yield
from beatneat.application import filesystem_safety as safety
from beatneat.application import hidden_songs as hidden
from beatneat.application.activity_feed import ActivityEntry, _lossless_repair_entries
from beatneat.application.filename_rename import FilenameRenameService
from beatneat.application.move_without_copy import (
    AlbumMovePlan,
    MoveWithoutCopy,
    album_plan,
    capture_member_quick,
    check_eligibility,
)
from beatneat.automation import hidden_repair
from beatneat.automation.repair_files import RepairFiles
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.plex_repair_journal import NewJournalEvent
from beatneat.db.repositories import InventoryRepository
from beatneat.db.song_changes import changed_days
from beatneat.ui.activity_labels import entry_words
from beatneat.ui.activity_wiring import ActivityController, tool_undo_spec
from beatneat.ui.repair_files_tool import PLACE, RepairFilesTool

ARCHIVE = stat.FILE_ATTRIBUTE_ARCHIVE
OFFLINE = stat.FILE_ATTRIBUTE_OFFLINE


class Stopped(BaseException):
    """The program ends here."""


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    for name in ("one.mp3", "two.mp3"):
        _song(tmp_path, name).write_bytes(f"synthetic song {name}".encode())
    with closing(_service(tmp_path)) as opened:
        yield opened


def _music(tmp_path: Path, name: str = "one.mp3") -> Path:
    return tmp_path / "Music" / name


def _marks(path: Path) -> int:
    return path.stat().st_file_attributes


def _is_hidden(path: Path) -> bool:
    return bool(_marks(path) & HIDDEN)


def _repair(service: AutomationService, *songs: Path) -> dict[str, Any]:
    plan = service.preview_repair_files(list(songs), repairs=CHECK)
    return dict(
        service.execute_repair_files(
            list(songs), repairs=CHECK, confirmation_id=plan["confirmation_id"]
        )
    )


def _undo(service: AutomationService, done: dict[str, Any]) -> dict[str, Any]:
    return dict(service.undo_repair_files(**done["undo"]["arguments"]))


def _entries(service: AutomationService, song: Path) -> list[Any]:
    journal: Any = service._audio_repairs()._journal()
    return list(journal.scope_entries([str(song)]))


def _renamed(service: AutomationService, song: Path, name: str) -> Path:
    """What a rename by BeatNeat leaves: the file and its record at the new name."""

    target = song.with_name(name)
    song.rename(target)
    now = target.stat()
    with service.session_factory.begin() as session:
        InventoryRepository(session).relocate_filename_only(
            source_path=song,
            target_path=target,
            size_bytes=now.st_size,
            modified_time_ns=now.st_mtime_ns,
        )
    return target


# -- a stop in the middle --------------------------------------------------------------------------


@WINDOWS
def test_a_stop_after_the_mark_is_gone_keeps_the_undo(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _music(tmp_path)
    _mark(song)
    before = _marks(song)
    record = hidden_repair._record

    def stop(ops: Any, entry: Any, event: str, *rest: Any) -> None:
        raise Stopped(event)

    monkeypatch.setattr(hidden_repair, "_record", stop)
    with pytest.raises(Stopped):
        _repair(service, song)
    assert not _is_hidden(song)
    monkeypatch.setattr(hidden_repair, "_record", record)

    service._audio_repairs().recover()

    (entry,) = _entries(service, song)
    assert entry.state == "REPAIRED"
    undone = service.undo_repair_files(operation_ids=[entry.entry_id])
    assert undone["undone_count"] == 1, undone
    assert _marks(song) == before


@WINDOWS
def test_a_stop_before_the_mark_is_gone_leaves_the_song_hidden_and_the_entry_closed(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _music(tmp_path)
    _mark(song)
    change = hidden.change

    def stop(*_args: Any, **_kwargs: Any) -> None:
        raise Stopped

    monkeypatch.setattr(hidden, "change", stop)
    with pytest.raises(Stopped):
        _repair(service, song)
    monkeypatch.setattr(hidden, "change", change)
    service._audio_repairs().recover()
    (entry,) = _entries(service, song)
    assert entry.state == "FAILED" and _is_hidden(song)
    assert _repair(service, song)["repaired_count"] == 1


@WINDOWS
def test_an_undo_that_stopped_after_the_mark_was_back_can_be_finished(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _music(tmp_path)
    _mark(song)
    done = _repair(service, song)
    record = hidden_repair._record

    def stop(ops: Any, entry: Any, event: str, *rest: Any) -> None:
        raise Stopped(event)

    monkeypatch.setattr(hidden_repair, "_record", stop)
    with pytest.raises(Stopped):
        _undo(service, done)
    assert _is_hidden(song)
    monkeypatch.setattr(hidden_repair, "_record", record)
    assert _undo(service, done)["undone_count"] == 1
    assert _is_hidden(song)
    assert _entries(service, song)[0].state == "UNDONE"


@WINDOWS
def test_a_time_that_moves_right_after_the_change_does_not_lose_the_undo(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A share can move the access time, or another mark, together with the change."""

    song = _music(tmp_path)
    _mark(song)
    read, seen = hidden._info, []

    def moved(fd: int) -> tuple[int, Any]:
        handle, info = read(fd)
        if not info.file_attributes & HIDDEN:
            seen.append(fd)
            info.last_access_time += len(seen)
        return handle, info

    monkeypatch.setattr(hidden, "_info", moved)
    done = _repair(service, song)
    assert done["repaired_count"] == 1, done
    assert _undo(service, done)["undone_count"] == 1
    assert _is_hidden(song)


@WINDOWS
def test_a_share_that_answers_with_the_old_mark_for_a_while_is_no_refusal(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A NAS did so for ten seconds after every second change. Its folder was right each time."""

    song = _music(tmp_path)
    _mark(song)
    read, first = hidden._info, _marks(song)

    def remembered(fd: int) -> tuple[int, Any]:
        handle, info = read(fd)
        info.file_attributes = first
        return handle, info

    monkeypatch.setattr(hidden, "_info", remembered)
    done = _repair(service, song)
    assert done["repaired_count"] == 1, done
    assert not _is_hidden(song)
    # The old answer says that the mark is back already. It is not, so Undo sets it.
    assert _undo(service, done)["undone_count"] == 1
    assert _is_hidden(song)


@WINDOWS
def test_a_stop_is_settled_on_what_the_folder_says(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _music(tmp_path)
    _mark(song)
    change = hidden.change

    def refused(path: Path, fd: int, expected: Any, *, hide: bool) -> Any:
        change(path, fd, expected, hide=hide)
        raise OSError("The reply got lost.")

    monkeypatch.setattr(hidden_repair.hidden_songs, "change", refused)
    done = _repair(service, song)
    monkeypatch.undo()
    assert done["repaired_count"] == 1, done
    assert _undo(service, done)["undone_count"] == 1 and _is_hidden(song)


@WINDOWS
def test_a_write_right_after_the_repair_does_not_hide_the_song_again(
    service: AutomationService, tmp_path: Path
) -> None:
    """A write remembers for a minute which marks the song had."""

    song = _music(tmp_path)
    _mark(song)
    safety._remember_given(song.stat(), HIDDEN)
    assert safety.visibility_at(song) == HIDDEN
    done = _repair(service, song)
    assert done["repaired_count"] == 1, done
    assert safety.visibility_at(song) == 0
    assert _undo(service, done)["undone_count"] == 1
    assert safety.visibility_at(song) == HIDDEN


# -- Undo later on ---------------------------------------------------------------------------------


@WINDOWS
def test_undo_follows_a_rename_by_beatneat(service: AutomationService, tmp_path: Path) -> None:
    song = _music(tmp_path)
    _mark(song)
    done = _repair(service, song)
    target = _renamed(service, song, "One, renamed.mp3")
    undone = _undo(service, done)
    assert undone["undone_count"] == 1, undone
    assert _is_hidden(target) and not song.exists()


@WINDOWS
@pytest.mark.parametrize("later", ["archive", "times", "same bytes in a new file"])
def test_undo_puts_the_mark_back_whatever_else_changed_since(
    service: AutomationService, tmp_path: Path, later: str
) -> None:
    """A backup program, a copy that came back, a new time: the song is the same. Only the Hidden
    mark goes back, and everything that is newer stays."""

    song = _music(tmp_path)
    _mark(song)
    done = _repair(service, song)
    if later == "archive":
        fd = safety.open_for_change(song, delete=False, share_delete=False, attributes=True)
        try:
            safety.set_folder_art_attributes(fd, _marks(song) ^ ARCHIVE)
        finally:
            os.close(fd)
    elif later == "times":
        os.utime(song, ns=(1_600_000_000 * 10**9, 1_600_000_000 * 10**9))
    else:
        data = song.read_bytes()
        song.unlink()
        song.write_bytes(data)
    marks, modified = _marks(song), song.stat().st_mtime_ns
    undone = _undo(service, done)
    assert undone["undone_count"] == 1, undone
    assert _marks(song) == marks | HIDDEN
    assert song.stat().st_mtime_ns == modified


@WINDOWS
def test_neither_the_repair_nor_undo_needs_a_backup_folder_or_its_room(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def room(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("No copy is made, so nobody asks for room.")

    monkeypatch.setattr(type(service), "_recovery_capacity", room)
    monkeypatch.setattr(type(service._audio_repairs()), "_backup", lambda _self: None)
    song = _music(tmp_path)
    _mark(song)
    done = _repair(service, song)
    assert done["repaired_count"] == 1, done
    assert not _is_hidden(song)
    undone = _undo(service, done)
    assert undone["undone_count"] == 1, undone
    assert _is_hidden(song)


@WINDOWS
def test_undo_leaves_a_song_that_changed_since_and_says_why(
    service: AutomationService, tmp_path: Path
) -> None:
    song, other = _music(tmp_path), _music(tmp_path, "two.mp3")
    _mark(song)
    _mark(other)
    done = _repair(service, song, other)
    song.write_bytes(b"another synthetic song")
    undone = _undo(service, done)
    assert (undone["undone_count"], undone["failed_count"]) == (1, 1)
    assert not _is_hidden(song) and _is_hidden(other)
    (problem,) = [item["error"] for item in undone["results"] if item.get("error")]
    assert "changed after the repair" in problem and "Nothing was changed." in problem


@WINDOWS
def test_undo_of_a_song_that_was_hidden_again_by_hand_only_says_so(
    service: AutomationService, tmp_path: Path
) -> None:
    song = _music(tmp_path)
    _mark(song)
    done = _repair(service, song)
    _mark(song)
    before = song.stat()
    assert _undo(service, done)["undone_count"] == 1
    after = song.stat()
    assert after.st_file_attributes == before.st_file_attributes
    assert after.st_mtime_ns == before.st_mtime_ns


# -- the write itself ------------------------------------------------------------------------------


@WINDOWS
def test_only_the_mark_and_the_file_systems_own_change_time_move(
    service: AutomationService, tmp_path: Path
) -> None:
    """The change time says when anything about a file changed, so backup programs look at it.
    Putting the old one back would hide the change from them."""

    song = _music(tmp_path)
    note = Path(f"{song}:note")
    note.write_bytes(b"synthetic note")
    _mark(song)

    def change_time() -> int:
        with song.open("rb") as stream:
            return int(safety.windows_file_change_time(stream.fileno()) or 0)

    before, changed = song.stat(), change_time()
    _repair(service, song)
    after = song.stat()
    assert after.st_file_attributes == before.st_file_attributes & ~HIDDEN
    assert (after.st_mtime_ns, after.st_birthtime_ns, after.st_size, after.st_ino) == (
        before.st_mtime_ns,
        before.st_birthtime_ns,
        before.st_size,
        before.st_ino,
    )
    assert change_time() > changed
    assert note.read_bytes() == b"synthetic note"


@WINDOWS
def test_a_compressed_song_can_be_repaired_too(service: AutomationService, tmp_path: Path) -> None:
    song = _music(tmp_path)
    song.write_bytes(b"synthetic song " * 20_000)
    service.scan(roots=[song.parent])
    subprocess.run(["compact", "/c", str(song)], capture_output=True, check=True)
    _mark(song)
    before = _marks(song)
    assert before & stat.FILE_ATTRIBUTE_COMPRESSED
    done = _repair(service, song)
    assert done["repaired_count"] == 1, done
    assert _marks(song) == before & ~HIDDEN
    assert _undo(service, done)["undone_count"] == 1
    assert _marks(song) == before


@WINDOWS
@pytest.mark.parametrize("extra", [0x20, 0x100, 0x2000, 0x0008_0000, 0x0010_0000])
def test_every_other_mark_stays(service: AutomationService, tmp_path: Path, extra: int) -> None:
    """Archive, temporary, not indexed, and a cloud drive's two wishes about a file."""

    song = _music(tmp_path)
    marks = HIDDEN | extra
    assert ctypes.windll.kernel32.SetFileAttributesW(str(song), marks)  # type: ignore[attr-defined]
    assert _marks(song) == marks
    done = _repair(service, song)
    assert done["repaired_count"] == 1, done
    assert _marks(song) == extra
    assert _undo(service, done)["undone_count"] == 1
    assert _marks(song) == marks


@WINDOWS
def test_a_program_that_lost_the_writing_role_changes_nothing(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _music(tmp_path)
    _mark(song)
    with hidden.held(song, write=True) as fd:
        plan = hidden.identity(song, fd)
        authority = writing_authority.WritingAuthority(lambda: OSError("Another program writes."))
        authority.close()
        writing_authority.writes_with(authority)
        try:
            with pytest.raises(OSError, match="Another program writes"):
                hidden.change(song, fd, plan, hide=False)
        finally:
            writing_authority.writes_with(None)
    assert _is_hidden(song)

    monkeypatch.setattr(hidden_repair, "still_writing", lambda _factory: False)
    done = _repair(service, song)
    assert done["failed_count"] == 1, done
    assert _is_hidden(song)


@WINDOWS
def test_one_song_that_another_program_holds_stops_no_other(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = [_music(tmp_path), _music(tmp_path, "two.mp3")]
    for song in songs:
        _mark(song)
    held = hidden.held

    def busy(path: Path, *, write: bool) -> Any:
        if write and path == songs[0]:
            raise PermissionError(13, "The file is in use", str(path))
        return held(path, write=write)

    monkeypatch.setattr(hidden, "held", busy)
    done = _repair(service, *songs)
    assert (done["repaired_count"], done["failed_count"]) == (1, 1), done
    assert _is_hidden(songs[0]) and not _is_hidden(songs[1])


# -- the check -------------------------------------------------------------------------------------


@WINDOWS
def test_one_song_that_cannot_be_read_does_not_end_the_check(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the audio checks ticked as well, a visible song goes through them."""

    songs = [_music(tmp_path), _music(tmp_path, "two.mp3")]
    look = RepairFiles._file

    def lost(self: RepairFiles, path: Path, *args: Any, **kwargs: Any) -> dict[str, Any]:
        if path == songs[0]:
            raise OSError("The drive is away.")
        return look(self, path, *args, **kwargs)

    monkeypatch.setattr(RepairFiles, "_file", lost)
    items = list(
        RepairFiles(service).check(
            songs, ["duration_header", *CHECK], workers=4, is_cancelled=lambda: False
        )
    )
    assert [item["path"] for item in items] == [str(song) for song in songs]
    assert items[0]["reason"] == "unreadable"


@WINDOWS
def test_a_song_that_is_only_online_is_named_and_never_opened(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading it would download it."""

    song = _music(tmp_path)
    _mark(song)
    listing = hidden.listing
    monkeypatch.setattr(
        hidden,
        "listing",
        lambda folder, stop: {
            name: marks | (OFFLINE if name == song.name else 0)
            for name, marks in listing(folder, stop).items()
        },
    )

    def opened(path: Path, *, write: bool) -> None:
        raise AssertionError(f"{path.name} was opened")

    monkeypatch.setattr(hidden, "held", opened)
    (item,) = service.preview_repair_files([song], repairs=CHECK)["items"]
    assert (item["status"], item["reason"]) == ("refused", "online_only")
    tool = RepairFilesTool((), 0, service_factory=lambda: service, blocker=lambda _: None)
    result = tool.audit(
        service, lambda *_: None, lambda: False, query={"scope": PLACE, "hidden_songs": True}
    )
    (row,) = [row for row in result.rows if Path(row.key) == song]
    assert not row.selectable
    assert "online" in tool.why(row).text


@WINDOWS
def test_a_song_with_a_second_name_is_named_as_no_ordinary_file(
    service: AutomationService, tmp_path: Path
) -> None:
    song = _music(tmp_path)
    _mark(song)
    os.link(song, tmp_path / "second name.mp3")
    (item,) = service.preview_repair_files([song], repairs=CHECK)["items"]
    assert (item["status"], item["reason"]) == ("refused", "not_a_regular_file")
    assert _is_hidden(song)


@WINDOWS
def test_a_song_in_a_hidden_folder_is_not_read(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _music(tmp_path)
    _mark(song)
    monkeypatch.setattr(hidden, "folder_marks", lambda _folder: HIDDEN)

    def read(*_args: Any) -> None:
        raise AssertionError("a song that stays as it is was read")

    monkeypatch.setattr(hidden, "identity", read)
    (item,) = service.preview_repair_files([song], repairs=CHECK)["items"]
    assert (item["status"], item["reason"]) == ("refused", "hidden_by_name")


@WINDOWS
def test_a_song_whose_letter_case_a_person_changed_is_found(
    service: AutomationService, tmp_path: Path
) -> None:
    song = _music(tmp_path)
    song.rename(song.with_name("ONE.mp3"))
    (item,) = service.preview_repair_files([song], repairs=CHECK)["items"]
    assert item["status"] == "not_needed", item


@WINDOWS
def test_how_often_one_song_is_read(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a share each read of a song is a transfer. The mark itself needs none."""

    song = _music(tmp_path)
    _mark(song)
    reads: Counter[str] = Counter()
    content = exact_files.descriptor_content

    def counted(fd: int, *args: Any, **kwargs: Any) -> Any:
        reads["held"] += 1
        return content(fd, *args, **kwargs)

    plan = service.preview_repair_files([song], repairs=CHECK)
    monkeypatch.setattr(exact_files, "descriptor_content", counted)
    service.execute_repair_files([song], repairs=CHECK, confirmation_id=plan["confirmation_id"])
    assert reads["held"] == 1  # the look right before the run


@WINDOWS
def test_each_hidden_song_is_progress_and_cancel_works_between_two(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = [_music(tmp_path), _music(tmp_path, "two.mp3")]
    for song in songs:
        _mark(song)
    identity, read, stopped = hidden.identity, [], []

    def reading(path: Path, fd: int) -> dict[str, Any]:
        read.append(path)
        return identity(path, fd)

    monkeypatch.setattr(hidden, "identity", reading)
    items = RepairFiles(service).check(songs, CHECK, workers=4, is_cancelled=lambda: bool(stopped))
    assert next(items)["status"] == "ready"
    assert read == songs[:1]
    stopped.append(True)
    assert list(items) == [] and read == songs[:1]


@WINDOWS
def test_the_check_gives_way_to_the_window(
    service: AutomationService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A library of 300,000 songs is a long loop beside a window that wants to draw."""

    pauses: list[int] = []
    monkeypatch.setattr(gui_yield, "pause_for_gui", lambda: pauses.append(1))
    songs = [_music(tmp_path), _music(tmp_path, "two.mp3")]
    items = RepairFiles(service).check(songs, CHECK, workers=1, is_cancelled=lambda: False)
    assert [item["reason"] for item in items] == ["visible", "visible"]
    assert len(pauses) >= 2 * len(songs)  # each name of the listing, and each song


# -- when BeatNeat changed the song ----------------------------------------------------------------


def _named_song(service: AutomationService, folder: Path, name: str) -> Path:
    song = folder / name
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Tideline"]))
    tags.add(TPE1(encoding=3, text=["The Alders"]))
    tags.add(TPE2(encoding=3, text=["The Alders"]))
    tags.add(TALB(encoding=3, text=["Coastlines"]))
    tags.save(song, v2_version=3)
    now = song.stat()
    with service.session_factory.begin() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=song, size_bytes=now.st_size, modified_time_ns=now.st_mtime_ns, status="ok"
        )
        inventory.mark_inspected(
            path=song, status="ok", error_message=None, title="Tideline", artist="The Alders",
            album="Coastlines", album_artist="The Alders", track_number=None, track_total=None,
            disc_number=None, disc_total=None, year=None, date=None, genre=None, artwork_count=0,
            duration_seconds=4.0, bitrate=192000, sample_rate=44100, channels=2,
        )  # fmt: skip
    return song


def _sha(path: Path) -> str:
    return exact_files.named_content(path)[1]


def _today() -> str:
    return date.today().isoformat()


def test_a_rename_from_review_is_named(service: AutomationService, tmp_path: Path) -> None:
    song = _named_song(service, tmp_path / "Music", "tideline.mp3")
    renames = FilenameRenameService(service.session_factory)
    preview = renames.preview(
        (song,),
        naming_template="{artist} - {title}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )
    receipt = renames.execute(preview.plan, confirmation_id=preview.plan.plan_id)
    target = song.with_name("The Alders - Tideline.mp3")
    assert receipt and target.is_file()
    sha = _sha(target)
    assert changed_days(service.session_factory, {str(target): sha}) == {str(target): _today()}
    # The same name with other bytes is not the song that was renamed, and nobody has the old name.
    assert changed_days(service.session_factory, {str(target): "0" * 64}) == {}
    assert changed_days(service.session_factory, {str(song): sha}) == {}


@pytest.mark.parametrize("name", ["Renamed.mp3", "ONE.mp3"])
def test_a_rename_of_the_whole_library_is_named_also_when_only_the_letter_case_changed(
    service: AutomationService, tmp_path: Path, name: str
) -> None:
    """Most songs that 0.9.2 to 0.9.10 left hidden on a share got another letter case."""

    song = _music(tmp_path)
    target = song.with_name(name)
    if check_eligibility(song, target) is not None:
        pytest.skip("This drive can't prove a move without a copy, so BeatNeat never makes one.")
    member = capture_member_quick("song", song, target, ordinal=0)
    plan = album_plan("the-alders/coastlines", song.parent, [member])  # type: ignore[list-item]
    assert isinstance(plan, AlbumMovePlan)
    moved = MoveWithoutCopy(service.session_factory, projection=None).execute(
        plan, operation_id=uuid4().hex
    )
    assert moved.outcome == "committed"
    assert name in os.listdir(song.parent)
    days = changed_days(service.session_factory, {str(target): _sha(target)})
    assert days == {str(target): _today()}


def test_no_claim_when_no_journal_knows_the_song(
    service: AutomationService, tmp_path: Path
) -> None:
    """The journals don't hold every kind of change, so the page never says there was none."""

    from beatneat.ui import review_messages as words

    song = _music(tmp_path)
    assert changed_days(service.session_factory, {str(song): _sha(song)}) == {}
    assert "no record" not in words.REPAIR_FILES_HIDDEN_UNKNOWN()


# -- Activity --------------------------------------------------------------------------------------


@WINDOWS
def test_many_songs_are_one_row_whose_undo_takes_them_all_after_a_restart(tmp_path: Path) -> None:
    """A row for each song would leave the older ones without a way back: Activity lists 200."""

    songs = [_song(tmp_path, f"{number}.mp3") for number in range(3)]
    with closing(_service(tmp_path)) as first:
        for song in songs:
            _mark(song)
        assert _repair(first, *songs)["repaired_count"] == 3
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        (row,) = _lossless_repair_entries(service.session_factory)
        assert (row.count, len(row.undo_parts), row.outcome) == (3, 3, "done")
        assert row.undo_operation_id and "Hidden" in row.title
        title, detail = entry_words(row)
        assert "Hidden" in title and "2" in detail
        ids = set(row.operation_ids)
        spec = tool_undo_spec(row)
        assert spec is not None and len(spec.rows) == 3
        undone = service.undo_lossless_repairs(run_id=row.undo_operation_id)
        assert undone["undone_count"] == 3
        assert _notice(row, undone) == ("Put the Hidden mark back", {row.undo_operation_id, *ids})
        assert all(map(_is_hidden, songs))
        (row,) = _lossless_repair_entries(service.session_factory)
        assert row.outcome == "undone" and row.undo_operation_id is None


def _notice(row: ActivityEntry, result: dict[str, Any]) -> tuple[str, set[str]]:
    """What the window says after this Undo, and which changes a tool page must not offer again."""

    said: list[str] = []
    told: set[str] = set()
    window = SimpleNamespace(
        tools_wiring=SimpleNamespace(
            after_tool_write=lambda _source: None, undone_in_activity=told.update
        ),
        shell=SimpleNamespace(announce=lambda _title, detail="", **_more: said.append(detail)),
        report_media_server_refresh=lambda _refresh: None,
    )
    controller = SimpleNamespace(
        _closed=False,
        _undo_entry=row,
        _window=window,
        workspace=SimpleNamespace(forget_detail=lambda _key: None, show_notice=lambda _text: None),
        mark_stale=lambda: None,
        update_undo_state=lambda: None,
        open_latest=lambda: None,
        _finish_picture_job=lambda: None,
        _plex_after=lambda _phase, _result: ("", None),
    )
    ActivityController._on_tool_undone(
        controller,  # type: ignore[arg-type]
        str(row.undo_operation),
        result,
    )
    return said[0], told


@WINDOWS
def test_other_repairs_of_the_same_run_have_one_row_each(tmp_path: Path) -> None:
    """One run of Repair files can hold hidden songs and other repairs, which name no group."""

    songs = [_song(tmp_path, f"{number}.mp3") for number in range(2)]
    with closing(_service(tmp_path)) as service:
        for song in songs:
            _mark(song)
        _repair(service, *songs)
        journal: Any = service._audio_repairs()._journal()
        journal.append(
            NewJournalEvent(
                entry_id=uuid4().hex,
                event_type="STARTED",
                run_id=_entries(service, songs[0])[0].run_id,
                scope=str(songs[0]),
                message="Header.",
                details={"kind": "duration_header"},
            )
        )
        rows = _lossless_repair_entries(service.session_factory)
        assert len(rows) == 3 and all(row.count == 1 for row in rows)
