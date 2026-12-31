"""0.9.9: what a conversion or its Undo says of a song is what is really there.

The song was changed since, or deleted; another program wrote a file at the original's place; the
copy of the original is damaged; a file can't be read; the run's program is gone. A copy is never
advised to a path that has a file, and a file that is in the way is never touched.
"""

from __future__ import annotations

import errno
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.application.test_v099_conversion_drive_away import (
    CONVERTED,
    ENTRY,
    ORIGINAL,
    OTHER_FILE,
    RUN,
    Killed,
    Library,
    _as_before,
    _fail,
    _stop_at,
    _stuck,
    library,
)

from beatneat.application import activity_feed
from beatneat.application import format_conversion_transactions as conversions
from beatneat.application.activity_feed import read_activity, read_activity_detail
from beatneat.application.recovery_memo import RecoveryMemo
from beatneat.application.scan_service import ScanService
from beatneat.automation import measured_writes
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.domain.scope import OperationScope
from beatneat.ui.format_conversion_files import FileRow, with_results

assert library  # the fixture: one song, converted under another name or the same one
EDITED = CONVERTED + b" with other tags"


def _undo(library: Library) -> Any:
    return conversions.FormatConversionTransactions(library.factory).undo(ENTRY)


def _again(library: Library, how: str) -> None:
    _undo(library) if how == "Undo" else library.start()


def _hidden(library: Library) -> list[Path]:
    return list(library.drive.glob("*conversion-restore*"))


_AGAIN = pytest.mark.parametrize("how", ["Undo", "a start"])


# 1. Another program writes a file at the original's place while Undo copies.


