"""0.9.11: copies leave their original alone, take their cue sheet along, and go on after a stop.

An enhanced file replaces its original only when the setting allows it and the person chose that
song. Nothing starts while a drive is away, and Continue says so before it takes the run.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mutagen.flac import FLAC
from sqlalchemy import text
from tests.sound_workshop import Workshop, open_workshop
from tests.unit.automation.test_sound_writes import BY_ALBUM, LIMIT, LOUD, Controls, Crash

from beatneat.application import volume_reachability
from beatneat.application.format_conversion_transactions import FormatConversionTransactions
from beatneat.application.sound_check import SONG_GONE
from beatneat.application.sound_copies import SoundCopies
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.sound_note import read_note_text
from beatneat.automation import sound_operations, sound_write_run
from beatneat.automation.format_conversion_operations import FormatConversionOperations
from beatneat.automation.sound_copies_update import SOUND_COPIES_UPDATE
from beatneat.automation.sound_operations import SOUND_EXECUTE, SoundWorkshop
from beatneat.automation.sound_writes import CHOOSE_ENHANCED, SoundWrites
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.format_conversion import CONVERSION_IO_ERROR
from beatneat.domain.sound_chain import ENHANCED_STAYS_AWAY, SoundMark
from beatneat.domain.sound_note import read_note
from beatneat.domain.sound_plan import SongPlan, SoundRecord
from beatneat.domain.sound_requests import SoundUndoRequest

FLAC_FILE = {"step": "save", "target": "flac"}
_REAL_ENGINE, _REAL_SILENCE = sound_operations.sound_engine, sound_operations.read_silence


@pytest.fixture
def workshop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Workshop]:
    monkeypatch.setattr(SoundWorkshop, "_whole_album", lambda _self, _settings: lambda *_: None)
    with open_workshop(tmp_path, monkeypatch) as found:
        yield found


@pytest.fixture
def real_engine(workshop: Workshop, monkeypatch: pytest.MonkeyPatch) -> None:
    """For another format: the made-up engine writes WAV only."""

    assert workshop.engine
    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for the real sound engine")
    monkeypatch.setattr(sound_operations, "sound_engine", _REAL_ENGINE)
    monkeypatch.setattr(sound_operations, "read_silence", _REAL_SILENCE)


def _album(workshop: Workshop, *levels: float) -> list[Path]:
    """An album with a cue sheet for all its songs, a cover and one song's lyrics."""

    songs = workshop.album(*levels)
    folder = songs[0].parent
    lines = [f'FILE "{song.name}" WAVE\r\n  TRACK {n:02} AUDIO\r\n' for n, song in _numbered(songs)]
    (folder / "Album.cue").write_bytes("".join(lines).encode())
    songs[0].with_suffix(".lrc").write_text("[00:00.10] Made up", encoding="utf-8")
    return songs


def _numbered(songs: list[Path]) -> list[tuple[int, Path]]:
    return list(enumerate(songs, 1))


def _files(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file()
    }


