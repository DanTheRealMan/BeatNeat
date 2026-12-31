"""0.9.9: a drive goes away, or a disk is full, in the middle of a conversion or its Undo.

The song is always at its place, or its row names the copy of the original with its full path. A
later start settles what an earlier one could not, also the entries of 0.9.8 that no start looked
at again. A file that is in the way is never replaced.
"""

from __future__ import annotations

import errno
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_format_conversion_transactions import (
    _NAS_FIXTURE_BYTES as ORIGINAL,
)
from tests.unit.application.test_format_conversion_transactions import (
    _OPTIONS,
    FakeCodec,
)
from tests.unit.application.test_format_conversion_transactions import (
    _STAGE_BYTES as CONVERTED,
)

from beatneat.application import format_conversion_transactions as conversions
from beatneat.application import volume_reachability
from beatneat.application.format_conversion_preview import (
    ConversionCandidate,
    ConversionLocation,
    ConversionPlacement,
    preview_format_conversion,
)
from beatneat.application.recovery_capacity import assess_recovery_capacity
from beatneat.application.recovery_memo import RecoveryMemo
from beatneat.application.scan_service import ScanService
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal
from beatneat.domain.format_conversion import left_as_changed
from beatneat.domain.scope import OperationScope

ENTRY, RUN = "e" * 32, "d" * 32
OTHER_FILE = b"a file of somebody else"


class Killed(BaseException):
    """BeatNeat ends here: nothing after it runs."""


