"""A move or Undo whose process really ends (``os._exit``) at each step: after the intent, after
a rename, after a journal step, and inside a recovery that is itself ended. The next start finds
every file by its identity and finishes the album or puts it back."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from tests.unit.application.test_move_without_copy import (
    ROOT,
    _ids,
    _phases,
    _plan,
    _require_eligible,
    _song,
    _tree,
    _write,
)

from beatneat.application.move_without_copy import MoveWithoutCopy
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.move_journal import MoveJournal
from beatneat.filesystem import file_identity as files

_CHILD = r"""
import json
import os
import sys
from pathlib import Path

from beatneat.application import move_without_copy as moves
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.move_journal import MoveJournal


def main():
    database, place, operation_id, work = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
    what, _, rest = place.partition(":")
    seen = {"n": 0}

    def ending():
        seen["n"] += 1
        if seen["n"] == int(rest.rpartition(":")[2] or 1):
            os._exit(31)

    if what == "intent":
        moves.MoveWithoutCopy._create_folders = staticmethod(lambda folders, made: os._exit(31))
    elif what == "commit":
        commit = moves.MoveWithoutCopy._commit

        def committing(self, *args, **kwargs):
            commit(self, *args, **kwargs)
            os._exit(31)

        moves.MoveWithoutCopy._commit = committing
    elif what == "rename":
        if os.name == "nt":
            real = moves.exact_files._rename_handle

            def renaming(fd, target):
                real(fd, target)
                ending()

            moves.exact_files._rename_handle = renaming
        else:
            real_posix = moves.no_replace.move_posix

            def renaming_posix(source, target, platform, **kwargs):
                real_posix(source, target, platform, **kwargs)
                ending()

            moves.no_replace.move_posix = renaming_posix
    elif what == "journal":
        phase = rest.partition(":")[0]
        append = MoveJournal.append

        def journaling(self, operation, kind, **kwargs):
            append(self, operation, kind, **kwargs)
            if kind == phase:
                ending()

        MoveJournal.append = journaling
    engine = create_database(database)
    mover = moves.MoveWithoutCopy(create_session_factory(engine), projection=None)
    if work == "recover":
        mover.recover_pending()
    elif work.startswith("undo:"):
        mover.undo(work[5:], undo_id=operation_id)
    else:
        mover.execute(moves._plan_from(json.loads(work)), operation_id=operation_id)
    print("finished without the planned end")
    os._exit(0)


if __name__ == "__main__":
    main()