def _car(tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    car = tmp_path / "Car"
    car.mkdir()
    return car, {"place": "export_only", "folder": str(car), "by_album": True}


def _recovery(workshop: Workshop) -> Path:
    root = FormatConversionOperations(workshop.service)._recovery_root(workshop.service._settings())
    assert root is not None
    return root / "format-conversion-recovery"


def _crash_at(monkeypatch: pytest.MonkeyPatch, workshop: Workshop, step: str, nth: int) -> None:
    """The program ends at the ``nth`` time of a step, and only once."""

    seen: list[str] = []

    def here(call: str, *_: Any) -> None:
        seen.extend([call] if call == step else [])
        if len(seen) == nth and call == step:
            seen.append("over")
            raise Crash

    def around(name: str, before: str, after: str) -> None:
        real = getattr(FormatConversionTransactions, name)

        def hook(self: Any, *arguments: Any, **more: Any) -> Any:
            here(before)
            result = real(self, *arguments, **more)
            here(after)
            return result

        monkeypatch.setattr(FormatConversionTransactions, name, hook)

    workshop.engine.before = here
    around("begin", "before the start", "started")
    around("publish", "made", "in its place")
    around("with_ready_file", "before the cue sheet", "with the cue sheet")


STEPS = {
    "before the start": 2,
    "started": 2,
    "render": 2,
    "prove": 2,
    "recheck": 2,
    "made": 2,
    "before the cue sheet": 1,
    "with the cue sheet": 1,
    "in its place": 2,
    "in its place, all of them": 3,
}


@pytest.mark.parametrize("together", [False, True], ids=["songs", "an album as a whole"])
@pytest.mark.parametrize("step", STEPS)
def test_copies_go_on_after_a_crash_at_any_moment(
    workshop: Workshop,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    step: str,
    together: bool,
) -> None:
    workshop.settings(conversion_workers=1)
    songs = _album(workshop, -30, -28, -34)
    before, (car, where) = _files(workshop.folder), _car(tmp_path)
    check = workshop.check(BY_ALBUM if together else LOUD, LIMIT, **where)["run_id"]
    asked = workshop.preview(check)
    assert asked["recovery_capacity"]["planned_bytes"] == 0 == asked["estimate"]["backup_bytes"]
    _crash_at(monkeypatch, workshop, step.partition(",")[0], STEPS[step])
    workshop.begin_run(Controls().run_id)
    writes = SoundWrites(workshop.service)
    with pytest.raises(Crash):
        writes.execute(asked["confirmation_id"], Controls())
    assert _files(workshop.folder) == before

    result = SoundWrites(workshop.service).execute(asked["confirmation_id"], Controls())

    assert result["counts"] == {"written": 3, "failed": 0, "left": 0}, result["items"]
    assert _files(workshop.folder) == before and result["stayed_behind"] == []
    made = _files(car)
    names = {f"Band/Album/{song.stem}" for song in songs}
    wanted = {f"{name}.wav" for name in names} | {"Band/Album/Album.cue", "Band/Album/01.lrc"}
    assert set(made) == wanted
    assert made["Band/Album/Album.cue"].count(b".wav") == 3
    assert not list(_recovery(workshop).rglob("original*"))
    workshop.end_run(Controls().run_id)
    entries = [item["operation_id"] for item in result["items"]]
    back = writes.undo(SoundUndoRequest(operation_ids=tuple(entries)))
    assert back["undone_count"] == 3, back["items"]
    assert _files(car) == {} and _files(workshop.folder) == before


def test_repeating_a_sound_preview_gives_a_fresh_confirmation(
    workshop: Workshop, tmp_path: Path
) -> None:
    _album(workshop, -30)
    _, where = _car(tmp_path)
    check = workshop.check(LOUD, LIMIT, **where)["run_id"]
    first = workshop.preview(check)["confirmation_id"]
    second = workshop.preview(check)["confirmation_id"]
    assert first and second and first != second


@pytest.mark.parametrize("claim", [False, True])
def test_a_changed_sound_preview_cannot_be_used(
    workshop: Workshop, tmp_path: Path, claim: bool
) -> None:
    _album(workshop, -30)
    _, where = _car(tmp_path)
    check = workshop.check(LOUD, LIMIT, **where)["run_id"]
    identifier = workshop.preview(check)["confirmation_id"]
    with workshop.service.session_factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO format_conversion_plans (confirmation_id, plan_document, created_at) "
                "SELECT :other, json_set(plan_document, '$.cover_max_dimension', 1234), created_at "
                "FROM format_conversion_plans WHERE confirmation_id = :id"
            ),
            {"id": identifier, "other": "f" * 64},
        )
    identifier = "f" * 64
    writes = SoundWrites(workshop.service)
    with pytest.raises(ValueError, match="confirmation"):
        if claim:
            writes._claim(identifier, Controls().run_id, Controls())
        else:
            writes._waiting(identifier)


def test_more_copies_than_the_limit_of_recovery_are_made(
    workshop: Workshop, tmp_path: Path
) -> None:
    """The limit counts copies of originals, and a copy leaves its original where it is."""

    _album(workshop, -30, -28, -34)
    car, where = _car(tmp_path)
    workshop.settings(recovery_limit_mode="file_count", recovery_max_file_count=1)
    run = workshop.write(workshop.check(LOUD, LIMIT, **where)["run_id"])
    assert run["result"]["counts"] == {"written": 3, "failed": 0, "left": 0}
    assert len(list(car.rglob("*.wav"))) == 3 and not list(_recovery(workshop).rglob("*"))


