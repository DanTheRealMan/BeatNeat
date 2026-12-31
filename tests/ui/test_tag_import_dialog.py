"""The desktop maps columns and confirms the same import the automation clients use."""

from __future__ import annotations

from base64 import b64decode
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFileDialog, QWidget
from pytestqt.qtbot import QtBot

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.tag_import_dialog import TagImportDialog
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def test_preview_shows_exact_values_and_refusals_before_apply(qtbot: QtBot, tmp_path: Path) -> None:
    source = tmp_path / "example.csv"
    source.write_bytes(b"Track,Tag\n8,After\n9,Unmatched")
    track = tmp_path / "Music" / "Example.mp3"
    calls: list[tuple[str, dict[str, Any]]] = []
    confirmations: list[WriteConfirmationSpec] = []
    committed: list[tuple[Path, ...]] = []

    def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((operation, arguments))
        if operation == "library.tags.apply":
            return {"status": "written", "written": 1}
        return {
            "status": "ready",
            "write_count": 1,
            "confirmation_id": "preview-a",
            "items": [
                {
                    "line": 2,
                    "path": str(track),
                    "changes": [{"field": "title", "before": ["Before"], "after": ["After"]}],
                }
            ],
            "refusals": [],
            "csv_refusals": [{"line": 3, "reason": "No matching track."}],
            "csv_unchanged_lines": [],
        }

    def confirm(_widget: QWidget, spec: WriteConfirmationSpec) -> bool:
        confirmations.append(spec)
        return len(confirmations) == 2

    dialog = TagImportDialog(
        source,
        invoke=invoke,
        field_labels={"title": "Title"},
        max_rows=50,
        confirm=confirm,
    )
    qtbot.addWidget(dialog)
    dialog.changed.connect(committed.append)
    dialog.show()
    assert not dialog.preview_button.isEnabled()
    qtbot.mouseClick(dialog.read_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.identity_column.count() == 3)
    dialog.identity_kind.setCurrentIndex(dialog.identity_kind.findData("id"))
    dialog.identity_column.setCurrentIndex(dialog.identity_column.findData("Track"))
    dialog.field_column.setCurrentIndex(dialog.field_column.findData("Tag"))
    dialog.field_name.setCurrentIndex(dialog.field_name.findData("title"))
    qtbot.mouseClick(dialog.map_button, Qt.MouseButton.LeftButton)

    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: len(confirmations) == 1)
    assert [operation for operation, _ in calls] == ["library.tags.import.preview"]
    _, request = calls[0]
    assert b64decode(request["csv_base64"]) == source.read_bytes()
    assert request["identity_kind"] == "id"
    assert request["identity_column"] == "Track"
    assert request["field_columns"] == {"Tag": "title"}
    spec = confirmations[0]
    assert [(row.field, row.before, row.after) for row in spec.rows] == [
        ("Title", "Before", "After")
    ]
    assert spec.problems == ("Row 3. No matching track.",)
    assert "1 track" in spec.title
    assert committed == []

    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(committed))
    assert calls[-1] == ("library.tags.apply", {"confirmation_id": "preview-a"})
    assert committed == [(track,)]
    assert "Undo is in Activity." in dialog.status.text()


def test_remove_mapping_uses_the_original_csv_column(qtbot: QtBot, tmp_path: Path) -> None:
    source = tmp_path / "example.csv"
    source.write_bytes(b"Track,Tag,Other\n8,After,West")
    dialog = TagImportDialog(
        source,
        invoke=lambda *_: {},
        field_labels={"title": "Title", "artist": "Artist"},
        max_rows=50,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.read_button.click()
    qtbot.waitUntil(lambda: dialog.identity_column.count() == 4)
    dialog.identity_kind.setCurrentIndex(dialog.identity_kind.findData("id"))
    dialog.identity_column.setCurrentIndex(dialog.identity_column.findData("Track"))
    for column, field in (("Tag", "title"), ("Other", "artist")):
        dialog.field_column.setCurrentIndex(dialog.field_column.findData(column))
        dialog.field_name.setCurrentIndex(dialog.field_name.findData(field))
        dialog.map_button.click()
    assert dialog.mappings.rowCount() == 2
    dialog.mappings.item(0, 0).setText("Glimble")
    dialog.mappings.selectRow(0)
    dialog.remove_button.click()
    assert dialog.mappings.rowCount() == 1
    assert dialog._mapping == {"Other": "artist"}


def test_switching_encoding_clears_the_previous_column_choices(
    qtbot: QtBot, tmp_path: Path
) -> None:
    source = tmp_path / "example.csv"
    source.write_bytes(b"Path,Title\nexample,a")
    dialog = TagImportDialog(
        source, invoke=lambda *_: {}, field_labels={"title": "Title"}, max_rows=50
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.mouseClick(dialog.read_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.identity_column.count() == 3)
    dialog.encoding.setCurrentIndex(dialog.encoding.findData("cp1252"))

    assert dialog.identity_column.count() == 1
    assert not dialog.preview_button.isEnabled()


def test_library_more_menu_opens_the_csv_picker(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    opened: list[str] = []

    def choose(_parent: QWidget, title: str, _folder: str, _formats: str) -> tuple[str, str]:
        opened.append(title)
        return "", ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", choose)
    menu = window.library_workspace.selection_actions.more_menu
    menu.aboutToShow.emit()
    action = menu.findChild(QAction, "libraryImportTagsButtonMenuAction")
    assert action is not None
    assert action.isEnabled()
    action.trigger()
    assert opened == ["Import tags from CSV"]


def test_large_refusal_list_uses_the_shared_confirmation_scroll_area(
    qtbot: QtBot, tmp_path: Path
) -> None:
    captured: list[WriteConfirmationSpec] = []

    def cancel(_dialog: QWidget, spec: WriteConfirmationSpec) -> bool:
        captured.append(spec)
        return False

    dialog = TagImportDialog(
        tmp_path / "tags.csv",
        invoke=lambda *_: {},
        field_labels={"title": "Title"},
        max_rows=256,
        confirm=cancel,
    )
    qtbot.addWidget(dialog)
    dialog._review(
        {
            "status": "ready",
            "write_count": 1,
            "items": [
                {
                    "line": 2,
                    "path": str(tmp_path / "Example.mp3"),
                    "changes": [{"field": "title", "before": ["Before"], "after": ["After"]}],
                }
            ],
            "csv_refusals": [
                {"line": line, "reason": "No matching track."} for line in range(3, 258)
            ],
        }
    )
    assert captured[0].problems == ("255 rows were refused. Open More to read each reason.",)
    assert captured[0].extra_details.splitlines()[-1] == "Row 257. No matching track."
