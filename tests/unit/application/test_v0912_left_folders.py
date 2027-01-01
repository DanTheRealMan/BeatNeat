"""0.9.12: what a stopped program left in hidden folders is found and settled, or named.

The programs here really end (``os._exit``) at each step. The next start puts back or finishes
what the journal proves. It never deletes a file that nobody can place: it names the folder once.
"""

from __future__ import annotations

import errno
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v099_conversion_drive_away import CONVERTED, ENTRY, Library

from beatneat.application import volume_reachability
from beatneat.application.activity_feed import read_activity
from beatneat.application.format_conversion_transactions import FormatConversionTransactions
from beatneat.application.scan_service import ScanService
from beatneat.application.transaction_recovery import (
    TransactionRecoverySummary,
    recover_media_transactions,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.filesystem import work_folder_notes as notes
from beatneat.filesystem.work_folder_notes import WorkFolderNote

SONG = b"a song of the person"
POSIX = pytest.mark.skipif(
    sys.platform not in {"linux", "darwin"}, reason="only there a removal has a private folder"
)


@pytest.fixture(autouse=True)
def _no_notes_afterwards(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(notes, "_folder", None)


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Library:
    return Library(tmp_path, monkeypatch, "Track.wav")


def _start(library: Library) -> TransactionRecoverySummary:
    return recover_media_transactions(library.factory)


def _scan(library: Library, *, hidden: bool = False) -> None:
    ScanService(
        library.factory, inspector=lambda _path: {"status": "ok"}, include_hidden_folders=hidden
    ).scan(OperationScope(roots=(ScanRoot(library.drive),), selected_files=()))


def _kept() -> list[WorkFolderNote]:
    return notes.notes()


def _hidden(place: Path) -> list[Path]:
    return [*place.rglob(".convert-*"), *place.rglob(".beatneat-recovery-*")]


def _private(place: Path, number: int = 1) -> Path:
    folder = place / f".beatneat-recovery-{number:032x}"
    folder.mkdir(mode=0o700)
    return folder


# ---- conversions --------------------------------------------------------------------------------

_CONVERSION = r"""
import os, sys
from pathlib import Path
import pytest
from tests.unit.application import test_v099_conversion_drive_away as made
from beatneat.application import format_conversion_transactions as conversions
from beatneat.db.plex_repair_journal import RepairJournal

step = sys.argv[2]
library = made.Library(Path(sys.argv[1]), pytest.MonkeyPatch(), "Track.wav")

def ends_after(owner, name, when=lambda *a, **k: True):
    real = getattr(owner, name)
    def hook(*args, **options):
        result = real(*args, **options)
        if when(*args, **options):
            os._exit(31)
        return result
    setattr(owner, name, hook)

if step == "folder":
    ends_after(Path, "mkdir", lambda path, *a, **k: path.name.startswith(".convert-"))
elif step == "new file":
    ends_after(made.FakeCodec, "encode")
elif step in {"STARTED", "STAGED", "COMMITTED"}:
    ends_after(RepairJournal, "append", lambda _j, event, **k: event.event_type == step)
elif step == "original":
    ends_after(conversions, "_remove_verified_source")
elif step == "in place":
    ends_after(conversions, "_publish_without_replace")
elif step == "folder gone":
    ends_after(conversions, "_remove_empty_stage_folder")
library.convert()
"""


@pytest.mark.parametrize(
    "step",
    [
        "STARTED",
        "folder",
        "new file",
        "STAGED",
        "original",
        "in place",
        "folder gone",
        "COMMITTED",
    ],
)
def test_a_killed_conversion_leaves_no_hidden_folder(tmp_path: Path, step: str) -> None:
    ended = subprocess.run(
        [sys.executable, "-c", _CONVERSION, str(tmp_path), step],
        cwd=Path(__file__).parents[3],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert ended.returncode == 31, ended.stderr
    summary = recover_media_transactions(
        create_session_factory(create_database(tmp_path / "test.sqlite"))
    )
    drive = tmp_path / "Music"
    assert not _hidden(drive) and not summary.hidden_folders_left
    (song,) = drive.iterdir()
    assert (song.suffix == ".flac") is (step in {"in place", "folder gone", "COMMITTED"})


@pytest.mark.parametrize("long_ago", [True, False], ids=["long ago", "just now"])
def test_the_folder_of_a_conversion_that_ended_is_cleared(
    library: Library, monkeypatch: pytest.MonkeyPatch, long_ago: bool
) -> None:
    """A start looks for the folders of the last conversions. A scan finds the older ones."""

    library.convert()
    assert library.is_converted()
    folder = library.drive / f".convert-{ENTRY}"
    folder.mkdir(mode=0o700)
    (folder / ".audio.flac").write_bytes(b"half a song")
    if long_ago:
        monkeypatch.setattr(
            FormatConversionTransactions, "clear_hidden", lambda *_a, **_options: None
        )
        assert not _start(library).hidden_folders_left  # nobody knows of it yet
        assert folder.exists()
        _scan(library)
        assert [note.place for note in _kept()] == [folder]

    assert not _start(library).hidden_folders_left

    assert library.is_converted() and not folder.exists() and not _kept()
    kept = [path.read_bytes() for path in library.root.rglob("*.flac")]
    assert b"half a song" in kept  # not deleted: it is in the recovery folder


def test_a_file_of_somebody_else_keeps_such_a_folder(library: Library) -> None:
    library.convert()
    folder = library.drive / f".convert-{ENTRY}"
    folder.mkdir()
    foreign = folder / "notes.txt"
    foreign.write_bytes(b"somebody else's")
    assert _start(library).hidden_folders_left == (str(folder),)
    assert foreign.read_bytes() == b"somebody else's"


def test_a_conversion_that_cannot_clear_its_folder_notes_it(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another program looks into the folder at the end of the conversion."""

    _start(library)
    real = Path.rmdir

    def busy(path: Path) -> None:
        if path.name.startswith(".convert-"):
            raise PermissionError(13, "The folder is in use", str(path))
        real(path)

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "rmdir", busy)
        library.convert()
    (note,) = _kept()
    assert note.place.is_dir()
    _start(library)
    assert library.is_converted() and not _kept()


# ---- folders in no journal ----------------------------------------------------------------------


def test_a_folder_that_no_journal_knows_is_named_once_and_stays(library: Library) -> None:
    unknown = library.drive / f".convert-{'a' * 32}"
    unknown.mkdir()
    (unknown / ".audio.flac").write_bytes(CONVERTED)
    private = _private(library.drive)
    (private / "Song.mp3").write_bytes(SONG)
    empty = _private(library.drive, 2)
    _start(library)
    _scan(library)

    left = _start(library).hidden_folders_left

    assert left == tuple(sorted(map(str, (unknown, private))))
    assert (unknown / ".audio.flac").read_bytes() == CONVERTED
    assert (private / "Song.mp3").read_bytes() == SONG
    assert not empty.exists()
    (row,) = [
        entry
        for entry in read_activity(library.factory).entries
        if entry.title == "Hidden folders left by a stopped change"
    ]
    assert [track.title for track in row.tracks] == [private.name, unknown.name]
    assert all(place in track.detail for place, track in zip(left, row.tracks, strict=True))

    assert _start(library).hidden_folders_left == ()
    _scan(library)
    assert _start(library).hidden_folders_left == ()  # a scan does not make it news again
    (private / "Song.mp3").unlink()
    private.rmdir()
    _start(library)
    assert [note.place for note in _kept()] == [unknown]


def test_recovery_reaches_every_note(tmp_path, monkeypatch):
    notes.keep_beside(tmp_path / "test.db")
    backlog = [WorkFolderNote(tmp_path / str(n), told=True) for n in range(1000)]
    last = WorkFolderNote(tmp_path / "last", "track.flac")
    monkeypatch.setattr(
        notes, "_read", lambda _root: iter([*backlog, last, WorkFolderNote(tmp_path)])
    )
    assert len(_kept()) == 1002
    assert last in _kept()


def test_recovery_lists_every_folder_in_activity(library):
    _start(library)
    for index in range(40):
        folder = _private(library.drive, index)
        (folder / "Track.mp3").write_bytes(SONG)
    _scan(library)
    left = _start(library).hidden_folders_left
    assert len(left) == 40
    tracks = [t.detail for e in read_activity(library.factory).entries for t in e.tracks]
    assert all(any(place in detail for detail in tracks) for place in left)
    assert all(note.told for note in _kept())


def test_failed_activity_rows_stay_pending(library, monkeypatch):
    from beatneat.application import tool_run_activity

    _start(library)
    folder = _private(library.drive)
    (folder / "Track.mp3").write_bytes(SONG)
    _scan(library)
    with monkeypatch.context() as scoped:
        scoped.setattr(tool_run_activity, "_append_summary", lambda *args: None)
        assert _start(library).hidden_folders_left == (str(folder),)
        assert not _kept()[0].told
    assert _start(library).hidden_folders_left == (str(folder),)


def test_activity_round_trips_long_and_unusual_places(library):
    from beatneat.application.tool_run_activity import record_places

    detail = "Directory  ⇒  ‖ " + ("Long folder/" * 80)
    assert record_places(
        library.factory,
        tool="Recovery",
        title="Check folders",
        summary="One folder",
        entries=[("Folder", detail)],
    ) == {0}
    assert any(
        track.detail == detail
        for row in read_activity(library.factory).entries
        for track in row.tracks
    )


def test_recovery_names_unreadable_folder_and_song(library, monkeypatch):
    folder, place = _held(library)
    real = Path.iterdir

    def denied(path):
        if path == folder:
            raise PermissionError
        return real(path)

    monkeypatch.setattr(Path, "iterdir", denied)
    assert _start(library).hidden_folders_left == (str(folder),)
    tracks = [t.detail for e in read_activity(library.factory).entries for t in e.tracks]
    assert any(str(folder / place.name) in detail and "access" in detail for detail in tracks)
    assert not place.exists()


def test_recovery_asks_a_missing_drive_once(library, monkeypatch):
    _start(library)
    for index in range(5):
        notes.found(library.drive / str(index) / f".convert-{index:032x}")
    calls = []
    monkeypatch.setattr(
        volume_reachability, "volume_answers", lambda root, **kw: calls.append(root) or False
    )
    assert len(_start(library).hidden_folders_left) == 5
    assert len(calls) == 1


def test_recovery_explains_unavailable_destination(library, monkeypatch):
    from beatneat.application import format_conversion_transactions as conversions

    library.convert()
    folder = library.drive / f".convert-{ENTRY}"
    folder.mkdir()
    staged = folder / ".audio.flac"
    staged.write_bytes(SONG)
    monkeypatch.setattr(conversions, "set_aside_interrupted_stage", lambda **kwargs: None)
    assert _start(library).hidden_folders_left == (str(folder),)
    assert staged.read_bytes() == SONG
    assert any(
        "recovery folder" in t.detail
        for e in read_activity(library.factory).entries
        for t in e.tracks
    )


def test_a_broken_letter_does_not_lose_this_page_or_repeat_it(library, monkeypatch):
    from beatneat.application import left_folders

    _start(library)
    odd = library.drive / "odd\udc80" / (".convert-" + "a" * 32)
    ordinary = library.drive / (".convert-" + "b" * 32)
    with notes.scan() as add:
        add(str(odd))
        add(str(ordinary))
    monkeypatch.setattr(left_folders, "_is_there", lambda *_: True)
    monkeypatch.setattr(left_folders, "_settled", lambda *_: False)
    assert set(_start(library).hidden_folders_left) == {str(odd), str(ordinary)}
    assert _start(library).hidden_folders_left == ()
    tracks = [
        track.detail for row in read_activity(library.factory).entries for track in row.tracks
    ]
    assert all(any(str(path) in detail for detail in tracks) for path in (odd, ordinary))


def test_a_folder_can_be_compared_when_the_drive_returns(library, monkeypatch):
    _start(library)
    folder = _private(library.drive)
    (folder / "Track.mp3").write_bytes(SONG)
    _scan(library)
    with monkeypatch.context() as scoped:
        scoped.setattr(volume_reachability, "volume_answers", lambda *_a, **_k: False)
        assert _start(library).hidden_folders_left == (str(folder),)
        assert _start(library).hidden_folders_left == ()
    _start(library)
    assert _start(library).hidden_folders_left == ()
    details = [
        t.detail
        for e in read_activity(library.factory).entries
        for t in e.tracks
        if str(folder) in t.detail
    ]
    assert sum("Compare" in detail for detail in details) == 1


def test_recovery_failure_repeats_notice(library, monkeypatch):
    from beatneat.application import transaction_recovery

    folder = _private(library.drive)
    (folder / "Track.mp3").write_bytes(SONG)
    _start(library)
    _scan(library)

    def fail(*args, **kwargs):
        raise RuntimeError("later part")

    with monkeypatch.context() as scoped:
        scoped.setattr(transaction_recovery, "recover_companion_removals", fail)
        for _ in range(3):
            with pytest.raises(RuntimeError):
                _start(library)
    assert _start(library).hidden_folders_left == (str(folder),)
    assert _start(library).hidden_folders_left == ()
    assert (
        sum(
            str(folder) in t.detail
            for e in read_activity(library.factory).entries
            for t in e.tracks
        )
        == 1
    )


def test_recovery_records_both_moves(library):
    library.convert()
    folder, place = _held(library)
    stage = library.drive / f".convert-{ENTRY}"
    stage.mkdir(mode=0o700)
    (stage / ".audio.flac").write_bytes(SONG)
    assert _start(library).held_files_returned == 1
    assert not folder.exists() and not stage.exists()
    details = [t.detail for e in read_activity(library.factory).entries for t in e.tracks]
    assert any(str(place) in line for line in details)
    assert any(str(library.root) in line and ".flac" in line for line in details)


@pytest.mark.parametrize("damaged", [b"unfinished", bytes(200)], ids=["cut off", "zeros"])
def test_a_damaged_scan_list_stops_no_start_and_no_scan(library, tmp_path, damaged):
    """A start that fails lets nothing be written, and every later start read the same list."""
    folder, place = _held(library)
    index = tmp_path / notes.FOLDER_NAME / "sightings"
    index.write_bytes(damaged)
    result = recover_media_transactions(library.factory, collect_failures=True)
    assert result.held_files_returned == 1 and place.read_bytes() == SONG
    assert not folder.exists() and not result.step_failures
    assert index.with_name("sightings.damaged").read_bytes() == damaged

    left = _private(library.drive, 2)
    (left / "Song.mp3").write_bytes(SONG)
    index.write_bytes(damaged)
    _scan(library)
    assert [note.place for note in _kept()] == [left]
    assert _start(library).hidden_folders_left == (str(left),)
    assert not _start(library).hidden_folders_left


@pytest.mark.parametrize("step", ["read_bytes", "replace"])
def test_a_scan_list_in_use_stops_no_start_and_no_scan(library, tmp_path, monkeypatch, step):
    left = _private(library.drive)
    (left / "Song.mp3").write_bytes(SONG)
    _start(library)
    _scan(library)
    saved = (tmp_path / notes.FOLDER_NAME / "sightings").read_bytes()
    real = getattr(Path, step)

    def held(path, *args):
        if path.name.startswith("sightings"):
            raise PermissionError(errno.EACCES, "in use", str(path))
        return real(path, *args)

    with monkeypatch.context() as patch:
        patch.setattr(Path, step, held)
        found = _start(library).hidden_folders_left
        assert found == (() if step == "read_bytes" else (str(left),))
        _private(library.drive, 2)
        _scan(library)
    assert (tmp_path / notes.FOLDER_NAME / "sightings").read_bytes() == saved
    assert _start(library).hidden_folders_left == (str(left),)
    assert not _start(library).hidden_folders_left


def test_recovery_scan_batches_sightings(tmp_path, monkeypatch):
    notes.keep_beside(tmp_path / "test.db")
    writes = []
    monkeypatch.setattr(os, "fsync", writes.append)
    notes.found(tmp_path / f".convert-{1:032x}")
    assert not writes
    assert len(_kept()) == 1
    notes.write(WorkFolderNote(tmp_path / "held", "track.flac"))
    assert writes


def test_a_scan_of_hidden_folders_takes_no_song_from_there(library: Library) -> None:
    (_private(library.drive) / "Song.mp3").write_bytes(SONG)
    _start(library)
    _scan(library, hidden=True)
    from sqlalchemy import select

    from beatneat.db.models import InventoryRecordModel

    with library.factory() as session:
        found = session.scalars(select(InventoryRecordModel.filename)).all()
    assert "Song.mp3" not in found


# ---- files held by a stopped removal ------------------------------------------------------------


def _held(library: Library, *, here: bool = True) -> tuple[Path, Path]:
    """A removal that stopped while its file waited: the folder and the place of the file."""

    _start(library)
    folder, place = _private(library.drive), library.drive / "Song.mp3"
    held = folder / place.name
    held.write_bytes(SONG)
    status = held.stat()
    notes.write(WorkFolderNote(folder, place.name, status.st_size, status.st_mtime_ns))
    if not here:
        held.unlink()
    return folder, place


def test_a_held_file_goes_back_to_its_place(library: Library) -> None:
    folder, place = _held(library)
    summary = _start(library)
    assert (summary.held_files_returned, summary.hidden_folders_left) == (1, ())
    assert place.read_bytes() == SONG
    assert not folder.exists() and not _kept()


def test_a_held_file_of_a_conversion_goes_back_before_the_conversion_is_settled(
    library: Library,
) -> None:
    library.convert()
    _start(library)
    hidden = library.drive / f".convert-{ENTRY}"
    hidden.mkdir(mode=0o700)
    folder = _private(hidden)
    stage = folder / ".audio.flac"
    stage.write_bytes(b"half a song")
    status = stage.stat()
    notes.write(WorkFolderNote(folder, stage.name, status.st_size, status.st_mtime_ns))
    notes.found(hidden)

    assert _start(library).held_files_returned == 1

    assert library.is_converted() and not hidden.exists() and not _kept()


def test_a_removal_that_was_done_needs_only_its_folder_cleared(library: Library) -> None:
    folder, place = _held(library, here=False)
    summary = _start(library)
    assert (summary.held_files_returned, summary.hidden_folders_left) == (0, ())
    assert not folder.exists() and not place.exists() and not _kept()


def test_a_held_file_that_has_its_place_already_goes(library: Library) -> None:
    """The return stopped after the copy at its place was whole."""

    folder, place = _held(library)
    place.write_bytes(SONG)
    assert _start(library).held_files_returned == 1
    assert place.read_bytes() == SONG
    assert not folder.exists() and not _kept()


@pytest.mark.parametrize("what", ["the place has another file", "it changed", "another file"])
def test_what_the_note_does_not_prove_stays_and_is_named(library: Library, what: str) -> None:
    folder, place = _held(library)
    if what == "the place has another file":
        place.write_bytes(b"another song")
    elif what == "it changed":
        (folder / place.name).write_bytes(b"other bytes")
    else:
        (folder / "zz notes.txt").write_bytes(b"somebody else's")
    before = {path: path.read_bytes() for path in library.drive.rglob("*") if path.is_file()}

    summary = _start(library)

    assert (summary.held_files_returned, summary.hidden_folders_left) == (0, (str(folder),))
    assert before == {
        path: path.read_bytes() for path in library.drive.rglob("*") if path.is_file()
    }
    assert _start(library).hidden_folders_left == ()


def test_a_drive_that_is_away_keeps_the_note(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, place = _held(library)
    with monkeypatch.context() as scoped:
        scoped.setattr(volume_reachability, "volume_answers", lambda *_a, **_k: False)
        assert _start(library).hidden_folders_left == (str(folder),)
    library.unplug()
    assert _start(library).hidden_folders_left == ()
    library.plug_in()
    assert [note.place for note in _kept()] == [folder]
    _start(library)
    assert place.read_bytes() == SONG


def test_a_note_that_was_cut_off_is_dropped(library: Library, tmp_path: Path) -> None:
    folder, _place = _held(library)
    (note,) = (tmp_path / notes.FOLDER_NAME).iterdir()
    note.write_bytes(note.read_bytes()[:20])
    note.with_suffix(".new").write_bytes(b"{")
    assert not _kept()
    assert not list((tmp_path / notes.FOLDER_NAME).iterdir())
    assert folder.is_dir()


def test_a_note_never_leads_out_of_its_folder(library: Library) -> None:
    _start(library)
    outside = library.drive / "Album"
    outside.mkdir()
    (outside / "Song.mp3").write_bytes(SONG)
    status = (outside / "Song.mp3").stat()
    notes.write(WorkFolderNote(outside, "Song.mp3", status.st_size, status.st_mtime_ns))
    private = _private(library.drive)
    (private / "Song.mp3").write_bytes(SONG)
    notes.write(WorkFolderNote(private, "../Song.mp3", len(SONG), 0))
    assert _start(library).hidden_folders_left == (str(private),)
    assert (outside / "Song.mp3").read_bytes() == SONG
    assert not (library.drive / "Song.mp3").exists()


# ---- a real removal on Linux and macOS ----------------------------------------------------------

_REMOVAL = r"""
import os, sys
from pathlib import Path
from beatneat.application import recovery_retirement as retirement
from beatneat.application.filesystem_safety import remove_verified_file_by_handle
from beatneat.filesystem import work_folder_notes as notes

database, song, step = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
notes.keep_beside(database)

def ends_after(owner, name):
    real = getattr(owner, name)
    def hook(*args, **options):
        real(*args, **options)
        if owner is not retirement.os or options.get("dir_fd") is not None:
            os._exit(31)
    setattr(owner, name, hook)

if step == "noted":
    ends_after(notes, "write")
elif step == "held":
    ends_after(retirement, "_take")
else:
    calls = {"folder": "mkdir", "removed": "unlink", "folder gone": "rmdir"}
    ends_after(retirement.os, calls[step])
remove_verified_file_by_handle(song, lambda descriptor: True)
"""


@POSIX
@pytest.mark.parametrize("step", ["noted", "folder", "held", "removed", "folder gone"])
def test_a_killed_removal_is_put_back_or_finished(library: Library, step: str) -> None:
    song = library.drive / "Song.mp3"
    song.write_bytes(SONG)
    database = library.root.with_name("test.sqlite")
    ended = subprocess.run(
        [sys.executable, "-c", _REMOVAL, str(database), str(song), step],
        cwd=Path(__file__).parents[3],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert ended.returncode == 31, ended.stderr
    summary = _start(library)
    assert summary.held_files_returned == (step == "held")
    assert not summary.hidden_folders_left and not _hidden(library.drive) and not _kept()
    assert song.exists() is (step in {"noted", "folder", "held"})


@POSIX
def test_a_removal_needs_its_note_and_leaves_none(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.filesystem_safety import remove_verified_file_by_handle

    song = library.drive / "Song.mp3"
    song.write_bytes(SONG)
    _start(library)

    def full(_note: WorkFolderNote) -> None:
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as scoped:
        scoped.setattr(notes, "write", full)
        with pytest.raises(OSError, match="No space"):
            remove_verified_file_by_handle(song, lambda _descriptor: True)
    assert song.read_bytes() == SONG and not _hidden(library.drive)
    seen: list[Any] = []

    def look(_descriptor: int) -> bool:
        seen.append([note.place.name for note in _kept()])
        return True

    assert remove_verified_file_by_handle(song, look)
    assert not song.exists() and not _hidden(library.drive) and not _kept()
    assert seen[0] == [] and len(seen[1]) == 1  # the note was there before the folder


# ---- what the person reads ----------------------------------------------------------------------


def test_the_desktop_and_the_server_name_the_places(capsys: pytest.CaptureFixture[str]) -> None:
    from beatneat import cli
    from beatneat.ui.desktop_writer import hidden_folders_message

    places = tuple(os.path.join("Music", f"{number}") for number in range(5))
    said = hidden_folders_message(places)
    assert "left 5 hidden folders" in said and "2 more" in said
    assert "compare" in said.lower() and "Activity" in said
    assert "left 1 hidden folder." in hidden_folders_message(places[:1])
    summary = TransactionRecoverySummary(
        0, 0, 0, 0, held_files_returned=2, hidden_folders_left=places
    )
    cli._print_recovery_summary("test", summary)
    printed = capsys.readouterr().err
    assert "put back 2 file(s)" in printed and printed.count("they stay, see Activity") == 5
