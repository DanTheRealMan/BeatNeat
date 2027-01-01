"""0.9.11: what the conversion journal does for the Sound workshop.

A copy leaves its original where it is, so BeatNeat makes no copy of that original in recovery.
Wherever such a write or its Undo stops, and whatever happens to either file afterwards, the last
whole version of the song is never taken away, no file of somebody else changes, and the row says
only what is true.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application import test_v099_conversion_table as corners
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.application.test_v099_conversion_drive_away import (
    CONVERTED,
    ORIGINAL,
    Killed,
    _stop_at,
)

from beatneat.application import earlier_failures
from beatneat.application import format_conversion_transactions as conversions
from beatneat.application.companion_files import CompanionMove
from beatneat.application.format_conversion_preview import ConversionPreviewItem
from beatneat.application.metadata_mutation import capture_file_identity
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.sound_chain import ENHANCED_STAYS_AWAY, SoundMark
from beatneat.domain.sound_plan import SoundRecord

ENTRY, RUN = "e" * 32, "d" * 32
RECORD = SoundRecord(({"step": "tone"},), SoundMark.CHANGES, "wav", True)
NO_COPY = "BeatNeat made no copy of the original, because it was to stay at its place."
KIND = "conversion that keeps the original"


def _item(source: Path, target: Path, *, replaces: bool = False) -> ConversionPreviewItem:
    return ConversionPreviewItem(
        source,
        target,
        "ready",
        source_identity=capture_file_identity(source),
        retire_source=replaces,
        same_path_replacement=source == target,
    )


def _makes(content: bytes) -> conversions.StagePreparation:
    def prepare(_original: Path, stage: Path) -> conversions.StageVerifier:
        stage.write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        return lambda: conversions.StageAudioProof("identical_pcm", digest)

    return prepare


# 1. Every corner: what is at the place of the original, and where the copy is.


class Copies(corners.Table):
    """The table of 0.9.9 for copies of the Sound workshop."""

    def write(self, cell: corners.Cell) -> None:
        work = self.journaled.begin(
            _item(cell.source, cell.target),
            recovery_root=self.root,
            run_id=cell.run_id,
            operation_id=cell.entry_id,
            sound=RECORD,
        )
        assert isinstance(work, conversions.ConversionWork)
        made = _makes(cell.holds(CONVERTED))
        self.journaled.publish(self.journaled.stage_prepared(work, made))


def _expected(
    cell: corners.Cell, way: str, folder: str, state: str
) -> tuple[str, dict[str, bytes]]:
    """The rules of 0.9.9 for a whole copy, with one more: a checked copy that waits in its hidden
    folder gets its place when nothing is at the place of the original, or another song. Nothing of
    a copy lies in the recovery folder before its Undo, so it doesn't matter where that is."""

    folder = "whole copy" if folder == "recovery folder moved" else folder
    waits = way in {"a start after a conversion", "Undo of a stopped conversion"}
    away = cell.old == corners.KEPT or not cell.kept("whole copy")
    if folder != "drive away" and waits and cell.new == "hidden" and away:
        files = {**cell.files(), cell.target.name: CONVERTED}
        if way == "a start after a conversion" or cell.old != corners.KEPT:
            return "COMMITTED", files  # Undo leaves the last version of a song alone
        return "UNDONE", cell.files()
    return corners._expected(cell, way, folder, state)


_MORE_TRUE: tuple[tuple[str, Callable[[Path], bool]], ...] = (
    (r'The original is now "([^"]+)"\.', lambda path: corners._read(path) == ORIGINAL),
    (r'The new version is in recovery at "([^"]+)"\.', lambda p: corners._read(p) == CONVERTED),
)


_AFTER, _UNDO = "a start after a conversion", "Undo"
_PARTS = [
    *((way, "whole copy", "") for way in (*corners.WAYS, corners.AGAIN)),
    (_UNDO, "recovery folder moved", ""),
    *((way, "drive away", "") for way in (_AFTER, _UNDO)),
    *((way, "whole copy", twin) for way in (_AFTER, _UNDO) for twin in corners.TWINS[:2]),
]


