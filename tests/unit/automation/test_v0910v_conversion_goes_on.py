"""0.9.10: a conversion that was interrupted goes on with its confirmed plan, and what became of
each file is always known: the journal knows it, whatever the run's own result says.

The program is ended for real here: a process of its own is killed in the middle of a file.
"""

from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.automation.conversion_kill_child import REACHED, STEPS

from beatneat.application import format_conversion_transactions as transactions
from beatneat.application import volume_reachability
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.format_conversion_codec import FormatConversionCodec
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation.format_conversion_operations import (
    FormatConversionOperations,
    confirmed_conversion,
    conversion_files,
)
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import InventoryRepository
from beatneat.platform_paths import AppPaths

CONVERT = "library.convert_formats.execute"
UNDO = "library.convert_formats.undo"
_REPOSITORY = Path(__file__).resolve().parents[3]
_LAST_YEAR_NS = 1_750_000_000 * 10**9


@dataclass
class Tapes:
    root: Path
    paths: AppPaths
    songs: list[Path]
    originals: dict[Path, tuple[bytes, int]]
    confirmation: str = ""

    @property
    def folder(self) -> Path:
        return self.songs[0].parent

    def files(self) -> list[str]:
        """What the folder holds, hidden files too, without the suffix rules of any listing."""

        found = self.folder.rglob("*")
        return sorted(path.relative_to(self.folder).as_posix() for path in found if path.is_file())

    def originals_are_back(self) -> bool:
        return self.files() == [song.name for song in self.songs] and all(
            self.is_as_it_was(song) for song in self.songs
        )

    def is_as_it_was(self, song: Path) -> bool:
        """Its bytes and its date."""

        return (song.read_bytes(), song.stat().st_mtime_ns) == self.originals[song]

    def states(self, service: AutomationService) -> dict[str, str]:
        found = conversion_files(service.session_factory, self.confirmation)["files"]
        return {Path(file["scope"]).name: file["state"] for file in found}


def _tapes(folder: Path, count: int = 3, **request: Any) -> Tapes:
    """``count`` WAV songs in a synthetic library, and the plan to convert them."""

    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
    folder.mkdir(exist_ok=True)
    seeded = seed_synthetic_uat(folder / "mp3-cleaner-uat-tapes")
    album = seeded.media_directory / "Tapes"
    album.mkdir()
    songs = [album / f"{number} Tape.wav" for number in range(1, count + 1)]
    originals = {}
    for song in songs:
        write_wav(song, info={"INAM": song.stem})
        os.utime(song, ns=(_LAST_YEAR_NS, _LAST_YEAR_NS))
        originals[song] = song.read_bytes(), song.stat().st_mtime_ns
    tapes = Tapes(seeded.root, seeded.app_paths, songs, originals)
    with closing(AutomationService.open(tapes.paths)) as service:
        service.update_settings({"conversion_workers": 2})
        wanted = {"scope": {"paths": [str(song) for song in songs]}, "location": "replace"}
        preview = service.invoke(
            "library.convert_formats.preview", {"request": {**wanted, "target": "flac", **request}}
        )
    assert preview["ready_count"] == count, preview
    tapes.confirmation = preview["confirmation_id"]
    return tapes


@pytest.fixture
def tapes(tmp_path: Path) -> Tapes:
    return _tapes(tmp_path)


def _convert(service: AutomationService, tapes: Tapes) -> dict[str, Any]:
    return service.invoke(CONVERT, {"confirmation_id": tapes.confirmation})


