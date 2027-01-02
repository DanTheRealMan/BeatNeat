"""0.9.13: Settings > Backups and recovery shows the kept copies of the database. Made-up files."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt

from beatneat.application import database_copies as copies_module
from beatneat.application.database_copies import CopyUse
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import database_copies_dialog as module
from beatneat.ui.database_copies_dialog import DatabaseCopiesDialog, copies_text
from beatneat.ui.settings_layout import PLACEMENTS

_MOVE = "inventory-before-move-0f8fad5b-d9cb-469f-a165-70867728950e.sqlite3"
_RESTORE = "inventory-before-restore-20261230T101112Z.sqlite3"


def _data(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    for number, name in enumerate((_RESTORE, _MOVE), start=1):
        (data / name).write_bytes(b"x" * 1024 * number)
        os.utime(data / name, (1_000_000 * number, 1_000_000 * number))
    return data


def test_the_window_lists_the_copies_and_moves_only_the_ticked_one(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = _data(tmp_path)
    sessions = create_session_factory(create_database(tmp_path / "library.sqlite3"))
    folder = str(tmp_path / "Music")
    real = copies_module.copy_uses
    monkeypatch.setattr(
        module,
        "copy_uses",
        lambda factory, copies: {
            path: CopyUse(undo_folder=folder) if path.name == _MOVE else use
            for path, use in real(factory, copies).items()
        },
    )
    gone: list[Path] = []

    def recycle(path: Path) -> None:
        gone.append(path)
        path.unlink()

    reasons = ["Not now."]
    dialog = DatabaseCopiesDialog(
        sessions, data, blocker=lambda: reasons[-1], recycle=recycle, parent=None
    )
    qtbot.addWidget(dialog)
    changed: list[bool] = []
    dialog.copies_changed.connect(lambda: changed.append(True))
    assert copies_text(data) == "2 copies, 3.07 KB"
    dialog.open_now()
    qtbot.waitUntil(lambda: dialog.copies.topLevelItemCount() == 2 and not dialog.busy)
    rows = [dialog.copies.topLevelItem(number) for number in range(2)]
    assert [(row.text(0), row.text(2)) for row in rows if row is not None] == [
        ("Taking over a moved music folder", "2.05 KB"),
        ("Restoring the database", "1.02 KB"),
    ]
    assert folder in dialog.uses.text() and "Undo" in dialog.uses.text()
    assert dialog.chosen() == () and not dialog.recycle_button.isEnabled(), "nothing is ticked"

    assert rows[1] is not None
    rows[1].setCheckState(0, Qt.CheckState.Checked)
    assert dialog.recycle_button.text() == "Move 1 copy (1,024 bytes) to the Recycle Bin"
    dialog.recycle_button.click()
    assert dialog.status.text() == "Not now." and gone == []
    reasons.append("")
    dialog.recycle_button.click()
    qtbot.waitUntil(lambda: dialog.copies.topLevelItemCount() == 1 and not dialog.busy)
    assert gone == [data / _RESTORE] and (data / _MOVE).exists()
    assert dialog.status.text() == "Moved 1 copy to the Recycle Bin."
    assert changed == [True] and copies_text(data) == "1 copy, 2.05 KB"


def test_a_copy_that_is_used_or_that_windows_keeps_stays(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = _data(tmp_path)
    sessions = create_session_factory(create_database(tmp_path / "library.sqlite3"))
    monkeypatch.setattr(
        module,
        "copy_uses",
        lambda _sessions, copies: {
            copy.path: CopyUse(needed=copy.path.name == _MOVE) for copy in copies
        },
    )

    def refuse(_path: Path) -> None:
        raise OSError("The Recycle Bin is too small.")

    dialog = DatabaseCopiesDialog(sessions, data, recycle=refuse)
    qtbot.addWidget(dialog)
    dialog.open_now()
    qtbot.waitUntil(lambda: dialog.copies.topLevelItemCount() == 2 and not dialog.busy)
    used, other = (dialog.copies.topLevelItem(number) for number in range(2))
    assert used is not None and other is not None
    assert used.isDisabled() and used.text(0).endswith("In use now")
    other.setCheckState(0, Qt.CheckState.Checked)
    dialog.recycle_button.click()
    qtbot.waitUntil(lambda: bool(dialog.status.text()) and not dialog.busy)
    assert "too small" in dialog.status.text() and len(list(data.iterdir())) == 2


def test_the_row_stands_below_the_size_of_the_database() -> None:
    placement = {placement.key: placement for placement in PLACEMENTS.values()}[
        "@databaseCopiesActions"
    ]
    assert (placement.group, placement.section) == ("safety", "database")