@pytest.mark.parametrize(("way", "folder", "twin"), _PARTS, ids=["-".join(p) for p in _PARTS])
def test_every_corner_of_a_copy_ends_by_the_rules_and_says_what_is_true(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, way: str, folder: str, twin: str
) -> None:
    monkeypatch.setattr(corners, "_TRUE", (*corners._TRUE, *_MORE_TRUE))
    table = Copies(tmp_path, monkeypatch, KIND, twin)
    table.reach(way)
    assert not any(table.backup(cell).exists() for cell in table.cells)
    if folder != "whole copy" and table.root.exists():
        table.change_recovery(folder)
    table.away = folder == "drive away"
    before = {cell.number: table.entry(cell).state for cell in table.cells}
    wanted = {cell.name: _expected(cell, way, folder, before[cell.number]) for cell in table.cells}
    songs, there = table.whole_files(), {cell.name for cell in table.cells if cell.files()}

    refused: dict[int, str] = {}
    if way.startswith("Undo"):
        refused = table.undo()
    else:
        table.start()

    assert {cell.name: (table.entry(cell).state, cell.files()) for cell in table.cells} == wanted
    corners._no_song_is_lost(table, songs)
    if folder != "drive away":
        _rows_are_true(table, way, refused)

    rows = {cell.name: table.entry(cell) for cell in table.cells}
    seen = {cell.name: cell.files() for cell in table.cells}
    table.start()
    assert {cell.name: cell.files() for cell in table.cells} == seen
    assert {cell.name: table.entry(cell) for cell in table.cells} == rows

    if folder != "recovery folder moved":  # its Undo made a new one, which holds the copies now
        table.bring_back()
    table.start()
    table.undo()
    corners._no_song_is_lost(table, songs)
    for cell in table.cells:
        files = cell.files()
        # Never the last version of a song: Undo after the person deleted both has a copy.
        assert files or cell.name not in there, cell.name
        for name, content in seen[cell.name].items():
            if content != CONVERTED:
                assert files.get(name) == content, cell.name


def _rows_are_true(table: Copies, way: str, refused: dict[int, str]) -> None:
    wrong: dict[str, Any] = {}
    for cell in table.cells:
        entry = table.entry(cell)
        said = refused.get(cell.number, entry.message)
        untrue = corners._untrue(said) + corners._untrue(entry.message)
        for path in map(Path, re.findall(r'"([^"]+)"', f"{said} {entry.message}")):
            if path == Path(cell.target.name) and cell.asks_first(way):
                # The newer Rename names the old file by name and its new place in full.
                path = cell.target
            if not any(path.is_relative_to(place) for place in (cell.folder, table.root)):
                untrue.append(f"another song's: {path}")
        missing = []
        ended = entry.state in {"FAILED", "UNDONE"}
        newer = not ended and cell.asks_first(way)
        if newer:
            missing.append(corners.FIRST.format(cell.renamed))
        elif cell.found and not ended:
            missing.append(f'The new version is now "{cell.renamed}".')
        if entry.state == "UNDONE" and cell.named_after:
            missing.append(f'It is now "{cell.renamed}" and stays there.')
        elif ended and cell.new not in {"at its place", "hidden"}:
            missing.append(corners.MAY_BE)
        if ended and cell.source.name not in cell.files():
            missing.append(f'Nothing is at "{cell.source}" now.')
        if not newer and not cell.kept("whole copy") and way != "a start after a conversion":
            missing.append(NO_COPY)
        for never in ("is in recovery at", "gone or damaged", "recovery folder", "Undo needs it"):
            if never in said and "The new version is in recovery at" not in said:
                untrue.append(never)
        if ended and cell.left_over():
            untrue.append(f"left over: {cell.left_over()}")
        missing = [part for part in missing if part not in said]
        if missing or untrue:
            wrong[cell.name] = (entry.state, said, missing, untrue)
    assert wrong == {}


# 2. One song: BeatNeat ends, or the drive goes, at each step.