def _killed(tapes: Tapes, step: str, operation: str, name: str, value: str, nth: int) -> None:
    child = [sys.executable, "-m", "tests.unit.automation.conversion_kill_child"]
    end = subprocess.run(
        [*child, str(tapes.root), step, str(nth), operation, name, value],
        cwd=_REPOSITORY,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    assert REACHED in end.stdout, (step, end.returncode, end.stderr[-2000:])
    assert end.returncode != 0


def _interrupted(tapes: Tapes, step: str) -> None:
    """Convert the songs in a process of its own, which ends at ``step`` of the second one."""

    _killed(tapes, step, CONVERT, "confirmation_id", tapes.confirmation, 2)


FORWARD = [step for step in STEPS if not step.startswith("Undo")]
BACKWARD = [step for step in STEPS if step.startswith("Undo")]


# A program is stopped at each step and started again: 158 s on a public test machine.
@pytest.mark.timeout(480)
def test_a_killed_conversion_goes_on_and_undoes_whatever_step_it_was_at(tmp_path: Path) -> None:
    """Every step of one file, with Replace: end BeatNeat there, start it again, continue, undo."""

    libraries = [_tapes(tmp_path / str(number)) for number, _step in enumerate(FORWARD)]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(_interrupted, libraries, FORWARD))
    for step, tapes in zip(FORWARD, libraries, strict=True):
        with closing(AutomationService.open(tapes.paths)) as service:
            recover_media_transactions(service.session_factory)
            (run,) = service.list_operation_runs(operation=CONVERT)["runs"]
            assert run["status"] == "interrupted", step
            # Nothing is lost and nothing is there twice while it waits.
            standing = tapes.files()
            assert [Path(name).stem for name in standing] == ["1 Tape", "2 Tape", "3 Tape"], step

            going = service.resume_operation_run(run["run_id"])

            assert going["status"] == "completed", (step, going)
            assert [item["state"] for item in going["result"]["items"]] == ["COMMITTED"] * 3, step
            assert tapes.files() == ["1 Tape.flac", "2 Tape.flac", "3 Tape.flac"], step
            assert set(tapes.states(service).values()) == {"COMMITTED"}, step
            _the_library_has(service, tapes, ".flac")
            for item in going["result"]["items"]:
                assert service.invoke(UNDO, {"operation_id": item["id"]})["state"] == "UNDONE", step
            assert tapes.originals_are_back(), step


# Each interruption has its own conversion, killed process and recovery (108 s together).
@pytest.mark.timeout(300)
def test_a_killed_undo_is_finished_by_the_next_start(tmp_path: Path) -> None:
    libraries = [_tapes(tmp_path / str(number), count=1) for number, _step in enumerate(BACKWARD)]

    def end(tapes: Tapes, step: str) -> None:
        with closing(AutomationService.open(tapes.paths)) as service:
            (item,) = _convert(service, tapes)["result"]["items"]
        _killed(tapes, step, UNDO, "operation_id", item["id"], 1)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(end, libraries, BACKWARD))
    for step, tapes in zip(BACKWARD, libraries, strict=True):
        with closing(AutomationService.open(tapes.paths)) as service:
            recover_media_transactions(service.session_factory)
            assert tapes.states(service) == {"1 Tape.wav": "UNDONE"}, step
            # No hidden copy stays behind either.
            assert tapes.originals_are_back(), (step, tapes.files())


