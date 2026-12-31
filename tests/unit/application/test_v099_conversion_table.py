"""0.9.9: every corner of a conversion or a leveling that stopped in the middle, and of its Undo.

What is at the place of the original, what the recovery folder holds and where the new file is now
make a table. A start and Undo go through all of it. The end is one of a few rules
(:func:`_expected`), each row says only what is true, and no file changes that BeatNeat did not
write. A second conversion can have written the same bytes: no song's row then names the other one's
file. Another song can have had the place of the new file, and a new name from BeatNeat: it is never
called the new version. Another song can also have the place of an original that the conversion
kept: Undo then leaves the new version alone.

0.9.10: when BeatNeat renamed the new version, Undo asks for that change to be undone first, and
then it gives the original back. A song that another program saved while its conversion ran stays,
and the conversion ends as not done.
"""

from __future__ import annotations

import errno
import os
import re
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.application.test_format_conversion_transactions import _OPTIONS, FakeCodec
from tests.unit.application.test_v099_conversion_drive_away import (
    CONVERTED,
    ORIGINAL,
    Killed,
    _stop_at,
)

from beatneat.application import format_conversion_transactions as conversions
from beatneat.application import recovery_availability as availability
from beatneat.application import volume_reachability
from beatneat.application.activity_feed import read_activity
from beatneat.application.format_conversion_preview import (
    ConversionCandidate,
    ConversionLocation,
    ConversionPlacement,
    preview_format_conversion,
)
from beatneat.application.metadata_mutation import capture_file_identity
from beatneat.application.recovery_capacity import assess_recovery_capacity
from beatneat.application.recovery_memo import RecoveryMemo
from beatneat.application.scan_service import ScanService
from beatneat.audio.format_conversion_verification import ConversionAudioVerification
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.scope import OperationScope

KINDS = ("conversion", "conversion that keeps the original", "leveling")
WAYS = (
    "a start after a conversion",
    "a start after an Undo",
    "Undo",
    "Undo of a stopped conversion",
)
AGAIN = "Undo after a refused one"
FOLDERS = (
    "whole copy",
    "damaged copy",
    "no copy",
    "its folder moved",
    "recovery folder moved",
    "locked",
    "drive away",
)
OLD = ("empty", "original", "edited")
NEW = (
    "at its place",
    "hidden",
    "renamed by BeatNeat",
    "renamed elsewhere, then scanned",
    "renamed elsewhere",
    "moved to another drive, then scanned",
    "deleted",
    "edited",
    "renamed by BeatNeat, then edited",
    "deleted, and another song there got a new name from BeatNeat",
)
MOVED = "moved to another drive, then scanned"
FOUND = ("renamed by BeatNeat", "renamed elsewhere, then scanned", MOVED)
# Where the new file of the other conversion is that wrote the same bytes.
TWINS = ("at its place", *FOUND, "deleted")
KEPT = "renamed by BeatNeat"  # an original that the conversion kept
# Another song is in the file of that original now, or had its place until BeatNeat's Rename.
OTHER, OTHER_RENAMED = "another song was copied over it", "deleted, and another song was renamed"
SAVED_ANEW = "edited by a program that writes a new file"
KEPT_OLD = (KEPT, OTHER, OTHER_RENAMED, SAVED_ANEW)
OLD_EDITED, NEW_EDITED = ORIGINAL + b" with other tags", CONVERTED + b" with other tags"
OTHER_SONG = b"x" * len(CONVERTED)
MAY_BE = "The new version was not at its place, so it may be there under another name."
FIRST = 'Undo the newer change first: BeatNeat renamed "Track.flac". It is now "{}".'
_MARK = b" of song "


def _read(path: Path) -> bytes:
    """What a file holds, without the mark of its song."""

    return path.read_bytes().partition(_MARK)[0]


@dataclass(frozen=True)
class Cell:
    """One song: what is at the place of its original, and where its new file is."""

    number: int
    old: str
    new: str
    folder: Path
    kind: str
    song: int
    # Another conversion wrote the same bytes, and whether this is that other one.
    twin: bool = False
    other: bool = False

    @property
    def name(self) -> str:
        whose = f"the twin of song {self.song}: " if self.other else ""
        return f"{whose}original {self.old}, new file {self.new}"

    @property
    def found(self) -> bool:
        """Whether anybody can know where the new file is, now that it left its place. A copy of it
        can be the other conversion's as well, and BeatNeat's Rename makes a copy."""

        copied = self.new in {"renamed by BeatNeat", MOVED}
        return self.new in FOUND and not (self.twin and copied)

    def asks_first(self, way: str) -> bool:
        """0.9.10: BeatNeat renamed what was at the place of the new file, whatever that file holds
        now. Undo asks for that change to be undone first. Else the song would be there twice."""

        if "BeatNeat" not in self.new or way not in {"Undo", AGAIN}:
            return False
        if self.kind == "leveling":  # one name: a file that is there now is answered for first
            return self.old == "empty" or (self.old == "edited" and self.found)
        if way == "Undo":
            return True
        if self.kind == "conversion":
            return self.old != "original"  # else the start before has ended the Undo already
        return self.found and self.old != "original"

    @property
    def named_after(self) -> bool:
        """Whether an Undo that is done can name the new file: its bytes are in the same folder, and
        no other conversion can have written that file."""

        copied = self.new in {"renamed by BeatNeat", MOVED}
        return self.new in {*FOUND, "renamed elsewhere"} and not (self.twin and copied)

    def holds(self, content: bytes) -> bytes:
        return content + _MARK + str(self.song).encode()

    @property
    def entry_id(self) -> str:
        return f"{self.number:032x}"

    @property
    def run_id(self) -> str:
        return f"{self.number + 4096:032x}"

    @property
    def target(self) -> Path:
        return self.folder / "Track.flac"

    @property
    def source(self) -> Path:
        return self.target if self.kind == "leveling" else self.folder / "Track.wav"

    @property
    def renamed(self) -> Path:
        return self.folder / ("01 Track.flac" if "BeatNeat" in self.new else "Another name.flac")

    @property
    def original_now(self) -> Path:
        return self.folder / "01 Track.wav" if self.old in {KEPT, OTHER_RENAMED} else self.source

    def kept(self, folder: str) -> bool:
        """Whether anybody can know that an original is still there that the conversion kept. Only
        the copy in recovery can tell that a file with other tags is that original."""

        edited = self.old in {"edited", SAVED_ANEW}
        return self.old in {"original", KEPT} or (edited and folder == "whole copy")

    def files(self) -> dict[str, bytes]:
        """What the person sees there."""

        return {
            path.name: _read(path)
            for path in self.folder.iterdir()
            if path.is_file() and not path.name.startswith(".")
        }

    def left_over(self) -> list[str]:
        return [path.name for path in self.folder.iterdir() if path.name.startswith(".")]