"""


def _killed(database: Path, place: str, work: str, operation_id: str = "") -> None:
    done = subprocess.run(
        [sys.executable, "-c", _CHILD, str(database), place, operation_id or "0" * 32, work],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert done.returncode == 31, done.stdout[-2000:] + done.stderr[-2000:]


def _open(database: Path) -> tuple[Any, SessionFactory]:
    engine = create_database(database)
    return engine, create_session_factory(engine)


def _album(tmp_path: Path) -> tuple[Path, list[tuple[str, Path, Path]]]:
    root = tmp_path / ROOT
    incoming = root / "Incoming"
    album = root / "The Alders" / "Coastlines"
    _song(incoming / "coastlines.mp3", "c")
    _song(incoming / "piers.mp3", "p")
    _write(incoming / "folder.jpg", b"\xff\xd8\xff" + b"j" * 512)
    _require_eligible(incoming / "coastlines.mp3")
    return root, [
        ("song", incoming / "coastlines.mp3", album / "01 - Coastlines.mp3"),
        ("song", incoming / "piers.mp3", album / "02 - Piers.mp3"),
        ("folder_file", incoming / "folder.jpg", album / "folder.jpg"),
    ]


def _start(tmp_path: Path) -> tuple[Path, Path, list[tuple[str, Path, Path]], str]:
    """A library, an album and its plan, as the run hands them over."""
    database = tmp_path / "library.sqlite3"
    engine, factory = _open(database)
    del factory
    engine.dispose()
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs)
    return database, root, pairs, json.dumps(plan.document())


def _recover(database: Path) -> tuple[Any, SessionFactory, Any]:
    engine, factory = _open(database)
    summary = MoveWithoutCopy(factory, projection=None).recover_pending()
    return engine, factory, summary


@pytest.mark.parametrize(
    ("place", "ends", "phases"),
    [
        ("intent", "rolled_back", ["INTENT", "ROLLED_BACK"]),
        (
            "rename:1",
            "rolled_back",
            ["INTENT", "MEMBER_MOVED:0", "REVERSING", "MEMBER_RETURNED:0", "ROLLED_BACK"],
        ),
        (
            "journal:MEMBER_MOVED:2",
            "rolled_back",
            [
                "INTENT",
                "MEMBER_MOVED:0",
                "MEMBER_MOVED:1",
                "REVERSING",
                "MEMBER_RETURNED:1",
                "MEMBER_RETURNED:0",
                "ROLLED_BACK",
            ],
        ),
        (
            "rename:3",
            "committed",
            ["INTENT", "MEMBER_MOVED:0", "MEMBER_MOVED:1", "MEMBER_MOVED:2", "COMMITTED"],
        ),
        (
            "journal:MEMBER_MOVED:3",
            "committed",
            ["INTENT", "MEMBER_MOVED:0", "MEMBER_MOVED:1", "MEMBER_MOVED:2", "COMMITTED"],
        ),
        (
            "commit",
            "nothing",
            ["INTENT", "MEMBER_MOVED:0", "MEMBER_MOVED:1", "MEMBER_MOVED:2", "COMMITTED"],
        ),
    ],
)
def test_a_move_whose_process_ended(
    tmp_path: Path, place: str, ends: str, phases: list[str]
) -> None:
    database, root, pairs, work = _start(tmp_path)
    before, numbers = _tree(root), _ids(pairs)
    operation_id = uuid4().hex
    _killed(database, place, work, operation_id)
    engine, factory, summary = _recover(database)
    try:
        if ends == "nothing":
            assert summary.examined == 0
        else:
            assert summary.examined == 1
            assert (summary.committed if ends == "committed" else summary.rolled_back) == (
                operation_id,
            )
        assert _phases(factory, operation_id) == phases
        if ends == "rolled_back":
            assert _tree(root) == before and _ids(pairs) == numbers
            album = pairs[0][2].parent
            if place == "rename:1" and not hasattr(root.stat(), "st_birthtime_ns"):
                # The first move ended before it journaled folder creation. Without
                # birth times recovery cannot prove the folders are its own to remove.
                assert MoveJournal(factory).created_folders() == ()
                assert list(album.parent.iterdir()) == [album]
                assert not any(album.iterdir())
            else:
                assert not album.parent.exists()
        else:
            targets = [target for _kind, _source, target in pairs]
            assert [files.path_facts(target).file_id for target in targets] == numbers  # type: ignore[union-attr]
            assert sorted(_tree(root).values()) == sorted(before.values())
        assert MoveWithoutCopy(factory, projection=None).recover_pending().examined == 0
    finally:
        engine.dispose()


@pytest.mark.parametrize("place", ["rename:1", "journal:MEMBER_MOVED:1"])
def test_a_case_only_rename_whose_process_ended(tmp_path: Path, place: str) -> None:
    database = tmp_path / "library.sqlite3"
    engine, _factory = _open(database)
    engine.dispose()
    root = tmp_path / ROOT
    song = _song(root / "The Alders" / "coastlines.mp3", "c")
    _require_eligible(song)
    pairs = [("song", song, song.with_name("Coastlines.mp3"))]
    number = _ids(pairs)
    operation_id = uuid4().hex
    _killed(database, place, json.dumps(_plan(root, pairs).document()), operation_id)
    engine, _factory, summary = _recover(database)
    try:
        assert summary.committed == (operation_id,)
        assert os.listdir(song.parent) == ["Coastlines.mp3"]
        assert files.path_facts(song.with_name("Coastlines.mp3")).file_id == number[0]  # type: ignore[union-attr]
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("place", "ends"),
    [
        ("intent", "rolled_back"),
        ("rename:1", "rolled_back"),
        ("journal:MEMBER_MOVED:2", "rolled_back"),
        ("rename:3", "committed"),
    ],
)
def test_an_undo_whose_process_ended(tmp_path: Path, place: str, ends: str) -> None:
    database, root, _pairs, work = _start(tmp_path)
    before = _tree(root)
    engine, factory = _open(database)
    try:
        moved = MoveWithoutCopy(factory, projection=None).execute(
            json_plan(work), operation_id=uuid4().hex
        )
        assert moved.outcome == "committed"
    finally:
        engine.dispose()
    after_move = _tree(root)
    undo_id = uuid4().hex
    _killed(database, place, f"undo:{moved.operation_id}", undo_id)
    engine, factory, summary = _recover(database)
    try:
        mover = MoveWithoutCopy(factory, projection=None)
        if ends == "committed":
            assert summary.committed == (undo_id,)
            assert _tree(root) == before and mover.is_undone(moved.operation_id)
            assert not (root / "The Alders").exists()
        else:
            assert summary.rolled_back == (undo_id,)
            assert _tree(root) == after_move and not mover.is_undone(moved.operation_id)
            assert mover.undo(moved.operation_id, undo_id=uuid4().hex).outcome == "committed"
            assert _tree(root) == before
    finally:
        engine.dispose()


def test_a_recovery_whose_process_ended_is_finished_by_the_next_one(tmp_path: Path) -> None:
    database, root, pairs, work = _start(tmp_path)
    before, numbers = _tree(root), _ids(pairs)
    operation_id = uuid4().hex
    _killed(database, "rename:3", work, operation_id)  # Every file moved, the last unjournaled.
    # The recovery proves the last file, journals it, and ends before its commit.
    _killed(database, "journal:MEMBER_MOVED:1", "recover")
    engine, factory, summary = _recover(database)
    try:
        assert summary.committed == (operation_id,)
        assert _phases(factory, operation_id) == [
            "INTENT",
            "MEMBER_MOVED:0",
            "MEMBER_MOVED:1",
            "MEMBER_MOVED:2",
            "COMMITTED",
        ]
        assert [files.path_facts(t).file_id for _k, _s, t in pairs] == numbers  # type: ignore[union-attr]
    finally:
        engine.dispose()
    assert sorted(_tree(root).values()) == sorted(before.values())


def test_a_reversal_whose_process_ended_is_finished_by_the_next_recovery(tmp_path: Path) -> None:
    database, root, pairs, work = _start(tmp_path)
    before, numbers = _tree(root), _ids(pairs)
    operation_id = uuid4().hex
    _killed(database, "journal:MEMBER_MOVED:2", work, operation_id)
    # The recovery starts putting the album back and ends after its first return.
    _killed(database, "journal:MEMBER_RETURNED:1", "recover")
    engine, factory, summary = _recover(database)
    try:
        assert summary.rolled_back == (operation_id,)
        assert _phases(factory, operation_id) == [
            "INTENT",
            "MEMBER_MOVED:0",
            "MEMBER_MOVED:1",
            "REVERSING",
            "MEMBER_RETURNED:1",
            "MEMBER_RETURNED:0",
            "ROLLED_BACK",
        ]
        assert _tree(root) == before and _ids(pairs) == numbers
    finally:
        engine.dispose()


def json_plan(work: str) -> Any:
    from beatneat.application.move_without_copy import _plan_from

    return _plan_from(json.loads(work))
