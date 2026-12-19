"""What a repair promises a person about a song, kept in the rare cases too (0.9.1).

The hidden files beside a song say what happened, and each of them can be gone when BeatNeat looks.
A look never forgets what the journal knew. A song that a person protects, changes, puts back or
deletes is the person's. And a start does not read a song again that stayed as it was.
"""

from __future__ import annotations

import os
import shutil
import stat
import threading
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation import repair_bench
from tests.unit.automation.repair_bench import Bench, Stopped, beatneat_moves

from beatneat.application import metadata_mutation
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation import media_repairs, recovery_transaction
from beatneat.db.plex_repair_journal import RepairJournal

fingerprints = support.fingerprints
DONE = {"REPAIRED", "CONVERTED"}


@pytest.fixture(params=repair_bench.KINDS)
def bench(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Bench]:
    with repair_bench.opened(str(request.param), tmp_path, monkeypatch) as made:
        yield made
        # Files only: on Linux and macOS a folder without its execute bit can't be opened.
        for path in (tmp_path / "Music").rglob("*"):
            if path.is_file():
                path.chmod(stat.S_IREAD | stat.S_IWRITE)


def _start(bench: Bench) -> None:
    recover_media_transactions(bench.service.session_factory)


def _undo(bench: Bench) -> None:
    bench.undo()


def _stopped(
    patch: pytest.MonkeyPatch, step: str, work: Callable[[], object], *, before: bool = False
) -> None:
    """Run ``work`` until ``step`` (or right before it), then end the program."""

    real = getattr(media_repairs, step)

    def stopping(*arguments: Any, **options: Any) -> None:
        if not before:
            real(*arguments, **options)
        raise Stopped

    with patch.context() as hooked:
        hooked.setattr(media_repairs, step, stopping)
        with pytest.raises(Stopped):
            work()


def _hidden(bench: Bench, marker: str = "") -> list[Path]:
    files = sorted(bench.song.parent.iterdir())
    return [path for path in files if path.name[0] == "." and marker in path.name]


def _copy(bench: Bench) -> Path:
    """The original's copy in the backup folder."""

    root = Path(str(bench.entry().started["recovery_root"]))
    files = [path for path in root.rglob("*") if path.is_file()]
    return next(path for path in files if path.read_bytes() == bench.original)


def _as_before(bench: Bench) -> bool:
    return bench.files() == [bench.song.name] and bench.song.read_bytes() == bench.original


# -- each hidden file alone says enough ------------------------------------------------------------


@pytest.mark.parametrize("then", [_start, _undo])
@pytest.mark.parametrize("gone", ["original", "new"])
def test_a_cleanup_removes_one_hidden_file(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, gone: str, then: Callable[[Bench], None]
) -> None:
    """BeatNeat took the song off its place and stopped. The other hidden file proves it."""

    _stopped(monkeypatch, "put_in_place", bench.repair, before=True)
    (original,) = _hidden(bench, ".original.")
    (new,) = (path for path in _hidden(bench) if path != original)
    (original if gone == "original" else new).unlink()
    then(bench)
    assert _as_before(bench) and bench.entry().state in {"FAILED", "UNDONE"}
    _start(bench)
    assert _as_before(bench) and _copy(bench).is_file()


@pytest.mark.parametrize("then", [_start, _undo])
@pytest.mark.parametrize("gone", ["repaired", "restore"])
def test_a_cleanup_removes_one_hidden_file_of_an_undo(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, gone: str, then: Callable[[Bench], None]
) -> None:
    assert bench.repair()["state"] in DONE
    _stopped(monkeypatch, "put_in_place", bench.undo, before=True)
    (path,) = _hidden(bench, f".{gone}.")
    path.unlink()
    then(bench)
    assert _as_before(bench) and bench.entry().state == "UNDONE"


@pytest.mark.parametrize("in_undo", [False, True])
@pytest.mark.parametrize("person", ["deletes", "renames"])
def test_the_hidden_file_stays_while_the_place_is_empty(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, person: str, in_undo: bool
) -> None:
    """The new file was in its place. What it replaced is kept until the song was seen again."""

    if in_undo:
        bench.repair()
    _stopped(monkeypatch, "put_in_place", bench.undo if in_undo else bench.repair)
    placed, elsewhere = bench.song.read_bytes(), bench.song.with_name("Mine.mp3")
    bench.song.unlink() if person == "deletes" else bench.song.rename(elsewhere)
    (kept,) = _hidden(bench)
    for _ in range(2):
        _start(bench)
        if person == "renames" or in_undo:  # a deleted song comes back with its first Undo
            bench.undo()
        assert kept.is_file() and not bench.song.exists()
        assert elsewhere.exists() == (person == "renames")
    # The person puts it back: now the repair, or the Undo, can end.
    bench.song.write_bytes(placed)
    _start(bench)
    assert bench.entry().state == "UNDONE" if in_undo else bench.entry().state in DONE
    assert not _hidden(bench)


