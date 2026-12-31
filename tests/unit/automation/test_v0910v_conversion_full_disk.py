"""0.9.10: a disk that gets full in the middle of a conversion with Replace, at each thing that is
written. No song is ever lost or there twice, what became of each is told truly, and with room again
the others are converted and everything can be undone."""

from __future__ import annotations

import errno
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError
from tests.unit.automation.test_v0910v_conversion_goes_on import (
    CONVERT,
    UNDO,
    Tapes,
    _convert,
    _tapes,
)

from beatneat.application import format_conversion_transactions as transactions
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.audio.format_conversion_codec import FormatConversionCodec
from beatneat.automation import format_conversion_operations as operations
from beatneat.automation.service import AutomationService
from beatneat.db.plex_repair_journal import RepairJournal


def _full(*_arguments: Any, **_options: Any) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def _database_full(*_arguments: Any, **_options: Any) -> None:
    raise OperationalError("INSERT", {}, Exception("database or disk is full"))


def _half(source: Path, target: Path, **_options: Any) -> None:
    """As a real copy does: it takes its unfinished part away."""

    target.write_bytes(source.read_bytes()[: source.stat().st_size // 2])
    target.unlink()
    _full()


def _half_a_new_file(*_arguments: Any, **options: Any) -> None:
    raise ValueError("FFmpeg could not write the new file: No space left on device")


def _event(state: str) -> Callable[..., bool]:
    return lambda _journal, event, **_options: event.event_type == state


def _to(part: str) -> Callable[..., bool]:
    """A copy to a file with ``part`` in its name."""

    return lambda _source, target, **_options: part in target.name


def _any(*_arguments: Any, **_options: Any) -> bool:
    return True


# Each thing that is written for one file: where, its name, for which calls, and how it fails.
_WRITES: dict[str, tuple[Any, str, Callable[..., bool], Callable[..., Any]]] = {
    "its start": (RepairJournal, "append", _event("STARTED"), _database_full),
    "the copy of the original": (transactions, "_copy_from_stable_handle", _any, _half),
    "the new file": (FormatConversionCodec, "encode", _any, _half_a_new_file),
    "its tags": (operations, "write_conversion_tags", _any, _full),
    "the new file to the disk": (transactions, "_fsync_file", _any, _full),
    "that the new file is ready": (RepairJournal, "append", _event("STAGED"), _database_full),
    "its end": (RepairJournal, "append", _event("COMMITTED"), _database_full),
    "the Library": (AutomationService, "_register_converted_file", _any, _database_full),
}


# The same for the Undo of one file.
_UNDO_WRITES: dict[str, tuple[Any, str, Callable[..., bool], Callable[..., Any]]] = {
    "its start": (RepairJournal, "append", _event("UNDO_STARTED"), _database_full),
    "the copy of the new file": (transactions, "_copy_from_stable_handle", _to("converted"), _half),
    "the original": (transactions, "_copy_from_stable_handle", _to("restore"), _half),
    "its end": (RepairJournal, "append", _event("UNDONE"), _database_full),
    "the Library": (AutomationService, "_register_converted_file", _any, _database_full),
}


def _fill_up(
    monkeypatch: pytest.MonkeyPatch,
    write: tuple[Any, str, Callable[..., bool], Callable[..., Any]],
    after: int,
) -> None:
    """From the call after ``after`` on there is no room for this write."""

    where, name, mine, fails = write
    real, seen = getattr(where, name), []

    def hook(*arguments: Any, **options: Any) -> Any:
        if mine(*arguments, **options):
            seen.append(name)
            if len(seen) > after:
                return fails(*arguments, **options)
        return real(*arguments, **options)

    monkeypatch.setattr(where, name, hook)


def _one_of_each(tapes: Tapes) -> bool:
    found = [Path(name).stem for name in tapes.files() if not Path(name).name.startswith(".")]
    return sorted(found) == [song.stem for song in tapes.songs]


@pytest.mark.parametrize("write", _WRITES)
def test_a_full_disk_loses_no_song(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write: str
) -> None:
    tapes = _tapes(tmp_path)
    with closing(AutomationService.open(tapes.paths)) as service:
        with monkeypatch.context() as full:
            _fill_up(full, _WRITES[write], 1)
            _convert(service, tapes)
        assert _one_of_each(tapes), tapes.files()
        # The program is started again with room on the disk.
        recover_media_transactions(service.session_factory)
        states = tapes.states(service)
        standing = tapes.files()
        assert _one_of_each(tapes) and not any("/" in name for name in standing), standing
        for song in tapes.songs:
            there = song.with_suffix(".flac").name in standing
            assert (states.get(song.name) == "COMMITTED") is there, (song.name, states)
            if not there:
                assert tapes.is_as_it_was(song)

        # The rest is converted with another plan, and all of it can be undone.
        rest = [song for song in tapes.songs if states.get(song.name) != "COMMITTED"]
        done = [tapes.confirmation]
        if rest:
            wanted = {"scope": {"paths": [str(song) for song in rest]}, "location": "replace"}
            preview = service.invoke(
                "library.convert_formats.preview", {"request": {**wanted, "target": "flac"}}
            )
            assert preview["ready_count"] == len(rest), preview
            again = service.invoke(CONVERT, {"confirmation_id": preview["confirmation_id"]})
            assert again["status"] == "completed", again
            done.append(preview["confirmation_id"])
        assert tapes.files() == [song.with_suffix(".flac").name for song in tapes.songs]
        for confirmation in done:
            for file in operations.conversion_files(service.session_factory, confirmation)["files"]:
                if file["state"] == "COMMITTED":
                    undone = service.invoke(UNDO, {"operation_id": file["id"]})
                    assert undone["state"] == "UNDONE"
        assert tapes.originals_are_back()


@pytest.mark.parametrize("write", _UNDO_WRITES)
def test_an_undo_without_room_leaves_the_song_where_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write: str
) -> None:
    """Before, the new file was gone already when the original, which is larger, had no room."""

    tapes = _tapes(tmp_path, count=1)
    with closing(AutomationService.open(tapes.paths)) as service:
        (item,) = _convert(service, tapes)["result"]["items"]
        with monkeypatch.context() as full:
            _fill_up(full, _UNDO_WRITES[write], 0)
            try:
                state = service.invoke(UNDO, {"operation_id": item["id"]})["state"]
            except (OperationalError, ValueError) as error:
                state = type(error).__name__
        assert _one_of_each(tapes) and len(tapes.files()) == 1, (state, tapes.files())
        if write in {"the copy of the new file", "the original"}:
            assert state == "UNDO_FAILED" and tapes.files() == ["1 Tape.flac"]
        # With room again: the next start and the same Undo finish it.
        recover_media_transactions(service.session_factory)
        if tapes.states(service) != {"1 Tape.wav": "UNDONE"}:
            assert service.invoke(UNDO, {"operation_id": item["id"]})["state"] == "UNDONE"
        assert tapes.originals_are_back(), tapes.files()


def test_an_undo_that_stops_at_the_new_file_leaves_no_hidden_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new file is open in another program: the copy of the original that was ready beside it
    goes again."""

    tapes = _tapes(tmp_path, count=1)

    def in_use(*_arguments: Any, **_options: Any) -> None:
        raise ValueError("1 Tape.flac is open in another program.")

    with closing(AutomationService.open(tapes.paths)) as service:
        (item,) = _convert(service, tapes)["result"]["items"]
        real = transactions._remove_verified_source
        with monkeypatch.context() as held:
            held.setattr(
                transactions,
                "_remove_verified_source",
                lambda path, *rest, **options: (
                    in_use() if path.suffix == ".flac" else real(path, *rest, **options)
                ),
            )
            assert service.invoke(UNDO, {"operation_id": item["id"]})["state"] == "UNDO_FAILED"
        assert tapes.files() == ["1 Tape.flac"]
        assert service.invoke(UNDO, {"operation_id": item["id"]})["state"] == "UNDONE"
        assert tapes.originals_are_back()
