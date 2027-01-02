"""0.9.13: the verified copies BeatNeat keeps beside its library database, and what goes."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from beatneat.application.database_copies import (
    clear_unfinished_copy,
    copy_uses,
    database_copies,
    recycle_copies,
)
from beatneat.db.engine import create_database, create_session_factory

_NAMES = (
    "inventory-before-upgrade-0123456789abcdef0123456789abcdef.sqlite3",
    "inventory-before-restore-20261230T101112Z.sqlite3",
    "inventory-before-compaction-20261230T101112Z.sqlite3",
    "inventory-before-move-0f8fad5b-d9cb-469f-a165-70867728950e.sqlite3",
)


def _folder(tmp_path: Path) -> Path:
    for number, name in enumerate(_NAMES):
        (tmp_path / name).write_bytes(b"x" * (number + 1))
        os.utime(tmp_path / name, (1_000 + number, 1_000 + number))
    for other in ("inventory.sqlite3", "inventory-before-lunch-1.sqlite3", "my backup.sqlite3"):
        (tmp_path / other).write_bytes(b"not a copy")
    (tmp_path / "inventory-before-restore-folder.sqlite3").mkdir()
    return tmp_path


def test_every_kind_of_copy_is_listed_with_its_size(tmp_path: Path) -> None:
    found = database_copies(_folder(tmp_path))
    assert [(copy.path.name, copy.purpose, copy.size_bytes) for copy in found] == [
        (_NAMES[3], "move", 4),
        (_NAMES[2], "compaction", 3),
        (_NAMES[1], "restore", 2),
        (_NAMES[0], "upgrade", 1),
    ]
    assert database_copies(tmp_path / "nowhere") == ()


def test_only_the_chosen_files_go_and_only_as_they_were_shown(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    folder = _folder(data)
    sessions = create_session_factory(create_database(tmp_path / "library.sqlite3"))
    move, compaction, restore, _upgrade = database_copies(folder)
    assert not any(use.needed or use.undo_folder for use in copy_uses(sessions, (move,)).values())
    compaction.path.write_bytes(b"another file by now")
    gone: list[str] = []

    def recycle(path: Path) -> None:
        gone.append(path.name)
        path.unlink()

    assert recycle_copies(sessions, (move, compaction, restore), recycle) == 2
    assert gone == [_NAMES[3], _NAMES[1]]
    assert compaction.path.exists() and (folder / _NAMES[0]).exists()
    assert recycle_copies(sessions, (move,), recycle) == 0, "it is gone already"


def test_a_copy_in_use_stays(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.application import database_copies as module

    folder = _folder(tmp_path)
    copies = database_copies(folder)
    monkeypatch.setattr(
        module,
        "copy_uses",
        lambda _sessions, chosen: {copy.path: module.CopyUse(needed=True) for copy in chosen},
    )
    assert recycle_copies(None, copies, Path.unlink) == 0  # type: ignore[arg-type]
    assert database_copies(folder) == copies


def test_only_a_copy_is_cleared_after_a_cut_off_try(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not a copy"):
        clear_unfinished_copy(tmp_path / "inventory.sqlite3")