class Library:
    """One song on a drive of its own, and the recovery folder on another one."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
        self.drive = tmp_path / "Music"
        self.drive.mkdir()
        self.codec, self.root = FakeCodec(), tmp_path / "Recovery"
        (self.drive / name).write_bytes(ORIGINAL)
        self.factory = create_session_factory(create_database(tmp_path / "test.sqlite"))
        self.item = preview_format_conversion(
            [ConversionCandidate(self.drive / name)],
            _OPTIONS,
            ConversionPlacement(location=ConversionLocation.REPLACE, recovery_root=self.root),
            intake_folders=(),
            probe=self.codec.probe,
            assess_recovery=lambda root, count, size: assess_recovery_capacity(
                root,
                mode="disabled",
                maximum_file_count=100,
                maximum_bytes=10_000_000,
                planned_file_count=count,
                planned_bytes=size,
            ),
        ).items[0]
        self.journaled = conversions.FormatConversionTransactions(self.factory)
        self.gone = False
        monkeypatch.setattr(
            volume_reachability, "volume_answers", lambda *_a, **_options: not self.gone
        )

    @property
    def source(self) -> Path:
        return self.item.source

    @property
    def target(self) -> Path:
        assert self.item.target is not None
        return self.item.target

    @property
    def backup(self) -> Path:
        return Path(self.entry().started["backup"])

    def entry(self) -> Any:
        found = self.journaled.journal.entry(ENTRY)
        assert found is not None
        return found

    def convert(self) -> Any:
        return self.journaled.execute(
            self.item,
            options=_OPTIONS,
            recovery_root=self.root,
            run_id=RUN,
            codec=self.codec,
            apply_tags=lambda _source, _stage, _plan: None,
            operation_id=ENTRY,
        )

    def start(self, memo: RecoveryMemo | None = None) -> int:
        """The next start of BeatNeat."""

        fresh = conversions.FormatConversionTransactions(self.factory)
        return fresh.recover_pending(memo)

    def files(self) -> dict[str, bytes]:
        found = (path for path in self.drive.rglob("*") if path.is_file())
        return {path.relative_to(self.drive).as_posix(): path.read_bytes() for path in found}

    def unplug(self) -> None:
        """The drive goes away: Windows says "not found" for each of its files."""

        self.gone = True
        self.drive.rename(self.drive.with_name("Unplugged"))

    def plug_in(self) -> None:
        self.gone = False
        self.drive.with_name("Unplugged").rename(self.drive)

    def is_original(self) -> bool:
        return self.files() == {self.source.name: ORIGINAL}

    def is_converted(self) -> bool:
        return self.files() == {self.target.name: CONVERTED}


@pytest.fixture(params=["Track.wav", "Track.flac"], ids=["another name", "same name"])
def library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Library:
    return Library(tmp_path, monkeypatch, request.param)


def _fail(
    monkeypatch: pytest.MonkeyPatch, name: str, when: Callable[[Path], bool], code: int
) -> list[Path]:
    """The function ``name`` fails for the files that ``when`` picks (by its last path)."""

    real, seen = getattr(conversions, name), []

    def broken(first: Path, second: Path) -> Any:
        if when(second):
            seen.append(second)
            raise OSError(code, "Synthetic failure", str(second))
        return real(first, second)

    monkeypatch.setattr(conversions, name, broken)
    return seen


# Each step that changes a file or notes one: its function and which call of it.
_STEPS: dict[str, tuple[Any, str, Callable[..., bool]]] = {
    "noted": (
        RepairJournal,
        "append",
        lambda _journal, event, **_options: event.event_type in {"STAGED", "UNDO_STARTED"},
    ),
    "taken away": (
        conversions,
        "_remove_verified_source",
        lambda path, *_a, **_k: not path.name.startswith("."),
    ),
    "put in place": (conversions, "_publish_without_replace", lambda *_a: True),
    "the end": (
        RepairJournal,
        "append",
        lambda _journal, event, **_options: event.event_type in {"COMMITTED", "UNDONE"},
    ),
}


def _stop_at(
    monkeypatch: pytest.MonkeyPatch, step: str, before: bool, happens: Callable[[], None]
) -> None:
    where, name, mine = _STEPS[step]
    real, seen = getattr(where, name), []

    def hook(*arguments: Any, **options: Any) -> Any:
        hit = not seen and mine(*arguments, **options)
        if hit:
            seen.append(step)
        if hit and before:
            happens()
        result = real(*arguments, **options)
        if hit and not before:
            happens()
        return result

    monkeypatch.setattr(where, name, hook)


@pytest.mark.parametrize("before", [True, False], ids=["before", "after"])
@pytest.mark.parametrize("step", _STEPS)
@pytest.mark.parametrize("what", ["the drive goes", "BeatNeat ends"])
def test_a_conversion_that_stops_at_any_step_is_settled_by_the_next_start(
    library: Library, monkeypatch: pytest.MonkeyPatch, what: str, step: str, before: bool
) -> None:
    _stopped(library, monkeypatch, what, step, before, library.convert)
    if library.entry().state != "COMMITTED":
        library.start()
    assert (library.entry().state, library.is_original(), library.is_converted()) in {
        ("FAILED", True, False),
        ("COMMITTED", False, True),
    }
    assert library.backup.read_bytes() == ORIGINAL
    if library.entry().state == "COMMITTED":
        assert library.journaled.undo(ENTRY).state == "UNDONE"
    assert library.is_original()


@pytest.mark.parametrize("before", [True, False], ids=["before", "after"])
@pytest.mark.parametrize("step", _STEPS)
@pytest.mark.parametrize("what", ["the drive goes", "BeatNeat ends"])
def test_an_undo_that_stops_at_any_step_is_settled_by_the_next_start(
    library: Library, monkeypatch: pytest.MonkeyPatch, what: str, step: str, before: bool
) -> None:
    library.convert()
    _stopped(library, monkeypatch, what, step, before, lambda: library.journaled.undo(ENTRY))
    library.start()
    if library.entry().state == "COMMITTED":  # it ended before the Undo was noted
        assert library.is_converted()
        library.journaled.undo(ENTRY)
    assert library.entry().state == "UNDONE"
    assert library.is_original()


def _stopped(
    library: Library,
    monkeypatch: pytest.MonkeyPatch,
    what: str,
    step: str,
    before: bool,
    work: Callable[[], Any],
) -> None:
    """``work`` stops at a step. A start without the drive then changes and notes nothing."""

    def ends() -> None:
        raise Killed

    with monkeypatch.context() as scoped:
        _stop_at(scoped, step, before, library.unplug if what == "the drive goes" else ends)
        if what == "BeatNeat ends":
            with pytest.raises(Killed):
                work()
            library.unplug()
        else:
            work()
    assert library.gone, "the step was not reached"
    entry = library.entry()
    assert entry.state in {"STARTED", "STAGED", "UNDO_STARTED", "COMMITTED", "UNDONE"}, entry
    if entry.state in {"STAGED", "UNDO_STARTED"}:
        assert str(library.backup) in conversions.what_it_says(entry)
    assert library.start() == 0
    assert library.entry() == entry
    library.plug_in()


def _stuck(library: Library, monkeypatch: pytest.MonkeyPatch, *, old: bool = False) -> None:
    """Neither file gets its name, though the drive answers."""

    with monkeypatch.context() as scoped:
        failed = _fail(
            scoped, "_publish_without_replace", lambda path: path.parent == library.drive, 5
        )
        if old:
            _as_before(scoped)
        assert library.convert().state == "RECOVERY_REQUIRED"
        assert failed
    assert not library.source.exists() and not library.target.exists()


def _as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    """What 0.9.8 wrote: one last step without the place of the original."""

    def leave(self: Any, entry: Any, error: Exception) -> None:
        undo = entry.state == "UNDO_STARTED"
        self._add(
            entry.entry_id,
            "UNDO_FAILED" if undo else "RECOVERY_REQUIRED",
            f"{'Undo could not finish' if undo else 'The conversion needs recovery'}. {error}",
            entry.outcome,
        )

    monkeypatch.setattr(conversions.FormatConversionTransactions, "_leave", leave)


@pytest.mark.parametrize("old", [False, True], ids=["0.9.9", "0.9.8"])
def test_a_start_puts_the_song_back_that_an_earlier_one_could_not(
    library: Library, monkeypatch: pytest.MonkeyPatch, old: bool
) -> None:
    _stuck(library, monkeypatch, old=old)
    said = library.entry().message
    assert (f'"{library.backup}"' in said and f'"{library.source}"' in said) is not old
    recover_media_transactions(library.factory)
    assert library.entry().state == "FAILED"
    assert library.is_original()
    assert library.start() == 0


def test_undo_puts_the_song_back_that_a_conversion_left_out(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stuck(library, monkeypatch)
    assert library.journaled.undo(ENTRY).state == "FAILED"
    assert library.is_original()


@pytest.mark.parametrize("old", [False, True], ids=["0.9.9", "0.9.8"])
@pytest.mark.parametrize("way", ["Undo", "a start"])
def test_a_file_that_another_program_put_there_stays_and_the_conversion_ends(
    library: Library, monkeypatch: pytest.MonkeyPatch, old: bool, way: str
) -> None:
    """0.9.10: the original waits in the recovery folder, and its hidden copy goes."""

    _stuck(library, monkeypatch, old=old)
    library.source.write_bytes(OTHER_FILE)
    copy = library.backup.read_bytes()
    if way == "Undo":
        assert left_as_changed(library.journaled.undo(ENTRY).document())
    else:
        library.start()
    entry = library.entry()
    assert entry.state == "FAILED" and left_as_changed(entry.document())
    assert f'The original is in recovery at "{library.backup}".' in entry.message
    assert "hidden copy" not in entry.message
    assert library.files() == {library.source.name: OTHER_FILE}
    assert library.backup.read_bytes() == copy
    assert library.start() == 0


@pytest.mark.parametrize("old", [False, True], ids=["0.9.9", "0.9.8"])
def test_a_start_that_cannot_settle_names_the_copy_and_changes_nothing(
    library: Library, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, old: bool
) -> None:
    _stuck(library, monkeypatch, old=old)
    (hidden,) = [path for path in library.drive.rglob("*.flac") if path.parent != library.drive]
    hidden.unlink()
    before, copy = library.files(), library.backup.read_bytes()
    memo_file = tmp_path / "judged.json"
    seen = []
    for _start in range(3):
        memo = RecoveryMemo(memo_file)
        library.start(memo)
        memo.save()
        seen.append((library.entry().event_count, memo.judged, memo.remembered))
        assert library.entry().state == "RECOVERY_REQUIRED"
        assert f'"{library.backup}"' in library.entry().message
        assert (library.files(), library.backup.read_bytes()) == (before, copy)
    # One start says it. The later ones add nothing, and don't read the files again.
    assert seen[1][0] == seen[2][0] == seen[0][0]
    assert [row[1:] for row in seen] == [(1, 0), (0, 1), (0, 1)]


def test_a_song_that_the_person_put_back_is_not_missing_any_more(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stuck(library, monkeypatch)
    library.source.write_bytes(library.backup.read_bytes())
    library.start()
    assert library.entry().state == "FAILED"
    assert library.is_original()


def test_a_full_disk_leaves_the_song_named_and_a_later_start_puts_it_back(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as scoped:
        _fail(scoped, "_publish_without_replace", lambda path: path == library.target, 28)
        _fail(
            scoped,
            "_copy_from_stable_handle",
            lambda path: path.parent == library.drive,
            errno.ENOSPC,
        )
        assert library.convert().state == "RECOVERY_REQUIRED"
        said = library.entry().message
        assert f'"{library.backup}"' in said
        library.start()
        assert library.entry().state == "RECOVERY_REQUIRED"
        assert (library.entry().message, library.entry().event_count) == (said, 3)
    library.start()
    assert library.entry().state == "FAILED"
    assert library.is_original()


def test_undo_with_a_full_disk_keeps_the_new_file(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.convert()
    with monkeypatch.context() as scoped:
        full = _fail(
            scoped,
            "_copy_from_stable_handle",
            lambda path: path.parent == library.drive,
            errno.ENOSPC,
        )
        undone = library.journaled.undo(ENTRY)
        assert full and undone.state == "UNDO_FAILED"
        assert f'"{library.target}"' in undone.message
        assert conversions.SONG_AWAY not in undone.outcome
        assert library.is_converted()
        # A start leaves it to the person: nothing is missing.
        library.start()
        assert library.entry() == undone
    assert library.journaled.undo(ENTRY).state == "UNDONE"
    assert library.is_original()


@pytest.mark.parametrize("again", ["a start", "Undo"])
def test_an_undo_whose_last_step_failed_says_so_and_is_finished(
    library: Library, monkeypatch: pytest.MonkeyPatch, again: str
) -> None:
    library.convert()
    with monkeypatch.context() as scoped:
        _fail(scoped, "_publish_without_replace", lambda path: path == library.source, 5)
        undone = library.journaled.undo(ENTRY)
    assert undone.state == "UNDO_FAILED" and undone.outcome[conversions.SONG_AWAY] is True
    assert f'"{library.backup}"' in undone.message and f'"{library.source}"' in undone.message
    if again == "a start":
        library.start()
    else:
        library.journaled.undo(ENTRY)
    assert library.entry().state == "UNDONE"
    assert conversions.SONG_AWAY not in library.entry().outcome
    assert library.is_original()


def _old_failed_undo(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """An Undo of 0.9.8 that took the new file away, and could not put the original back."""

    library.convert()
    ScanService(library.factory, inspector=lambda _path: {"status": "ok"}).scan(
        OperationScope(roots=(), selected_files=(library.target,))
    )
    with monkeypatch.context() as scoped:
        _fail(scoped, "_publish_without_replace", lambda path: path == library.source, 5)
        _as_before(scoped)
        assert library.journaled.undo(ENTRY).state == "UNDO_FAILED"
    # 0.9.8 gave its hidden copy a name of its own, and nothing found it again.
    for path in library.drive.iterdir():
        if "conversion-restore" in path.name:
            path.unlink()
    assert library.files() == {}


def test_a_start_finishes_an_undo_of_0_9_8(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    _old_failed_undo(library, monkeypatch)
    library.start()
    assert library.entry().state == "UNDONE"
    assert library.is_original()


def test_a_start_does_not_bring_a_song_back_that_was_renamed_after_a_failed_undo(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import text

    _old_failed_undo(library, monkeypatch)
    renamed = library.drive / "Renamed.flac"
    renamed.write_bytes(CONVERTED)
    with library.factory.begin() as session:
        session.execute(text("DELETE FROM inventory_records"))  # its row has the new name
    library.start()
    assert library.entry().state == "UNDO_FAILED"
    assert f'"{library.backup}"' in library.entry().message
    assert library.files() == {"Renamed.flac": CONVERTED}


def test_undo_waits_for_the_drive(library: Library) -> None:
    library.convert()
    before = library.entry()
    library.unplug()
    with pytest.raises(ValueError, match="doesn't answer"):
        library.journaled.undo(ENTRY)
    assert library.entry() == before
    library.plug_in()
    assert library.journaled.undo(ENTRY).state == "UNDONE"
    assert library.is_original()


def test_an_undo_is_refused_while_the_conversion_still_runs(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stuck(library, monkeypatch)
    monkeypatch.setattr(conversions, "active_runs", lambda _factory, runs: frozenset(runs))
    with pytest.raises(ValueError, match="still running"):
        library.journaled.undo(ENTRY)
    assert library.entry().state == "RECOVERY_REQUIRED"


def test_a_conversion_that_is_finished_later_is_whole(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new file had its place and then was renamed, so its first start left it alone."""

    def stop() -> None:
        raise Killed

    with monkeypatch.context() as scoped:
        _stop_at(scoped, "put in place", False, stop)
        with pytest.raises(Killed):
            library.convert()
    away = library.target.rename(library.drive / "Another name.flac")
    ScanService(library.factory, inspector=lambda _path: {"status": "ok"}).scan(
        OperationScope(roots=(), selected_files=(away,))
    )
    library.start()
    held = library.entry()
    assert held.state == "RECOVERY_REQUIRED" and held.outcome[conversions.NEW_STAYS] is True
    assert f'The new version is now "{away}".' in held.message
    away.rename(library.target)
    library.start()
    assert library.entry().state == "COMMITTED"
    states = [event.event_type for event in library.journaled.journal.events(ENTRY)]
    assert states == ["STARTED", "STAGED", "RECOVERY_REQUIRED", "STAGED", "COMMITTED"]
    assert library.is_converted()
    assert library.journaled.undo(ENTRY).state == "UNDONE"
    assert library.is_original()


