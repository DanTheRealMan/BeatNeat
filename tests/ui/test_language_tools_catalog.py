"""The tool catalog keeps its keys and searchable English while displaying the viewer's words."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel

from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import TOOL_GROUPS, TOOLS_BY_KEY
from beatneat.ui.tools_list import ToolListRow


@pytest.mark.parametrize("language", ["en", "de", "fr", "es", "pseudo"])
def test_all_tool_rows_are_searchable_and_spoken(qtbot: Any, language: str) -> None:
    with using_catalog(load_catalog(language)):
        for group in TOOL_GROUPS:
            for tool in group.tools:
                clicked = []
                row = ToolListRow(tool, clicked.append)
                qtbot.addWidget(row)
                name = row.findChild(QLabel, "toolRowName").text()
                detail = row.findChild(QLabel, "toolRowWhat").text()
                assert name and name in row.accessibleName()
                assert name in row.open_button.accessibleName()
                assert detail and detail == row.accessibleDescription()
                assert (detail == tool.what) is (language == "en"), tool.key
                assert row.chips and all(chip.text() in row.accessibleName() for chip in row.chips)
                row.open_button.click()
                assert clicked == [tool.key]


@pytest.mark.parametrize(
    ("language", "name"),
    [("de", "Interpretennamen"), ("fr", "Noms des artistes"), ("es", "Nombres de artistas")],
)
def test_tools_hub_keeps_index_and_actions(
    qtbot: Any, tmp_path: Path, language: str, name: str
) -> None:
    with using_catalog(load_catalog(language)):
        window = MainWindow(create_session_factory(create_database(tmp_path / "tools.db")))
        qtbot.addWidget(window)
        try:
            window.navigation.setCurrentRow(Workspace.TOOLS)
            tools = window.tools_workspace
            row = tools.rows["artist_names"]
            assert name in row.accessibleName()
            results = tools.list_page.results
            for query in (name, "Artist names"):
                tools._finder.setText(query)
                assert results.isVisibleTo(tools)
                assert results.matches[0].key == "artist_names"
                assert results.rows[0].accessibleName() == name
            assert TOOLS_BY_KEY["artist_names"].name == "Artist names"
            tools._finder.setText("xxxxxxxxxx-0")
            assert results.no_match.isVisibleTo(tools)
            assert "xxxxxxxxxx-0" in results.no_match.text()
            tools._finder.clear()
            for count in (0, 1, 4):
                tools.show_duplicate_checkup_counts(count, 0)
                duplicates = tools.list_page.duplicates_row
                assert duplicates is not None
                assert (duplicates.badge is not None) is bool(count)
                if duplicates.badge is not None:
                    label = duplicates.badge.text()
                    assert str(count) in label and label in duplicates.accessibleName()
        finally:
            window.close()
