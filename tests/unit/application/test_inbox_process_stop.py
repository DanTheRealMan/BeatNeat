"""End the writer process without exception cleanup, then open the synthetic library again."""

from __future__ import annotations

import json
import multiprocessing
import os
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.inbox_fixtures import inbox_box, two_drives
from tests.unit.application.test_v0913_inbox_copies_moves import OTHER, SAME, Copies

from beatneat.application import duplicate_recycle, filename_rename
from beatneat.application.inbox_copies import InboxCopies
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def _end_writer(base: Path, point: str, undo: bool, apart: bool, place: str = OTHER) -> None:
    with inbox_box(base, local_removal_destination="managed_recovery") as box:
        patch = pytest.MonkeyPatch()
        if apart:
            two_drives(patch, box.root, box.inbox, box.backups)
        box.choose(copies="better")
        shelf = Copies(box)
        old, song = shelf.pair(place)
        (base / "expected.json").write_text(
            json.dumps([str(song), song.read_bytes().hex(), old.read_bytes().hex()]),
            encoding="utf-8",
        )
        receipt = shelf.replace(old, song) if undo else None

        def end_at(owner: Any, name: str) -> None:
            original = getattr(owner, name)

            def run(*args: Any, **kwargs: Any) -> Any:
                result = original(*args, **kwargs)
                if name == "_verified_copy" and bool(kwargs.get("for_move")) != (point == "stage"):
                    return result
                os._exit(73)

            patch.setattr(owner, name, run)

        if point in {"backup", "stage"}:
            end_at(filename_rename, "_verified_copy")
        elif point == "publish":
            end_at(filename_rename, "_publish_without_replace")
        elif point == "retire":
            end_at(filename_rename, "_remove_verified_source")
        elif point == "listed":
            end_at(InboxCopies, "_file")
        elif point == "recovery":
            end_at(duplicate_recycle, "_copy_to_managed_recovery")
        elif point == "removed":
            end_at(duplicate_recycle, "_remove_beside_copy")
        elif point == "restored":
            end_at(InboxCopies, "_restore")
        elif point == "gone":
            end_at(InboxCopies, "_to_recovery")
        elif point == "named":
            end_at(InboxCopies, "_take_name")
        elif point == "back":
            end_at(InboxCopies, "_undo_move")
        if receipt:
            shelf.copies.undo(receipt)
        else:
            shelf.replace(old, song)


@pytest.mark.parametrize("apart", [False, True], ids=["local", "across"])
@pytest.mark.parametrize(
    ("point", "undo"),
    [(p, False) for p in ("backup", "stage", "publish", "retire", "listed", "recovery", "removed")]
    + [(p, True) for p in ("restored", "stage", "publish", "retire")],
)
def test_interrupted_replacement(tmp_path: Path, point: str, undo: bool, apart: bool) -> None:
    process = multiprocessing.get_context("spawn").Process(
        target=_end_writer, args=(tmp_path, point, undo, apart)
    )
    process.start()
    try:
        process.join(45)
        assert process.exitcode == 73
    finally:
        if process.is_alive():
            process.terminate()
            process.join(10)
        process.close()
    source, new_bytes, old_bytes = json.loads(
        (tmp_path / "expected.json").read_text(encoding="utf-8")
    )
    old = tmp_path / "Music" / OTHER
    target = tmp_path / "Music" / SAME
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        recover_media_transactions(service.session_factory)
        copies = InboxCopies(service)
        copies.recover()
        copies.recover()
        places = [p for p in (Path(source), target) if p.exists()]
        assert len(places) == 1
        assert places[0].read_bytes() == bytes.fromhex(new_bytes)
        assert target.exists() or old.exists()
        if old.exists():
            assert old.read_bytes() == bytes.fromhex(old_bytes)
        else:
            assert any(
                p.read_bytes() == bytes.fromhex(old_bytes)
                for p in (tmp_path / "backups").rglob("*.mp3")
            )
        assert service.get_inventory(places[0])["path"] == str(places[0])


@pytest.mark.parametrize("apart", [False, True], ids=["local", "across"])
@pytest.mark.parametrize(
    ("point", "undo"),
    [
        (p, False)
        for p in ("recovery", "removed", "gone", "backup", "stage", "publish", "retire", "named")
    ]
    + [(p, True) for p in ("stage", "publish", "retire", "back", "restored")],
)
def test_interrupted_replacement_of_the_same_name(
    tmp_path: Path, point: str, undo: bool, apart: bool
) -> None:
    """The old file goes first here, so the process ends where the name has no song at all."""

    process = multiprocessing.get_context("spawn").Process(
        target=_end_writer, args=(tmp_path, point, undo, apart, SAME)
    )
    process.start()
    try:
        process.join(45)
        assert process.exitcode == 73
    finally:
        if process.is_alive():
            process.terminate()
            process.join(10)
        process.close()
    source, new, old = json.loads((tmp_path / "expected.json").read_text(encoding="utf-8"))
    song, name = Path(source), tmp_path / "Music" / SAME
    there = {path.read_bytes().hex() for path in tmp_path.rglob("*.mp3")}
    assert {new, old} <= there  # a whole copy of both, before anything is repaired
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        recover_media_transactions(service.session_factory)
        copies = InboxCopies(service)
        copies.recover()
        once = {path: path.read_bytes() for path in tmp_path.rglob("*.mp3")}
        copies.recover()
        assert once == {path: path.read_bytes() for path in tmp_path.rglob("*.mp3")}
        if song.exists():  # nothing happened, or all of it was taken back
            assert (song.read_bytes().hex(), name.read_bytes().hex()) == (new, old)
        else:
            assert name.read_bytes().hex() == new
            kept = {path.read_bytes().hex() for path in (tmp_path / "backups").rglob("*.mp3")}
            assert old in kept
        assert service.get_inventory(name)["size_bytes"] == name.stat().st_size
