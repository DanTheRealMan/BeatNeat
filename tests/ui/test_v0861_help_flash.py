"""0.8.61: Help's guide, and the Settings groups it opens, show no window of their own.

Small windows appeared and vanished when clicking sections of the guide in the
deployed 0.8.60. Each was a sub-group's one-line description in Settings ("The tools and
folders this computer has."), made visible before it had a parent. The guide's links to Settings
built the group on its first open, so every sub-group of the group flashed one window on
Windows: 249 across the thirteen groups. The labels are parented when made, and so are the four
other widgets the same pattern showed early (Home's figure bars, an Analytics tile's detail, a
message's detail and Approve Values' release-context box).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QPushButton,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from tests.ui.window_flashes import recording_window_shows

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.approve_values_dialog import ApproveValuesDialog
from beatneat.ui.charts import StatTile
from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS
from beatneat.ui.home_dashboard import FigureCard
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.settings_layout import GROUP_KEYS, SUBGROUPS
from beatneat.ui.settings_subgroups import SubgroupHeading
from beatneat.ui.toast import CompletionMessage, Toast
from beatneat.ui.tool_catalog import TOOL_ALIASES, TOOLS_BY_KEY
from beatneat.ui.tool_chips import CountChip, CountChips


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Iterator[MainWindow]:
    # As the desktop starts: the Settings groups are built when first opened.
    window = MainWindow(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3")),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    window.resize(1400, 900)
    yield window
    window.close()


def _sections(guide: Any) -> list[QTreeWidgetItem]:
    tree = guide.contents
    return [
        tree.topLevelItem(row).child(index)
        for row in range(tree.topLevelItemCount())
        for index in range(tree.topLevelItem(row).childCount())
    ]


def test_clicking_every_guide_section_shows_no_window_of_its_own(
    qtbot: Any, window: MainWindow
) -> None:
    window.show()
    qtbot.waitExposed(window)
    window.show_documentation("overview")
    guide = window.documentation_workspace
    qtbot.waitUntil(lambda: guide.is_built("overview"))
    tree = guide.contents
    opened: list[str] = []
    linked: list[str] = []
    with recording_window_shows(window) as recorder:
        for item in _sections(guide):
            address = item.data(0, Qt.ItemDataRole.UserRole)
            item.parent().setExpanded(True)
            tree.scrollToItem(item)
            QApplication.processEvents()
            rect = tree.visualItemRect(item)
            qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
            QApplication.processEvents()
            opened.append(address)
            # The section's own link to Settings opens a group, built on its first open.
            link = guide._section_widgets[address].findChild(
                QPushButton, "documentationWorkspaceLink"
            )
            section = next(s for s in DOCUMENTATION_SECTIONS if s.section_id == address)
            if link is not None and section.action_settings_tab is not None:
                link.click()
                QApplication.processEvents()
                assert window.workspace_stack.currentIndex() == Workspace.SETTINGS
                linked.append(address)
                window.show_documentation(address)
                QApplication.processEvents()
    assert recorder.shown == []
    assert sorted(opened) == sorted(section.section_id for section in DOCUMENTATION_SECTIONS)
    assert sorted(linked) == sorted(
        section.section_id for section in DOCUMENTATION_SECTIONS if section.action_settings_tab
    )


def test_opening_every_settings_group_shows_no_window_of_its_own(
    qtbot: Any, window: MainWindow
) -> None:
    window.show()
    qtbot.waitExposed(window)
    window.navigation_controller.go_to_workspace(Workspace.SETTINGS)
    settings = window.settings_workspace
    with recording_window_shows(window) as recorder:
        for key in GROUP_KEYS:
            settings.open_group(key)
            QApplication.processEvents()
    assert recorder.shown == []
    assert all(group.attached for group in settings._groups)  # each group was built


def test_the_start_the_loading_ahead_and_every_tool_show_no_window_of_their_own(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.12: the chips of the Sound workshop did while it was loaded ahead. Each flashed on the
    screen and took the keyboard focus from the list that the person was working in."""

    monkeypatch.setattr(QDialog, "exec", lambda box: pytest.fail(f"A window: {box.windowTitle()}"))
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with recording_window_shows() as recorder:
        window = MainWindow(factory, defer_startup_work=True)
        qtbot.addWidget(window)
        window.resize(1400, 900)
        assert recorder.shown == []
        window.show()
        qtbot.waitExposed(window)
        window.activateWindow()
        window.lazy_pages.load_ahead()
        qtbot.waitUntil(lambda: window.lazy_pages._sound_ready, timeout=60_000)
        assert recorder.shown == ["MainWindow"]
        assert window.isActiveWindow()
        window.navigation_controller.go_to_workspace(Workspace.TOOLS)
        flashed: dict[str, list[str]] = {}
        for key in (*TOOLS_BY_KEY, *TOOL_ALIASES):
            window.tools_workspace.open_tool(key)
            QApplication.processEvents()
            if own := recorder.shown[1:]:
                flashed[key] = own
                del recorder.shown[1:]
        assert flashed == {}
        window.close()


def test_a_part_without_a_page_waits_for_it(qtbot: Any) -> None:
    page = QWidget()
    qtbot.addWidget(page)
    layout = QVBoxLayout(page)
    empty, chips = CountChips(), CountChips([CountChip("all", "All")])
    with recording_window_shows(page) as recorder:
        empty.set_chips([CountChip("all", "All")])  # hidden while it had nothing to show
        layout.addWidget(empty)
        layout.addWidget(chips)
        page.show()
        QApplication.processEvents()
        assert empty.isVisible() and chips.isVisible()
        chips.set_chips([])
        assert not chips.isVisible()
        chips.set_chips([CountChip("all", "All")])
        assert chips.isVisible()
    assert recorder.shown == []


def test_widgets_shown_from_the_start_have_their_parent_first(qtbot: Any) -> None:
    """Each made a widget visible before it was placed: a window of its own for a moment."""

    subgroup = next(sub for subs in SUBGROUPS.values() for sub in subs if sub.line)
    with recording_window_shows() as recorder:
        widgets = (
            SubgroupHeading(subgroup, first=True),
            FigureCard("tracks", "Tracks", has_share=True),
            StatTile("Tracks", "12", "3 new this week"),
            Toast(CompletionMessage("Scan finished", "12 tracks read.")),
            ApproveValuesDialog(
                {}, filename="track.mp3", release_candidate=("candidate", "An album (2001)")
            ),
        )
        for widget in widgets:
            qtbot.addWidget(widget)
        QApplication.processEvents()
    assert recorder.shown == []
    heading, card, tile, toast, dialog = widgets
    assert isinstance(heading, SubgroupHeading) and heading.line.parentWidget() is heading
    assert isinstance(card, FigureCard) and card.bar.parentWidget() is card
    assert isinstance(tile, StatTile) and tile.detail.parentWidget() is tile
    assert isinstance(toast, Toast) and toast.detail_label.parentWidget() is toast
    assert isinstance(dialog, ApproveValuesDialog)
    assert dialog.keep_release_context_checkbox.parentWidget() is not None