class _Codec(FakeCodec):
    def __init__(self, cell: Cell) -> None:
        self.original, self.converted = cell.holds(ORIGINAL), cell.holds(CONVERTED)

    def encode(self, recipe: Any, *, input_path: Path) -> None:
        assert input_path.read_bytes() == self.original
        Path(recipe.arguments[-1]).write_bytes(self.converted)

    def verify(self, source: Path, stage: Path, recipe: Any) -> ConversionAudioVerification:
        assert (source.read_bytes(), stage.read_bytes()) == (self.original, self.converted)
        return ConversionAudioVerification(recipe.plan.verification, 48_000, 48_000, "0" * 64, 0)


def _sound(path: Path) -> bytes:
    """What a file sounds like, whatever its tags say."""

    return path.read_bytes().replace(b" with other tags", b"")


class Table:
    """The songs of one kind, each stopped in its own way, with one recovery folder. ``twin``: the
    songs whose original is gone, and a second conversion of each one, with its new file there."""

    def __init__(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, twin: str = ""
    ) -> None:
        self.base, self.root, self.kind = tmp_path, tmp_path / "Recovery", kind
        self.factory = create_session_factory(create_database(tmp_path / "test.sqlite"))
        self.journaled = conversions.FormatConversionTransactions(self.factory)
        self.monkeypatch = monkeypatch
        self.moved: list[tuple[Path, Path]] = []
        self.away = False
        monkeypatch.setattr(
            volume_reachability, "volume_answers", lambda *_a, **_options: not self.away
        )
        # Some thousand small files: nothing here depends on their reaching the disk.
        monkeypatch.setattr(os, "fsync", lambda _file: None)
        monkeypatch.setattr(conversions, "media_audio_payload_digest", _sound, raising=False)
        self.cells: list[Cell] = []
        for song, (old, new) in enumerate(_corners(kind), start=1):
            if twin and old != "empty":
                continue
            for state in (new, twin) if twin else (new,):
                number, other = len(self.cells) + 1, len(self.cells) % 2 == 1 and twin != ""
                folder = tmp_path / "Music" / f"{number:02}"
                self.cells.append(Cell(number, old, state, folder, kind, song, twin != "", other))
        for cell in self.cells:
            cell.folder.mkdir(parents=True)
            cell.source.write_bytes(cell.holds(ORIGINAL))
        self.scan()

    def scan(self, songs: tuple[Path, ...] = ()) -> None:
        every = (path for cell in self.cells for path in (cell.source, cell.target))
        ScanService(self.factory, inspector=lambda _path: {"status": "ok"}).scan(
            OperationScope(
                roots=(), selected_files=songs or tuple(path for path in every if path.exists())
            )
        )

    def entry(self, cell: Cell) -> Any:
        found = self.journaled.journal.entry(cell.entry_id)
        assert found is not None
        return found

    def backup(self, cell: Cell) -> Path:
        return (
            self.root
            / conversions.RECOVERY_NAMESPACE
            / cell.entry_id
            / f"original{cell.source.suffix}"
        )

    # How each song got there.

    def write(self, cell: Cell) -> None:
        if self.kind == "leveling":
            work = self.journaled.begin_leveling(
                capture_file_identity(cell.source),
                cell.target,
                recovery_root=self.root,
                run_id=cell.run_id,
                operation_id=cell.entry_id,
            )

            def prepare(_backup: Path, stage: Path) -> Any:
                stage.write_bytes(cell.holds(CONVERTED))
                return lambda: conversions.StageAudioProof("identical_pcm", "0" * 64)

            assert isinstance(work, conversions.ConversionWork)
            self.journaled.publish(self.journaled.stage_prepared(work, prepare))
            return
        codec = _Codec(cell)
        keeps = self.kind == "conversion that keeps the original"
        item = preview_format_conversion(
            [ConversionCandidate(cell.source)],
            _OPTIONS,
            ConversionPlacement(
                location=ConversionLocation.BESIDE if keeps else ConversionLocation.REPLACE,
                recovery_root=None if keeps else self.root,
            ),
            intake_folders=(),
            probe=codec.probe,
            assess_recovery=lambda root, count, size: assess_recovery_capacity(
                root,
                mode="disabled",
                maximum_file_count=100,
                maximum_bytes=10_000_000,
                planned_file_count=count,
                planned_bytes=size,
            ),
        ).items[0]
        assert (item.status, item.target) == ("ready", cell.target)
        self.journaled.execute(
            item,
            options=_OPTIONS,
            recovery_root=self.root,
            run_id=cell.run_id,
            codec=codec,
            apply_tags=lambda _source, _stage, _plan: None,
            operation_id=cell.entry_id,
        )

    def stops(self, step: str, before: bool, work: Callable[[], Any]) -> None:
        def ends() -> None:
            raise Killed

        with self.monkeypatch.context() as scoped:
            _stop_at(scoped, step, before, ends)
            with pytest.raises(Killed):
                work()

    def reach(self, way: str) -> None:
        """BeatNeat ended in the middle, or the conversion is finished and Undo comes next."""

        for cell in self.cells:
            hidden = cell.new == "hidden"
            if way in {"a start after a conversion", "Undo of a stopped conversion"}:
                self.stops("put in place", hidden, lambda cell=cell: self.write(cell))
                continue
            self.write(cell)
            if way == AGAIN:
                self._refused(cell)
            if hidden or way == "a start after an Undo":
                step = "taken away" if hidden else "noted"
                self.stops(step, False, lambda cell=cell: self.journaled.undo(cell.entry_id))
        self.scan()
        for cell in self.cells:
            self._since(cell)
        self.scan(tuple(cell.renamed for cell in self.cells if cell.new in FOUND))
        if way == AGAIN:
            self.start()
            rows = [(self.entry(cell), cell.files()) for cell in self.cells]
            (self.base / "judged.json").unlink(missing_ok=True)
            self.start()  # a song that the person took away stays away
            assert [(self.entry(cell), cell.files()) for cell in self.cells] == rows

    def _refused(self, cell: Cell) -> None:
        """Undo while another program uses the new file: it stays, and the row says that."""

        real = conversions._remove_verified_source

        def busy(path: Path, *arguments: Any, **options: Any) -> Any:
            if path == cell.target:
                raise PermissionError(errno.EACCES, "The file is in use", str(path))
            return real(path, *arguments, **options)

        with self.monkeypatch.context() as scoped:
            scoped.setattr(conversions, "_remove_verified_source", busy)
            assert self.journaled.undo(cell.entry_id).state == "UNDO_FAILED"

    def _since(self, cell: Cell) -> None:
        """What the person, BeatNeat's Rename or another program did afterwards."""

        # Written before the new file goes: Linux can give a file made after that its file number.
        written = cell.folder.with_name(f"{cell.number:02} written")
        if cell.old in {"original", "edited"}:
            written.write_bytes(cell.holds(ORIGINAL if cell.old == "original" else OLD_EDITED))
        if cell.new.startswith("renamed by BeatNeat"):
            self._rename(cell.target, cell.renamed)
            if "edited" in cell.new:
                cell.renamed.write_bytes(cell.holds(NEW_EDITED))
        elif "another song" in cell.new:
            cell.target.write_bytes(cell.holds(OTHER_SONG))
            self._rename(cell.target, cell.renamed)
        elif "renamed elsewhere" in cell.new:
            cell.target.rename(cell.renamed)
        elif cell.new == MOVED:
            shutil.copy2(cell.target, cell.renamed)
            cell.target.unlink()
        elif cell.new == "deleted":
            cell.target.unlink()
        elif cell.new == "edited":
            cell.target.write_bytes(cell.holds(NEW_EDITED))
        if cell.old in {"original", "edited"}:
            if cell.source.exists():  # an original that the conversion kept stays the same file
                cell.source.write_bytes(written.read_bytes())
                written.unlink()
            else:
                written.replace(cell.source)
        elif cell.old == KEPT:
            self._rename(cell.source, cell.original_now)
        elif cell.old == SAVED_ANEW:
            anew = cell.folder / "Track.new"
            anew.write_bytes(cell.holds(OLD_EDITED))
            anew.replace(cell.source)
        elif cell.old == OTHER:
            cell.source.write_bytes(cell.holds(OTHER_SONG))
        elif cell.old == OTHER_RENAMED:
            cell.source.unlink()
            cell.source.write_bytes(cell.holds(OTHER_SONG))
            self.scan((cell.source,))
            self._rename(cell.source, cell.original_now)
        elif cell.source != cell.target:
            cell.source.unlink(missing_ok=True)

    def _rename(self, song: Path, to: Path) -> None:
        """BeatNeat's own Rename: a checked copy under the new name, then the old name goes."""

        held = song.stat()
        shutil.copy2(song, to)
        song.unlink()
        with self.factory.begin() as session:
            InventoryRepository(session).relocate_filename_only(
                source_path=song,
                target_path=to,
                size_bytes=held.st_size,
                modified_time_ns=held.st_mtime_ns,
            )

    def change_recovery(self, how: str) -> None:
        for cell in self.cells:
            backup = self.backup(cell)
            if how == "damaged copy":
                backup.write_bytes(b"x" * len(ORIGINAL))
            elif how == "no copy":
                backup.unlink()
            elif how == "its folder moved":
                self._move(backup.parent, self.base / "Elsewhere" / cell.entry_id)
        if how in {"recovery folder moved", "drive away"}:
            self._move(self.root, self.base / "Elsewhere")
        self.away = how == "drive away"
        if how == "locked":
            real, locked = capture_file_identity, {self.backup(cell) for cell in self.cells}

            def capture(path: Path) -> Any:
                if path in locked:
                    raise PermissionError(errno.EACCES, "The file is in use", str(path))
                return real(path)

            self.monkeypatch.setattr(conversions, "capture_file_identity", capture)

    def _move(self, folder: Path, to: Path) -> None:
        to.parent.mkdir(exist_ok=True)
        folder.rename(to)
        self.moved.append((folder, to))

    def bring_back(self) -> None:
        while self.moved:
            folder, to = self.moved.pop()
            to.rename(folder)
        self.away = False
        self.monkeypatch.setattr(conversions, "capture_file_identity", capture_file_identity)

    # A start, or Undo.

    def start(self) -> None:
        """The next start of BeatNeat. It remembers what the last one judged, as it always does."""

        memo = RecoveryMemo(self.base / "judged.json")
        conversions.FormatConversionTransactions(self.factory).recover_pending(memo)
        memo.save()

    def undo(self) -> dict[int, str]:
        refused = {}
        for cell in self.cells:
            try:
                conversions.FormatConversionTransactions(self.factory).undo(cell.entry_id)
            except ValueError as error:
                refused[cell.number] = str(error)
        return refused

    def whole_files(self) -> dict[str, int]:
        """How many whole versions of each song exist anywhere, by the place they are in."""

        found: dict[str, int] = {}
        for cell in self.cells:
            places = [cell.folder, self.backup(cell).parent]
            places += [to for folder, to in self.moved if folder == self.backup(cell).parent]
            places += [
                to / conversions.RECOVERY_NAMESPACE / cell.entry_id
                for folder, to in self.moved
                if folder == self.root
            ]
            found[cell.name] = sum(
                path.is_file() and _read(path) in (ORIGINAL, CONVERTED)
                for place in places
                if place.exists()
                for path in place.rglob("*")
            )
        return found


