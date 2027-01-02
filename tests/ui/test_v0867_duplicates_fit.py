"""A saved comparison leaves room to choose groups in the minimum desktop window."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QSize
from PySide6.QtWidgets import QApplication, QPushButton
from tests.ui.lazy_pages import build_page
from tests.ui.test_v08xl_duplicates_refresh import _settle
from tests.ui.test_v0864_duplicates_panes import SONGS, SavedComparison, _relaid, _two_copies

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import TEXT_SIZE_FACTORS, table_row_height


@pytest.mark.parametrize("theme", ["midnight", "light"])
@pytest.mark.parametrize("factor", [1.0, 1.25])
def test_small_window_shows_three_groups_after_the_preview(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    qapp: QApplication,
    theme: str,
    factor: float,
) -> None:
    # Scale every type style and the table rows together. The largest preset is 120%.
    monkeypatch.setitem(TEXT_SIZE_FACTORS, "medium", factor)
    register_bundled_fonts()
    sheet = qapp.styleSheet()
    apply_appearance(qapp, theme, "medium")
    service = SavedComparison([_two_copies(index, title) for index, title in enumerate(SONGS)])
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        user_settings=UserSettings(theme=theme, backup_directory=str(tmp_path / "recovery")),
    )
    qtbot.addWidget(window)
    try:
        build_page(window, Workspace.DUPLICATES)
        controller = window.duplicates_controller
        controller._hooks = dataclasses.replace(
            controller._hooks, service_factory=lambda: service, persistent_compare=True
        )
        window.resize(1080, 680)
        window.show()
        window.navigation.setCurrentRow(Workspace.DUPLICATES)
        workspace = window.duplicates_workspace
        _settle(
            qtbot,
            lambda: any(name == "preview" for name, _ in service.calls) and not controller.busy(),
        )
        _relaid(qtbot)
        view = workspace.group_list
        assert window.size() == QSize(1080, 680)
        assert view.model().rowCount() == len(SONGS)
        assert view.isVisible()
        assert view.verticalHeader().defaultSectionSize() == table_row_height()
        # 0.9.13: a small window's menu is narrow; the wide one leaves the least room.
        for form in ("fit_window", "wide"):
            window.main_menu.set_choice(form)
            _relaid(qtbot)
            viewport = view.viewport().visibleRegion().boundingRect()
            for row in range(3):
                cell = view.visualRect(view.model().index(row, 0))
                assert cell.isValid() and viewport.contains(cell), (
                    row,
                    cell,
                    viewport,
                    workspace.header_text.geometry(),
                    workspace.group_splitter.sizes(),
                )
        columns = workspace.findChild(QPushButton, "duplicateGroupColumns")
        assert columns is not None and columns.isVisible()
        assert columns.geometry().top() >= workspace.tabs.geometry().bottom()
        assert workspace.header_text.geometry().right() < columns.geometry().left()
        assert workspace.summary_label.height() >= workspace.summary_label.heightForWidth(
            workspace.summary_label.width()
        )
        comparison = workspace.comparison
        assert comparison.grid.left is None
        comparison.copy_table.selectRow(0)
        _relaid(qtbot)
        assert comparison.cards[0].isVisible()
        assert comparison.cards[0].width() <= comparison.cards_scroll.viewport().width()
        tag = comparison.cards[0].tag_label
        assert tag.isVisible()
        assert tag.height() >= tag.heightForWidth(tag.width()) > 0

        table = comparison.copy_table
        table.selectRow(1)
        _relaid(qtbot)
        plan = table.visualItemRect(table.item(0, 1))
        image = table.viewport().grab().toImage()
        x, y = plan.left(), plan.top() + 4
        assert image.pixelColor(x + 3, y) == image.pixelColor(x - 4, y)

        window.resize(1920, 1080)
        _relaid(qtbot)
        assert workspace.groups_panel.isAncestorOf(columns) and columns.isVisible()
        assert workspace.header_text.geometry().left() > workspace.tabs.geometry().right()
    finally:
        window.close()
        qapp.setStyleSheet(sheet)