class Shelf:
    """One song, and a copy of it in another folder that takes its lyrics along."""

    def __init__(self, tmp_path: Path, content: bytes = CONVERTED) -> None:
        self.music, self.car = tmp_path / "Music", tmp_path / "Car"
        self.root = tmp_path / "Recovery"
        self.source, self.target = self.music / "Track.wav", self.car / "Track.flac"
        self.lyrics = (self.music / "Track.lrc", self.car / "Track.lrc")
        self.cue, self.sheet = self.car / "Album.cue", b'FILE "Track.flac" WAVE\r\n'
        self.music.mkdir()
        self.source.write_bytes(ORIGINAL)
        self.lyrics[0].write_bytes(b"[00:01.00] Made up")
        self.content = content
        self.factory = create_session_factory(create_database(tmp_path / "test.sqlite"))
        self.journaled = conversions.FormatConversionTransactions(self.factory)

    def begin(self, **more: Any) -> Any:
        return self.journaled.begin(
            _item(self.source, self.target),
            recovery_root=self.root,
            run_id=RUN,
            operation_id=ENTRY,
            companions=(
                CompanionMove(capture_file_identity(self.lyrics[0]), self.lyrics[1], copy=True),
            ),
            sound=RECORD,
            **more,
        )

    def write(self) -> Any:
        stage = self.journaled.stage_prepared(self.begin(), _makes(self.content))
        return self.journaled.publish(self.journaled.with_ready_file(stage, self.cue, self.sheet))

    def entry(self) -> Any:
        found = self.journaled.journal.entry(ENTRY)
        assert found is not None
        return found

    def start(self) -> None:
        conversions.FormatConversionTransactions(self.factory).recover_pending()

    def undo(self) -> Any:
        return conversions.FormatConversionTransactions(self.factory).undo(ENTRY)

    def in_the_car(self) -> dict[str, bytes]:
        found = (path for path in self.car.rglob("*") if path.is_file())
        return {path.relative_to(self.car).as_posix(): path.read_bytes() for path in found}

    @property
    def whole(self) -> dict[str, bytes]:
        return {
            "Track.flac": self.content,
            "Track.lrc": b"[00:01.00] Made up",
            "Album.cue": self.sheet,
        }

    def in_recovery(self) -> dict[str, bytes]:
        found = (path for path in self.root.rglob("*") if path.is_file())
        return {path.name: path.read_bytes() for path in found}


@pytest.fixture(params=[CONVERTED, ORIGINAL], ids=["new sound", "byte for byte"])
def shelf(tmp_path: Path, request: pytest.FixtureRequest) -> Shelf:
    return Shelf(tmp_path, request.param)


def _dies(
    monkeypatch: pytest.MonkeyPatch, step: str, before: bool, work: Callable[[], Any]
) -> None:
    def ends() -> None:
        raise Killed

    with monkeypatch.context() as scoped:
        _stop_at(scoped, step, before, ends)
        with pytest.raises(Killed):
            work()


_BEFORE = pytest.mark.parametrize("before", [True, False], ids=["before", "after"])


@_BEFORE
@pytest.mark.parametrize("step", ["noted", "put in place", "the end"])
def test_a_copy_that_stops_at_any_step_is_whole_or_gone_after_the_next_start(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, step: str, before: bool
) -> None:
    _dies(monkeypatch, step, before, shelf.write)
    shelf.start()

    assert shelf.source.read_bytes() == ORIGINAL
    if shelf.entry().state == "COMMITTED":
        assert shelf.in_the_car() == shelf.whole
        assert shelf.undo().state == "UNDONE"
        assert shelf.in_recovery()["converted.flac"] == shelf.content
    else:
        assert shelf.entry().state == "FAILED"
        assert conversions.was_interrupted(shelf.entry())
    assert shelf.in_the_car() == {} and shelf.source.read_bytes() == ORIGINAL


@_BEFORE
@pytest.mark.parametrize("step", ["noted", "taken away", "the end"])
def test_an_undo_of_a_copy_that_stops_at_any_step_is_finished_by_the_next_start(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, step: str, before: bool
) -> None:
    assert shelf.write().state == "COMMITTED"
    _dies(monkeypatch, step, before, shelf.undo)
    shelf.start()

    if shelf.entry().state == "COMMITTED":  # it ended before the Undo was noted
        assert shelf.in_the_car() == shelf.whole
        shelf.undo()
    assert shelf.entry().state == "UNDONE" and shelf.in_the_car() == {}
    assert shelf.source.read_bytes() == ORIGINAL
    assert shelf.in_recovery()["converted.flac"] == shelf.content