def _corners(kind: str) -> Iterator[tuple[str, str]]:
    for old in (*OLD, *(KEPT_OLD if kind == "conversion that keeps the original" else ())):
        for new in NEW:
            if kind == "leveling" and old != "empty" and new in {"at its place", "edited"}:
                continue  # both have one place
            yield old, new


def _expected(
    cell: Cell, way: str, folder: str, state: str, files: dict[str, bytes] | None = None
) -> tuple[str, dict[str, bytes]]:
    """The rules, and which files the person sees then."""

    if way == "Undo of a stopped conversion":
        # What a start does comes first. What is finished then is undone.
        state, files = _expected(cell, "a start after a conversion", folder, state)
        if state != "COMMITTED":
            return state, files
        return _expected(replace(cell, new="at its place"), "Undo", folder, state, files)
    now = cell.files() if files is None else files
    retires = cell.kind != "conversion that keeps the original"
    back = {**now, cell.source.name: ORIGINAL} if retires else now
    whole, gone = folder == "whole copy", folder in {"damaged copy", "no copy"}
    if folder == "drive away":
        return state, now  # a missing file proves nothing then
    if cell.kind == "leveling" and cell.old == "original":
        # One name: the original is back at the place of the new file, wherever that is now.
        return ("FAILED" if way == "a start after a conversion" else "UNDONE"), now
    if way == "a start after a conversion":
        if cell.new == "at its place":
            return "COMMITTED", now
        if cell.found or cell.new == "edited":
            return "RECOVERY_REQUIRED", now  # the new version is the song
        if cell.old == "edited" and retires and not (cell.new == "hidden" and whole):
            return "RECOVERY_REQUIRED", now  # the edited original is the song
        if cell.old not in {"empty", KEPT} and (retires or cell.kept(folder)):
            return "FAILED", now
        if cell.new == "hidden" and gone:
            return "COMMITTED", {**now, cell.target.name: CONVERTED}
        if whole or (cell.new != "hidden" and not retires):
            return "FAILED", back
        return "RECOVERY_REQUIRED", now
    if cell.found and way == AGAIN and cell.old == "original":
        return "UNDONE", now  # the person put the original back, and the start ended it
    if cell.found or cell.asks_first(way):
        return ("COMMITTED" if way == "Undo" else "UNDO_FAILED"), now
    if cell.new == "edited" or (cell.old == "edited" and retires):
        return "UNDO_FAILED", now
    if cell.new == "at its place":
        if not retires and not cell.kept(folder):  # the new version is the last one there is
            return ("COMMITTED" if way == "Undo" else "UNDO_FAILED"), now
        if not whole:
            return "UNDO_FAILED", now
        back.pop(cell.target.name)
        return "UNDONE", {**back, cell.source.name: ORIGINAL} if retires else back
    if cell.old == "empty" and retires and cell.new != "hidden" and not whole:
        return "UNDO_FAILED", now
    return "UNDONE", back if cell.old == "empty" else now


