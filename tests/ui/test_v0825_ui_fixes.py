"""0.8.25: small fixes from the coordinator's interactive test of 0.8.24 (4K at 150 %).

* Qt reads a single "&" in a button, group box, tab or form label as a mnemonic and hides it:
  "Environment & setup" showed as "Environment _setup", "Backups and recovery → …" chips and
  "Test & Discover" lost their "&".
* Paths too long to write's default choice says "· Recommended" like its neighbours.
* Settings search: every word must match; rows holding the whole phrase come first and are
  counted on their own ("too long" said "40 matches").
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QAbstractButton, QGroupBox, QLabel, QTabBar

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.help_panel import HelpLink
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.path_limit_settings import PathLimitSettingsGroup

_MNEMONIC = re.compile(r"(?<!&)&(?!&)")


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    session_factory: SessionFactory = create_session_factory(
        create_database(tmp_path / "inventory.sqlite3")
    )
    built = MainWindow(session_factory)
    qtbot.addWidget(built)
    built.resize(1440, 900)
    return built


def _dropped_ampersands(window: MainWindow) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for button in window.findChildren(QAbstractButton):
        if _MNEMONIC.search(button.text()):
            found.add((button.objectName(), button.text()))
    for group in window.findChildren(QGroupBox):
        if _MNEMONIC.search(group.title()):
            found.add((group.objectName(), group.title()))
    for bar in window.findChildren(QTabBar):
        for index in range(bar.count()):
            if _MNEMONIC.search(bar.tabText(index)):
                found.add((bar.objectName(), bar.tabText(index)))
    for label in window.findChildren(QLabel):
        if label.buddy() is not None and _MNEMONIC.search(label.text()):
            found.add((label.objectName(), label.text()))
    return found


def test_no_text_qt_reads_as_a_mnemonic_drops_an_ampersand(window: MainWindow) -> None:
    assert _dropped_ampersands(window) == set()
    environment = [
        label.text()
        for label in window.findChildren(QLabel)
        if label.buddy() is window.settings_controls.environment_card
    ]
    assert environment == ["Environment and setup"]
    assert window.settings_controls.plex_test_button.text() == "Test && Discover"
    assert window.review_page.open_apply_history_button.text() == "Activity && Undo"
    # Help's settings entries keep it too.
    link = HelpLink("Activity & Undo → Batch history", "helpSettingEntry", "")
    assert link.text() == "Activity && Undo → Batch history"


def test_a_mirrored_button_text_keeps_one_ampersand(window: MainWindow, qtbot: Any) -> None:
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.show()
    menu = window.findChild(QAbstractButton, "reviewGroupToolsButton").menu()  # type: ignore[union-attr]
    texts = {action.text() for action in menu.actions()}
    assert "Activity && Undo" in texts


@pytest.mark.usefixtures("qapp")
def test_the_recommended_choice_says_so() -> None:
    group = PathLimitSettingsGroup(UserSettings())
    assert group.over_long.itemText(0) == "Shorten the name to fit · Recommended"
    assert group.over_long.itemData(0) == "shorten"


def test_search_counts_and_ranks_rows_with_the_whole_phrase_first(window: MainWindow) -> None:
    workspace = window.settings_workspace
    workspace._update_search_results("too long")
    status = workspace.search_status.text()
    results = workspace.search_results
    assert results.count() >= 1
    assert "Paths too long to write" in results.item(0).text()
    assert "mention" in status


def test_search_names_the_switch_first_and_counts_other_mentions(window: MainWindow) -> None:
    workspace = window.settings_workspace
    workspace._update_search_results("full auto")
    results = workspace.search_results
    assert results.item(0).text().endswith("→  Full Auto Process")
    names = [
        results.item(i).text().split("→")[-1].strip().casefold() for i in range(results.count())
    ]
    named = sum("full auto" in name for name in names)
    assert 1 < named < len(names)
    assert workspace.search_status.text() == (
        f"{named} settings are called so, {len(names) - named} mention it"
    )
    workspace._update_search_results("full auto confirmation")
    assert results.item(0).text().endswith("→  Full Auto confirmation")
