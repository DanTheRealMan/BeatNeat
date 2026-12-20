"""The one recovery of every repair and its Undo: an entry closes only on what was seen (0.9.1).

``test_v0910_repair_kills`` stops the program at every step. Here are the other ways in which a
repair can be wrong about a song: a drive that goes away, a program that sleeps, another song at the
same name, a file that a scanner holds, and a Library that stands for other bytes.
"""

from __future__ import annotations

import errno
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.audio import trim_fixtures as fx
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation import repair_bench
from tests.unit.automation.repair_bench import Bench, beatneat_moves
from tests.unit.automation.test_v08xd_audio_repairs import _service as repair_service

from beatneat.application import duplicate_recycle
from beatneat.application.activity_feed import ActivityEntry, _lossless_repair_entries
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation import media_repairs, recovery_transaction, repair_owners
from beatneat.db.writer_lease import WriterLease

fingerprints = support.fingerprints
DONE = {"REPAIRED", "CONVERTED"}
on_windows = pytest.mark.skipif(os.name != "nt", reason="an open file stays only on Windows")


@pytest.fixture(params=repair_bench.KINDS)
def bench(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Bench]:
    with repair_bench.opened(str(request.param), tmp_path, monkeypatch) as made:
        yield made


def _start(bench: Bench) -> None:
    recover_media_transactions(bench.service.session_factory)


def _copy(bench: Bench) -> Path:
    """The original's copy in the backup folder."""

    root = Path(str(bench.entry().started["recovery_root"]))
    files = [path for path in root.rglob("*") if path.is_file()]
    (copy,) = (path for path in files if path.read_bytes() == bench.original)
    return copy


def _after(
    patch: pytest.MonkeyPatch, step: str, then: Callable[..., None], where: Any = media_repairs
) -> None:
    """Do ``then`` right after one step of the next repair or Undo, once."""

    real, done = getattr(where, step), []

    def hook(*arguments: Any, **options: Any) -> Any:
        result = real(*arguments, **options)
        if not done:
            done.append(True)
            then(*arguments)
        return result

    patch.setattr(where, step, hook)


def _plain(words: object) -> None:
    """A sentence for a person: no class names, no error numbers."""

    text = str(words)
    for part in ("Errno", "WinError", "Error:", "Exception", "sqlalchemy", "INSERT", "Illegal"):
        assert part not in text, text


# -- a look that fails says nothing ----------------------------------------------------------------


def _lost(path: object, number: int) -> OSError:
    return OSError(errno.ENETRESET, "The network name is gone", str(path), number)


def _drive_goes(patch: pytest.MonkeyPatch, part: str, number: int) -> None:
    """Every look at a file below the folder ``part`` fails now, as on a share that is gone."""

    for name in ("path_present", "capture_file_identity", "_named"):
        real = getattr(recovery_transaction, name)

        def away(path: Path, *rest: Any, _real: Any = real) -> Any:
            if part in path.parts:
                raise _lost(path, number)
            return _real(path, *rest)

        patch.setattr(recovery_transaction, name, away)


@pytest.mark.parametrize("number", [53, 64])
def test_a_share_that_goes_right_after_the_song_left_its_place(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, number: int
) -> None:
    with monkeypatch.context() as patch:

        def goes(swap: Any) -> None:
            _drive_goes(patch, "Music", number)
            raise _lost(swap.place, number)

        _after(patch, "take_off", goes)
        outcome = bench.repair()
        assert outcome["state"] == "ORIGINAL_RECOVERED", outcome
        said = outcome["error"]
        assert "not connected or does not answer" in said and str(_copy(bench)) in said
        assert "another file" not in said.casefold() and "nothing changed" not in said.casefold()
        _plain(said)
        _start(bench)  # the share is still away
        assert bench.entry().state == "ORIGINAL_RECOVERED"
        assert str(_copy(bench)) in bench.entry().message
    _start(bench)
    assert bench.files() == ["Song" + bench.song.suffix]
    assert bench.song.read_bytes() == bench.original and bench.entry().state == "FAILED"