# Each sentence that names a file, and what has to be true of it.
_TRUE: tuple[tuple[str, Callable[[Path], bool]], ...] = (
    (r'The new version is now "([^"]+)"\.', lambda path: _read(path) == CONVERTED),
    (
        r'The new version is at its place, "([^"]+)"\.',
        lambda path: _read(path) == CONVERTED,
    ),
    (
        r'Undo the newer change first: BeatNeat renamed "Track\.flac"\. It is now "([^"]+)"\.',
        Path.exists,
    ),
    (
        r'The new version was not at its place\. It is now "([^"]+)" and stays there\.',
        lambda path: _read(path) == CONVERTED,
    ),
    (
        r'The file at "([^"]+)" was changed or replaced after the (?:conversion|leveling) began\.',
        lambda path: _read(path) in (OLD_EDITED, OTHER_SONG),
    ),
    (r'The original is at its place, "([^"]+)"\.', lambda path: _read(path) == ORIGINAL),
    (r'The original is no longer at its place, "([^"]+)",', lambda path: not path.exists()),
    (r'To undo the conversion, copy it to "([^"]+)" first\.', lambda path: not path.exists()),
    (r'The original is in recovery at "([^"]+)"\.', lambda path: _read(path) == ORIGINAL),
    (r'A whole copy is at "([^"]+)"\.', lambda path: _read(path) == ORIGINAL),
    (r'Its hidden copy "([^"]+)" waits', lambda path: _read(path) == ORIGINAL),
    (
        r'The new version was checked and is at "([^"]+)"\.',
        lambda path: _read(path) == CONVERTED,
    ),
    (r'A copy of the new version is at "([^"]+)"\.', lambda path: _read(path) == CONVERTED),
    (
        # With one name for both, nobody can know which of the two was changed.
        r'The song at "([^"]+)" was changed since the (?:conversion|leveling), so it stays\.',
        lambda path: _read(path) in (OLD_EDITED, NEW_EDITED),
    ),
    (
        r'Another file is at "([^"]+)" now, and it stays\.',
        lambda path: _read(path) in (OLD_EDITED, NEW_EDITED),
    ),
    (
        r'The file at "([^"]+)" is not the original, or it was changed since\. It stays\.',
        lambda path: _read(path) in (OLD_EDITED, OTHER_SONG),
    ),
    (r'The recovery folder "([^"]+)" is not there now\.', lambda path: not path.exists()),
    (
        r'When BeatNeat looked, the recovery folder "([^"]+)" was not there\.',
        lambda path: path.name != "",
    ),
    (
        r'When BeatNeat looked, the copy of the original at "([^"]+)" could not be read\.',
        lambda path: path.name != "",
    ),
    (
        r'The copy of the original at "([^"]+)" is gone or damaged',
        lambda path: path.parent.exists() and (not path.exists() or _read(path) != ORIGINAL),
    ),
    (r'The copy of the original at "([^"]+)" could not be read now\.', Path.exists),
    (r'Nothing is at "([^"]+)" now\.', lambda path: not path.exists()),
    (r'copy (?:it|the new version) to "([^"]+)" yourself\.', lambda path: not path.exists()),
)