@pytest.mark.parametrize("which", ["converted.flac", "converted-companion-0.lrc"])
def test_an_undo_that_ended_in_the_middle_of_its_copy_can_go_on(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    shelf.write()
    real = conversions._copy_from_stable_handle

    def half(first: Path, second: Path) -> None:
        if second.name == which:
            second.write_bytes(first.read_bytes()[:5])
            raise Killed
        real(first, second)

    with monkeypatch.context() as scoped:
        scoped.setattr(conversions, "_copy_from_stable_handle", half)
        with pytest.raises(Killed):
            shelf.undo()
    assert shelf.in_the_car() == shelf.whole
    shelf.start()

    assert shelf.entry().state == "UNDONE" and shelf.in_the_car() == {}
    saved = shelf.in_recovery()
    assert saved["converted.flac"] == shelf.content and saved[f"unfinished-1-{which}"]


@pytest.mark.parametrize("when", ["while it is made", "after it was made"])
@pytest.mark.parametrize("how", ["edited", "gone"])
def test_a_song_that_changes_while_it_is_copied_is_not_written(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, how: str, when: str
) -> None:
    def change() -> None:
        shelf.source.unlink() if how == "gone" else shelf.source.write_bytes(b"mine")

    made = _makes(shelf.content)

    def prepare(original: Path, stage: Path) -> conversions.StageVerifier:
        verify = made(original, stage)
        if when == "while it is made":
            change()
        return verify

    stage = shelf.journaled.stage_prepared(shelf.begin(), prepare)
    if when == "after it was made":
        change()
    ended = shelf.journaled.publish(stage)

    if when == "after it was made" and how == "gone":
        # The checked copy is the only version that is left of this song.
        assert ended.state == "COMMITTED" and "Album.cue" not in shelf.in_the_car()
        assert shelf.in_the_car()["Track.flac"] == shelf.content and NO_COPY in ended.message
        with pytest.raises(ValueError, match="may be the last one in the Library"):
            shelf.undo()
        return
    if when == "after it was made":
        assert ended.state in {"FAILED", "COMMITTED"}
        assert shelf.source.read_bytes() == b"mine"
        return
    assert ended.state == "FAILED" and shelf.in_the_car() == {}
    assert shelf.source.exists() == (how == "edited")


def test_a_ready_file_never_takes_the_place_of_another(shelf: Shelf) -> None:
    stage = shelf.journaled.stage_prepared(shelf.begin(), _makes(shelf.content))
    shelf.cue.write_bytes(b"mine")
    with pytest.raises(ValueError, match="A file is at"):
        shelf.journaled.with_ready_file(stage, shelf.cue, shelf.sheet)
    with pytest.raises(ValueError, match="beside its new song"):
        shelf.journaled.with_ready_file(stage, shelf.music / "New.cue", shelf.sheet)

    assert shelf.journaled.publish(stage).state == "COMMITTED"
    assert shelf.in_the_car() == {**shelf.whole, "Album.cue": b"mine"}


# 3. What the start entry says, and what the journal refuses.


def test_a_copy_is_noted_with_its_sound_and_the_time_of_its_original(shelf: Shelf) -> None:
    started = shelf.write().started

    assert started["sound"] == RECORD.document() and started["original_stays"] is True
    assert started["source_bytes"] == {
        "size": len(ORIGINAL),
        "sha256": hashlib.sha256(ORIGINAL).hexdigest(),
        "modified_time_ns": shelf.source.stat().st_mtime_ns,
    }
    assert not Path(started["backup"]).parent.exists()


@pytest.mark.parametrize("allowed", [False, True], ids=["not allowed", "allowed and chosen"])
def test_only_an_enhanced_file_that_was_allowed_and_chosen_replaces_its_original(
    shelf: Shelf, allowed: bool
) -> None:
    adds = SoundRecord(({"step": "new"},), SoundMark.ADDS, "wav", True)
    item = _item(shelf.source, shelf.source, replaces=True)
    item = replace(item, audio=object())  # its plan, which the journal doesn't read

    def begin() -> Any:
        return shelf.journaled.begin(
            item,
            recovery_root=shelf.root,
            run_id=RUN,
            operation_id=ENTRY,
            sound=adds,
            enhanced_may_replace=allowed,
        )

    if not allowed:
        with pytest.raises(ValueError, match="Enhanced files may replace the original"):
            begin()
        assert shelf.journaled.journal.entry(ENTRY) is None and not shelf.root.exists()
        assert "Settings" in ENHANCED_STAYS_AWAY
        return
    done = shelf.journaled.publish(shelf.journaled.stage_prepared(begin(), _makes(CONVERTED)))
    assert done.state == "COMMITTED" and shelf.source.read_bytes() == CONVERTED
    assert Path(done.started["backup"]).read_bytes() == ORIGINAL
    assert "original_stays" not in done.started
    assert shelf.undo().state == "UNDONE" and shelf.source.read_bytes() == ORIGINAL


def test_a_conversion_without_the_workshop_still_needs_its_plan_and_keeps_a_copy(
    shelf: Shelf,
) -> None:
    with pytest.raises(ValueError, match="Only ready files"):
        shelf.journaled.begin(
            _item(shelf.source, shelf.target), recovery_root=shelf.root, run_id=RUN
        )


def test_a_copy_takes_over_a_correction_and_gives_it_back(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    shelf.write()
    said = {"made_by": ENTRY, "original": {"path": str(shelf.source)}, "changed": ["title"]}
    update, better = "f" * 32, shelf.content + b" with other tags"

    def correct() -> Any:
        work = shelf.journaled.begin_copy_tags(
            capture_file_identity(shelf.target),
            copy_tags=said,
            recovery_root=shelf.root,
            run_id="a" * 32,
            operation_id=update,
        )
        assert isinstance(work, conversions.ConversionWork)
        stage = shelf.journaled.stage_prepared(work, _makes(better))
        return shelf.journaled.publish(stage)

    _dies(monkeypatch, "put in place", False, correct)
    shelf.start()
    done = shelf.journaled.journal.entry(update)

    assert done is not None and done.state == "COMMITTED"
    assert done.started["copy_tags"] == said and not {"sound", "write_kind"} & set(done.started)
    assert Path(done.started["backup"]).read_bytes() == shelf.content
    assert shelf.target.read_bytes() == better
    assert shelf.journaled.undo(update).state == "UNDONE"
    assert shelf.target.read_bytes() == shelf.content


def test_the_original_of_a_copy_is_known_by_its_sound_when_its_tags_changed(
    tmp_path: Path,
) -> None:
    shelf = Shelf(tmp_path)
    shelf.source.unlink()
    write_wav(shelf.source, info={"INAM": "First title"})
    assert shelf.write().state == "COMMITTED"
    shelf.source.unlink()
    write_wav(shelf.source, info={"INAM": "A better title"})
    corrected = shelf.source.read_bytes()

    assert shelf.undo().state == "UNDONE"
    assert shelf.source.read_bytes() == corrected and shelf.in_the_car() == {}


def test_another_song_at_the_place_of_the_original_keeps_its_copy(tmp_path: Path) -> None:
    shelf = Shelf(tmp_path)
    shelf.source.unlink()
    write_wav(shelf.source)
    shelf.write()
    shelf.source.unlink()
    write_wav(shelf.source, seed=77)

    with pytest.raises(ValueError, match="is not the original") as refused:
        shelf.undo()
    assert NO_COPY in str(refused.value) and shelf.in_the_car() == shelf.whole


def test_an_earlier_failure_of_a_copy_can_be_judged_without_a_recovery_copy(
    shelf: Shelf,
) -> None:
    stage = shelf.journaled.stage_prepared(shelf.begin(), _makes(shelf.content))
    done = shelf.journaled.publish(stage)
    paths = conversions._Paths.from_entry(done)
    proof = {key: value for key, value in done.outcome.items() if key != "companions"}
    saved = paths.backup.with_name("converted.flac")

    def judge(undo: bool = False) -> str:
        original = done.started["source_bytes"]
        return earlier_failures._judge_format(paths, saved, original, proof, undo)

    assert judge() == "output"
    shelf.source.write_bytes(b"mine")
    assert judge() == "uncertain"
    shelf.source.write_bytes(ORIGINAL)
    shelf.target.unlink()
    assert judge() == "original"


@pytest.mark.parametrize("then", ["updated", "update undone", "changed by hand"])
def test_undo_takes_a_copy_that_took_over_a_correction(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, then: str
) -> None:
    shelf.write()
    first = capture_file_identity(shelf.target), shelf.target.stat().st_ino
    update, better = "f" * 32, shelf.content + b" with other tags"
    work = shelf.journaled.begin_copy_tags(
        capture_file_identity(shelf.target),
        copy_tags={"made_by": ENTRY},
        recovery_root=shelf.root,
        run_id="a" * 32,
        operation_id=update,
    )
    assert isinstance(work, conversions.ConversionWork)
    shelf.journaled.publish(shelf.journaled.stage_prepared(work, _makes(better)))
    if then == "changed by hand":
        shelf.target.write_bytes(b"mine")
        left = shelf.undo()
        assert "was changed since the conversion, so it stays" in left.message
        assert left.state == "UNDO_FAILED" and shelf.target.read_bytes() == b"mine"
        return
    if then == "update undone":
        shelf.journaled.undo(update)
        better = shelf.content
    # Linux can give the file its old number again. Then it is the first copy itself.
    there = capture_file_identity(shelf.target), shelf.target.stat().st_ino
    followed = None if there == first else update
    _dies(monkeypatch, "taken away", False, shelf.undo)
    shelf.start()

    assert shelf.entry().state == "UNDONE" and shelf.in_the_car() == {}
    assert shelf.entry().outcome.get("followed") == followed
    kept = Path(shelf.entry().started["backup"]).with_name("converted.flac")
    assert kept.read_bytes() == better
