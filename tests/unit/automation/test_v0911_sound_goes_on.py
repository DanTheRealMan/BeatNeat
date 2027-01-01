"""0.9.11: a write of the Sound workshop that is killed in the middle goes on, for every goal of the
page, over every way in. No original is lost or changed, no unfinished file stays, and Undo leaves
everything as it was.

The songs are made up, and the files are really made and checked.
"""

from __future__ import annotations

import json
import subprocess
import sys
import wave
from array import array
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import TALB, TIT2, TPE1, TPE2, TRCK
from mutagen.wave import WAVE
from tests.unit.audio.test_sound_engine import arrangement
from tests.unit.automation.conversion_kill_child import REACHED
from tests.unit.automation.sound_kill_child import STEPS, WAV_IS_JOINED, adds_sound, drive

from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.domain.sound_plan import SongPlan

_REPOSITORY = Path(__file__).resolve().parents[3]
_LIMIT = {"step": "limiter"}
_MP3 = {"step": "save", "target": "mp3", "mp3_preset": "v0"}
_FLAC = {"step": "save", "target": "flac"}
_LOUD = {"step": "loudness", "target_lufs": -14}
_CUT = {"step": "cut"}


@dataclass(frozen=True)
class Goal:
    """A goal of the page. ``suffix``: that of the new files."""

    steps: tuple[dict[str, Any], ...]
    place: str
    suffix: str
    adds: bool = False
    settings: dict[str, Any] = field(default_factory=dict)

    @property
    def in_place(self) -> bool:
        return self.place == "replace"


GOALS = {
    "copies for the car": Goal(
        (_CUT, {"step": "range"}, _LOUD, _LIMIT, _MP3), "export_only", ".mp3"
    ),
    "another format": Goal((_FLAC,), "beside", ".flac"),
    "same loudness in place": Goal((_LOUD, _LIMIT), "replace", ".wav"),
    "cut silence and save as FLAC": Goal((_CUT, _FLAC), "replace", ".flac"),
    "enhanced copies": Goal((_LOUD, _LIMIT, _FLAC), "mirror_tree", ".flac", adds=True),
    "enhanced in place": Goal(
        (_LOUD, _LIMIT), "replace", ".wav", adds=True, settings={"sound_enhanced_may_replace": True}
    ),
}
_ONLY_IN_PLACE = {"the original is half copied", "the original is copied", "the original is away"}
_COPY_STEPS = [step for step in STEPS if step not in _ONLY_IN_PLACE]
WAYS = ("program", "API", "command line")


@pytest.fixture(scope="module")
def tones(tmp_path_factory: pytest.TempPathFactory) -> list[bytes]:
    """Three songs of six seconds with four silent ones at each end, not equally loud."""

    if not FfmpegCodec().availability().available:
        pytest.skip("ffmpeg and ffprobe are required for the real sound engine")
    folder = tmp_path_factory.mktemp("tones")
    with wave.open(str(arrangement(folder / "one.wav", 6, rate=22_050))) as song:
        shape, sound = song.getparams(), array("h", song.readframes(song.getnframes()))
    quiet, made = array("h", bytes(4 * 4 * 22_050)), []
    for number, level in enumerate((0.7, 0.45, 0.28)):
        path = folder / f"{number}.wav"
        with wave.open(str(path), "wb") as song:
            song.setparams(shape)
            song.writeframes(quiet + array("h", (int(value * level) for value in sound)) + quiet)
        made.append(path.read_bytes())
    return made


@dataclass
class Shelf:
    """A made-up library with one album, and a plan for it."""

    root: Path
    paths: AppPaths
    music: Path
    car: Path
    goal: Goal
    before: dict[str, bytes]
    asked: dict[str, Any] = field(default_factory=dict)

    def files(self, folder: Path) -> dict[str, bytes]:
        return {
            path.relative_to(folder).as_posix(): path.read_bytes()
            for path in folder.rglob("*")
            if path.is_file()
        }

    def originals_are_there(self) -> bool:
        """Every original is in its place, or whole in recovery while its new file is made."""

        there = Counter(self.files(self.root).values())
        return all(there[data] for data in self.before.values())

    def new_files(self) -> dict[str, bytes]:
        """What stands beside the originals and in the folder for copies, or in place of them."""

        now = self.files(self.music)
        beside = {name: data for name, data in now.items() if self.before.get(name) != data}
        return beside | self.files(self.car)