def _untrue(said: str) -> list[str]:
    """What a row says of a file and is not so. Each path has to be in a sentence above."""

    wrong, rest = [], said
    for pattern, holds in _TRUE:
        for found in re.finditer(pattern, said):
            path = Path(found[1])
            if not holds(path):
                wrong.append(found[0])
            rest = rest.replace(found[0], "")
    return wrong + [f"unknown: {path}" for path in re.findall(r'"[^"]+"', rest)]


def _must_say(cell: Cell, way: str, folder: str, state: str, table: Table) -> list[str]:
    """What the row can't leave out."""

    backup, retires = table.backup(cell), cell.kind != "conversion that keeps the original"
    parts = []
    waits = state not in {"FAILED", "UNDONE"}
    if waits and cell.asks_first(way):
        return [FIRST.format(cell.renamed)]
    if cell.found and waits:
        parts.append(f'The new version is now "{cell.renamed}".')
    if state == "UNDONE" and cell.named_after:
        parts.append(f'It is now "{cell.renamed}" and stays there.')
    elif not waits and cell.new not in {"at its place", "hidden"}:
        parts.append(MAY_BE)
    now = cell.files()
    if not retires and cell.source.name not in now and state in {"FAILED", "UNDONE"}:
        parts.append(f'Nothing is at "{cell.source}" now.')
    elif not retires and not cell.kept(folder) and way != "a start after a conversion":
        last = now.get(cell.target.name) == CONVERTED
        if last and cell.source.name not in now:
            parts.append(f'The original is no longer at its place, "{cell.source}"')
        elif cell.source.name in now and (last or state in {"FAILED", "UNDONE"}):
            parts.append(f'The file at "{cell.source}" is not the original, or it was changed')
        if last and folder == "whole copy":
            parts.append(f'The original is in recovery at "{backup}".')
    if state == "COMMITTED" and way == "a start after a conversion":
        looked = {
            "locked": f'the copy of the original at "{backup}" could not be read.',
            "its folder moved": f'the recovery folder "{backup.parent}" was not there.',
            "recovery folder moved": f'the recovery folder "{table.root}" was not there.',
        }.get(folder)
        parts += [f"When BeatNeat looked, {looked} Undo needs it."] if looked else []
    if state in {"RECOVERY_REQUIRED", "UNDO_FAILED"} and cell.old != "original":
        parts.append(
            {
                "whole copy": f'"{backup}"',
                "damaged copy": f'"{backup}" is gone or damaged',
                "no copy": f'"{backup}" is gone or damaged',
                "locked": f'"{backup}" could not be read now',
                "its folder moved": f'The recovery folder "{backup.parent}" is not there now.',
                "recovery folder moved": f'The recovery folder "{table.root}" is not there now.',
            }[folder]
        )
    if state in {"RECOVERY_REQUIRED", "UNDO_FAILED"} and cell.old == "edited" and retires:
        parts.append(f'"{cell.source}"')
    return parts


_PARTS = [
    *((kind, way, folder, "") for kind in KINDS for way in WAYS for folder in FOLDERS),
    *((kind, AGAIN, "whole copy", "") for kind in KINDS),
    *(
        (kind, way, "whole copy", twin)
        for kind in KINDS
        for way in ("a start after a conversion", "Undo")
        for twin in TWINS
    ),
]


@pytest.mark.parametrize(
    ("kind", "way", "folder", "twin"),
    _PARTS,
    ids=["-".join((*part[:3], *([f"twin {part[3]}"] if part[3] else []))) for part in _PARTS],
)
def test_every_corner_ends_by_the_rules_and_says_what_is_true(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, way: str, folder: str, twin: str
) -> None:
    table = Table(tmp_path, monkeypatch, kind, twin)
    table.reach(way)
    table.change_recovery(folder)
    before = {cell.number: table.entry(cell).state for cell in table.cells}
    wanted = {cell.name: _expected(cell, way, folder, before[cell.number]) for cell in table.cells}
    songs, there = table.whole_files(), {cell.name for cell in table.cells if cell.files()}

    refused: dict[int, str] = {}
    if way.startswith("Undo"):
        refused = table.undo()
    else:
        table.start()

    assert {cell.name: (table.entry(cell).state, cell.files()) for cell in table.cells} == wanted
    _no_song_is_lost(table, songs)
    assert _without_the_original(table, folder) == []
    if folder == "drive away":
        assert all("drive" in said for said in refused.values())
        assert len(refused) == (len(table.cells) if way.startswith("Undo") else 0)
    else:
        _rows_are_true(table, way, folder, refused)

    # The next start finds nothing else to do, and the rows stay as they are.
    rows = {cell.name: table.entry(cell) for cell in table.cells}
    seen = {cell.name: cell.files() for cell in table.cells}
    table.start()
    assert {cell.name: cell.files() for cell in table.cells} == seen
    assert {cell.name: table.entry(cell) for cell in table.cells} == rows

    # Everything is back: a start and Undo then end what can end, as the rows say.
    table.bring_back()
    table.start()
    _no_song_is_lost(table, songs)
    table.undo()
    _no_song_is_lost(table, songs)
    for cell in table.cells:
        files = cell.files()
        assert files or cell.name not in there, cell.name  # never the last version of a song
        for name, content in seen[cell.name].items():
            if content not in (ORIGINAL, CONVERTED):
                assert files.get(name) == content, cell.name  # not a file that BeatNeat wrote
        if "renamed" in cell.new or cell.new == MOVED:
            assert {CONVERTED, NEW_EDITED} & set(files.values()), cell.name
        if folder in {"damaged copy", "no copy"} or kind == "conversion that keeps the original":
            continue
        if cell.asks_first("Undo") and table.entry(cell).state in {"COMMITTED", "UNDO_FAILED"}:
            continue  # that change is undone first (the next test does it)
        if cell.old != "edited" and not (cell.found or cell.new == "edited"):
            assert files[cell.source.name] == ORIGINAL, (cell.name, table.entry(cell).message)
            assert table.entry(cell).state in {"FAILED", "UNDONE"}, cell.name
            assert not cell.left_over(), cell.name