@pytest.mark.parametrize("person", ["deletes", "renames"])
def test_a_hidden_file_proves_nothing_before_the_song_left_its_place(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, person: str
) -> None:
    """The new file was ready, no more. That the place is empty is the person's doing."""

    _stopped(monkeypatch, "copy_to_backup", bench.repair)
    elsewhere = bench.song.with_name("Mine.mp3")
    bench.song.unlink() if person == "deletes" else bench.song.rename(elsewhere)
    _start(bench)
    if person == "renames":
        # The song was seen there, byte for byte: the repair is over.
        assert bench.entry().state == "FAILED" and str(elsewhere) in bench.entry().message
        assert bench.files() == [elsewhere.name]
    else:
        assert bench.entry().state == "ORIGINAL_RECOVERED"
        assert str(_copy(bench)) in bench.entry().message
        assert not bench.song.exists()
    # Whoever deleted the song and then asks for Undo gets the original. A start never does that.
    bench.undo()
    assert bench.song.exists() == (person == "deletes")
    assert person == "renames" or bench.song.read_bytes() == bench.original


@pytest.mark.parametrize("person", ["deletes", "renames"])
@pytest.mark.parametrize("gone", ["nothing", "the hidden original"])
def test_a_stop_right_after_the_song_went_back(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, gone: str, person: str
) -> None:
    """The start put the original back and stopped before it could say so."""

    _stopped(monkeypatch, "put_in_place", bench.repair, before=True)
    if gone != "nothing":
        (original,) = _hidden(bench, ".original.")
        original.unlink()
    _stopped(monkeypatch, "give_back", lambda: _start(bench))
    assert bench.song.read_bytes() == bench.original
    elsewhere = bench.song.with_name("Mine.mp3")
    bench.song.unlink() if person == "deletes" else bench.song.rename(elsewhere)
    for _ in range(2):
        _start(bench)
        assert not bench.song.exists() and elsewhere.exists() == (person == "renames")
    bench.undo()
    assert bench.song.exists() == (person == "deletes")
    assert elsewhere.exists() == (person == "renames")


@pytest.mark.parametrize("person", ["deletes", "renames"])
def test_a_stop_right_after_the_repaired_song_went_back(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, person: str
) -> None:
    """The same for an Undo whose last step failed."""

    bench.repair()

    def fails(_swap: Any) -> None:
        raise OSError("It does not work now.")

    with monkeypatch.context() as patch:
        patch.setattr(media_repairs, "put_in_place", fails)
        _stopped(patch, "give_back", bench.undo)
    assert bench.song.exists() and bench.song.read_bytes() != bench.original
    elsewhere = bench.song.with_name("Mine.mp3")
    bench.song.unlink() if person == "deletes" else bench.song.rename(elsewhere)
    for _ in range(2):
        _start(bench)
        bench.undo()
        assert not bench.song.exists() and elsewhere.exists() == (person == "renames")