def test_an_album_waits_as_a_whole_while_its_drive_is_away(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.metadata_mutation import capture_file_identity

    library = Library(tmp_path, monkeypatch, "Track.flac")
    other = library.drive / "Other.flac"
    other.write_bytes(ORIGINAL)
    ids, stages = ("1" * 32, "2" * 32), []
    for operation_id, song in zip(ids, (library.source, other), strict=True):
        work = library.journaled.begin_leveling(
            capture_file_identity(song),
            song,
            recovery_root=library.root,
            run_id=RUN,
            operation_id=operation_id,
        )

        def prepare(_backup: Path, stage: Path) -> Any:
            stage.write_bytes(CONVERTED)
            return lambda: conversions.StageAudioProof("identical_pcm", "0" * 64)

        stages.append(library.journaled.stage_prepared(work, prepare))
    library.journaled.register_leveling_album(ids[0], ids, stages=stages)
    assert library.journaled.publish(stages[0]).state == "COMMITTED"
    with monkeypatch.context() as scoped:
        _stop_at(scoped, "put in place", True, library.unplug)
        assert library.journaled.publish(stages[1]).state == "STAGED"
    library.journaled.settle_leveling_album(ids[0], abort=True)
    assert library.start() == 2
    library.plug_in()
    library.start()
    states = [library.journaled.journal.entry(entry).state for entry in ids]
    assert states == ["UNDONE", "FAILED"]
    assert library.files() == {"Track.flac": ORIGINAL, "Other.flac": ORIGINAL}


def test_the_journal_refuses_what_it_did_not_allow_before(library: Library) -> None:
    library.convert()
    entry = library.entry()
    for state in ("STAGED", "FAILED", "RECOVERY_REQUIRED"):
        with pytest.raises(ValueError, match="Illegal"):
            library.journaled.journal.append(
                NewJournalEvent(ENTRY, state, RUN, entry.scope, "Synthetic.", entry.outcome)
            )


@pytest.mark.parametrize("name", ["Song.wav", "Song.flac"])
def test_an_undo_without_the_songs_folder_says_which_folder_to_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """0.9.10: the window showed "[Errno 2] No such file or directory" with a hidden name."""

    library = Library(tmp_path, monkeypatch, name)
    library.convert()
    shutil.rmtree(library.drive)
    assert library.journaled.undo(ENTRY).state == "UNDO_FAILED"
    said = library.entry().message
    assert "Errno" not in said and "conversion-restore" not in said
    assert f'"{library.drive}"' in said
    library.drive.mkdir()
    assert library.journaled.undo(ENTRY).state == "UNDONE"
    assert library.source.read_bytes() == ORIGINAL