@pytest.mark.parametrize("folder", ["whole copy", "its folder moved"])
@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("kind", KINDS)
def test_the_original_is_back_when_the_person_does_what_the_row_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, way: str, folder: str
) -> None:
    table = Table(tmp_path, monkeypatch, kind)
    table.reach(way)
    table.change_recovery(folder)
    table.undo() if way.startswith("Undo") else table.start()

    # Bring the folder back and move an edited file away. When the new version has another name now,
    # copy the original to a name of its own. An original that the conversion kept stays, and one
    # that was deleted is copied back.
    table.bring_back()
    kept = kind == "conversion that keeps the original"
    # 0.9.10: a song that another program saved meanwhile stays, and its conversion has ended.
    stopped = way in {"a start after a conversion", "Undo of a stopped conversion"}
    saved = [
        cell
        for cell in table.cells
        if (cell.old, cell.new) == ("edited", "hidden") and stopped and not kept
        if folder == "whole copy"
    ]
    for cell in saved:
        said = table.entry(cell).message
        assert table.entry(cell).state == "FAILED" and not cell.left_over(), said
        assert cell.files() == {cell.source.name: OLD_EDITED}, said
        assert f'The original is in recovery at "{table.backup(cell)}".' in said
        assert _read(table.backup(cell)) == ORIGINAL
    for cell in table.cells:
        for path in {cell.target} if kept else {cell.source, cell.target}:
            if path.exists() and _read(path) in (OLD_EDITED, NEW_EDITED):
                path.rename(path.with_name(f"Mine {path.name}"))
        if cell.old == OTHER:
            cell.source.rename(cell.folder / "Another song.wav")
        if cell.found:
            shutil.copy2(table.backup(cell), cell.folder / f"The original{cell.source.suffix}")
        elif cell.old in {"empty", OTHER, OTHER_RENAMED} and kept:
            cell.source.write_bytes(table.backup(cell).read_bytes())
    table.start()
    promised = [
        cell.name
        for cell in table.cells
        if cell.new == "hidden" and not kept and cell not in saved
        if _read(cell.source) != ORIGINAL
    ]
    assert promised == []  # "the next start of BeatNeat then puts the original back"
    refused = table.undo()

    # 0.9.10: BeatNeat's own Rename is undone first, as Undo says. The other song that had the name
    # for a while then goes elsewhere, and an edited new version, too.
    first = {cell.number for cell in table.cells if FIRST[:30] in refused.get(cell.number, "")}
    assert way != "Undo" or first
    for cell in table.cells:
        if cell.number in first:
            assert FIRST.format(cell.renamed) in refused[cell.number]
            table._rename(cell.renamed, cell.target)
            if _read(cell.target) != CONVERTED:
                cell.target.rename(cell.folder / "Mine too.flac")
            if kept and not cell.source.exists():  # as the next answer says
                shutil.copy2(table.backup(cell), cell.source)
    refused = table.undo()

    # Some of them ended with the first start already.
    ended = {cell.number for cell in table.cells if table.entry(cell).state == "FAILED"}
    # With one name for both, the original is back at the place of the new version. That ends it.
    back = {cell.number for cell in table.cells if (kind, cell.old) == ("leveling", "original")}
    renamed = {cell.number for cell in table.cells if cell.found} - ended - back
    renamed -= first  # its rename was undone, so this Undo went through
    assert renamed <= set(refused) <= ended | renamed, refused
    for cell in table.cells:
        if cell.number in renamed:
            assert {ORIGINAL, CONVERTED} <= set(cell.files().values()), cell.name
            continue
        assert table.entry(cell).state in {"FAILED", "UNDONE"}, cell.name
        assert not cell.left_over(), cell.name
        if not kept and cell not in saved:
            assert _read(cell.source) == ORIGINAL, cell.name


def _without_the_original(table: Table, folder: str) -> list[str]:
    """The songs whose original is nowhere whole: neither at a place of its own nor in the recovery
    folder, wherever that is now. A copy that somebody damaged or deleted is not BeatNeat's."""

    missing = []
    for cell in table.cells:
        backup = table.backup(cell)
        places = [cell.source, cell.original_now, backup]
        for left, to in table.moved:
            if backup.is_relative_to(left):
                places.append(to / backup.relative_to(left))
        if folder in {"damaged copy", "no copy"} and cell.old != "original":
            continue
        if not any(place.is_file() and _read(place) == ORIGINAL for place in places):
            missing.append(cell.name)
    return missing