@pytest.mark.usefixtures("real_engine")
@pytest.mark.parametrize("copied", [False, True], ids=["another format", "as they are"])
def test_the_journal_and_the_file_say_what_was_done(
    workshop: Workshop, tmp_path: Path, copied: bool
) -> None:
    _album(workshop, -30)
    car, where = _car(tmp_path)
    steps = [{"step": "cut"}] if copied else [LOUD, LIMIT, FLAC_FILE]
    run = workshop.write(workshop.check(*steps, **where)["run_id"])
    entry = FormatConversionTransactions(workshop.service.session_factory).journal.entry(
        run["result"]["items"][0]["operation_id"]
    )
    assert entry is not None
    record = SoundRecord.from_started(entry.started)
    assert record is not None and record.source_lossless and record.source_codec
    assert entry.started["source_bytes"]["modified_time_ns"] > 0
    (made,) = (path for path in car.rglob("*") if path.suffix in {".wav", ".flac"})
    note = read_note(read_note_text(made))
    if copied:  # byte for byte: nothing was done to it, and nothing is added
        assert (record.mark, record.steps, note) == (SoundMark.KEEPS, (), None)
        return
    # The limiter had nothing to do here, so nothing says that it did something.
    assert record.mark is SoundMark.CHANGES
    assert [step["step"] for step in record.steps] == ["loudness", "save"]
    assert note is not None and note.steps == ("loudness",)
    assert FLAC(made)["title"] == ["Song 1"]


# Added sound. No step of this version adds any, so these songs are said to.