def _shelf(folder: Path, tones: list[bytes], goal: Goal, *, plan: bool = True) -> Shelf:
    """A library for one goal. Without ``plan``, the songs are not checked yet."""

    if goal.suffix == ".mp3" and not ChromaprintAdapter().availability().available:
        pytest.skip("fpcalc is required to compare a lossy file with its song")
    folder.mkdir(exist_ok=True)
    seeded = seed_synthetic_uat(folder / "mp3-cleaner-uat-workshop")
    music, car = seeded.media_directory / "Goes on", folder / "Car"
    album = music / "Band" / "Tides"
    album.mkdir(parents=True)
    car.mkdir()
    for number, data in enumerate(tones, 1):
        song = album / f"{number:02} Tide.wav"
        song.write_bytes(data)
        media = WAVE(song)
        media.add_tags()
        for frame, value in (
            (TIT2, f"Tide {number}"),
            (TALB, "Tides"),
            (TPE1, "Band"),
            (TPE2, "Band"),
            (TRCK, f"{number}/3"),
        ):
            media.tags.add(frame(encoding=3, text=[value]))
        media.save()
    if _CUT not in goal.steps:  # a cut moves the times of a cue sheet, so it would hold the songs
        lines = [f'FILE "{n:02} Tide.wav" WAVE\n  TRACK {n:02} AUDIO\n' for n in (1, 2, 3)]
        (album / "Tides.cue").write_bytes("".join(lines).encode())
    (album / "cover.jpg").write_bytes(b"no picture")
    shelf = Shelf(seeded.root, seeded.app_paths, music, car, goal, {})
    shelf.before = shelf.files(music)
    chain: dict[str, Any] = {"steps": list(goal.steps), "place": goal.place}
    if goal.place in {"export_only", "mirror_tree"}:
        chain |= {"folder": str(car), "by_album": goal.place == "export_only"}
    with closing(AutomationService.open(shelf.paths)) as service:
        service.update_settings({"conversion_workers": 2, **goal.settings})
        service.invoke("library.scan", {"roots": [str(music)]})
        if not plan:
            return shelf
        request = {"scope": {"folder": str(music)}, "chain": chain}
        check = service.invoke("library.sound.check", {"request": request})
        found = service.get_operation_run(check["run_id"], wait_seconds=60)
        assert found["status"] == "completed", found["error"]
        rows = service.invoke("library.sound.rows", {"check_run_id": check["run_id"]})["items"]
        assert [row["status"] for row in rows] == ["ready"] * 3, rows
        # In place, a song with added sound has to be named. The others go by themselves.
        assert [row["tick"] for row in rows] == [not (goal.adds and goal.in_place)] * 3
        chosen = {row["path"]: row["change"] for row in rows}
        answer = service.invoke(
            "library.sound.preview", {"check_run_id": check["run_id"], "chosen": chosen}
        )
        assert answer["ready_count"] == 3, answer
        assert bool(answer["recovery_capacity"]["planned_bytes"]) is goal.in_place
    shelf.asked = {"confirmation_id": answer["confirmation_id"]}
    return shelf


def _kill(shelf: Shelf, way: str, step: str, nth: int, operation: str, asked: Any) -> None:
    """Ask for an operation in a process of its own, which ends at the ``nth`` time of ``step``."""

    child = [sys.executable, "-m", "tests.unit.automation.sound_kill_child"]
    adds = "adds" if shelf.goal.adds else ""
    end = subprocess.run(
        [*child, str(shelf.root), way, step, str(nth), operation, json.dumps(asked), adds],
        cwd=_REPOSITORY,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=170,
        check=False,
    )
    assert REACHED in end.stdout, (step, end.returncode, end.stdout, end.stderr[-2500:])
    assert end.returncode != 0


@pytest.fixture
def marks(request: pytest.FixtureRequest) -> Iterator[None]:
    """This process says the same of the songs as the one that is killed."""

    real = SongPlan.mark
    if GOALS[request.getfixturevalue("name")].adds:
        adds_sound()
    yield
    SongPlan.mark = real  # type: ignore[method-assign]


