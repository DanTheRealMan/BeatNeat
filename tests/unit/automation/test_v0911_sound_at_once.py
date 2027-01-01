"""0.9.11: two things at once, and what a stopped program leaves in hidden places.

A write that goes on keeps the Undo of its songs out, and an Undo keeps Continue out. Of two writes
that want one song, the first makes it and the second says so. What an answer, a row or Activity
says of a song is what is true at that moment.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError
from tests.sound_workshop import Workshop, open_workshop
from tests.unit.automation.test_sound_writes import LIMIT, LOUD, Controls, Crash

from beatneat.application import activity_feed, format_conversion_transactions
from beatneat.application.format_conversion_transactions import (
    SOMEONE_ELSE,
    FormatConversionTransactions,
)
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation import sound_operations
from beatneat.automation.format_conversion_operations import FormatConversionOperations
from beatneat.automation.sound_operations import SOUND_EXECUTE, SoundWorkshop
from beatneat.automation.sound_writes import (
    ANOTHER_WRITE,
    STILL_UNDOES,
    STILL_WRITES,
    SoundWrites,
)
from beatneat.db import format_conversion_repository
from beatneat.db.format_conversion_repository import FormatConversionPlaylistStore
from beatneat.db.plex_repair_journal import RepairJournal
from beatneat.domain.sound_requests import SoundUndoRequest

_REAL_ENGINE, _REAL_SILENCE = sound_operations.sound_engine, sound_operations.read_silence
_FIRST, _SECOND = "a" * 32, "b" * 32


class Run(Controls):
    """A run with an id of its own. ``resumed_from``: the one that it goes on with."""

    def __init__(self, run_id: str, resumed_from: str | None = None) -> None:
        self.run_id, self.resumed_from = run_id, resumed_from  # type: ignore[assignment]
        self.at_each_song: Callable[[], None] = lambda: None

    def position_progress(self, _done: int, _total: int, _path: str) -> None:
        self.at_each_song()


@pytest.fixture
def workshop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Workshop]:
    monkeypatch.setattr(SoundWorkshop, "_whole_album", lambda _self, _settings: lambda *_: None)
    with open_workshop(tmp_path, monkeypatch) as found:
        found.settings(conversion_workers=1)
        yield found


def _files(folder: Path) -> dict[str, tuple[bytes, int]]:
    return {
        path.relative_to(folder).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in folder.rglob("*")
        if path.is_file()
    }


def _start(workshop: Workshop, run: Run, confirmation: str) -> None:
    workshop.begin_run(
        run.run_id, arguments={"confirmation_id": confirmation}, resumed_from=run.resumed_from
    )


def _write(workshop: Workshop, run: Run, confirmation: str) -> dict[str, Any]:
    _start(workshop, run, confirmation)
    return SoundWrites(workshop.service).execute(confirmation, run)


def _stopped(workshop: Workshop, monkeypatch: pytest.MonkeyPatch, confirmation: str) -> None:
    """The first run ends when its first song has its place."""

    publish = FormatConversionTransactions.publish

    def ends(self: Any, *arguments: Any, **more: Any) -> Any:
        publish(self, *arguments, **more)
        raise Crash

    with monkeypatch.context() as scoped:
        scoped.setattr(FormatConversionTransactions, "publish", ends)
        with pytest.raises(Crash):
            _write(workshop, Run(_FIRST), confirmation)
    workshop.end_run(_FIRST, "interrupted")


def _once(work: Callable[[], Any]) -> tuple[Callable[..., None], list[Any]]:
    """``work`` at the first call, with its answer or its error."""

    told: list[Any] = []

    def now(*_call: Any) -> None:
        if not told:
            told.append(None)
            try:
                told[0] = work()
            except ValueError as error:
                told[0] = str(error)

    return now, told


def _entry_ids(workshop: Workshop) -> tuple[str, ...]:
    journal = FormatConversionTransactions(workshop.service.session_factory).journal
    return tuple(
        entry.entry_id for entry in journal.run_entries(_FIRST) if entry.state == "COMMITTED"
    )


@pytest.mark.parametrize("ask", ["the write", "one song"])
def test_no_undo_of_a_stopped_write_while_its_continue_works(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch, ask: str
) -> None:
    workshop.album(-30, -28, -34)
    before = _files(workshop.folder)
    confirmation = workshop.preview(workshop.check(LOUD, LIMIT, place="replace")["run_id"])[
        "confirmation_id"
    ]
    _stopped(workshop, monkeypatch, confirmation)
    request = (
        SoundUndoRequest(run_id=_FIRST)
        if ask == "the write"
        else SoundUndoRequest(operation_ids=_entry_ids(workshop))
    )
    writes = SoundWrites(workshop.service)
    workshop.engine.before, told = _once(lambda: writes.undo(request))

    result = _write(workshop, Run(_SECOND, _FIRST), confirmation)

    assert told == [STILL_WRITES]
    assert result["counts"] == {"written": 3, "failed": 0, "left": 0}, result["items"]
    workshop.end_run(_SECOND)
    assert writes.undo(SoundUndoRequest(run_id=_SECOND))["undone_count"] == 3
    assert _files(workshop.folder) == before


def test_no_continue_while_an_undo_of_the_write_works(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    workshop.album(-30, -28, -34)
    before = _files(workshop.folder)
    confirmation = workshop.preview(workshop.check(LOUD, LIMIT, place="replace")["run_id"])[
        "confirmation_id"
    ]
    _stopped(workshop, monkeypatch, confirmation)
    undo = Run("c" * 32)
    problem: list[str | None] = []

    def goes_on() -> Any:
        asked = {"confirmation_id": confirmation}
        problem.append(workshop.service._continue_problem(SOUND_EXECUTE, asked))
        return _write(workshop, Run(_SECOND, _FIRST), confirmation)

    undo.at_each_song, told = _once(goes_on)

    SoundWrites(workshop.service).undo(SoundUndoRequest(run_id=_FIRST), undo)

    assert (told, problem) == ([STILL_UNDOES], [STILL_UNDOES])
    FormatConversionTransactions(workshop.service.session_factory).recover_pending()
    assert _files(workshop.folder) == before


def test_a_song_that_was_undone_while_the_write_went_on_is_not_told_as_written(
    workshop: Workshop,
) -> None:
    """Activity undoes one file by the conversion journal, also while the run still works."""

    songs = workshop.album(-30, -28)
    confirmation = workshop.preview(workshop.check(LOUD, LIMIT, place="replace")["run_id"])[
        "confirmation_id"
    ]
    run = Run(_FIRST)

    def undone() -> Any:
        return FormatConversionOperations(workshop.service).undo(_entry_ids(workshop)[0])

    run.at_each_song, told = _once(undone)
    result = _write(workshop, run, confirmation)

    assert told[0]["state"] == "UNDONE"
    assert [item["state"] for item in result["items"]] == ["UNDONE", "COMMITTED"]
    assert [item["can_undo"] for item in result["items"]] == [False, True]
    assert result["counts"] == {"written": 1, "failed": 1, "left": 0}
    assert len(songs) == 2


def test_two_writes_of_one_check_at_the_same_moment(workshop: Workshop) -> None:
    workshop.album(-30, -28)
    before = _files(workshop.folder)
    check = workshop.check(LOUD, LIMIT, place="replace")["run_id"]
    first, second = (workshop.preview(check)["confirmation_id"] for _ in range(2))
    writes = SoundWrites(workshop.service)
    workshop.engine.before, told = _once(lambda: _write(workshop, Run(_SECOND), second))

    result = _write(workshop, Run(_FIRST), first)

    assert told == [ANOTHER_WRITE] and result["counts"]["written"] == 2
    with pytest.raises(ValueError, match="Another write of this check"):
        writes.arguments_for_submit(second)
    for run in (_FIRST, _SECOND):
        workshop.end_run(run)
    # It was not used up. The songs are other files now, and each of them says so.
    late = _write(workshop, Run("c" * 32), second)
    assert [item["state"] for item in late["items"]] == ["FAILED"] * 2
    assert writes.undo(SoundUndoRequest(run_id=_FIRST))["undone_count"] == 2
    assert _files(workshop.folder) == before


def test_of_two_checks_the_first_write_makes_the_song(workshop: Workshop, tmp_path: Path) -> None:
    """The songs that the other write began are refused one by one. A copy hinders nobody."""

    workshop.album(-30, -28)
    car = tmp_path / "Car"
    car.mkdir()
    before = _files(workshop.folder)
    replaces = [
        workshop.preview(workshop.check(LOUD, LIMIT, place="replace")["run_id"])["confirmation_id"]
        for _ in range(2)
    ]
    copies = [
        workshop.preview(
            workshop.check(LOUD, LIMIT, place="export_only", folder=str(car / name))["run_id"]
        )["confirmation_id"]
        for name in ("one", "two")
    ]
    workshop.engine.before, told = _once(lambda: _write(workshop, Run(_SECOND), replaces[1]))
    result = _write(workshop, Run(_FIRST), replaces[0])

    states = {item["path"]: item["state"] for item in result["items"]}
    other = {item["path"]: item["state"] for item in told[0]["items"]}
    assert set(states.values()) | set(other.values()) == {"COMMITTED", "FAILED"}
    # Each song was written by exactly one of them.
    assert all((states[path] == "COMMITTED") != (other[path] == "COMMITTED") for path in states)
    assert SOMEONE_ELSE in {item["message"] for item in told[0]["items"]}
    for run in (_FIRST, _SECOND):
        workshop.end_run(run)
        SoundWrites(workshop.service).undo(SoundUndoRequest(run_id=run))
    assert _files(workshop.folder) == before

    third, fourth = "c" * 32, "d" * 32
    workshop.engine.before, told = _once(lambda: _write(workshop, Run(fourth), copies[1]))
    result = _write(workshop, Run(third), copies[0])
    assert result["counts"]["written"] == told[0]["counts"]["written"] == 2


def test_the_first_error_is_told_when_nothing_can_be_noted(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    workshop.album(-30, -28)
    before = _files(workshop.folder)
    confirmation = workshop.preview(workshop.check(LOUD, LIMIT, place="replace")["run_id"])[
        "confirmation_id"
    ]
    append, failed = RepairJournal.append, []

    def full(self: Any, event: Any, **more: Any) -> Any:
        if event.event_type == "STARTED" and not failed:
            return append(self, event, **more)
        failed.append(event.event_type)
        raise OperationalError("COMMIT", {}, Exception(f"disk is full {len(failed)}"))

    with monkeypatch.context() as scoped:
        scoped.setattr(RepairJournal, "append", full)
        with pytest.raises(OperationalError, match="disk is full 1") as told:
            _write(workshop, Run(_FIRST), confirmation)
    assert len(failed) > 1 and any("disk is full 2" in note for note in told.value.__notes__)
    FormatConversionTransactions(workshop.service.session_factory).recover_pending()
    assert _files(workshop.folder) == before


def test_no_undo_is_offered_when_the_copy_of_the_original_is_gone(workshop: Workshop) -> None:
    workshop.album(-30, -28)
    check = workshop.check(LOUD, LIMIT, place="replace")["run_id"]
    workshop.write(check)
    rows = workshop.rows(check)["items"]
    assert [(row["status"], row["can_undo"]) for row in rows] == [("unneeded", True)] * 2

    recovery = FormatConversionOperations(workshop.service)._recovery_root(
        workshop.service._settings()
    )
    assert recovery is not None
    copies = sorted(recovery.rglob("original.wav"))
    copies[0].unlink()

    rows = workshop.rows(check)["items"]
    assert sorted(row["can_undo"] for row in rows) == [False, True]


def test_activity_counts_a_song_that_was_written_again_once(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    workshop.album(-30, -28, -34)
    confirmation = workshop.preview(workshop.check(LOUD, LIMIT, place="replace")["run_id"])[
        "confirmation_id"
    ]
    # The first run ends while its second song is made.
    calls: list[str] = []

    def ends(call: str, *_: Any) -> None:
        calls.append(call)
        if calls.count("render") == 2 and call == "render":
            raise Crash

    workshop.engine.before = ends
    with pytest.raises(Crash):
        _write(workshop, Run(_FIRST), confirmation)
    workshop.engine.before = lambda *_: None
    workshop.end_run(_FIRST, "interrupted")
    _write(workshop, Run(_SECOND, _FIRST), confirmation)
    workshop.end_run(_SECOND)
    sessions = workshop.service.session_factory
    journal = FormatConversionTransactions(sessions).journal
    states = [entry.state for entry in journal.run_entries(_FIRST)]
    assert states.count("FAILED") >= 1 and states.count("COMMITTED") == 3

    def said() -> tuple[Any, ...]:
        (row,) = activity_feed._format_conversion_entries(sessions)
        detail = activity_feed._format_conversion_detail(sessions, row)
        return (
            row.title,
            row.detail,
            row.outcome,
            row.count,
            len(detail.tracks),
            len(detail.undo_items),
        )

    whole = said()
    assert "stopped" not in whole[1] and whole[2:] == ("done", 3, 0, 3), whole
    # A run that is larger than what Activity reads of the journal is counted in the database.
    monkeypatch.setattr(activity_feed, "TOOL_JOURNAL_LIMIT", 2)
    format_conversion_repository._COUNTED.clear()
    assert said()[:4] == whole[:4]


def _hidden(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.rglob("*") if path.name.startswith("."))


@pytest.mark.parametrize(
    ("step", "goes_on"),
    [
        ("before it is noted", False),
        ("before it is noted", True),
        ("after its end", False),
        ("after its end", True),
        ("before its Undo", False),
    ],
)
def test_the_next_start_or_continue_clears_what_a_stopped_program_left_hidden(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch, step: str, goes_on: bool
) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for the real sound engine")
    monkeypatch.setattr(sound_operations, "sound_engine", _REAL_ENGINE)
    monkeypatch.setattr(sound_operations, "read_silence", _REAL_SILENCE)
    workshop.album(-30, -28)
    playlist = workshop.folder / "Order.m3u8"
    playlist.write_bytes(b"#EXTM3U\r\nAlbum/01.wav\r\nAlbum/02.wav\r\n")
    foreign = workshop.folder / f".Order.{'f' * 32}.playlist-next.m3u8.part"
    foreign.write_bytes(b"of something else")
    before = _files(workshop.folder)
    asked = workshop.preview(
        workshop.check({"step": "save", "target": "flac"}, place="replace")["run_id"]
    )
    assert asked["playlist_edits"]

    def ends(*_arguments: Any, **_more: Any) -> None:
        raise Crash

    writes, undo = SoundWrites(workshop.service), step == "before its Undo"
    if undo:
        _write(workshop, Run(_FIRST), asked["confirmation_id"])
        workshop.end_run(_FIRST)
    with monkeypatch.context() as scoped:
        if step == "after its end":
            scoped.setattr(format_conversion_transactions, "discard_prepared_playlist_swaps", ends)
        else:
            scoped.setattr(FormatConversionPlaylistStore, "append", ends)
        with pytest.raises(Crash):
            if undo:
                writes.undo(SoundUndoRequest(run_id=_FIRST))
            else:
                _write(workshop, Run(_FIRST), asked["confirmation_id"])
    if not undo:
        workshop.end_run(_FIRST, "interrupted")
    assert len(_hidden(workshop.folder)) > 1

    if goes_on:
        _write(workshop, Run(_SECOND, _FIRST), asked["confirmation_id"])
        workshop.end_run(_SECOND)
    else:
        FormatConversionTransactions(workshop.service.session_factory).recover_pending()

    assert _hidden(workshop.folder) == [foreign.name]
    writes.undo(SoundUndoRequest(run_id=_FIRST))
    after = _files(workshop.folder)
    assert after.pop("Order.m3u8")[0] == before.pop("Order.m3u8")[0]  # it was saved again
    assert after == before