def _no_song_is_lost(table: Table, before: dict[str, int]) -> None:
    """A whole version is still there, or the one that the person edited is and the row has ended.
    While a row is open, nothing whole goes away at all."""

    after, lost = table.whole_files(), []
    for cell in table.cells:
        ended = table.entry(cell).state in {"FAILED", "UNDONE"}
        edited = {OLD_EDITED, NEW_EDITED} & set(cell.files().values())
        if after[cell.name] < (
            before[cell.name] if not ended else before[cell.name] and not edited
        ):
            lost.append((cell.name, table.entry(cell).state, before[cell.name], after[cell.name]))
    assert lost == []


def _rows_are_true(table: Table, way: str, folder: str, refused: dict[int, str]) -> None:
    wrong: dict[str, Any] = {}
    for cell in table.cells:
        entry = table.entry(cell)
        said = refused.get(cell.number, entry.message)
        missing = [
            part for part in _must_say(cell, way, folder, entry.state, table) if part not in said
        ]
        untrue = _untrue(said) + _untrue(entry.message)
        ours = (cell.folder, table.root)
        for path in map(Path, re.findall(r'"([^"]+)"', f"{said} {entry.message}")):
            place = cell.folder / path  # a name without a folder is one of this folder
            if not any(place.is_relative_to(each) for each in ours):
                untrue.append(f"another song's: {path}")
        if way.startswith("Undo") and entry.state == "FAILED":
            said = f"{said} {conversions.taken_back(entry)}"
        original = cell.files().get(cell.source.name) == ORIGINAL
        if "The original is at its place." in said and not original:
            untrue.append("The original is at its place.")
        if entry.state in {"FAILED", "UNDONE"} and cell.left_over():
            untrue.append(f"left over: {cell.left_over()}")
        if missing or untrue:
            wrong[cell.name] = (entry.state, said, missing, untrue)
    assert wrong == {}

    kept = {
        entry.operation_ids[0]: "originals kept in the recovery folder" in entry.detail
        for entry in read_activity(table.factory).entries
        if entry.journal == "format_conversion"
    }
    lies = [cell.name for cell in table.cells if kept.get(cell.entry_id) and folder != "whole copy"]
    # A finished conversion whose Undo was refused before anything was written keeps its row.
    allowed = [cell.name for cell in table.cells if table.entry(cell).state == "COMMITTED"]
    assert [name for name in lies if way != "Undo" or name not in allowed] == []


@pytest.mark.parametrize("why", ["no access", "locked", "its drive is away"])
@pytest.mark.parametrize("old", ["original", "edited", KEPT, OTHER, OTHER_RENAMED])
@pytest.mark.parametrize("way", ["Undo", AGAIN])
def test_undo_waits_while_nobody_can_read_the_file_at_the_old_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, way: str, old: str, why: str
) -> None:
    table = Table(tmp_path, monkeypatch, "conversion that keeps the original")
    table.cells = [c for c in table.cells if (c.old, c.new) == (old, "at its place")]
    table.reach(way)
    (cell,) = table.cells
    place, answers, elsewhere = cell.original_now, availability.drives_answer, tmp_path / "Away"
    before, files = table.entry(cell), cell.files()

    def refuses(real: Callable[[Path], Any]) -> Callable[[Path], Any]:
        def look(path: Path) -> Any:
            if path == place:
                raise PermissionError(errno.EACCES, "No access", str(path))
            return real(path)

        return look

    with monkeypatch.context() as scoped:
        if why == "no access":
            scoped.setattr(conversions, "path_present", refuses(conversions.path_present))
        elif why == "locked":
            scoped.setattr(conversions, "capture_file_identity", refuses(capture_file_identity))
        else:
            place.rename(elsewhere)
            scoped.setattr(
                availability,
                "drives_answer",
                lambda *named, **how: [str(place)] not in named and answers(*named, **how),
            )
        table.start()
        said = table.undo()[cell.number]
        table.start()
        assert table.entry(cell) == before
    if why == "its drive is away":
        assert "drive" in said
        elsewhere.rename(place)
    else:
        waits = f'The file at "{place}" could not be read now. Another program may use it.'
        assert said.endswith(f"{waits} Choose Undo again later.")
        assert "not the original" not in said and "no longer at its place" not in said
    assert cell.files() == files

    refused = table.undo()
    assert table.entry(cell).state == ("UNDONE" if cell.kept("whole copy") else before.state)
    if cell.kept("whole copy"):
        files.pop(cell.target.name)
    else:
        assert f'The original is in recovery at "{table.backup(cell)}".' in refused[cell.number]
    assert cell.files() == files


def test_only_the_same_audio_is_the_original_with_other_tags(tmp_path: Path) -> None:
    copy, there = tmp_path / "original.wav", tmp_path / "Track.wav"
    write_wav(copy, info={"INAM": "First title"})
    kept = capture_file_identity(copy)
    original = {"size": kept.size_bytes, "sha256": kept.sha256_hex}

    write_wav(there, info={"INAM": "A better title"})
    assert conversions._same_sound(there, copy, original)
    write_wav(there, info={"INAM": "First title"}, seed=77)
    assert not conversions._same_sound(there, copy, original)
    there.write_bytes(b"not a song")
    assert not conversions._same_sound(there, copy, original)

    # A copy that is not whole any more proves nothing.
    write_wav(there, info={"INAM": "A better title"})
    write_wav(copy, info={"INAM": "Another title"})
    assert not conversions._same_sound(there, copy, original)
    copy.unlink()
    assert not conversions._same_sound(there, copy, original)


def _one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, way: str = "Undo"
) -> tuple[Table, Cell]:
    """One conversion or leveling, before anything else happened. It is finished, or BeatNeat ended
    before it noted that."""

    table = Table(tmp_path, monkeypatch, kind)
    cell = next(c for c in table.cells if (c.old, c.new) == ("empty", "renamed by BeatNeat"))
    table.cells = [cell]
    if way == "a start after a conversion":
        table.stops("put in place", False, lambda: table.write(cell))
    else:
        table.write(cell)
    if way == AGAIN:
        table._refused(cell)
    if cell.source != cell.target and cell.source.exists():
        cell.source.rename(table.base / "The original elsewhere.wav")
    table.scan()
    return table, cell