# Each goal stops a write at up to ten steps, starts again and takes it back: many programs one
# after the other. That took 166 to 184 s on a public test machine.
@pytest.mark.timeout(480)
@pytest.mark.allow_loopback
@pytest.mark.usefixtures("marks")
@pytest.mark.parametrize("name", GOALS)
def test_a_killed_write_goes_on_and_undoes_whatever_step_it_was_at(
    tmp_path: Path, tones: list[bytes], name: str
) -> None:
    goal = GOALS[name]
    steps = list(STEPS if goal.in_place else _COPY_STEPS)
    if goal.suffix != ".wav":
        steps.remove(WAV_IS_JOINED)
    if goal.place == "export_only":  # the Library has no copies for a player
        steps = [step for step in steps if step != "the Library read it"]
    shelves = [_shelf(tmp_path / str(number), tones, goal) for number, _ in enumerate(steps)]
    ways = [WAYS[number % 3] for number, _step in enumerate(steps)]

    def kill(shelf: Shelf, step: str, way: str) -> None:
        _kill(shelf, way, step, 2, "library.sound.execute", shelf.asked)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(kill, shelves, steps, ways))
    for step, way, shelf in zip(steps, ways, shelves, strict=True):
        assert shelf.originals_are_there(), step
        if not goal.in_place:
            now = shelf.files(shelf.music)
            assert {path: now[path] for path in shelf.before} == shelf.before, step
        with closing(AutomationService.open(shelf.paths)) as service:
            recover_media_transactions(service.session_factory)
            (run,) = service.list_operation_runs(operation="library.sound.execute")["runs"]
            assert run["status"] == "interrupted", step
        assert shelf.originals_are_there(), step

        done = drive(shelf.root, way, "operations.runs.resume", {"run_id": run["run_id"]})

        result = done["result"]
        assert result["counts"] == {"written": 3, "failed": 0, "left": 0}, (step, result["items"])
        assert shelf.originals_are_there(), step
        suffixes = Counter(Path(path).suffix for path in shelf.new_files())
        wanted = Counter({goal.suffix: 3})
        if goal.place in {"export_only", "mirror_tree"}:
            wanted[".jpg"] = 1  # the cover goes along into another folder
        # So does a sheet for the new names. Beside the songs, the sheet goes on naming the songs.
        if _CUT not in goal.steps and goal.suffix != ".wav" and goal.place != "beside":
            wanted[".cue"] = 1
        assert suffixes == wanted, step

        back = drive(shelf.root, way, "library.sound.undo", {"run_id": done["run_id"]})
        assert back["result"]["undone_count"] == 3, (step, back["result"]["items"])
        assert (shelf.files(shelf.music), shelf.files(shelf.car)) == (shelf.before, {}), step


@pytest.mark.allow_loopback
@pytest.mark.usefixtures("marks")
@pytest.mark.parametrize("name", ["copies for the car", "cut silence and save as FLAC"])
def test_a_write_that_is_killed_twice_goes_on_twice(
    tmp_path: Path, tones: list[bytes], name: str
) -> None:
    shelf = _shelf(tmp_path, tones, GOALS[name])
    _kill(shelf, "API", "its end is noted", 1, "library.sound.execute", shelf.asked)
    with closing(AutomationService.open(shelf.paths)) as service:
        (first,) = service.list_operation_runs(operation="library.sound.execute")["runs"]
    # No start in between: Continue settles what the last run left in the middle itself.
    asked = {"run_id": first["run_id"]}
    _kill(shelf, "program", "the new file is in its place", 1, "operations.runs.resume", asked)
    assert shelf.originals_are_there()
    with closing(AutomationService.open(shelf.paths)) as service:
        second = service.list_operation_runs(operation="library.sound.execute")["runs"][0]
    assert second["run_id"] != first["run_id"]

    done = drive(shelf.root, "API", "operations.runs.resume", {"run_id": second["run_id"]})

    assert done["result"]["counts"] == {"written": 3, "failed": 0, "left": 0}, done["result"]
    entries = [item["operation_id"] for item in done["result"]["items"]]
    assert len(set(entries)) == 3
    back = drive(shelf.root, "API", "library.sound.undo", {"operation_ids": entries})
    assert back["undone_count"] == 3, back["items"]
    assert (shelf.files(shelf.music), shelf.files(shelf.car)) == (shelf.before, {})
