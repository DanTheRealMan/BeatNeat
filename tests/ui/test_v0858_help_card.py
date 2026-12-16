"""0.8.58: the Help panel always offers the full guide.

Every view of the panel (a topic, a setting's explanation, the settings that govern a topic, the
state badges and the search) keeps "Open the full guide" in view under the page, outside its
scroll area. It opens the full guide (the Documentation workspace) at the matching place: the
topic's section, the setting's own entry, the highlighted search result, else the guide's start.
Tab reaches it after the page's own controls, and Ctrl+F1 does the same from anywhere in the
window (with Help closed: at what F1 would open).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.documentation_model import setting_anchor
from beatneat.ui.help_panel import HelpPanel, KeyHint, full_guide_target
from beatneat.ui.help_topics import (
    EVERYWHERE_KEYS,
    FULL_GUIDE_KEY,
    STATE_BADGES_TOPIC_ID,
    help_topic,
    search_help,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

PLEX_SYNC = SETTINGS_BY_FIELD["plex_sync_mode"]
PLEX_SYNC_ANCHOR = setting_anchor(PLEX_SYNC.group, PLEX_SYNC.field)


@pytest.fixture
def panel(qtbot: Any) -> HelpPanel:
    panel = HelpPanel()
    qtbot.addWidget(panel)
    # A short window (1366 x 768 leaves Help about 660 pixels): long pages scroll.
    panel.resize(panel.width(), 560)
    panel.open_panel(focus=False)
    qtbot.waitExposed(panel)
    return panel


def _searched(qtbot: Any, panel: HelpPanel, text: str) -> None:
    # 0.8.59: the search runs off the GUI thread.
    panel.search_box.setText(text)
    qtbot.waitUntil(lambda: panel.search_settled, timeout=10_000)


def _opened(panel: HelpPanel) -> list[str]:
    opened: list[str] = []
    panel.full_guide_requested.connect(opened.append)
    return opened


def _in_view(panel: HelpPanel) -> bool:
    QApplication.processEvents()
    button = panel.full_guide_button
    rect = QRect(button.mapTo(panel, QPoint(0, 0)), button.size())
    return (
        button.isVisible()
        and button.isEnabled()
        and panel.rect().contains(rect)
        and not panel.page_scroll.isAncestorOf(button)
    )


def test_every_view_keeps_the_full_guide_in_view(qtbot: Any, panel: HelpPanel) -> None:
    opened = _opened(panel)
    # (how the view opens, where the full guide opens)
    views = (
        (lambda: panel.show_topic("review"), "review"),
        (lambda: panel.show_setting((PLEX_SYNC,)), PLEX_SYNC_ANCHOR),
        (lambda: panel.show_settings_list("review"), "review"),
        (lambda: panel.show_topic(STATE_BADGES_TOPIC_ID), "overview"),
        (lambda: panel.show_topic("help"), "overview"),
        (lambda: panel.show_topic("tool-artist-names"), "tool-artist-names"),
    )
    for show, target in views:
        show()
        assert _in_view(panel), panel.page_title
        assert panel.full_guide_button.text() == "Open the full guide"
        assert panel.full_guide_target == target, panel.page_title
        panel.full_guide_button.click()
        assert opened[-1] == target
    # Long pages scroll; the button stays put below them.
    panel.show_topic("review")
    panel.ensure_built()
    qtbot.waitUntil(lambda: panel.page_scroll.verticalScrollBar().maximum() > 0)
    panel.page_scroll.verticalScrollBar().setValue(0)
    assert _in_view(panel)
    # No link inside the page repeats it.
    names = {button.objectName() for button in panel.content.findChildren(QPushButton)}
    assert not names & {"helpFullGuideLink", "helpSettingFullGuideLink"}


def test_the_search_keeps_it_and_follows_the_highlighted_result(
    qtbot: Any, panel: HelpPanel
) -> None:
    opened = _opened(panel)
    panel.show_topic("library")

    _searched(qtbot, panel, "undo")

    assert panel.search_results.isVisible() and _in_view(panel)
    assert panel.full_guide_target == help_topic("apply").section_id
    assert "Apply" in panel.full_guide_button.toolTip()

    _searched(qtbot, panel, "moderate evidence")
    row = panel.search_result_titles.index("Moderate evidence")
    panel.set_current_result(row)

    setting = next(
        result.setting
        for result in search_help("moderate evidence")
        if result.title == "Setting: Moderate evidence"
    )
    assert setting is not None
    assert panel.full_guide_target == setting_anchor(setting.group, setting.field)
    assert "Moderate evidence's entry in Settings in detail" in panel.full_guide_button.toolTip()
    panel.full_guide_button.click()
    assert opened[-1] == panel.full_guide_target

    # No result: the page underneath (Library) is where it opens.
    _searched(qtbot, panel, "zzzz no such words")
    assert _in_view(panel)
    assert panel.full_guide_target == "library"
    panel.search_box.clear()
    assert panel.full_guide_target == "library"
    assert panel.full_guide_button.toolTip() == "Open the full guide at Library (Ctrl+F1)."


def test_the_tooltip_names_the_place_and_the_key(panel: HelpPanel) -> None:
    panel.show_setting((PLEX_SYNC,))

    tip = panel.full_guide_button.toolTip()
    assert (
        tip == f"Open the full guide at {PLEX_SYNC.topic}'s entry in Settings in detail (Ctrl+F1)."
    )
    assert panel.full_guide_button.accessibleDescription() == tip
    # The key cap beside it: Ctrl+F1, outside the page.
    hints = [hint for hint in panel.findChildren(KeyHint) if hint.spec == FULL_GUIDE_KEY]
    assert len(hints) == 1 and not panel.page_scroll.isAncestorOf(hints[0])
    assert [cap.text() for cap in hints[0].caps] == ["Ctrl", "F1"]


def test_tab_reaches_it_after_the_page(panel: HelpPanel) -> None:
    for show in (
        lambda: panel.show_topic("review"),
        lambda: panel.show_setting((PLEX_SYNC,)),
        lambda: panel.show_settings_list("review"),
    ):
        show()
        panel.ensure_built()
        focusable = [
            widget
            for widget in panel.content.findChildren(QWidget)
            if widget.focusPolicy() & Qt.FocusPolicy.TabFocus
        ]
        assert focusable[-1].nextInFocusChain() is panel.full_guide_button, panel.page_title
        assert panel.full_guide_button.focusPolicy() & Qt.FocusPolicy.TabFocus


def test_targets_for_topics_and_settings() -> None:
    assert full_guide_target("review") == "review"
    assert full_guide_target("no such topic") == "overview"
    assert full_guide_target(STATE_BADGES_TOPIC_ID) == "overview"
    assert full_guide_target("review", (PLEX_SYNC,)) == PLEX_SYNC_ANCHOR


def test_ctrl_f1_opens_the_full_guide_from_the_window(qtbot: Any, tmp_path: Path) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    qtbot.waitExposed(window)
    docs = window.documentation_workspace

    def current_section() -> str:
        item = docs.contents.currentItem()
        return str(item.data(0, Qt.ItemDataRole.UserRole)) if item is not None else ""

    shortcut = next(
        shortcut
        for shortcut in window.findChildren(QShortcut)
        if shortcut.objectName() == "helpShortcutFullGuide"
    )
    assert shortcut.key().toString() == FULL_GUIDE_KEY.text == "Ctrl+F1"
    assert shortcut.context() == Qt.ShortcutContext.WindowShortcut
    assert FULL_GUIDE_KEY in EVERYWHERE_KEYS
    assert "Ctrl+F1" in help_topic("help").intro

    # Help closed: what F1 would open (Review's topic), pressed on the Review table.
    window.navigation.setCurrentRow(Workspace.REVIEW)
    table = window.review_page.review_table
    table.setFocus(Qt.FocusReason.OtherFocusReason)
    QApplication.processEvents()
    qtbot.keyClick(table, Qt.Key.Key_F1, Qt.KeyboardModifier.ControlModifier)
    QApplication.processEvents()

    assert window.current_workspace() == Workspace.DOCUMENTATION
    assert current_section() == "review"
    assert window.help_panel.isHidden()

    # Inside the full guide with Help closed, it stays where the reader is.
    docs.open_section("library")
    shortcut.activated.emit()
    assert current_section() == "library"

    # Help open on a setting's explanation: the setting's own entry.
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.help_panel.show_setting((PLEX_SYNC,))
    window.help_panel.open_panel(focus=False)
    shortcut.activated.emit()

    assert window.current_workspace() == Workspace.DOCUMENTATION
    assert current_section() == f"settings-details/{PLEX_SYNC.group}"

    # Help closed, a Settings control focused: that setting's own entry.
    window.help_panel.close_panel()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    control = window.findChild(QWidget, "plexSyncModeComboBox")
    assert control is not None
    window.settings_workspace.reveal(control)
    control.setFocus(Qt.FocusReason.OtherFocusReason)
    QApplication.processEvents()
    shortcut.activated.emit()

    assert window.current_workspace() == Workspace.DOCUMENTATION
    assert current_section() == f"settings-details/{PLEX_SYNC.group}"
