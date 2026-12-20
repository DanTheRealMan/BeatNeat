"""The import dialog ends every import with its summary and saves it as a report or a log."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QWidget
from pytestqt.qtbot import QtBot

from beatneat.application.tag_import_summary import ImportProblem, build_summary
from beatneat.ui.tag_import_dialog import TagImportDialog
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def _summary(status: str) -> dict[str, Any]:
    return build_summary(
        rows=4,
        ready=[2],
        unchanged=[3],
        problems=[
            ImportProblem(4, "Track", "unmatched", "skipped", "No available track matches."),
            ImportProblem(5, "Tag", "invalid_value", "refused", "Too long for this tag."),
        ],
        status=status,  # type: ignore[arg-type]
    )


def _dialog(qtbot: QtBot, tmp_path: Path, invoke) -> TagImportDialog:
    source = tmp_path / "edits.csv"
    source.write_bytes(b"Track,Tag\n8,After\n9,Same\n10,Unmatched\n11,Long\n")
    dialog = TagImportDialog(
        source,
        invoke=invoke,
        field_labels={"title": "Title"},
        max_rows=50,
        confirm=lambda _widget, _spec: True,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.mouseClick(dialog.read_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.identity_column.count() == 3)
    dialog.identity_kind.setCurrentIndex(dialog.identity_kind.findData("id"))
    dialog.identity_column.setCurrentIndex(dialog.identity_column.findData("Track"))
    dialog.field_column.setCurrentIndex(dialog.field_column.findData("Tag"))
    dialog.field_name.setCurrentIndex(dialog.field_name.findData("title"))
    qtbot.mouseClick(dialog.map_button, Qt.MouseButton.LeftButton)
    return dialog


def test_the_end_of_an_import_shows_and_saves_its_summary(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = tmp_path / "Music" / "Example.mp3"

    def invoke(operation: str, _arguments: dict[str, Any]) -> dict[str, Any]:
        if operation == "library.tags.apply":
            return {"status": "written", "written": 1, "import_summary": _summary("imported")}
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
            "csv_refusals": [{"line": 4, "reason": "No available track matches."}],
            "csv_unchanged_lines": [3],
            "import_summary": _summary("ready"),
        }

    dialog = _dialog(qtbot, tmp_path, invoke)
    committed: list[object] = []
    dialog.changed.connect(committed.append)
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(committed))
    assert dialog.summary_box.isVisible()
    assert dialog.summary_counts.text().startswith(
        "4 rows: 1 imported, 1 unchanged, 1 skipped, 1 refused."
    )
    cells = [
        [dialog.summary_rows.item(row, column).text() for column in range(5)]
        for row in range(dialog.summary_rows.rowCount())
    ]
    assert cells == [
        ["4", "Track", "Unmatched", "Skipped", "No available track matches."],
        ["5", "Tag", "Invalid value", "Refused", "Too long for this tag."],
    ]

    target = tmp_path / "saved summary"
    asked: list[str] = []

    def choose(_parent: QWidget, title: str, suggested: str, formats: str) -> tuple[str, str]:
        asked.append(suggested)
        assert title == "Save import summary"
        assert formats == "CSV report (*.csv);;Text log (*.txt)"
        return str(target), "CSV report (*.csv)"

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    qtbot.mouseClick(dialog.save_summary_button, Qt.MouseButton.LeftButton)
    assert asked == [str(tmp_path / "edits import summary.csv")]
    saved = target.with_suffix(".csv")
    with saved.open(encoding="utf-8-sig", newline="") as handle:
        lines = list(csv.reader(handle))
    assert lines[0] == ["Spreadsheet", "edits.csv"]
    assert lines[-1][:3] == ["5", "Tag", "Invalid value"]
    assert "Saved the import summary" in dialog.status.text()


def test_a_closed_confirmation_and_a_failed_write_still_end_with_a_summary(
    qtbot: QtBot, tmp_path: Path
) -> None:
    def invoke(operation: str, _arguments: dict[str, Any]) -> dict[str, Any]:
        if operation == "library.tags.apply":
            raise ValueError("The file changed while preparing or confirming its edit.")
        return {
            "status": "ready",
            "write_count": 1,
            "confirmation_id": "preview-b",
            "items": [
                {
                    "line": 2,
                    "path": str(tmp_path / "Example.mp3"),
                    "changes": [{"field": "title", "before": ["Before"], "after": ["After"]}],
                }
            ],
            "refusals": [],
            "csv_refusals": [],
            "csv_unchanged_lines": [3],
            "import_summary": _summary("ready"),
        }

    dialog = _dialog(qtbot, tmp_path, invoke)
    closed: list[WriteConfirmationSpec] = []
    dialog._confirm = lambda _widget, spec: bool(closed.append(spec))
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(closed))
    assert "confirmation was closed" in dialog.summary_counts.text()
    assert dialog.summary_counts.text().startswith("4 rows: 1 ready")

    dialog._confirm = lambda _widget, _spec: True
    qtbot.mouseClick(dialog.preview_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.summary_counts.text().startswith("4 rows: 0 imported"))
    assert "2 refused" in dialog.summary_counts.text()
    reasons = [
        dialog.summary_rows.item(row, 4).text() for row in range(dialog.summary_rows.rowCount())
    ]
    assert "The file changed while preparing or confirming its edit." in reasons