@_AGAIN
def test_undo_never_says_it_is_done_when_another_file_has_the_place(
    library: Library, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    library.convert()
    # Written before the song goes: Linux can give a file made after that the song's file number.
    theirs = library.drive.parent / "Theirs.tmp"
    theirs.write_bytes(OTHER_FILE)
    with monkeypatch.context() as scoped:
        _stop_at(scoped, "taken away", False, lambda: theirs.rename(library.source) and None)
        undone = library.journaled.undo(ENTRY)
    (hidden,) = _hidden(library)

    assert undone.state == "UNDO_FAILED" and undone.outcome[conversions.SONG_AWAY] is True
    assert f'Another file is at "{library.source}" now, and it stays.' in undone.message
    assert f'"{library.backup}"' in undone.message and f'"{hidden}"' in undone.message
    assert "copy it to" not in undone.message
    for _time in range(2):
        library.start()
        assert library.entry() == undone
    assert _undo(library).message == undone.message
    assert library.source.read_bytes() == OTHER_FILE and hidden.read_bytes() == ORIGINAL

    library.source.rename(library.drive / "Theirs.bin")
    _again(library, how)

    assert library.entry().state == "UNDONE"
    assert library.files() == {library.source.name: ORIGINAL, "Theirs.bin": OTHER_FILE}


@pytest.mark.parametrize("library", ["Track.wav"], indirect=True)
def test_the_new_file_stays_when_another_one_comes_while_the_original_is_copied(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.convert()
    real = conversions._copy_from_stable_handle

    def copy(first: Path, second: Path) -> None:
        real(first, second)
        if second.parent == library.drive:
            library.source.write_bytes(OTHER_FILE)

    with monkeypatch.context() as scoped:
        scoped.setattr(conversions, "_copy_from_stable_handle", copy)
        undone = library.journaled.undo(ENTRY)
    assert undone.state == "UNDO_FAILED" and undone.message == (
        f'Undo changed nothing. The new version is at its place, "{library.target}". Another file '
        f'is at "{library.source}" now, and it stays. The original is in recovery at '
        f'"{library.backup}". Move that file to another place. Then choose Undo again.'
    )
    assert library.files() == {library.target.name: CONVERTED, library.source.name: OTHER_FILE}
    library.source.unlink()
    assert _undo(library).state == "UNDONE" and library.is_original()


# 2. The song was changed since the conversion.


def _edit(path: Path, *, in_place: bool) -> None:
    """A tag editor writes the file again, or puts a new one in its place."""

    if in_place:
        path.write_bytes(EDITED)
        return
    fresh = path.with_name("fresh.tmp")
    fresh.write_bytes(EDITED)
    fresh.replace(path)


@pytest.mark.parametrize("in_place", [True, False], ids=["the same file", "a new file"])
def test_undo_of_a_song_that_was_changed_since_says_so_and_keeps_it(
    library: Library, in_place: bool
) -> None:
    library.convert()
    _edit(library.target, in_place=in_place)

    undone = library.journaled.undo(ENTRY)

    assert undone.state == "UNDO_FAILED" and undone.message == (
        f'Undo changed nothing. The song at "{library.target}" was changed since the conversion, '
        f'so it stays. The original is in recovery at "{library.backup}". To use it, copy it to '
        "another name or folder."
    )
    assert conversions.SONG_AWAY not in undone.outcome
    library.start()
    assert library.entry() == undone
    assert library.files() == {library.target.name: EDITED}
    (entry,) = read_activity(library.factory).entries
    assert (entry.title, entry.outcome) == ("Converted 1 file to FLAC", "done")
    assert "waiting for recovery" not in entry.detail
    assert f'"{library.backup}"' in entry.tracks[0].detail
    row = conversions.FormatConversionTransactions(library.factory).journal.entry(ENTRY)
    assert row is not None
    document = {**row.document(), "gain_method": None}
    (shown,) = with_results(
        [FileRow(row.scope, str(library.target), "done")], [{**document, "stays": True}]
    )
    assert shown.state == "done" and shown.why == undone.message
    assert measured_writes._state_of(row) == "written"  # what the page of Audio leveling says


def _written_anew(path: Path) -> None:
    """What the Undo of a later change leaves: the same bytes in another file."""

    fresh = path.with_name("fresh.tmp")
    fresh.write_bytes(path.read_bytes())
    fresh.replace(path)


@pytest.mark.parametrize("refused", [False, True], ids=["first", "after a refused one"])
def test_undo_takes_the_new_version_whatever_its_file_number(
    library: Library, refused: bool
) -> None:
    """0.9.10: a later change of it was undone, so the song is another file with the same bytes."""

    library.convert()
    if refused:
        _edit(library.target, in_place=False)
        assert library.journaled.undo(ENTRY).state == "UNDO_FAILED"
        library.target.write_bytes(CONVERTED)
    _written_anew(library.target)
    assert _undo(library).state == "UNDONE" and library.is_original()
    saved = library.backup.with_name(f"converted{library.target.suffix}")
    assert saved.read_bytes() == CONVERTED


@pytest.mark.parametrize("before", [True, False], ids=["before", "after"])
def test_a_start_finishes_such_an_undo(
    library: Library, monkeypatch: pytest.MonkeyPatch, before: bool
) -> None:
    def ends() -> None:
        raise Killed

    library.convert()
    _written_anew(library.target)
    with monkeypatch.context() as scoped:
        _stop_at(scoped, "taken away", before, ends)
        with pytest.raises(Killed):
            _undo(library)
    library.start()
    assert library.entry().state == "UNDONE" and library.is_original()


def test_a_start_never_takes_a_copy_away_that_the_person_put_there(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the Undo that the person asks for goes by the bytes alone."""

    library.convert()
    _edit(library.target, in_place=False)
    assert library.journaled.undo(ENTRY).state == "UNDO_FAILED"
    library.target.write_bytes(CONVERTED)
    _written_anew(library.target)
    for _time in range(2):
        library.start()
        assert library.files() == {library.target.name: CONVERTED}


@pytest.mark.parametrize("kind", ["audio_leveling", None], ids=["leveling", "conversion"])
def test_a_refused_undo_names_the_change(library: Library, kind: str | None) -> None:
    library.convert()
    entry = library.entry()
    _edit(library.target, in_place=False)
    transactions = conversions.FormatConversionTransactions(library.factory)
    started = {**entry.started, **({"write_kind": kind} if kind else {})}
    now = transactions._now(replace(entry, started=started), undo=True)
    word = "leveling" if kind else "conversion"
    assert f"was changed since the {word}, so it stays." in now.sentences(puts_back=False)


def test_a_start_leaves_a_refused_undo_of_0_9_8_as_it_is(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.convert()
    _edit(library.target, in_place=False)
    with monkeypatch.context() as scoped:
        _as_before(scoped)
        refused = library.journaled.undo(ENTRY)
    assert refused.state == "UNDO_FAILED"
    library.start()
    assert library.entry() == refused
    (entry,) = read_activity(library.factory).entries
    assert entry.outcome == "done"


def test_a_song_that_was_changed_after_an_undo_with_a_full_disk_stays(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.convert()
    with monkeypatch.context() as scoped:
        _fail(
            scoped,
            "_copy_from_stable_handle",
            lambda path: path.parent == library.drive,
            errno.ENOSPC,
        )
        library.journaled.undo(ENTRY)
    _edit(library.target, in_place=False)
    assert "was changed since the conversion" in library.journaled.undo(ENTRY).message
    assert library.files() == {library.target.name: EDITED}


def test_a_start_keeps_the_changed_song_of_a_conversion_that_was_not_noted(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    def ends() -> None:
        raise Killed

    with monkeypatch.context() as scoped:
        _stop_at(scoped, "put in place", False, ends)
        with pytest.raises(Killed):
            library.convert()
    _edit(library.target, in_place=False)
    library.start()
    held = library.entry()
    assert held.state == "RECOVERY_REQUIRED"
    assert "was changed since the conversion" in held.message
    assert f'"{library.backup}"' in held.message and "Each start" not in held.message
    assert library.files() == {library.target.name: EDITED}
    (entry,) = read_activity(library.factory).entries
    assert (entry.title, entry.outcome) == ("Converted 1 file to FLAC", "done")
    library.start()
    assert library.entry() == held


# 3. The person deleted the new file.


def test_undo_puts_the_original_back_when_the_new_file_was_deleted(library: Library) -> None:
    library.convert()
    library.target.unlink()
    asked: list[Any] = []
    undone = library.journaled.undo(ENTRY, check_capacity=lambda *room: asked.append(room))
    assert (undone.state, undone.message) == (
        "UNDONE",
        "The conversion was undone. The new version was not at its place, so it may be there under "
        "another name.",
    )
    assert library.is_original() and not asked


def test_a_start_does_what_the_row_of_that_undo_promised(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.convert()
    library.target.unlink()
    with monkeypatch.context() as scoped:
        _fail(
            scoped,
            "_copy_from_stable_handle",
            lambda path: path.parent == library.drive,
            errno.ENOSPC,
        )
        undone = library.journaled.undo(ENTRY)
    assert undone.state == "UNDO_FAILED"
    assert "Neither file is at its place now." in undone.message
    assert "Each start of BeatNeat tries to put it back." in undone.message
    assert f'"{library.source}" yourself' in undone.message
    library.start()
    assert library.entry().state == "UNDONE" and library.is_original()


def test_a_start_finishes_such_an_undo_of_0_9_8(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.convert()
    ScanService(library.factory, inspector=lambda _path: {"status": "ok"}).scan(
        OperationScope(roots=(), selected_files=(library.target,))
    )
    library.target.unlink()
    with monkeypatch.context() as scoped:
        _as_before(scoped)
        _fail(scoped, "_publish_without_replace", lambda path: path == library.source, 5)
        assert library.journaled.undo(ENTRY).state == "UNDO_FAILED"
    for path in _hidden(library):
        path.unlink()
    library.start()
    assert library.entry().state == "UNDONE" and library.is_original()


# 4. No copy of the original is whole, and the checked new file waits in its hidden folder.


def _only_new(library: Library, monkeypatch: pytest.MonkeyPatch, *, gone: bool) -> Path:
    _stuck(library, monkeypatch)
    for path in _hidden(library):
        path.unlink()
    if gone:
        library.backup.unlink()
    else:
        library.backup.write_bytes(b"x" * len(ORIGINAL))
    (hidden,) = [path for path in library.drive.rglob("*.flac") if path.parent != library.drive]
    return hidden


@pytest.mark.parametrize("gone", [True, False], ids=["gone", "damaged"])
@_AGAIN
def test_the_only_whole_file_gets_its_place(
    library: Library, monkeypatch: pytest.MonkeyPatch, gone: bool, how: str
) -> None:
    _only_new(library, monkeypatch, gone=gone)
    if how == "a start":
        library.start()
    finished = library.entry() if how == "a start" else None
    if finished is not None:
        assert finished.state == "COMMITTED"
        assert f'"{library.backup}" is gone or damaged' in finished.message
        (entry,) = read_activity(library.factory).entries
        assert entry.outcome == "done" and "originals kept" not in entry.detail
        assert "is gone or damaged" in entry.tracks[0].detail
        assert "is gone or damaged" in read_activity_detail(library.factory, entry).tracks[0].detail
    undone = _undo(library)
    assert undone.state == "UNDO_FAILED"
    assert f'The new version is at its place, "{library.target}".' in undone.message
    assert f'"{library.backup}" is gone or damaged' in undone.message
    assert library.is_converted()


def test_the_only_whole_file_is_named_and_kept_when_it_cannot_get_its_place(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    hidden = _only_new(library, monkeypatch, gone=False)
    with monkeypatch.context() as scoped:
        _fail(scoped, "_publish_without_replace", lambda path: path == library.target, 5)
        for _time in range(2):
            library.start()
            assert library.entry().state == "RECOVERY_REQUIRED"
            assert f'"{hidden}"' in library.entry().message
            assert hidden.read_bytes() == CONVERTED
    library.start()
    assert library.entry().state == "COMMITTED" and library.is_converted()


# 5. A file can't be read, or the drive answers without its files.


def _locked(monkeypatch: pytest.MonkeyPatch, locked: Path) -> None:
    real = conversions.capture_file_identity

    def capture(path: Path) -> Any:
        if path == locked:
            raise PermissionError(errno.EACCES, "The file is in use", str(path))
        return real(path)

    monkeypatch.setattr(conversions, "capture_file_identity", capture)


@_AGAIN
def test_undo_names_the_file_that_could_not_be_read(
    library: Library, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, how: str
) -> None:
    library.convert()
    with monkeypatch.context() as scoped:
        _locked(scoped, library.target)
        undone = library.journaled.undo(ENTRY)
        library.start(RecoveryMemo(tmp_path / "judged.json"))
        assert library.entry() == undone
    assert undone.state == "UNDO_FAILED" and conversions.SONG_AWAY not in undone.outcome
    assert (
        f'The new version is at its place, "{library.target}", but it could not be read now.'
        in undone.message
    )
    assert f'The original is in recovery at "{library.backup}".' in undone.message
    (entry,) = read_activity(library.factory).entries
    assert entry.outcome == "done"
    if how == "Undo":
        assert _undo(library).state == "UNDONE" and library.is_original()
        return
    library.start(RecoveryMemo(tmp_path / "judged.json"))
    assert library.entry().message == (
        f'Undo changed nothing. The new version is at its place, "{library.target}". The original '
        f'is in recovery at "{library.backup}".'
    )


def test_a_conversion_whose_new_file_was_locked_at_a_start_is_finished_by_the_next(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    def ends() -> None:
        raise Killed

    with monkeypatch.context() as scoped:
        _stop_at(scoped, "put in place", False, ends)
        with pytest.raises(Killed):
            library.convert()
    with monkeypatch.context() as scoped:
        _locked(scoped, library.target)
        library.start()
    held = library.entry()
    assert held.state == "RECOVERY_REQUIRED"
    assert f'"{library.target}", but it could not be read now' in held.message
    assert f'The original is in recovery at "{library.backup}".' in held.message
    library.start()
    assert library.entry().state == "COMMITTED" and library.is_converted()


def test_a_row_is_corrected_when_the_files_of_a_drive_are_back(library: Library) -> None:
    library.convert()
    library.unplug()
    library.gone = False  # the drive answers, without its files
    undone = library.journaled.undo(ENTRY)
    assert undone.state == "UNDO_FAILED" and undone.outcome[conversions.SONG_AWAY] is True
    assert f'The folder "{library.drive}" is not there now.' in undone.message
    assert "copy it to" not in undone.message
    library.plug_in()
    library.start()
    corrected = library.entry()
    assert f'The new version is at its place, "{library.target}".' in corrected.message
    assert conversions.SONG_AWAY not in corrected.outcome
    assert library.is_converted()
    library.start()
    assert library.entry() == corrected
    assert _undo(library).state == "UNDONE" and library.is_original()


# 6. A run whose program is gone.


@pytest.fixture
def program() -> Iterator[subprocess.Popen[bytes]]:
    """The program that ran the conversion."""

    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    yield child
    if child.poll() is None:
        child.communicate(b"\n", timeout=60)


def _note_run(library: Library, pid: int) -> None:
    with library.factory.begin() as session:
        OperationRunRepository(session.connection()).insert(
            run_id=RUN,
            operation="library.convert_formats.execute",
            lane=None,
            status="running",
            transport="http",
            arguments={},
            items=(),
            owner=f"{socket.gethostname()}:{pid}:0123abcd",
            owner_process_id=pid,
            progress={},
        )


@pytest.mark.parametrize("stopped", ["conversion", "Undo"])
def test_a_run_whose_program_ended_is_interrupted_and_can_be_undone(
    library: Library,
    monkeypatch: pytest.MonkeyPatch,
    program: subprocess.Popen[bytes],
    stopped: str,
) -> None:
    def ends() -> None:
        raise Killed

    if stopped == "Undo":
        library.convert()
    with monkeypatch.context() as scoped:
        _stop_at(scoped, "taken away", False, ends)
        with pytest.raises(Killed):
            library.convert() if stopped == "conversion" else library.journaled.undo(ENTRY)
    _note_run(library, program.pid)
    if stopped == "conversion":
        (entry,) = read_activity(library.factory).entries
        assert entry.outcome == "running"
        with pytest.raises(ValueError, match="still running"):
            _undo(library)
    program.communicate(b"\n", timeout=60)
    library.unplug()

    library.start()  # the drive is away: nothing can be settled

    monkeypatch.setattr(activity_feed, "_UNDO_TAKES", timedelta(0))
    (entry,) = read_activity(library.factory).entries
    assert (entry.title, entry.outcome) == ("Conversion to FLAC was interrupted", "interrupted")
    assert f'"{library.backup}"' in entry.tracks[0].detail
    (offered,) = read_activity_detail(library.factory, entry).undo_items
    assert offered.operation_id == ENTRY
    with pytest.raises(ValueError, match="Connect the drive"):
        _undo(library)
    library.plug_in()
    assert _undo(library).state in {"FAILED", "UNDONE"}
    assert library.is_original()
    with library.factory() as session:  # nobody had marked the run
        status = session.execute(text("SELECT status FROM operation_runs")).scalar_one()
    assert status == "running"


# The words never send a copy to a path that has a file.


@pytest.mark.parametrize("undo", [False, True], ids=["a conversion", "an Undo"])
def test_no_row_advises_a_copy_onto_a_file(
    library: Library, monkeypatch: pytest.MonkeyPatch, undo: bool
) -> None:
    if undo:
        library.convert()
        work: Callable[[], Any] = lambda: library.journaled.undo(ENTRY)  # noqa: E731
        with monkeypatch.context() as scoped:
            _fail(scoped, "_publish_without_replace", lambda path: path == library.source, 5)
            work()
    else:
        _stuck(library, monkeypatch)
    library.source.write_bytes(OTHER_FILE)
    library.start()
    said = library.entry().message
    assert f'"{library.source}"' in said and f'"{library.backup}"' in said
    assert f'to "{library.source}"' not in said
    assert library.source.read_bytes() == OTHER_FILE