def test_no_undo_of_a_file_that_continue_writes_now(
    tapes: Tapes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Continue writes under the entries of the first run, which has ended."""

    _interrupted(tapes, "its start is noted")
    publish, refused = transactions._publish_without_replace, []

    with closing(AutomationService.open(tapes.paths)) as service:
        recover_media_transactions(service.session_factory)
        (run,) = service.list_operation_runs(operation=CONVERT)["runs"]
        journal = transactions.FormatConversionTransactions(service.session_factory)

        def undone_meanwhile(stage: Path, target: Path) -> None:
            if not refused:
                entry = journal.journal.entry(stage.parent.name.removeprefix(".convert-"))
                assert entry is not None
                assert (entry.run_id, entry.state) == (run["run_id"], "STAGED")
                refused.append("")
                try:
                    refused[0] = journal.undo(entry.entry_id).state
                except ValueError as error:
                    refused[0] = str(error)
            publish(stage, target)

        monkeypatch.setattr(transactions, "_publish_without_replace", undone_meanwhile)
        going = service.resume_operation_run(run["run_id"])

        assert refused == ["This conversion is still running. Undo it when it has finished."]
        assert [item["state"] for item in going["result"]["items"]] == ["COMMITTED"] * 3
        for item in going["result"]["items"]:
            assert service.invoke(UNDO, {"operation_id": item["id"]})["state"] == "UNDONE"
        assert tapes.originals_are_back()


def _the_library_has(service: AutomationService, tapes: Tapes, suffix: str) -> None:
    with service.session_factory() as session:
        inventory = InventoryRepository(session)
        for song in tapes.songs:
            found = inventory.get_by_path(song.with_suffix(suffix))
            assert found is not None and found.status == "ok", song.name


def test_a_conversion_that_is_interrupted_twice_goes_on_twice(tapes: Tapes) -> None:
    _interrupted(tapes, "the original is away")
    with closing(AutomationService.open(tapes.paths)) as service:
        (first,) = service.list_operation_runs(operation=CONVERT)["runs"]
    # No recovery in between: Continue settles what the last run left in the middle itself.
    _killed(tapes, "the new file is in its place", "continue", "", first["run_id"], 1)
    with closing(AutomationService.open(tapes.paths)) as service:
        second, _first = service.list_operation_runs(operation=CONVERT)["runs"]
        assert second["status"] == "interrupted"
        assert second["run_id"] != first["run_id"]

        going = service.resume_operation_run(second["run_id"])

        assert going["status"] == "completed", going
        assert set(tapes.states(service).values()) == {"COMMITTED"}
        assert tapes.files() == ["1 Tape.flac", "2 Tape.flac", "3 Tape.flac"]
        _the_library_has(service, tapes, ".flac")


def test_continue_takes_up_only_the_files_that_are_left(tapes: Tapes) -> None:
    """A song that was undone, or changed since the plan, is left as the person has it."""

    first, second, third = tapes.songs
    _interrupted(tapes, "the original is away")
    with closing(AutomationService.open(tapes.paths)) as service:
        assert tapes.states(service) == {first.name: "COMMITTED", second.name: "STAGED"}
        (run,) = service.list_operation_runs(operation=CONVERT)["runs"]
        found = conversion_files(service.session_factory, tapes.confirmation)
        assert found["run_id"] == run["run_id"]
        plan = confirmed_conversion(service.session_factory, tapes.confirmation)
        assert plan is not None
        assert [item["source"] for item in plan["items"]] == [str(song) for song in tapes.songs]
        # Its result is gone with the program, and the plan is no other run's.
        assert not run.get("result")
        with pytest.raises(ValueError, match="already"):
            _convert(service, tapes)

        service.invoke(UNDO, {"operation_id": found["files"][0]["id"]})
        write_wav(third, info={"INAM": "Another recording"})
        changed = third.read_bytes()
        going = service.resume_operation_run(run["run_id"])

        assert going["status"] == "completed", going
        assert [item["state"] for item in going["result"]["items"]] == [
            "UNDONE",
            "COMMITTED",
            "FAILED",
        ]
        assert tapes.files() == ["1 Tape.wav", "2 Tape.flac", "3 Tape.wav"]
        assert first.read_bytes() == tapes.originals[first][0]
        assert third.read_bytes() == changed


class _Controls:
    def __init__(self, resumed_from: str | None) -> None:
        self.run_id = "c" * 32
        self.resumed_from = resumed_from

    def should_stop(self) -> bool:
        raise AssertionError("This run may not begin.")


@pytest.mark.parametrize(
    "of_the_earlier_run",
    [
        {"status": "running"},
        {"status": "paused"},
        {"status": "completed"},
        {"operation": "library.convert_lossless.execute"},
        {"arguments": {"confirmation_id": "another"}},
    ],
)
def test_no_other_run_takes_the_plan(
    tapes: Tapes, monkeypatch: pytest.MonkeyPatch, of_the_earlier_run: dict[str, Any]
) -> None:
    earlier: dict[str, Any] = {
        "operation": CONVERT,
        "status": "interrupted",
        "arguments": {"confirmation_id": tapes.confirmation},
        "progress": {},
        **of_the_earlier_run,
    }
    with closing(AutomationService.open(tapes.paths)) as service:
        operations = FormatConversionOperations(service)
        assert operations._take(tapes.confirmation, "a" * 32) is not None
        monkeypatch.setattr(service, "get_operation_run", lambda _run_id: earlier)
        for resumed_from in ("a" * 32, "b" * 32, None):
            with pytest.raises(ValueError, match="already used"):
                operations.execute(tapes.confirmation, _Controls(resumed_from))
        assert tapes.originals_are_back()


def test_an_error_leaves_no_new_file_that_was_made_ahead(
    tapes: Tapes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run fails after the first file. The journal still knows it, with its Undo."""

    with closing(AutomationService.open(tapes.paths)) as service:

        def refuse(_path: Path) -> None:
            raise RuntimeError("The Library could not be read.")

        monkeypatch.setattr(service, "_register_converted_file", refuse)
        run = _convert(service, tapes)

        assert run["status"] == "failed"
        assert not run.get("result")
        assert tapes.files() == ["1 Tape.flac", "2 Tape.wav", "3 Tape.wav"]
        assert tapes.states(service) == {"1 Tape.wav": "COMMITTED", "2 Tape.wav": "FAILED"}
        monkeypatch.undo()
        (first, _second) = conversion_files(service.session_factory, tapes.confirmation)["files"]
        assert service.invoke(UNDO, {"operation_id": first["id"]})["state"] == "UNDONE"
        assert tapes.originals_are_back()


def _stopped(service: AutomationService) -> dict[str, Any]:
    """The one conversion that is there: a refused Continue stores no run of its own."""

    (run,) = service.list_operation_runs(operation=CONVERT)["runs"]
    return run


def test_a_continue_that_is_refused_stays_possible(
    tapes: Tapes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before, a drive that was not back yet, or a changed recovery folder, used up the only
    Continue: the files that were left could not be converted with this plan any more."""

    _interrupted(tapes, "the original is away")
    standing = tapes.files()
    with closing(AutomationService.open(tapes.paths)) as service:
        run = _stopped(service)
        with monkeypatch.context() as away:
            away.setattr(volume_reachability, "volume_answers", lambda *_a, **_kw: False)
            with pytest.raises(ValueError, match="Connect it, then try again"):
                service.resume_operation_run(run["run_id"])
        assert tapes.files() == standing
        assert _stopped(service)["status"] == "interrupted"

        recovery = service._settings().backup_directory
        other = tapes.root / "another recovery folder"
        other.mkdir()
        service.update_settings({"backup_directory": str(other)})
        with pytest.raises(ValueError, match=r"recovery folder changed\. Change it back, or"):
            service.resume_operation_run(run["run_id"])
        assert tapes.files() == standing
        assert _stopped(service)["status"] == "interrupted"
        service.update_settings({"backup_directory": str(recovery)})

        going = service.resume_operation_run(run["run_id"])

        assert going["status"] == "completed", going
        assert tapes.files() == ["1 Tape.flac", "2 Tape.flac", "3 Tape.flac"]


def test_a_start_settles_what_a_refused_continue_left(
    tapes: Tapes, monkeypatch: pytest.MonkeyPatch
) -> None:
    _interrupted(tapes, "the original is away")
    with closing(AutomationService.open(tapes.paths)) as service:
        with monkeypatch.context() as away:
            away.setattr(volume_reachability, "volume_answers", lambda *_a, **_kw: False)
            with pytest.raises(ValueError, match="doesn't answer"):
                service.resume_operation_run(_stopped(service)["run_id"])
        recover_media_transactions(service.session_factory)
        assert tapes.states(service) == {"1 Tape.wav": "COMMITTED", "2 Tape.wav": "FAILED"}
        assert tapes.files() == ["1 Tape.flac", "2 Tape.wav", "3 Tape.wav"]


def test_a_recovery_folder_without_room_leaves_continue_as_it_is(
    tapes: Tapes, monkeypatch: pytest.MonkeyPatch
) -> None:
    _interrupted(tapes, "the original is away")
    with closing(AutomationService.open(tapes.paths)) as service:
        run = _stopped(service)
        real = service._recovery_capacity
        asked: list[tuple[int, bool]] = []

        def full(root: Path, *, planned_file_count: int, reserve: bool = True, **sizes: Any) -> Any:
            asked.append((planned_file_count, reserve))
            found = real(root, planned_file_count=planned_file_count, reserve=reserve, **sizes)
            return replace(found, allowed=False, message="The recovery folder is full.")

        with monkeypatch.context() as no_room:
            no_room.setattr(service, "_recovery_capacity", full)
            with pytest.raises(ValueError, match="The recovery folder is full"):
                service.resume_operation_run(run["run_id"])
        # Only for the files that are left, and nothing is kept free for a run that is not there.
        assert asked == [(2, False)]
        assert _stopped(service)["status"] == "interrupted"
        assert service.resume_operation_run(run["run_id"])["status"] == "completed"


def test_the_plan_says_what_it_was_for(tapes: Tapes) -> None:
    """A window that did not make the plan asks for the files that are left in the same way."""

    with closing(AutomationService.open(tapes.paths)) as service:
        plan = confirmed_conversion(service.session_factory, tapes.confirmation)
        assert plan is not None
        request = plan["request"]
        assert (request["target"], request["location"]) == ("flac", "replace")
        rest = {**request, "scope": {"paths": [str(tapes.songs[2])]}}
        preview = service.invoke("library.convert_formats.preview", {"request": rest})
        assert preview["ready_count"] == 1, preview
        again = confirmed_conversion(service.session_factory, preview["confirmation_id"])
        assert again is not None and again["request"] == request


# A playlist beside the songs ----------------------------------------------------------------------


_ORDER = b"#EXTM3U\r\n1 Tape.wav\r\n2 Tape.wav\r\n3 Tape.wav\r\n1 Tape.wav\r\n"


def _with_playlist(folder: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Tapes, Path]:
    """The songs, and a playlist that names them, the first one twice."""

    real = write_wav

    def also(song: Path, **values: Any) -> None:
        real(song, **values)
        (song.parent / "Order.m3u8").write_bytes(_ORDER)

    with monkeypatch.context() as beside:
        beside.setattr(sys.modules[__name__], "write_wav", also)
        tapes = _tapes(folder)
    return tapes, tapes.folder / "Order.m3u8"


def _names(order: Path) -> list[str]:
    return order.read_text(encoding="utf-8").splitlines()[1:]


@pytest.mark.parametrize(("step", "undone"), [("the original is away", 0), ("its end is noted", 1)])
def test_an_undo_in_between_is_no_change_by_somebody_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str, undone: int
) -> None:
    """Undo of a song puts its lines of the playlist back. Before, Continue then refused every
    other song in that playlist, because it "changed after preview"."""

    tapes, order = _with_playlist(tmp_path, monkeypatch)
    _interrupted(tapes, step)
    with closing(AutomationService.open(tapes.paths)) as service:
        recover_media_transactions(service.session_factory)
        files = conversion_files(service.session_factory, tapes.confirmation)["files"]
        newest = [file for file in files if file["state"] == "COMMITTED"][-1]
        assert newest["scope"] == str(tapes.songs[undone])
        assert service.invoke(UNDO, {"operation_id": newest["id"]})["state"] == "UNDONE"

        going = service.resume_operation_run(_stopped(service)["run_id"])

        expected = ["COMMITTED"] * 3
        expected[undone] = "UNDONE"
        assert [item["state"] for item in going["result"]["items"]] == expected, going
        one, two, three = (
            f"{number} Tape{'.wav' if number == undone + 1 else '.flac'}" for number in (1, 2, 3)
        )
        assert _names(order) == [one, two, three, one]
        for item in reversed(going["result"]["items"]):
            if item["state"] == "COMMITTED":
                assert service.invoke(UNDO, {"operation_id": item["id"]})["state"] == "UNDONE"
        assert order.read_bytes() == _ORDER


def test_continue_takes_up_a_playlist_that_no_start_settled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tapes, order = _with_playlist(tmp_path, monkeypatch)
    _interrupted(tapes, "the new file is in its place")
    with closing(AutomationService.open(tapes.paths)) as service:
        going = service.resume_operation_run(_stopped(service)["run_id"])
        assert [item["state"] for item in going["result"]["items"]] == ["COMMITTED"] * 3, going
        assert _names(order) == ["1 Tape.flac", "2 Tape.flac", "3 Tape.flac", "1 Tape.flac"]


def test_a_playlist_that_somebody_else_changed_stays_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tapes, order = _with_playlist(tmp_path, monkeypatch)
    _interrupted(tapes, "the original is away")
    with closing(AutomationService.open(tapes.paths)) as service:
        recover_media_transactions(service.session_factory)
        first = conversion_files(service.session_factory, tapes.confirmation)["files"][0]
        service.invoke(UNDO, {"operation_id": first["id"]})
        mine = order.read_bytes() + b"#EXTINF:1,Mine\r\n"
        order.write_bytes(mine)

        going = service.resume_operation_run(_stopped(service)["run_id"])

        states = [item["state"] for item in going["result"]["items"]]
        assert "COMMITTED" not in states, going
        assert order.read_bytes() == mine
        assert tapes.files() == ["1 Tape.wav", "2 Tape.wav", "3 Tape.wav", "Order.m3u8"]


@pytest.mark.parametrize("room", [True, False])
def test_an_unfinished_new_file_goes_to_the_recovery_folder(
    tapes: Tapes, monkeypatch: pytest.MonkeyPatch, room: bool
) -> None:
    """The program ended while a new file was made: only its start is in the journal. That part of
    a file is moved away, and the song can be converted again. Before, it stood there for good.
    What can't be moved keeps the conversion open."""

    class Ended(BaseException):
        pass

    encode = FormatConversionCodec.encode

    def end(*arguments: Any, **options: Any) -> None:
        encode(*arguments, **options)
        raise Ended

    with closing(AutomationService.open(tapes.paths)) as service:
        monkeypatch.setattr(FormatConversionCodec, "encode", end)
        with pytest.raises(Ended):
            _convert(service, tapes)
        monkeypatch.undo()
        assert any(name.startswith(".convert-") for name in tapes.files())

        with monkeypatch.context() as held:
            if not room:
                held.setattr(transactions, "set_aside_interrupted_stage", lambda **_options: None)
            recover_media_transactions(service.session_factory)
        states = set(tapes.states(service).values())
        if not room:
            assert "RECOVERY_REQUIRED" in states
            assert any(name.startswith(".convert-") for name in tapes.files())
            return
        assert states == {"FAILED"} and tapes.originals_are_back()
        aside = [path for path in tapes.root.rglob("*") if "interrupted-stage" in path.parts]
        assert any(path.suffix == ".flac" for path in aside), aside
        # The same button that clears the other unfinished files clears it.
        listed = service.invoke("maintenance.interrupted_stage.preview", {})
        assert listed["folders"] and not listed["protected_count"], listed
        assert _convert_again(service, tapes) == ["COMMITTED"] * 3


def _convert_again(service: AutomationService, tapes: Tapes) -> list[str]:
    wanted = {"scope": {"paths": [str(song) for song in tapes.songs]}, "location": "replace"}
    preview = service.invoke(
        "library.convert_formats.preview", {"request": {**wanted, "target": "flac"}}
    )
    run = service.invoke(CONVERT, {"confirmation_id": preview["confirmation_id"]})
    return [item["state"] for item in run["result"]["items"]]
