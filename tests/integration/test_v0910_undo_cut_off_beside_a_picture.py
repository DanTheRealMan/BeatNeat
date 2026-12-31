"""0.9.10: BeatNeat really ends (``os._exit``) in the Undo of an album with a folder picture.

The work copy that the ended Undo left beside the song was taken for another song of the folder.
The start left the Undo open and every later Undo was refused: "A shared image's audio ownership
has changed." And a picture whose move was cut off kept a hidden copy beside it for good."""

from __future__ import annotations

import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

from beatneat import cli
from beatneat.automation import AutomationService, review_runs
from beatneat.config import AppPaths

_CHILD = r"""
import json
import os
import sys
from pathlib import Path

from beatneat.application.filename_rename import FilenameRenameService
from beatneat.automation import AutomationService, review_runs
from beatneat.config import AppPaths
from beatneat.db.file_transaction_repository import FileTransactionEventStore


def main():
    paths, work, place = json.loads(sys.argv[1]), json.loads(sys.argv[2]), sys.argv[3]
    review_runs.PART_SIZE = work["part"]
    append = FileTransactionEventStore.append

    def journaling(self, *args, **kwargs):
        if place in (args + tuple(kwargs.values())) and "file_undo" in (
            args + tuple(kwargs.values())
        ):
            os._exit(31)
        return append(self, *args, **kwargs)

    if place == "picture":
        from beatneat.application import filename_rename

        filename_rename._publish_without_replace = lambda *args, **kwargs: os._exit(31)
    else:
        FileTransactionEventStore.append = journaling
    service = AutomationService.open(AppPaths(**{k: Path(v) for k, v in paths.items()}))
    if "undo" in work:
        service.undo_bulk_review_apply(work["undo"])
    else:
        service.execute_bulk_review_apply(work["rows"], **work["confirmed"])
    os._exit(0)


if __name__ == "__main__":
    main()
"""


def _tree(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _killed(paths: AppPaths, work: dict[str, object], place: str) -> None:
    fields = {name: str(getattr(paths, name)) for name in type(paths).__dataclass_fields__}
    done = subprocess.run(
        [sys.executable, "-c", _CHILD, json.dumps(fields), json.dumps(work), place],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert done.returncode == 31, done.stdout[-2000:] + done.stderr[-2000:]


def _album(tmp_path: Path, strategy: str) -> tuple[AppPaths, Path, list[dict[str, str]]]:
    seeded, service = _seeded(
        tmp_path,
        "cut-off",
        backup_strategy=strategy,
        path_update_mode="standardized",
        naming_template="Albums/{title}.mp3",
    )
    with closing(service):
        folder = seeded.source_path.parent
        rows = [
            (seeded.source_path, seeded.candidate_id),
            _second_track(service, seeded, "song2.mp3", "Tune 2"),
        ]
        (folder / "cover.jpg").write_bytes(b"\xff\xd8\xff\xe0 picture")
    return (
        seeded.app_paths,
        folder,
        [{"path": str(path), "candidate_id": candidate} for path, candidate in rows],
    )


def _confirmed(service: AutomationService, rows: list[dict[str, str]]) -> dict[str, str]:
    seen = service.preview_bulk_review_apply(rows)
    return {
        name: seen[name]
        for name in (
            "confirmation_id",
            "source_removal_confirmation_id",
            "playlist_exception_confirmation_id",
        )
    }


def _start(paths: AppPaths) -> None:
    with closing(AutomationService.open(paths)) as service:
        cli._run_startup_recovery(service, "start")


@pytest.mark.parametrize("strategy", ["database_history", "full_file"])
@pytest.mark.parametrize("place", ["PROMOTION_INTENT", "SOURCE_REMOVAL_INTENT", "picture"])
@pytest.mark.parametrize("part", [1, 512], ids=["parts", "whole"])
def test_the_album_comes_back_whole_and_no_copy_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, strategy: str, place: str, part: int
) -> None:
    monkeypatch.setattr(review_runs, "PART_SIZE", part)
    paths, folder, rows = _album(tmp_path, strategy)
    before = _tree(folder)
    with closing(AutomationService.open(paths)) as service:
        confirmed = _confirmed(service, rows)
        done = service.execute_bulk_review_apply(rows, **confirmed)
        run = str(done["operation_id"])
    moved = _tree(folder)
    assert "Albums/cover.jpg" in moved and all(name.startswith("Albums/") for name in moved)

    _killed(paths, {"undo": run, "part": part}, place)
    assert [name for name in _tree(folder) if Path(name).name.startswith(".")] or (
        place == "SOURCE_REMOVAL_INTENT"
    )
    _start(paths)
    if part == 1:
        # An Apply in parts goes on when the person asks for its Undo again.
        with closing(AutomationService.open(paths)) as service:
            service.undo_bulk_review_apply(run)
    assert _tree(folder) == before


@pytest.mark.parametrize("strategy", ["database_history", "full_file"])
def test_an_apply_that_ends_while_it_moves_the_picture_leaves_no_copy(
    tmp_path: Path, strategy: str
) -> None:
    paths, folder, rows = _album(tmp_path, strategy)
    before = _tree(folder)
    with closing(AutomationService.open(paths)) as service:
        confirmed = _confirmed(service, rows)
    _killed(paths, {"rows": rows, "confirmed": confirmed, "part": 512}, "picture")
    assert [name for name in _tree(folder) if ".rename-stage." in name]
    _start(paths)
    after = _tree(folder)
    assert len(after) == len(before) and not any(Path(name).name.startswith(".") for name in after)
    assert (
        after["Albums/cover.jpg" if "Albums/cover.jpg" in after else "cover.jpg"]
        == (before["cover.jpg"])
    )