@pytest.mark.parametrize("start", [False, True], ids=["Undo", "a start, then Undo"])
@pytest.mark.parametrize("then", ["deleted", "renamed elsewhere", "edited", "there"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_song_that_had_its_name_for_a_while_is_not_the_new_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, then: str, start: bool
) -> None:
    """BeatNeat renames the new version. Another song gets the old name, and then a third one."""

    table, cell = _one(tmp_path, monkeypatch, kind, AGAIN if start else "Undo")
    table._rename(cell.target, cell.renamed)
    cell.target.write_bytes(cell.holds(OTHER_SONG))
    table.scan((cell.target,))
    other = cell.folder / "02 Track.flac"
    table._rename(cell.target, other)
    if then == "deleted":
        cell.renamed.unlink()
    elif then == "renamed elsewhere":
        cell.renamed.rename(cell.folder / "Mine.flac")
    elif then == "edited":
        cell.renamed.write_bytes(cell.holds(NEW_EDITED))
    files = cell.files()
    said = []
    if start:
        for _ in range(2):
            table.start()
            said.append(table.entry(cell).message)
        assert said[0] == said[1] and cell.files() == files
    refused = table.undo()
    said += [table.entry(cell).message, *refused.values()]

    assert not any(str(other) in words for words in said), said
    if then in {"there", "edited"} and (then == "there" or table.entry(cell).state != "UNDONE"):
        assert FIRST.format(cell.renamed) in refused[cell.number]
        assert cell.files() == files
    else:
        where = f'It is now "{cell.folder / "Mine.flac"}" and stays there.'
        assert table.entry(cell).state == "UNDONE"
        assert (where if then == "renamed elsewhere" else MAY_BE) in table.entry(cell).message
        back = {} if kind == "conversion that keeps the original" else {cell.source.name: ORIGINAL}
        assert cell.files() == {**files, **back}


@pytest.mark.parametrize("why", ["locked", "its drive is away"])
@pytest.mark.parametrize("whose", ["the new version", "another song"])
@pytest.mark.parametrize("way", ["Undo", AGAIN, "a start after a conversion"])
@pytest.mark.parametrize("kind", KINDS)
def test_undo_waits_while_a_file_that_beatneat_renamed_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, way: str, whose: str, why: str
) -> None:
    table, cell = _one(tmp_path, monkeypatch, kind, way)
    if whose == "another song":
        cell.target.write_bytes(cell.holds(OTHER_SONG))
        table.scan((cell.target,))
    table._rename(cell.target, cell.renamed)
    before, files = table.entry(cell), cell.files()
    answers, elsewhere = availability.drives_answer, table.base / "Elsewhere.flac"

    def capture(path: Path) -> Any:
        if path == cell.renamed:
            raise PermissionError(errno.EACCES, "The file is in use", str(path))
        return capture_file_identity(path)

    with monkeypatch.context() as scoped:
        if why == "locked":
            scoped.setattr(conversions, "capture_file_identity", capture)
        else:
            cell.renamed.rename(elsewhere)
            scoped.setattr(
                availability,
                "drives_answer",
                lambda *named, **how: [str(cell.renamed)] not in named and answers(*named, **how),
            )
        table.start()
        table.start()
        assert table.entry(cell) == before
        said = table.undo().get(cell.number, "")
        assert table.entry(cell) == before
    if why == "locked":  # no file has to be read to know that BeatNeat renamed it
        assert (FIRST.format(cell.renamed) if cell.asks_first(way) else "Not finished") in said
        assert "new version is" not in said
    else:
        assert "drive" in said
        elsewhere.rename(cell.renamed)
    assert cell.files() == files

    refused = table.undo()
    if cell.asks_first(way):
        assert FIRST.format(cell.renamed) in refused[cell.number]
        assert cell.files() == files and table.entry(cell).state == before.state
        table._rename(cell.renamed, cell.target)
        if whose == "another song":
            cell.target.rename(cell.renamed)  # by hand: BeatNeat did nothing with it then
        elif kind == "conversion that keeps the original":  # it is not at its place any more
            assert f'copy it to "{cell.source}" first' in table.undo()[cell.number]
            shutil.copy2(table.backup(cell), cell.source)
        refused = table.undo()
        assert refused == {} and table.entry(cell).state == "UNDONE"
    elif whose == "the new version":
        assert f'The new version is now "{cell.renamed}".' in refused[cell.number]
        assert cell.files() == files
        return
    assert table.entry(cell).state in {"UNDONE", "FAILED"}
    if whose == "another song":
        assert MAY_BE in table.entry(cell).message and str(cell.renamed) not in str(refused)
        assert files.items() <= cell.files().items()
    assert kind == "conversion that keeps the original" or _read(cell.source) == ORIGINAL


def test_a_start_that_knows_the_row_reads_no_song(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    table, cell = _one(tmp_path, monkeypatch, "conversion", AGAIN)
    table._rename(cell.target, cell.renamed)
    table.start()
    row = table.entry(cell)
    assert f'The new version is now "{cell.renamed}".' in row.message
    read: list[Path] = []

    def capture(path: Path) -> Any:
        read.append(path)
        return capture_file_identity(path)

    monkeypatch.setattr(conversions, "capture_file_identity", capture)
    table.start()
    assert read == [] and table.entry(cell) == row

    # Its tags changed: the row does not call it the new version any more.
    cell.renamed.write_bytes(cell.holds(NEW_EDITED))
    table.start()
    assert "new version is now" not in table.entry(cell).message
    assert "The new version may be there under another name." in table.entry(cell).message