def test_the_song_goes_back_after_a_stop_in_the_middle_of_that(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The copy from the backup was made, whole or in part, when the start stopped."""

    _stopped(monkeypatch, "put_in_place", bench.repair, before=True)
    (original,) = _hidden(bench, ".original.")
    original.unlink()
    copied = original.with_name(original.name.replace(".original.", ".copied."))
    copied.write_bytes(bench.original[:100])
    _start(bench)
    assert _as_before(bench) and bench.entry().state == "FAILED"


# -- a look takes no knowledge away ----------------------------------------------------------------


def _older(bench: Bench, patch: pytest.MonkeyPatch) -> None:
    """The next repair works and journals as 0.9.0 did: it deletes the song from its place."""

    append, take_off = type(bench.operations)._append, media_repairs.take_off

    def journaling(self: Any, entry: str, event: str, *rest: Any) -> None:
        *front, details = rest
        known = dict(details or {})
        for name in ("aside_path", "place", "program"):
            known.pop(name, None)
        append(self, entry, event, *front, known)

    def deleting(swap: Any) -> None:
        take_off(swap)
        swap.aside.unlink()

    patch.setattr(type(bench.operations), "_append", journaling)
    patch.setattr(media_repairs.MediaRepairs, "_require_own", lambda *_: None)
    patch.setattr(media_repairs, "take_off", deleting)


def _older_entry(bench: Bench, patch: pytest.MonkeyPatch, step: str, before: bool = False) -> None:
    with patch.context() as hooked:
        _older(bench, hooked)
        _stopped(hooked, step, bench.repair, before=before)


def _name_taken(bench: Bench, patch: pytest.MonkeyPatch) -> None:
    """0.9.0: another file took the name. It said so, and removed its hidden file."""

    _older_entry(bench, patch, "put_in_place", before=True)
    for path in _hidden(bench):
        path.unlink()
    bench.song.write_bytes(b"that file")
    kept = {**bench.entry().outcome, "kept_in_recovery": "name_taken", "problem": "taken"}
    bench.another_program_journals("ORIGINAL_RECOVERED", kept)


@pytest.mark.parametrize("then", [_start, _undo])
@pytest.mark.parametrize("looks", [1, 2])
def test_an_older_entry_whose_name_was_taken_keeps_its_promise(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, looks: int, then: Callable[[Bench], None]
) -> None:
    _name_taken(bench, monkeypatch)
    for _ in range(looks):
        _start(bench)
        bench.undo()
    said = bench.entry()
    assert "puts the original back" in said.message
    assert said.outcome["kept_in_recovery"] == "name_taken"
    assert bench.song.read_bytes() == b"that file"
    bench.song.rename(bench.song.with_name("That file.mp3"))
    then(bench)
    assert bench.files() == [bench.song.name, "That file.mp3"]
    assert bench.song.read_bytes() == bench.original


def test_a_new_entry_keeps_its_promise_over_many_looks(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stopped(monkeypatch, "put_in_place", bench.repair, before=True)
    for path in _hidden(bench, ".original."):
        path.unlink()
    bench.song.write_bytes(b"that file")
    for _ in range(3):
        _start(bench)
        assert "puts the original back" in bench.entry().message
    bench.song.unlink()
    _start(bench)
    assert _as_before(bench)


# -- a song that a person protects -----------------------------------------------------------------


def _protect(path: Path) -> None:
    path.chmod(stat.S_IREAD)


def test_a_write_protected_song_is_refused_before_anything_starts(bench: Bench) -> None:
    execute, arguments = bench.confirmed()
    _protect(bench.song)
    preview = bench.previewed()
    (item,) = preview["items"]
    assert (item["status"], item["reason"]) == ("refused", "write_protected")
    assert item["error"] == "This song is write-protected. Remove the protection, then repair it."
    assert preview["confirmation_id"] is None
    with pytest.raises(ValueError, match="does not match"):
        execute(**arguments)
    # Protected right after that check, and from Apply, which has its own preview.
    refused = _repair_directly(bench)
    assert (refused["state"], refused["error"]) == ("FAILED", item["error"])
    assert not bench.journal.list_recent() and _as_before(bench)
    assert not any(path.is_file() for path in bench.song.parents[2].glob("backups/*/*/*"))
    bench.song.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert bench.repair()["state"] in DONE


def test_a_song_protected_since_its_repair_is_not_undone(bench: Bench) -> None:
    bench.repair()
    repaired = bench.song.read_bytes()
    _protect(bench.song)
    said = bench.undo()
    assert said["state"] == "UNDO_FAILED" and "write-protected" in said["error"]
    assert "Nothing was changed." in said["error"]
    assert bench.song.read_bytes() == repaired and bench.files() == [bench.song.name]
    bench.song.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert bench.undo()["state"] == "UNDONE" and _as_before(bench)


def test_a_start_waits_for_no_hidden_file(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    """One that cannot go now is tried once, without reading it when it is write-protected."""

    _stopped(monkeypatch, "put_in_place", bench.repair)
    for path in _hidden(bench):
        _protect(path)
    waits: list[float] = []
    monkeypatch.setattr(metadata_mutation.time, "sleep", waits.append)
    for _ in range(2):
        _start(bench)
        assert bench.entry().state in DONE and len(_hidden(bench)) == 1
    assert waits == []
    for path in _hidden(bench):
        path.chmod(stat.S_IREAD | stat.S_IWRITE)
    _start(bench)
    assert not _hidden(bench)


def test_a_song_put_back_by_hand_and_deleted_later_stays_deleted(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stopped(monkeypatch, "put_in_place", bench.repair, before=True)
    for path in _hidden(bench, ".original."):
        _protect(path)  # so it cannot go
    bench.song.write_bytes(bench.original)
    _start(bench)
    assert bench.entry().state == "FAILED" and _hidden(bench, ".original.")
    bench.song.unlink()
    for _ in range(2):
        _start(bench)
        bench.undo()
        assert not bench.song.exists()


# -- a song that changes while BeatNeat works on it ------------------------------------------------

CHANGED = "The song changed while BeatNeat worked on it. Nothing was repaired."


def _changed_right_before(bench: Bench, patch: pytest.MonkeyPatch, step: str) -> bytes:
    real, changed = getattr(media_repairs, step), bench.song.read_bytes()[:-1] + b"!"

    def late(swap: Any) -> Any:
        swap.place.write_bytes(changed)
        return real(swap)

    patch.setattr(media_repairs, step, late)
    return changed


def test_a_song_changed_before_it_left_its_place_is_the_persons(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        changed = _changed_right_before(bench, patch, "take_off")
        refused = bench.repair()
    assert (refused["state"], refused["error"]) == ("FAILED", CHANGED)
    assert bench.entry().state == "FAILED" and CHANGED in bench.entry().message
    assert bench.files() == [bench.song.name] and bench.song.read_bytes() == changed
    bench.song.rename(bench.song.with_name("Mine.mp3"))
    _start(bench)
    bench.undo()
    assert bench.files() == ["Mine.mp3"]


def test_a_changed_song_goes_back_also_after_a_stop(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The program ended right after the rename, before it looked at what it had taken."""

    changed = bench.original[:-1] + b"!"

    def only_the_rename(swap: Any) -> None:
        swap.place.write_bytes(changed)
        os.rename(swap.place, swap.aside)

    with monkeypatch.context() as patch:
        patch.setattr(media_repairs, "take_off", only_the_rename)
        _stopped(patch, "put_in_place", bench.repair, before=True)
    _start(bench)
    assert bench.files() == [bench.song.name] and bench.song.read_bytes() == changed
    assert bench.entry().state == "FAILED" and CHANGED in bench.entry().message


def test_a_song_changed_before_its_undo_took_it_stays(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.repair()
    with monkeypatch.context() as patch:
        changed = _changed_right_before(bench, patch, "take_off")
        said = bench.undo()
    assert said["state"] == "UNDO_FAILED" and "Nothing was changed." in said["error"]
    assert "The song changed while BeatNeat worked on it." in said["error"]
    assert bench.files() == [bench.song.name] and bench.song.read_bytes() == changed


def test_two_repairs_of_one_song_at_once(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    execute, arguments = bench.confirmed()
    inside, go_on = threading.Event(), threading.Event()
    copy, first = media_repairs.copy_to_backup, []

    def waiting(*parts: Any, **options: Any) -> None:
        inside.set()
        assert go_on.wait(60)
        copy(*parts, **options)

    monkeypatch.setattr(media_repairs, "copy_to_backup", waiting)
    running = threading.Thread(target=lambda: first.append(execute(**arguments)["results"][0]))
    running.start()
    try:
        assert inside.wait(60)
        second = _repair_directly(bench)
    finally:
        go_on.set()
        running.join(60)
    assert second["state"] == "FAILED" and "Another repair of this song" in second["error"]
    assert first[0]["state"] in DONE and len(bench.journal.list_recent()) == 1
    assert bench.undo()["state"] == "UNDONE" and _as_before(bench)


def test_an_undo_while_the_song_is_repaired_again(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Undo of an older repair follows the song to where another repair works on it now."""

    assert bench.repair()["state"] in DONE
    moved = beatneat_moves(bench, "Renamed.mp3")
    repaired = moved.read_bytes()
    inside, go_on = threading.Event(), threading.Event()

    def working() -> dict[str, Any]:
        inside.set()
        assert go_on.wait(60)
        return {}

    item = {"path": str(moved)}
    other = threading.Thread(target=lambda: bench.operations._alone(item, working))
    other.start()
    try:
        assert inside.wait(60)
        said = bench.undo()
    finally:
        go_on.set()
        other.join(60)
    assert said["state"] in DONE and "still working on this song" in said["error"]
    assert moved.read_bytes() == repaired and bench.files() == ["Renamed.mp3"]
    assert bench.undo()["state"] == "UNDONE" and moved.read_bytes() == bench.original


def test_a_look_waits_while_the_place_is_empty_for_another_repair(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An open entry promises the original once its place is free. A repair of the other file there
    frees it for a moment, and that does not count."""

    _stopped(monkeypatch, "put_in_place", bench.repair, before=True)
    bench.song.write_bytes(b"that file")

    def working() -> dict[str, Any]:
        bench.song.rename(bench.song.with_name(".hidden"))
        look = threading.Thread(target=_start, args=(bench,))
        look.start()
        look.join(60)
        bench.song.with_name(".hidden").rename(bench.song)
        return {}

    bench.operations._alone({"path": str(bench.song)}, working)
    assert bench.song.read_bytes() == b"that file"
    bench.song.unlink()
    _start(bench)
    assert _as_before(bench)


def _repair_directly(bench: Bench) -> dict[str, Any]:
    """The same repair without this preview, as Apply and Full Auto ask for it."""

    operations = bench.operations
    item = {"path": str(bench.song), "sha256": "0" * 64, "size_bytes": 1, "modified_time_ns": 1}
    run, backup = uuid.uuid4().hex, operations._backup()
    if bench.kind == "mp2":
        return dict(operations._convert({**item, "action": "convert"}, run=run, backup=backup))
    if bench.kind == "riff":
        return dict(operations._repair(item, run, backup))
    return dict(operations.repair_one("mp4_container", item, run=run, backup=backup, stage=None))


# -- entries of 0.9.0 ------------------------------------------------------------------------------


def test_a_rename_after_an_older_stop_makes_no_second_song(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.0 had its copy and stopped. Then the person renamed the song."""

    _older_entry(bench, monkeypatch, "copy_to_backup")
    mine = bench.song.with_name("Mine.mp3")
    bench.song.rename(mine)
    _start(bench)
    bench.undo()
    assert bench.files() == ["Mine.mp3"] and mine.read_bytes() == bench.original
    assert bench.entry().state == "FAILED" and str(mine) in bench.entry().message


def test_a_move_the_library_knows_makes_no_second_song(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    _older_entry(bench, monkeypatch, "copy_to_backup")
    other = bench.song.parent.with_name("Another album")
    other.mkdir()
    moved = other / "01.mp3"
    shutil.move(bench.song, moved)
    bench.service.scan(roots=[bench.song.parent.parent])
    _start(bench)
    bench.undo()
    assert not bench.song.exists() and moved.read_bytes() == bench.original
    assert bench.entry().state == "FAILED" and str(moved) in bench.entry().message


def test_an_older_stop_that_leaves_it_open_who_took_the_song(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The place is empty, and the journal does not say whether 0.9.0 emptied it: the start says
    so, and the person decides."""

    _older_entry(bench, monkeypatch, "take_off")
    _start(bench)
    said = bench.entry().message
    assert not bench.song.exists() and bench.entry().state == "ORIGINAL_RECOVERED"
    assert str(_copy(bench)) in said and "Undo puts the original back" in said
    assert bench.undo()["state"] == "UNDONE" and _as_before(bench)


def test_an_older_stop_after_the_journal_said_so_gives_the_song_back(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    _older_entry(bench, monkeypatch, "put_in_place", before=True)
    _start(bench)
    assert _as_before(bench) and bench.entry().state == "FAILED"


def test_an_undo_of_an_older_version_had_put_the_original_back(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.0 stopped, and its Undo stopped right after the original was back. Its journal says only
    that the original had left its place. Then the person renamed the song."""

    _older_entry(bench, monkeypatch, "put_in_place", before=True)
    mine = bench.song.with_name("Mine.mp3")
    mine.write_bytes(bench.original)
    _start(bench)
    assert bench.files() == ["Mine.mp3"] and bench.entry().state == "FAILED"
    assert str(mine) in bench.entry().message


def test_the_copy_that_an_older_undo_left_goes(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    _older_entry(bench, monkeypatch, "put_in_place", before=True)
    recovery_transaction.stage_copy(bench.song, _copy(bench), bench.entry().started["sha256"])
    _start(bench)
    assert _as_before(bench) and bench.entry().state == "FAILED"


def _older_undo(bench: Bench, patch: pytest.MonkeyPatch, *, taken: bool) -> None:
    """An Undo of 0.9.0 that stopped: the original is ready beside the song, which is in the backup
    folder already (``taken``) or not. The journal says nothing of either."""

    with patch.context() as hooked:
        _older(bench, hooked)
        assert bench.repair()["state"] in DONE
    recovery_transaction.stage_copy(bench.song, _copy(bench), bench.entry().started["sha256"])
    if taken:
        parked = _copy(bench).parents[1] / uuid.uuid4().hex / bench.song.name
        parked.parent.mkdir()
        shutil.move(bench.song, parked)


@pytest.mark.parametrize("taken", [False, True])
def test_an_undo_of_an_older_version_can_be_finished(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, taken: bool
) -> None:
    _older_undo(bench, monkeypatch, taken=taken)
    _start(bench)
    assert bench.undo()["state"] == "UNDONE" and _as_before(bench)


def test_an_older_undo_does_not_fill_the_place_of_a_renamed_song(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    _older_undo(bench, monkeypatch, taken=False)
    bench.song.rename(bench.song.with_name("Mine.mp3"))
    assert bench.undo()["state"] == "UNDO_FAILED"
    assert not bench.song.exists()


# -- how much a start reads ------------------------------------------------------------------------


def _reads(patch: pytest.MonkeyPatch) -> list[Path]:
    reads: list[Path] = []
    real = recovery_transaction.capture_file_identity

    def counting(path: Path) -> Any:
        reads.append(path)
        return real(path)

    patch.setattr(recovery_transaction, "capture_file_identity", counting)
    return reads


def _another_file_has_the_place(bench: Bench) -> None:
    bench.song.write_bytes(bytes(reversed(bench.original)))  # the same size


def _folder_away(bench: Bench) -> None:
    bench.song.parent.rename(bench.song.parent.with_name("Away"))


def _deleted(bench: Bench) -> None:
    for path in bench.song.parent.iterdir():
        path.unlink()


@pytest.mark.parametrize("then", [_another_file_has_the_place, _folder_away, _deleted])
@pytest.mark.parametrize("in_undo", [False, True])
def test_a_start_reads_each_file_once_and_never_again(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, then: Callable[[Bench], None], in_undo: bool
) -> None:
    if in_undo:
        bench.repair()
    _stopped(monkeypatch, "put_in_place", bench.undo if in_undo else bench.repair, before=True)
    then(bench)
    reads = _reads(monkeypatch)
    _start(bench)
    assert len(reads) == len(set(reads)) <= 3
    said = bench.entry()
    for _ in range(2):
        reads.clear()
        _start(bench)
        assert reads == [] and bench.entry() == said


def test_a_start_puts_a_song_back_with_one_read_of_each_file(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stopped(monkeypatch, "put_in_place", bench.repair, before=True)
    reads = _reads(monkeypatch)
    _start(bench)
    assert len(reads) == 2 and _as_before(bench)


def test_a_file_that_changed_is_read_again(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    _stopped(monkeypatch, "put_in_place", bench.repair, before=True)
    _another_file_has_the_place(bench)
    _start(bench)
    other = bench.song.stat()
    bench.song.write_bytes(bench.original)
    os.utime(bench.song, ns=(other.st_atime_ns, other.st_mtime_ns + 1_000_000_000))
    _start(bench)
    assert bench.entry().state == "FAILED" and _as_before(bench)


def test_what_a_start_had_seen_decides_nothing(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The backup copy was whole at the last start. Before it fills a place it is read again."""

    _name_taken(bench, monkeypatch)
    _start(bench)
    copy, data = _copy(bench), bench.original
    found = copy.stat()
    with copy.open("r+b") as handle:  # the same file, size and time
        handle.seek(len(data) - 1)
        handle.write(bytes([data[-1] ^ 1]))
    os.utime(copy, ns=(found.st_atime_ns, found.st_mtime_ns))
    bench.song.unlink()
    _start(bench)
    assert not bench.song.exists() and "does not hold" in bench.entry().message


def test_the_library_is_locked_while_a_start_looks(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What cannot be journaled now is looked at again, and nothing is lost by it."""

    _stopped(monkeypatch, "put_in_place", bench.repair, before=True)
    with monkeypatch.context() as patch:

        def locked(*_parts: Any, **_options: Any) -> None:
            raise OSError("locked")

        patch.setattr(RepairJournal, "append", locked)
        _start(bench)
    assert _as_before(bench) and bench.entry().state == "ORIGINAL_RECOVERED"
    beatneat_moves(bench, "Renamed.mp3")
    _start(bench)
    assert bench.entry().state == "FAILED" and bench.files() == ["Renamed.mp3"]