@pytest.fixture
def adds_sound(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(SongPlan, "mark", property(lambda _self: SoundMark.ADDS))


@pytest.mark.usefixtures("adds_sound")
def test_an_enhanced_file_replaces_its_original_only_when_allowed_and_chosen(
    workshop: Workshop,
) -> None:
    song, other = workshop.song("one.wav"), workshop.song("two.wav")
    before = {path: path.read_bytes() for path in (song, other)}
    assert workshop.check(LOUD, LIMIT, place="replace")["result"]["ready_count"] == 0
    workshop.settings(sound_enhanced_may_replace=True)
    check = workshop.check(LOUD, LIMIT, place="replace")["run_id"]
    rows = {Path(row["path"]): row for row in workshop.rows(check)["items"]}
    assert not any(row["tick"] for row in rows.values())

    everything = workshop.preview(check)
    assert everything["ready_count"] == 0 and everything["confirmation_id"] is None
    assert set(everything["left_out"].values()) == {CHOOSE_ENHANCED}
    chosen = workshop.preview(check, {str(song): rows[song]["change"]})
    assert chosen["ready_count"] == 1 and chosen["left_out"] == {}

    workshop.settings(sound_enhanced_may_replace=False)
    assert workshop.preview(check, {str(song): rows[song]["change"]})["left_out"] == {
        str(song): ENHANCED_STAYS_AWAY
    }
    run = workshop.service.invoke(SOUND_EXECUTE, {"confirmation_id": chosen["confirmation_id"]})
    refused = workshop.service.get_operation_run(run["run_id"], wait_seconds=60)
    assert refused["status"] == "refused" and ENHANCED_STAYS_AWAY in str(refused["error"])
    assert {path: path.read_bytes() for path in before} == before

    workshop.settings(sound_enhanced_may_replace=True)
    done = workshop.write(check, {str(song): rows[song]["change"]})
    assert done["result"]["counts"]["written"] == 1
    assert song.read_bytes() != before[song] and other.read_bytes() == before[other]
    SoundWrites(workshop.service).undo(SoundUndoRequest(run_id=done["run_id"]))
    assert song.read_bytes() == before[song]


@pytest.mark.usefixtures("adds_sound")
def test_the_journal_refuses_an_enhanced_file_that_nobody_chose(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = workshop.song("one.wav")
    before = song.read_bytes()
    workshop.settings(sound_enhanced_may_replace=True)
    check = workshop.check(LOUD, LIMIT, place="replace")["run_id"]
    (row,) = workshop.rows(check)["items"]
    real = sound_write_run.SoundWriteRun

    def without_the_choice(*arguments: Any, **more: Any) -> Any:
        run = real(*arguments, **more)
        run.enhanced = frozenset()
        return run

    monkeypatch.setattr("beatneat.automation.sound_writes.SoundWriteRun", without_the_choice)
    run = workshop.write(check, {str(song): row["change"]})
    (item,) = run["result"]["items"]
    assert item["state"] == "FAILED" and item["message"] == ENHANCED_STAYS_AWAY
    assert song.read_bytes() == before


# A stop, a drive and the Library.


def _stopped(workshop: Workshop, monkeypatch: pytest.MonkeyPatch, *steps: Any, **where: Any) -> str:
    """A write that ended after its first song has its place and before the Library read it."""

    workshop.settings(conversion_workers=1)
    asked = workshop.preview(workshop.check(*steps, **where)["run_id"])
    workshop.begin_run(Controls().run_id)
    with monkeypatch.context() as scoped:
        _crash_at(scoped, workshop, "in its place", 1)
        with pytest.raises(Crash):
            SoundWrites(workshop.service).execute(asked["confirmation_id"], Controls())
        workshop.engine.before = lambda _call, _path: None
    return str(asked["confirmation_id"])


def _known(workshop: Workshop, path: Path) -> bool:
    with workshop.service.session_factory() as session:
        row = InventoryRepository(session).get_by_path(path)
        return row is not None and row.status != "unavailable"


@pytest.mark.usefixtures("real_engine")
def test_the_library_reads_what_a_stopped_write_had_finished(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = workshop.album(-30, -28)
    confirmation = _stopped(workshop, monkeypatch, FLAC_FILE, place="replace")
    made = [song.with_suffix(".flac") for song in songs]
    assert (made[0].exists(), _known(workshop, made[0])) == (True, False)

    result = SoundWrites(workshop.service).execute(confirmation, Controls())
    assert result["counts"]["written"] == 2
    assert [_known(workshop, path) for path in (*made, *songs)] == [True, True, False, False]


def test_continue_and_undo_wait_for_a_drive(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    songs = _album(workshop, -30, -28)
    before, (car, where) = _files(workshop.folder), _car(tmp_path)
    confirmation = _stopped(workshop, monkeypatch, LOUD, LIMIT, **where)
    writes, there = SoundWrites(workshop.service), [True]
    problem = workshop.service._continue_problem
    assert problem(SOUND_EXECUTE, {"confirmation_id": confirmation}) is None

    monkeypatch.setattr(volume_reachability, "volume_answers", lambda *_a, **_more: there[0])
    there[0] = False
    said = problem(SOUND_EXECUTE, {"confirmation_id": confirmation})
    assert said is not None and "drive" in said
    entries = FormatConversionTransactions(writes.sessions).journal.run_entries(Controls().run_id)
    first = next(entry for entry in entries if entry.state == "COMMITTED")
    copies = _files(car)
    workshop.end_run(Controls().run_id, "interrupted")
    with pytest.raises(ValueError, match="doesn't answer"):
        writes.undo(SoundUndoRequest(operation_ids=(first.entry_id,)))
    assert _files(car) == copies

    there[0] = True
    workshop.settings(backup_directory=str(tmp_path / "Elsewhere"))
    said = problem(SOUND_EXECUTE, {"confirmation_id": confirmation})
    assert said is not None and said.startswith("The recovery folder changed. Change it")
    workshop.settings(backup_directory=str(_recovery(workshop).parent))
    assert len(songs) == 2 and _files(workshop.folder) == before


# Copies and their originals.


def _correct(song: Path) -> None:
    from mutagen.id3 import TIT2
    from mutagen.wave import WAVE

    wave = WAVE(song)
    wave.tags.add(TIT2(encoding=3, text=["A better title"]))
    wave.save()


@pytest.mark.usefixtures("real_engine")
def test_a_copy_takes_over_a_correction_and_still_goes_with_the_undo_of_its_write(
    workshop: Workshop, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song, other = workshop.album(-30, -28)
    car, where = _car(tmp_path)
    run = workshop.write(workshop.check(LOUD, LIMIT, FLAC_FILE, **where)["run_id"])
    made = {path.name: path for path in car.rglob("*.flac")}
    monkeypatch.setattr(SoundCopies, "_is_same_song", lambda *_: True)
    _correct(song)
    workshop.scan()
    made["02.flac"].unlink()
    _correct(other)

    asked = workshop.service.invoke(SOUND_COPIES_UPDATE, {"originals": [str(song), str(other)]})
    update = workshop.service.get_operation_run(asked["run_id"], wait_seconds=60)["result"]
    assert [item["state"] for item in update["items"]] == ["updated"], update
    assert (update["counts"]["updated"], update["counts"]["missing"]) == (1, 1)
    assert FLAC(made["01.flac"])["title"] == ["A better title"]

    undone = SoundWrites(workshop.service).undo(SoundUndoRequest(run_id=run["run_id"]))
    assert undone["undone_count"] == 2, undone["items"]
    assert not list(car.rglob("*")) and song.exists() and other.exists()


def test_a_cue_sheet_that_cannot_go_along_is_told(
    workshop: Workshop, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = _album(workshop, -30, -28)
    car, where = _car(tmp_path)
    check = workshop.check(LOUD, LIMIT, **where)["run_id"]
    real = FormatConversionTransactions.with_ready_file

    def in_the_way(self: Any, stage: Any, target: Path, data: bytes) -> Any:
        target.write_bytes(b"mine")
        return real(self, stage, target, data)

    monkeypatch.setattr(FormatConversionTransactions, "with_ready_file", in_the_way)
    result = workshop.write(check)["result"]
    assert result["counts"]["written"] == 2
    assert len(result["stayed_behind"]) == 1 and "Album.cue" in result["stayed_behind"][0]
    assert next(car.rglob("*.cue")).read_bytes() == b"mine"

    # Only some of the songs: the sheet stays behind, and the list says why.
    shutil.rmtree(car / "Band")
    partly = workshop.check(LOUD, LIMIT, scope={"paths": [str(songs[0])]}, **where)["run_id"]
    (row,) = workshop.rows(partly)["items"]
    assert any("Album.cue also names songs" in note for note in row["notes"])


# What an Undo leaves behind, and what a reason says.


def test_undo_takes_the_folders_it_made_and_no_other(workshop: Workshop, tmp_path: Path) -> None:
    """The folders of copies go with the last copy. One that was there before stays, empty or not,
    and so does one in which somebody put a file."""

    songs = workshop.album(-30, -28)
    car, where = _car(tmp_path)
    (car / "Mine").mkdir()
    run = workshop.write(workshop.check(LOUD, LIMIT, **where)["run_id"])
    items, writes = run["result"]["items"], SoundWrites(workshop.service)
    made = {path.parent for path in car.rglob("*.wav")}
    assert len(items) == len(songs) and len(made) == 1 and car not in made

    writes.undo(SoundUndoRequest(operation_ids=(items[0]["operation_id"],)))
    assert all(folder.is_dir() for folder in made)
    writes.undo(SoundUndoRequest(operation_ids=(items[1]["operation_id"],)))
    assert sorted(path.name for path in car.rglob("*")) == ["Mine"]

    run = workshop.write(workshop.check(LOUD, LIMIT, **where)["run_id"])
    note = made.pop() / "note.txt"
    note.write_text("kept", encoding="utf-8")
    undone = writes.undo(SoundUndoRequest(run_id=run["run_id"]))
    assert undone["undone_count"] == 2
    assert [path for path in car.rglob("*") if path.is_file()] == [note]


def test_a_folder_that_was_there_stays_when_its_copies_go(
    workshop: Workshop, tmp_path: Path
) -> None:
    workshop.album(-30)
    car, where = _car(tmp_path)
    run = workshop.write(workshop.check(LOUD, LIMIT, **where)["run_id"])
    folder = next(car.rglob("*.wav")).parent
    writes = SoundWrites(workshop.service)
    writes.undo(SoundUndoRequest(run_id=run["run_id"]))
    assert not folder.exists()
    folder.mkdir(parents=True)  # this time the person made it
    run = workshop.write(workshop.check(LOUD, LIMIT, **where)["run_id"])
    writes.undo(SoundUndoRequest(run_id=run["run_id"]))
    assert folder.is_dir() and not list(folder.iterdir())


def test_a_song_that_went_away_is_told_without_numbers_of_the_system(
    workshop: Workshop, tmp_path: Path
) -> None:
    songs = workshop.album(-30, -28)
    _, where = _car(tmp_path)
    check = workshop.check(LOUD, LIMIT, **where)
    away = songs[0].with_name("away.bin")
    songs[0].rename(away)
    assert workshop.preview(check["run_id"])["left_out"] == {str(songs[0]): SONG_GONE}

    away.rename(songs[0])
    check = workshop.check(LOUD, LIMIT, **where)

    def refuse(call: str, path: Path) -> None:
        if call == "render":
            raise PermissionError(13, "Access is denied", str(path), 5)

    workshop.engine.before = refuse
    run = workshop.write(check["run_id"])
    told = [item["message"] for item in run["result"]["items"]]
    assert told == [CONVERSION_IO_ERROR] * len(songs)
    assert all("Error" not in one and str(tmp_path) not in one for one in told)


def test_another_preview_of_the_same_batch_cannot_claim_a_song_in_use(
    workshop: Workshop, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation import sound_writes

    _album(workshop, -30)
    _, where = _car(tmp_path)
    check = workshop.check(LOUD, LIMIT, **where)["run_id"]
    first = workshop.preview(check)["confirmation_id"]
    other = workshop.preview(check)["confirmation_id"]
    writes = SoundWrites(workshop.service)
    busy, waiting = Controls(), Controls()
    waiting.run_id = "b" * 32
    writes._claim(first, busy.run_id, busy)
    monkeypatch.setattr(
        sound_writes, "active_runs", lambda _sessions, runs: {busy.run_id}.intersection(runs)
    )
    with pytest.raises(ValueError, match="Another write"):
        writes.arguments_for_submit(other)
    with pytest.raises(ValueError, match="Another write"):
        writes._claim(other, waiting.run_id, waiting)
    # Refusing the overlap did not consume the second confirmation.
    assert writes._waiting(other).check_run_id == check
