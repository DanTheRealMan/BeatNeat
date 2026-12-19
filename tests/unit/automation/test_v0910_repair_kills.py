"""A hard stop at every step of every repair and of its Undo, and whatever comes next (0.9.1).

The working thread is frozen for good at one step, and the marks that it left in the program are
taken away: nothing after that step runs, no ``finally`` either, as after a power cut. Then comes
what a person and BeatNeat can do: a start, Undo, both, or the song is renamed (by BeatNeat or by
the person) or deleted first, or a cleanup removes one of the hidden files.

After each of them the question is the same: is the song where a person finds it, once? All songs
are generated here.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation import repair_bench
from tests.unit.automation.repair_bench import Bench, beatneat_moves

from beatneat.application import recovery_availability
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation import media_repairs
from beatneat.db.plex_repair_journal import RepairJournal

fingerprints = support.fingerprints
ALL_KINDS = (*repair_bench.KINDS, *repair_bench.MORE_KINDS)
DONE = {"REPAIRED", "CONVERTED"}


@pytest.fixture(params=ALL_KINDS)
def bench(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Bench]:
    with repair_bench.opened(str(request.param), tmp_path, monkeypatch) as made:
        yield made


def _journals(names: set[str]) -> Callable[..., bool]:
    return lambda _journal, event, **_options: event.event_type in names


def _always(*_arguments: Any, **_options: Any) -> bool:
    return True


# Until here BeatNeat has not touched the song, so it has no copy of it either.
_UNTOUCHED = {"started", "the new file is made", "staged"}
# Each point: where it is, its function, whether the stop comes before it, and for which call.
_POINTS: dict[str, tuple[Any, str, bool, Callable[..., bool]]] = {
    "started": (RepairJournal, "append", False, _journals({"STARTED"})),
    "the new file is made": (RepairJournal, "append", True, _journals({"STAGED"})),
    "staged": (RepairJournal, "append", False, _journals({"STAGED"})),
    "copied": (media_repairs, "copy_to_backup", False, _always),
    "off its place": (media_repairs, "take_off", False, _always),
    "recovered": (RepairJournal, "append", False, _journals({"ORIGINAL_RECOVERED"})),
    "in its place": (media_repairs, "put_in_place", False, _always),
    "registered": (RepairJournal, "append", True, _journals(DONE)),
    "done": (RepairJournal, "append", False, _journals(DONE)),
    "Undo began": (RepairJournal, "append", False, _journals({"UNDO_FAILED"})),
    "Undo: staged": (media_repairs, "stage_copy", False, _always),
    "Undo: copied": (media_repairs, "copy_to_backup", False, _always),
    "Undo: off its place": (media_repairs, "take_off", False, _always),
    "Undo: in its place": (media_repairs, "put_in_place", False, _always),
    "Undo: registered": (RepairJournal, "append", True, _journals({"UNDONE"})),
    "Undo: done": (RepairJournal, "append", False, _journals({"UNDONE"})),
}


def _kill(patch: pytest.MonkeyPatch, point: str, work: Callable[[], object]) -> None:
    """Run ``work`` in a thread that stops for good at ``point``."""

    where, name, before, when = _POINTS[point]
    real, reached, problems = getattr(where, name), threading.Event(), []

    def freeze() -> None:
        reached.set()
        threading.Event().wait()

    def hook(*arguments: Any, **options: Any) -> Any:
        mine = threading.current_thread().name == "victim" and when(*arguments, **options)
        if mine and before:
            freeze()
        result = real(*arguments, **options)
        if mine:
            freeze()
        return result

    def run() -> None:
        try:
            work()
        except BaseException as error:
            problems.append(error)

    with patch.context() as hooked:
        hooked.setattr(where, name, hook)
        victim = threading.Thread(target=run, name="victim", daemon=True)
        victim.start()
        while not reached.wait(0.05):
            assert victim.is_alive(), f"{point} was never reached: {problems}"
    recovery_availability._running.clear()
    media_repairs._TURNS.clear()
    media_repairs._RUNNING.clear()


def _start(bench: Bench) -> None:
    recover_media_transactions(bench.service.session_factory)


def _undo(bench: Bench) -> None:
    bench.undo()


def _renamed_by_beatneat(bench: Bench) -> None:
    beatneat_moves(bench, f"Renamed{bench.song.suffix}")


def _renamed_by_the_person(bench: Bench) -> None:
    bench.song.rename(bench.song.with_name(f"My name{bench.song.suffix}"))


def _deleted(bench: Bench) -> None:
    bench.song.unlink()


def _cleaned_old(bench: Bench) -> None:
    """Removes what was at the place: the original, or the repaired file of an Undo."""

    _clean(bench, {"original", "replaced", "repaired"})


def _cleaned_new(bench: Bench) -> None:
    _clean(bench, {"repair", "stage", "restore"})


def _clean(bench: Bench, markers: set[str]) -> None:
    for path in bench.song.parent.iterdir():
        if path.name[0] == "." and path.name.split(".")[-2] in markers:
            path.unlink()


_NEXT: dict[str, tuple[Callable[[Bench], None], ...]] = {
    "a start": (_start,),
    "Undo": (_undo,),
    "a start and Undo": (_start, _undo),
    "BeatNeat renames it": (_renamed_by_beatneat, _start, _undo),
    "the person renames it": (_renamed_by_the_person, _start, _undo),
    "the person deletes it": (_deleted, _start, _undo),
    "a cleanup removes the old file": (_cleaned_old, _start, _undo),
    "a cleanup removes the new file": (_cleaned_new, _start, _undo),
    "a cleanup, and Undo": (_cleaned_old, _undo),
}
_CLEANUPS = {_cleaned_old, _cleaned_new}


def _visible(bench: Bench) -> list[Path]:
    return [path for path in sorted(bench.song.parent.iterdir()) if path.name[0] != "."]


@pytest.mark.parametrize("then", _NEXT)
@pytest.mark.parametrize("point", _POINTS)
def test_the_song_is_found_once_after_a_kill(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, point: str, then: str
) -> None:
    in_undo = point.startswith("Undo")
    if in_undo:
        assert bench.repair()["state"] in DONE
    _kill(monkeypatch, point, bench.undo if in_undo else bench.repair)
    _, *followed = steps = _NEXT[then]
    if steps[0] not in {_start, _undo, *_CLEANUPS} and not bench.song.exists():
        pytest.skip("the song is not at its place at this step")
    # The program ended right before it could journal that it took the song off its place, and then
    # the file that shows it went, too. A person can have deleted the song as well, so a start only
    # says where the original is.
    unknown = point.endswith("off its place") and steps[0] is _cleaned_old
    nowhere = then == "the person deletes it" or unknown
    # Whoever asks for Undo then gets the original, unless an Undo began before or BeatNeat had no
    # copy of the song yet.
    back = nowhere and not in_undo and point not in _UNTOUCHED

    for step in steps:
        step(bench)
        if nowhere and step is _start:
            assert not _visible(bench)

    def check() -> None:
        entry, songs = bench.entry(), _visible(bench)
        deleted = nowhere and not back
        assert len(songs) == (0 if deleted else 1), (entry.state, entry.message, songs)
        original = [song for song in songs if song.read_bytes() == bench.original]
        copies = [path for path in _backups(bench) if path.read_bytes() == bench.original]
        if not original and not (deleted and point in _UNTOUCHED):
            # Then it is in the backup folder, where the journal says.
            assert copies
            named = {str(event.details.get("recovery_path")) for event in _events(bench)}
            assert named & {str(copy) for copy in copies}
        if _undo in steps and not deleted and then != "the person renames it":
            assert original, (entry.state, entry.message)
        if entry.state in {*DONE, "FAILED", "UNDONE"}:
            assert bench.files() == [song.name for song in songs]  # and no hidden file
        else:
            # Open, with the reason; BeatNeat never touched the song before it had a backup copy.
            assert str(bench.song) in entry.message or entry.state in {"STARTED", "STAGED"}

    check()
    before = bench.files(), bench.entry().state
    _start(bench)
    check()
    assert (bench.files(), bench.entry().state) == before or not {_start, _undo} & set(followed)


def _backups(bench: Bench) -> list[Path]:
    root = Path(str(bench.entry().started["recovery_root"]))
    return [path for path in root.rglob("*") if path.is_file()]


def _events(bench: Bench) -> tuple[Any, ...]:
    return bench.journal.events(bench.entry().entry_id)
