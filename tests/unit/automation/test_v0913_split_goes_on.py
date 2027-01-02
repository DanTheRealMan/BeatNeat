"""0.9.13: BeatNeat ends in the middle of a split, for real, and starts again.

The big file is as it was at every step. Either no song stays, or all of them have their places and
Continue does what is left.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.split_album_fixtures import needs_ffmpeg
from tests.unit.automation.conversion_kill_child import REACHED
from tests.unit.automation.test_v0913_split_album_operations import _NAMES, Album

from beatneat.application.recovery_ledger import forget_recovery_ledger
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.automation.split_album_operations import SPLIT_EXECUTE, SPLIT_UNDO

_REPOSITORY = Path(__file__).resolve().parents[3]
_ALONE = ["Album.cue", "Album.flac"]

# The step, and the song at which BeatNeat ends there. No song is left of these.
TAKEN_BACK = [
    ("its start is noted", 1),
    ("a song is cut", 2),
    ("all songs are checked", 1),
    ("all proofs are noted", 1),
    ("the new file is in its place", 1),
    ("the new file is in its place", 3),
    ("its end is noted", 3),
]
# All songs have their places: the rest is done by Continue.
GOES_ON = [
    ("its end is noted", 4),
    ("the Library knows the songs", 1),
    ("the big file is away", 1),
    ("the sheet is copied", 1),
    ("the sheet is away", 1),
]
UNDO = [
    ("Undo: its start is noted", 2),
    ("Undo: the new file is copied", 2),
    ("Undo: the new file is away", 3),
    ("Undo: its end is noted", 4),
]


class Case:
    """One library with an album in one file, and a program that ends in it."""

    def __init__(self, folder: Path, **asked: Any) -> None:
        folder.mkdir()
        seeded = seed_synthetic_uat(folder / "mp3-cleaner-uat-split")
        self.root, self.paths = seeded.root, seeded.app_paths
        self.folder = seeded.media_directory / "One file"
        self.folder.mkdir()
        with self.open() as service:
            album = Album(service, self.folder)
            album.settings(naming_template="{album_artist}/{album}/<{disc_track} - >{title}.mp3")
            found = album.look(**asked)
            assert found["confirmation_id"], found["reason"]
            self.confirmation = found["confirmation_id"]
        self.big, self.cue = album.path, album.cue
        self.before = self.big.read_bytes(), self.cue.read_bytes()

    def open(self) -> closing[AutomationService]:
        forget_recovery_ledger()
        return closing(AutomationService.open(self.paths))

    def files(self) -> list[str]:
        """With the hidden ones."""

        return sorted(path.name for path in self.folder.iterdir())

    def as_it_was(self) -> bool:
        return (self.big.read_bytes(), self.cue.read_bytes()) == self.before

    def end_at(self, step: str, nth: int, operation: str, **asked: Any) -> None:
        child = [sys.executable, "-m", "tests.unit.automation.split_kill_child"]
        ended = subprocess.run(
            [*child, str(self.root), step, str(nth), operation, json.dumps(asked)],
            cwd=_REPOSITORY,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            check=False,
        )
        assert REACHED in ended.stdout, (step, ended.returncode, ended.stderr[-2000:])
        assert ended.returncode != 0

    def split_until(self, step: str, nth: int) -> None:
        self.end_at(step, nth, SPLIT_EXECUTE, confirmation_id=self.confirmation)


def _all(do: Callable[..., None], cases: list[Case], steps: list[tuple[str, int]]) -> None:
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda pair: do(pair[0], *pair[1]), zip(cases, steps, strict=True)))


def _ended(service: AutomationService, operation: str, **asked: Any) -> dict[str, Any]:
    run = service.invoke(operation, asked)
    done = service.get_operation_run(run["run_id"], wait_seconds=90)
    assert done["status"] == "completed", done.get("error")
    return done


@needs_ffmpeg
def test_no_song_stays_of_a_split_that_ended_before_all_had_their_places(tmp_path: Path) -> None:
    cases = [Case(tmp_path / str(number)) for number, _step in enumerate(TAKEN_BACK)]
    _all(Case.split_until, cases, TAKEN_BACK)
    for step, case in zip(TAKEN_BACK, cases, strict=True):
        assert case.as_it_was(), step
        with case.open() as service:
            recover_media_transactions(service.session_factory)
            assert case.files() == _ALONE, step
            assert case.as_it_was(), step
            (run,) = service.list_operation_runs(operation=SPLIT_EXECUTE)["runs"]
            assert run["status"] == "interrupted", step
            # There is nothing to continue, but the album can be split again.
            with pytest.raises(ValueError, match="taken back"):
                service.resume_operation_run(run["run_id"])
            album = Album.__new__(Album)
            album.service, album.folder, album.path = service, case.folder, case.big
            done = album.split()
            assert [item["state"] for item in done["result"]["items"]] == ["COMMITTED"] * 4, step
            assert case.files() == sorted([*_ALONE, *_NAMES]), step


@needs_ffmpeg
def test_a_split_whose_songs_all_have_their_places_goes_on_with_the_rest(tmp_path: Path) -> None:
    cases = [Case(tmp_path / str(number), move_original=True) for number in range(len(GOES_ON))]
    _all(Case.split_until, cases, GOES_ON)
    for step, case in zip(GOES_ON, cases, strict=True):
        with case.open() as service:
            recover_media_transactions(service.session_factory)
            assert [name for name in case.files() if name not in _ALONE] == _NAMES, step
            (run,) = service.list_operation_runs(operation=SPLIT_EXECUTE)["runs"]
            assert run["status"] == "interrupted", step
            going = service.resume_operation_run(run["run_id"])
            going = service.get_operation_run(going["run_id"], wait_seconds=90)
            assert going["status"] == "completed", (step, going.get("error"))
            assert going["result"]["original"] == {"state": "moved", "message": None}, step
            assert case.files() == _NAMES, step
            # Undo by the run that went on brings the big file and its sheet back, too.
            back = _ended(service, SPLIT_UNDO, run_id=going["run_id"])["result"]
            assert (back["undone_count"], back["failed_count"]) == (4, 0), step
            assert case.files() == _ALONE, step
            assert case.as_it_was(), step


@needs_ffmpeg
def test_an_undo_that_ended_in_the_middle_is_finished(tmp_path: Path) -> None:
    cases = [Case(tmp_path / str(number), move_original=True) for number in range(len(UNDO))]

    def end(case: Case, step: str, nth: int) -> None:
        with case.open() as service:
            done = _ended(service, SPLIT_EXECUTE, confirmation_id=case.confirmation)
        case.end_at(step, nth, SPLIT_UNDO, run_id=done["run_id"])

    for case, step in zip(cases, UNDO, strict=True):
        end(case, *step)
    for step, case in zip(UNDO, cases, strict=True):
        assert case.as_it_was(), step
        with case.open() as service:
            recover_media_transactions(service.session_factory)
            (run,) = service.list_operation_runs(operation=SPLIT_EXECUTE)["runs"]
            _ended(service, SPLIT_UNDO, run_id=run["run_id"])
            assert case.files() == _ALONE, step
            assert case.as_it_was(), step


@pytest.fixture(autouse=True)
def _no_ledger_stays() -> Any:
    yield
    forget_recovery_ledger()