def test_an_album_folder_that_is_away_says_nothing_about_the_song(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.stop_after(monkeypatch, "take_off")
    away = bench.song.parent.with_name("Away")
    bench.song.parent.rename(away)
    _start(bench)
    assert bench.entry().state == "ORIGINAL_RECOVERED"
    assert "is not there" in bench.entry().message and "not connected" in bench.entry().message
    away.rename(bench.song.parent)
    _start(bench)
    assert bench.song.read_bytes() == bench.original and bench.entry().state == "FAILED"


def test_the_song_goes_back_also_when_the_backup_drive_is_away(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bench.stop_after(monkeypatch, "take_off")
    backups = tmp_path / "backups"
    if not backups.is_dir():
        (backups,) = (path for path in tmp_path.iterdir() if "ackup" in path.name)
    backups.rename(tmp_path / "elsewhere")
    _start(bench)
    assert bench.files() == ["Song.mp3"] and bench.song.read_bytes() == bench.original


def _two_drives(patch: pytest.MonkeyPatch, backups: Path) -> None:
    """A rename or a link between the backup folder and any other one fails, as between drives."""

    for name in ("rename", "replace", "link"):
        real = getattr(os, name)

        def one_drive(source: Any, target: Any, *rest: Any, _real: Any = real, **more: Any) -> Any:
            if len({backups in Path(path).parents for path in (source, target)}) == 2:
                raise OSError(errno.EXDEV, "Not the same drive", str(source), 17, str(target))
            return _real(source, target, *rest, **more)

        patch.setattr(os, name, one_drive)


@pytest.mark.parametrize("kind", [*repair_bench.KINDS, *repair_bench.MORE_KINDS])
@pytest.mark.parametrize("stop", ["", "copy_to_backup", "take_off", "put_in_place"])
def test_the_backup_folder_is_on_another_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, stop: str
) -> None:
    with repair_bench.opened(kind, tmp_path, monkeypatch) as bench:
        backups = Path(str(bench.service._settings().backup_directory))
        _two_drives(monkeypatch, backups)
        with pytest.raises(OSError, match="Not the same drive"):
            os.rename(bench.song, backups / bench.song.name)
        if stop:
            bench.stop_after(monkeypatch, stop)
            _start(bench)
        else:
            assert bench.repair()["state"] in DONE
        assert backups in _copy(bench).parents
        assert bench.files() == [bench.song.name]
        if stop in {"", "put_in_place"}:
            assert bench.entry().state in DONE and bench.undo()["state"] == "UNDONE"
        assert bench.files() == [bench.song.name]
        assert bench.song.read_bytes() == bench.original


def test_the_hidden_original_stays_while_the_backup_drive_is_away(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bench.stop_after(monkeypatch, "put_in_place")
    backups = Path(str(bench.entry().started["recovery_root"]))
    backups.rename(tmp_path / "elsewhere")
    _start(bench)
    assert bench.entry().state in DONE
    (hidden,) = (name for name in bench.files() if name.startswith("."))
    assert bench.song.with_name(hidden).read_bytes() == bench.original
    (tmp_path / "elsewhere").rename(backups)
    _start(bench)
    assert bench.files() == ["Song.mp3"] and _copy(bench).is_file()


# -- other bytes at the place ----------------------------------------------------------------------


def test_another_song_at_the_place_is_never_taken_for_this_one(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.stop_after(monkeypatch, "take_off")
    bench.song.write_bytes(b"another song")
    for _ in range(2):
        _start(bench)
        entry = bench.entry()
        assert entry.state == "ORIGINAL_RECOVERED" and "Another file is at" in entry.message
        assert bench.song.read_bytes() == b"another song"
    said = bench.undo()
    assert said["state"] == "ORIGINAL_RECOVERED" and str(_copy(bench)) in said["error"]
    # BeatNeat renames that other song: it is still not this one, whatever its old name was.
    beatneat_moves(bench, "Other song.mp3")
    _start(bench)
    assert bench.song.read_bytes() == bench.original
    assert bench.files() == ["Other song.mp3", "Song.mp3"]


@pytest.mark.parametrize("then", ["tagged", "renamed by BeatNeat and tagged"])
def test_a_song_changed_after_the_stop_stays_as_it_is(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, then: str
) -> None:
    bench.stop_after(monkeypatch, "put_in_place")
    song = bench.song
    if then != "tagged":
        song = beatneat_moves(bench, "Renamed.mp3")
    changed = song.read_bytes() + b"a later tag"
    song.write_bytes(changed)
    for _ in range(2):
        _start(bench)
        assert song.read_bytes() == changed
        entry, copy = bench.entry(), _copy(bench)
        assert entry.state == "ORIGINAL_RECOVERED" and str(copy) in entry.message
        if then == "tagged":
            assert "has changed since" in entry.message
        else:
            # No second song, and what was there before stays while its place is empty.
            assert bench.files() == [_hidden(bench).name, song.name]
            assert _hidden(bench).read_bytes() == bench.original
            assert str(song) in entry.message and "did not move" not in entry.message
    assert bench.undo()["state"] == "ORIGINAL_RECOVERED" and song.read_bytes() == changed


def test_a_song_whose_entry_another_program_closed_goes_back(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closed in the very moment in which this program took the song off its place."""

    bench.stop_after(monkeypatch, "take_off")
    bench.another_program_journals("FAILED", {"resumed": True})
    bench.song.write_bytes(b"another song")
    _start(bench)
    assert bench.song.read_bytes() == b"another song"
    beatneat_moves(bench, "Other song.mp3")
    _start(bench)
    assert bench.song.read_bytes() == bench.original
    assert bench.files() == ["Other song.mp3", "Song.mp3"]


def test_a_new_file_that_something_removed_never_took_the_place(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        real = media_repairs.put_in_place

        def removed(swap: Any) -> None:
            swap.incoming.unlink()
            real(swap)

        patch.setattr(media_repairs, "put_in_place", removed)
        outcome = bench.repair()
    assert outcome["state"] == "FAILED" and outcome["restored"] is True
    assert bench.files() == ["Song.mp3"] and bench.song.read_bytes() == bench.original


# -- the library is locked -------------------------------------------------------------------------


def _locked(patch: pytest.MonkeyPatch, bench: Bench, events: set[str]) -> None:
    append = type(bench.operations)._append

    def busy(self: Any, entry: str, event: str, *rest: Any) -> None:
        if event in events:
            raise OperationalError("INSERT", {}, Exception("database is locked"))
        append(self, entry, event, *rest)

    patch.setattr(type(bench.operations), "_append", busy)


@pytest.mark.parametrize("then", ["nothing", "BeatNeat renames it", "the person deletes it"])
def test_a_repair_that_could_not_be_recorded(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, then: str
) -> None:
    with monkeypatch.context() as patch:
        _locked(patch, bench, DONE)
        outcome = bench.repair()
    assert outcome["state"] == "ORIGINAL_RECOVERED" and "library locked" in outcome["error"]
    _plain(outcome["error"])
    assert bench.song.read_bytes() != bench.original
    if then == "BeatNeat renames it":
        bench.song = beatneat_moves(bench, "Renamed.mp3")
    elif then == "the person deletes it":
        bench.song.unlink()
    _start(bench)
    if then == "the person deletes it":
        assert bench.files() == [] and bench.entry().state == "ORIGINAL_RECOVERED"
        assert str(_copy(bench)) in bench.entry().message
        return
    assert bench.entry().state in DONE and bench.files() == [bench.song.name]
    assert bench.undo()["state"] == "UNDONE"
    assert bench.files() == [bench.song.name] and bench.song.read_bytes() == bench.original


def test_a_library_that_locks_in_the_middle_puts_the_original_back(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        _locked(patch, bench, {"ORIGINAL_RECOVERED", "FAILED"})
        outcome = bench.repair()
    assert outcome["state"] == "FAILED" and outcome["restored"] is True
    assert "library locked" in outcome["error"]
    assert bench.files() == ["Song.mp3"] and bench.song.read_bytes() == bench.original
    assert bench.entry().state == "STAGED"
    _start(bench)
    assert bench.entry().state == "FAILED"


# -- the writer looks once more --------------------------------------------------------------------


def test_a_program_that_slept_leaves_the_song_of_a_closed_entry(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def another_computer_starts(*_arguments: Any) -> None:
        with monkeypatch.context() as there:
            there.setattr(media_repairs, "at_work", lambda *_: False)
            there.setattr(media_repairs, "_RUNNING", set())
            _start(bench)
        assert bench.entry().state == "FAILED"

    with monkeypatch.context() as patch:
        _after(patch, "copy_to_backup", another_computer_starts)
        outcome = bench.repair()
    assert outcome["state"] == "FAILED" and "took over" in outcome["error"]
    assert bench.files() == ["Song.mp3"] and bench.song.read_bytes() == bench.original
    copy = _copy(bench)
    _start(bench)
    # The copy stays where it is, under its own name.
    assert _copy(bench) == copy and copy.name == "Song.mp3"
    assert bench.files() == ["Song.mp3"]


@pytest.mark.parametrize("what", ["the writing role", "the backup copy"])
def test_a_song_stays_without_the_writing_role_or_its_copy(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    with monkeypatch.context() as patch:
        if what == "the writing role":
            patch.setattr(media_repairs, "still_writing", lambda _factory: False)
        else:
            _after(patch, "copy_to_backup", lambda _path, copy: copy.write_bytes(b"cut short"))
        outcome = bench.repair()
    assert outcome["state"] == "FAILED", outcome
    assert bench.files() == ["Song.mp3"] and bench.song.read_bytes() == bench.original


def test_who_still_has_the_writing_role(tmp_path: Path) -> None:
    (tmp_path / "Music").mkdir()
    with closing(support.open_library(tmp_path)) as service:
        factory = service.session_factory
        assert repair_owners.still_writing(factory)  # a single command takes no lease
        lease = WriterLease(factory.kw["bind"], kind="desktop", heartbeat_seconds=3_600)
        lease.start()
        try:
            assert repair_owners.still_writing(factory)
            with factory.kw["bind"].begin() as connection, lease.exempt():
                connection.exec_driver_sql("UPDATE writer_leases SET holder = 'COMPUTER-B:1:x'")
            assert not repair_owners.still_writing(factory)
        finally:
            lease.stop()


# -- a file that another program holds open --------------------------------------------------------


@on_windows
@pytest.mark.parametrize("what", ["the new file", "the original"])
def test_a_scanner_that_holds_a_hidden_file_changes_no_result(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    held = []
    with monkeypatch.context() as patch:
        if what == "the new file":
            _after(patch, "copy_to_backup", lambda *_: held.append(_hidden(bench).open("rb")))
        else:
            _after(patch, "put_in_place", lambda swap: held.append(swap.replaced.open("rb")))
        outcome = bench.repair()
    if what == "the new file":
        assert outcome["state"] == "FAILED" and "open in another program" in outcome["error"]
        _plain(outcome["error"])
        assert bench.song.read_bytes() == bench.original
    else:
        assert outcome["state"] in DONE and bench.song.read_bytes() != bench.original
    assert len(bench.files()) == 2  # the hidden one is left
    moved = beatneat_moves(bench, "Renamed.mp3")
    _start(bench)
    assert len(bench.files()) == 2  # still held
    held[0].close()
    _start(bench)
    assert bench.files() == ["Renamed.mp3"]
    if what == "the original":
        assert bench.undo()["state"] == "UNDONE"
    assert moved.read_bytes() == bench.original and bench.files() == ["Renamed.mp3"]


def _hidden(bench: Bench) -> Path:
    (name,) = (name for name in bench.files() if name.startswith("."))
    return bench.song.with_name(name)


# -- undo ------------------------------------------------------------------------------------------


@pytest.mark.skipif(os.name != "nt", reason="two names on other systems")
def test_undo_keeps_the_case_a_person_gave_the_name(bench: Bench) -> None:
    assert bench.repair()["state"] in DONE
    bench.song.rename(bench.song.with_name("SONG.MP3"))
    assert bench.undo()["state"] == "UNDONE"
    assert bench.files() == ["SONG.MP3"] and bench.song.read_bytes() == bench.original


@pytest.mark.skipif(os.name != "nt", reason="two names on other systems")
def test_a_repair_keeps_the_case_a_person_gave_the_name(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.song.rename(bench.song.with_name("SONG.MP3"))
    assert bench.repair()["state"] in DONE
    assert bench.files() == ["SONG.MP3"]


def test_undo_never_names_another_song_as_this_one(bench: Bench) -> None:
    bench.repair()
    first = bench.song
    moved = beatneat_moves(bench, "Real place.mp3")
    moved.write_bytes(moved.read_bytes() + b"a later tag")
    first.write_bytes(b"another song" * 1000)
    bench.service.scan(selected_files=[first])
    beatneat_moves(bench, "Another song.mp3")
    said = bench.undo()
    assert "Real place.mp3" in said["error"] and "Another song.mp3" not in said["error"]


def test_what_undo_says(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    copy = Path(str(bench.repair()["recovery_path"]))
    repaired, kept = bench.song.read_bytes(), copy.read_bytes()

    def refused(*parts: str) -> None:
        said = bench.undo()
        assert said["state"] == "UNDO_FAILED", said
        _plain(said["error"])
        assert all(part in said["error"] for part in parts), said["error"]
        assert bench.song.read_bytes() == repaired and bench.files() == ["Song.mp3"]

    music = bench.song.parent.parent
    music.rename(music.with_name("Unplugged"))
    said = bench.undo()["error"]
    assert "is not there" in said and "its drive is not connected" in said and str(copy) in said
    music.with_name("Unplugged").rename(music)

    if os.name == "nt":
        with bench.song.open("rb"):
            refused(str(bench.song), "open in another program", "Nothing was changed.")
    with monkeypatch.context() as patch:

        def full(_source: Path, target: Path) -> None:
            target.write_bytes(b"part")
            raise OSError(errno.ENOSPC, "No space left on device")

        patch.setattr(duplicate_recycle, "_copy_from_stable_handle", full)
        refused("not enough free space", "Nothing was changed.")
    copy.write_bytes(kept[:-1] + bytes([kept[-1] ^ 1]))
    refused(str(copy), "does not hold the original's bytes")
    copy.unlink()
    refused(str(copy), "is missing")
    copy.write_bytes(kept)
    assert bench.undo()["state"] == "UNDONE"
    assert bench.song.read_bytes() == bench.original and bench.files() == ["Song.mp3"]


@on_windows
def test_what_a_repair_says_about_a_song_that_is_played(bench: Bench) -> None:
    execute, arguments = bench.confirmed()
    with bench.song.open("rb"):
        (outcome,) = execute(**arguments)["results"]
    assert outcome["state"] == "FAILED" and "open in another program" in outcome["error"]
    _plain(outcome["error"])
    assert bench.files() == ["Song.mp3"] and bench.song.read_bytes() == bench.original
    # Nothing was changed, so the same confirmation is still good.
    assert execute(**arguments)["results"][0]["state"] in DONE


# -- one confirmation, one execution ---------------------------------------------------------------


def test_a_confirmation_is_used_up_also_after_undo(bench: Bench) -> None:
    execute, arguments = bench.confirmed()
    assert execute(**arguments)["results"][0]["state"] in DONE
    assert bench.undo()["state"] == "UNDONE"
    with pytest.raises(ValueError, match="does not match"):
        execute(**arguments)
    assert bench.song.read_bytes() == bench.original


def test_the_same_confirmation_twice_at_once(bench: Bench) -> None:
    execute, arguments = bench.confirmed()
    together, states = threading.Barrier(2), []

    def run() -> None:
        together.wait(30)
        try:
            states.append(execute(**arguments)["results"][0]["state"])
        except ValueError as error:
            states.append(str(error))

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(120)
    assert sum(state in DONE for state in states) == 1 and len(states) == 2
    assert bench.files() == ["Song.mp3"]


# -- what Activity says ----------------------------------------------------------------------------


def _row(bench: Bench) -> ActivityEntry | None:
    rows = _lossless_repair_entries(bench.service.session_factory)
    return next((row for row in rows if bench.entry().entry_id in row.operation_ids), None)


@pytest.mark.parametrize("step", ["copy_to_backup", "take_off", "put_in_place"])
def test_activity_says_that_a_stopped_repair_is_not_finished(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    bench.stop_after(monkeypatch, step)
    row = _row(bench)
    assert row is not None and row.outcome == "failed" and row.kind == "stopped"
    assert "Not finished" in row.detail and "each start looks at it again" in row.detail
    # The person deletes the song, or what is left of it, before the next start.
    for path in bench.song.parent.iterdir():
        path.unlink()
    _start(bench)
    row = _row(bench)
    assert row is not None and row.outcome == "failed"
    assert str(_copy(bench)) in row.detail and "is no longer at" in row.detail
    _plain(row.detail)


def test_activity_says_why_an_undo_stopped(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    bench.repair()
    bench.song.rename(bench.song.with_name("Mine.mp3"))
    assert bench.undo()["state"] == "UNDO_FAILED"
    row = _row(bench)
    assert row is not None and row.outcome == "failed"
    assert str(_copy(bench)) in row.detail and "Put it back there" in row.detail


# -- what the Library gets back --------------------------------------------------------------------


@pytest.mark.skipif(not dh.has_lame(), reason="ffmpeg with libmp3lame is missing")
@pytest.mark.parametrize("repair", ["trim", "header"])
@pytest.mark.parametrize("undone", [False, True])
def test_an_approval_never_reaches_another_recording(
    tmp_path: Path, repair: str, undone: bool
) -> None:
    """The file at the name became another recording after the approval, and no scan saw it yet."""

    song = support.write_song(tmp_path / "Music" / "Album")
    with closing(repair_service(tmp_path)) as service:
        service.invoke("library.fingerprint", {"paths": [str(song)]})
        service.update_settings({"approve_values_without_research": True})
        values = {"title": "Title of A", "artist": "Artist of A", "album": "Album of A"}
        approval = {"path": str(song), "evidence_note": "own", **values}
        candidate = service.invoke("review.approve_values", approval)["candidate_id"]
        before = support.record(service, song)
        other = fx.mp3("-q:a", "4", seconds=7.0, silence=2.5)
        if repair == "header":
            other = dh.vbr_frames()
        song.write_bytes(support.tagged(other))
        found = song.stat()
        os.utime(song, ns=(found.st_atime_ns, found.st_mtime_ns + 7_000_000_000))
        recording = song.read_bytes()
        if repair == "trim":
            (done,) = support.execute(service, support.request(song))["results"]
        else:
            plan = service.preview_duration_header_repair([song])
            (done,) = service.execute_duration_header_repair(
                [song], confirmation_id=plan["confirmation_id"]
            )["results"]
        assert done["state"] == "REPAIRED", done
        if undone:
            (back,) = service.undo_lossless_repairs(repair_ids=[done["repair_id"]])["results"]
            assert back["state"] == "UNDONE" and song.read_bytes() == recording
            # The record is what it was: the older file's, which this one is not.
            now = support.record(service, song)
            assert (now.size_bytes, now.modified_time_ns, now.review_state) == (
                before.size_bytes,
                before.modified_time_ns,
                before.review_state,
            )
        service.scan(roots=[tmp_path / "Music"])
        assert support.record(service, song).review_state != "approved"
        action = "trimmed" if repair == "trim" else "repaired"
        reason = (
            "Approve this exact" if undone else f"changed outside BeatNeat and was then {action}"
        )
        with pytest.raises(ValueError, match=reason):
            service.invoke("review.apply.preview", {"path": str(song), "candidate_id": candidate})
        (only,) = (tmp_path / "Music").rglob("*.mp3")
        assert only == song and (not undone or song.read_bytes() == recording)


# -- entries of 0.9.0 and before -------------------------------------------------------------------


def _older(bench: Bench, patch: pytest.MonkeyPatch) -> None:
    """The next repair works as an older BeatNeat did: it deletes the song from its place."""

    append = type(bench.operations)._append

    def journaling(self: Any, entry: str, event: str, *rest: Any) -> None:
        *front, details = rest
        known = {name: value for name, value in (details or {}).items() if name != "aside_path"}
        append(self, entry, event, *front, known)

    patch.setattr(type(bench.operations), "_append", journaling)
    patch.setattr(media_repairs.MediaRepairs, "_require_own", lambda *_: None)
    _after(patch, "take_off", lambda swap: swap.aside.unlink())


def test_an_entry_of_an_older_version_without_its_hidden_file(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The entries with it are in ``test_v0910_repair_promises.py``."""

    with monkeypatch.context() as patch:
        _older(bench, patch)
        bench.stop_after(patch, "take_off")
    assert not bench.song.exists()
    _hidden(bench).unlink()
    _start(bench)
    assert bench.files() == [] and bench.entry().state == "ORIGINAL_RECOVERED"
    assert str(_copy(bench)) in bench.entry().message


def test_an_older_entry_that_kept_the_original_gives_it_back(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another file had the name, so it said so and removed its hidden file."""

    with monkeypatch.context() as patch:
        _older(bench, patch)
        bench.stop_after(patch, "take_off")
    kept = dict(bench.entry().outcome)
    bench.another_program_journals("ORIGINAL_RECOVERED", {**kept, "kept_in_recovery": "name_taken"})
    _hidden(bench).unlink()
    assert bench.undo()["state"] == "UNDONE"
    assert bench.files() == ["Song.mp3"] and bench.song.read_bytes() == bench.original
