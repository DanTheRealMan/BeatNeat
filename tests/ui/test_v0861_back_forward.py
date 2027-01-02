"""0.8.61: Back and Forward at the top of every screen.

Two tool buttons at the left of the top bar, with the platform's arrows, greyed until there has
been a navigation; one history of the places visited, like a browser's (``ui/navigation_history``,
``ui/navigation_places``): Back and Forward restore the workspace and the place in it (a Settings
group, a part of the guide, a tool page, Library's filters and Albums view, Review's list and
state, Activity's and Analytics' tabs), a visit after Back drops the forward entries, and a
restore never runs a job, writes or opens a dialog.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QLabel,
    QSpinBox,
    QToolButton,
    QWidget,
)
from tests.ui.lazy_pages import build_page, open_workspace

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.domain.analytics import AnalyticsFacet, AnalyticsFilters, AnalyticsSlice
from beatneat.ui.documentation_workspace import section_title
from beatneat.ui.history_buttons import BUTTON_SIZE, shortcut_text
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_history import BACK_SHORTCUT, FORWARD_SHORTCUT
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme
from beatneat.ui.tool_catalog import TOOL_ALIASES, ToolAlias


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def window(qtbot: Any, session_factory: SessionFactory) -> Iterator[MainWindow]:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1366, 860)
    window.show()
    qtbot.waitExposed(window)
    yield window
    window.close()


def _settle() -> None:
    """Let the window record the place shown (it does so on the next turn)."""

    QApplication.processEvents()
    QApplication.processEvents()


def _go(window: MainWindow, workspace: Workspace) -> None:
    window.navigation.setCurrentRow(int(workspace))
    _settle()


def _labels(window: MainWindow) -> list[str]:
    return [place.label for place in window.navigation_controller.history.entries]


def _back(window: MainWindow) -> None:
    window.top_bar.back_button.click()
    _settle()


def _forward(window: MainWindow) -> None:
    window.top_bar.forward_button.click()
    _settle()


def _open_dialogs() -> list[QDialog]:
    return [
        widget
        for widget in QApplication.topLevelWidgets()
        if isinstance(widget, QDialog) and widget.isVisible()
    ]


# -- the buttons ------------------------------------------------------------------------------


def test_the_buttons_sit_first_in_the_top_bar_and_are_greyed_at_start(
    window: MainWindow,
) -> None:
    back = window.findChild(QToolButton, "workspaceBackButton")
    forward = window.findChild(QToolButton, "workspaceForwardButton")
    assert back is window.top_bar.back_button and forward is window.top_bar.forward_button
    # Before the app's name, Back first.
    wordmark = window.findChild(QLabel, "topBarWordmark")
    assert back.geometry().right() < forward.geometry().left()
    assert forward.geometry().right() < wordmark.geometry().left()
    for button, name in ((back, "Back"), (forward, "Forward")):
        assert isinstance(button, QToolButton)
        assert not button.isEnabled()
        assert button.accessibleName() == name
        assert button.width() >= 24 and button.height() >= 24
        assert button.size().width() == BUTTON_SIZE
        # The platform's arrow, drawn for the theme; the window's icon decoration leaves it.
        assert not button.icon().isNull()
        assert button.property("actionIcon") == "none"
        assert button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
    assert back.accessibleDescription() == "Nothing to go back to yet"
    assert forward.accessibleDescription() == "Nothing to go forward to"
    assert shortcut_text(BACK_SHORTCUT) in back.toolTip()
    assert shortcut_text(FORWARD_SHORTCUT) in forward.toolTip()
    assert _labels(window) == ["Home"]


def test_the_arrows_take_each_themes_colours(window: MainWindow) -> None:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    button = window.top_bar.back_button
    for theme in ("midnight", "light"):
        application.setStyleSheet(stylesheet_for_theme(theme))  # conftest puts it back
        QApplication.processEvents()
        button._retint()
        assert button._ink is not None
        ink, muted = button._ink
        assert ink.casefold().endswith(THEME_TOKENS[theme]["text"].removeprefix("#").casefold())
        assert muted.casefold().endswith(THEME_TOKENS[theme]["muted"].removeprefix("#").casefold())


# -- the history ------------------------------------------------------------------------------


def test_back_and_forward_walk_the_workspaces_and_name_where_they_go(
    window: MainWindow,
) -> None:
    bar = window.top_bar
    _go(window, Workspace.LIBRARY)
    assert bar.back_button.isEnabled() and not bar.forward_button.isEnabled()
    assert bar.back_button.toolTip().startswith("Back to Home")
    _go(window, Workspace.REVIEW)
    assert _labels(window) == ["Home", "Library", "Review"]
    assert bar.back_button.accessibleDescription() == "Back to Library"

    _back(window)
    assert window.current_workspace() == Workspace.LIBRARY
    assert bar.back_button.isEnabled() and bar.forward_button.isEnabled()
    assert bar.forward_button.toolTip().startswith("Forward to Review")
    assert bar.forward_button.accessibleDescription() == "Forward to Review"
    _back(window)
    assert window.current_workspace() == Workspace.HOME
    assert window.navigation.currentRow() == Workspace.HOME
    assert not bar.back_button.isEnabled() and bar.forward_button.isEnabled()

    _forward(window)
    _forward(window)
    assert window.current_workspace() == Workspace.REVIEW
    assert not bar.forward_button.isEnabled()
    # Forward with nothing ahead does nothing (it no longer walks the rail).
    window.navigation_controller.navigate_workspace_forward()
    _settle()
    assert window.current_workspace() == Workspace.REVIEW
    assert _labels(window) == ["Home", "Library", "Review"]


def test_a_visit_after_back_drops_the_forward_places(window: MainWindow) -> None:
    for workspace in (Workspace.LIBRARY, Workspace.REVIEW, Workspace.ANALYTICS):
        _go(window, workspace)
    _back(window)
    _back(window)
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.top_bar.forward_button.isEnabled()

    _go(window, Workspace.ACTIVITY)
    assert _labels(window) == ["Home", "Library", "Activity"]
    assert not window.top_bar.forward_button.isEnabled()
    _back(window)
    assert window.current_workspace() == Workspace.LIBRARY


def test_quick_visits_in_one_turn_are_each_recorded(window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.navigation_controller.navigate_workspace_back()
    _settle()
    assert window.current_workspace() == Workspace.LIBRARY
    assert _labels(window) == ["Home", "Library", "Review"]


# -- what a return restores -------------------------------------------------------------------


def test_back_returns_to_each_settings_group(window: MainWindow) -> None:
    settings = window.settings_workspace
    _go(window, Workspace.SETTINGS)
    first = settings.current_group()
    settings.open_group("covers")
    _settle()
    settings.open_group("plex")
    _settle()
    _go(window, Workspace.LIBRARY)
    assert _labels(window)[-2:] == ["Settings > Plex and media servers", "Library"]

    _back(window)
    assert window.current_workspace() == Workspace.SETTINGS
    assert settings.current_group() == "plex"
    _back(window)
    assert settings.current_group() == "covers"
    _back(window)
    assert settings.current_group() == first
    _back(window)
    assert window.current_workspace() == Workspace.HOME
    _forward(window)
    assert settings.current_group() == first


def test_workspaces_only_keeps_one_entry_per_workspace_visit(window: MainWindow) -> None:
    settings = window.settings_workspace
    # Settings > Appearance > Back and Forward go through: Workspaces only.
    choice = settings.open_field("navigation_history_scope")
    assert isinstance(choice, QComboBox)
    assert choice.currentData() == "places"  # the default
    assert [choice.itemData(index) for index in range(choice.count())] == [
        "places",
        "workspaces",
    ]
    choice.setCurrentIndex(choice.findData("workspaces"))
    window.settings_form.save_settings()
    assert window._user_settings.navigation_history_scope == "workspaces"
    _settle()
    _go(window, Workspace.SETTINGS)
    settings.open_group("covers")
    _settle()
    settings.open_group("plex")
    _settle()
    _go(window, Workspace.LIBRARY)
    assert _labels(window) == ["Home", "Settings > Plex and media servers", "Library"]
    _back(window)
    # The visit keeps the last group shown.
    assert settings.current_group() == "plex"
    _back(window)
    assert window.current_workspace() == Workspace.HOME


def test_back_returns_to_each_part_of_the_guide(window: MainWindow) -> None:
    guide = window.documentation_workspace
    window.show_documentation("fingerprinting")
    _settle()
    guide.open_section("plex")  # a link or the contents
    _settle()
    _go(window, Workspace.HOME)
    assert _labels(window)[-3:] == [
        f"Documentation > {section_title('fingerprinting')}",
        f"Documentation > {section_title('plex')}",
        "Home",
    ]

    _back(window)
    assert window.current_workspace() == Workspace.DOCUMENTATION
    # 0.8.61 (recovery-resolve): Documentation has its own row, directly below Settings.
    assert window.navigation.currentRow() == Workspace.DOCUMENTATION
    assert guide.current_section == "plex"
    _back(window)
    assert guide.current_section == "fingerprinting"
    _back(window)
    assert window.current_workspace() == Workspace.HOME


def test_back_returns_to_a_tool_page_without_running_it_again(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    build_page(window, Workspace.TOOLS)
    tools = window.tools_workspace
    run_page = tools.run_page
    audits: list[str] = []
    monkeypatch.setattr(run_page, "audit", lambda: audits.append("audit"))
    dialogs: list[str] = []
    monkeypatch.setattr(
        tools,
        "_callbacks",
        dataclasses.replace(tools._callbacks, open_dialog=dialogs.append),
    )
    # From Home, as Home's and Library's tool links open a tool: its page, its audit started.
    window.tools_wiring.open_tool("artist_names")
    tools.open_tool("artist_names", audit_on_open=True)
    _settle()
    assert audits == ["audit"]
    assert _labels(window) == ["Home", "Tools > Artist names"]
    _go(window, Workspace.HOME)
    shown = _open_dialogs()

    _back(window)
    assert window.current_workspace() == Workspace.TOOLS
    assert tools.pages.currentWidget() is run_page
    assert run_page.adapter is not None and run_page.adapter.key == "artist_names"
    _forward(window)
    _back(window)
    assert audits == ["audit"]  # never again
    assert dialogs == []
    assert _open_dialogs() == shown

    # A page that cannot be shown again leaves the tool list; a tool with its own window never
    # opens it from Back or Forward.
    tools.restore_place("tool:plex_sync")
    tools.restore_place("page:999")
    assert tools.pages.currentIndex() == 0
    assert dialogs == []


def test_a_place_with_the_key_of_a_merged_tool_shows_the_tool_it_is_part_of(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.9: a place that was saved before two tools became one still opens."""

    monkeypatch.setitem(TOOL_ALIASES, "old_names", ToolAlias("artist_names"))
    monkeypatch.setitem(TOOL_ALIASES, "old_window", ToolAlias("plex_sync"))
    build_page(window, Workspace.TOOLS)
    tools = window.tools_workspace
    dialogs: list[str] = []
    monkeypatch.setattr(
        tools,
        "_callbacks",
        dataclasses.replace(tools._callbacks, open_dialog=dialogs.append),
    )
    tools.restore_place("tool:old_names")
    assert tools.run_page.adapter is not None and tools.run_page.adapter.key == "artist_names"
    assert tools.pages.currentWidget() is tools.run_page
    tools.restore_place("tool:old_window")
    assert tools.pages.currentIndex() == 0 and dialogs == []


def test_back_restores_librarys_filters_and_an_analytics_drill_down(
    window: MainWindow,
) -> None:
    library = window.library_page
    _go(window, Workspace.LIBRARY)
    library.inventory_search_box.setText("rock")
    library.apply_inventory_filters()
    _settle()
    _go(window, Workspace.ANALYTICS)
    # An Analytics bar's drill-down: Library lists exactly its tracks.
    drill = AnalyticsSlice(AnalyticsFilters(), AnalyticsFacet("format", "flac"), label="FLAC")
    library.show_library_slice(drill)
    _settle()
    assert library.inventory_search_box.text() == ""
    assert _labels(window) == ["Home", "Library", "Analytics > Overview", "Library"]

    _back(window)
    assert window.current_workspace() == Workspace.ANALYTICS
    _back(window)
    assert window.current_workspace() == Workspace.LIBRARY
    assert library.inventory_search_box.text() == "rock"
    assert library._library_analytics_slice is None
    assert window.inventory_model.inventory_filter.text == "rock"
    _forward(window)
    _forward(window)
    assert library._library_analytics_slice == drill
    assert library.inventory_search_box.text() == ""
    assert window.inventory_model.inventory_filter.analytics == drill


def test_back_returns_to_the_albums_view_opened_from_home(window: MainWindow) -> None:
    window.open_albums("needs_attention")
    _settle()
    assert window.library_workspace.library_view == "albums"
    assert _labels(window) == ["Home", "Library > Albums"]
    window.library_workspace.show_library_view("tracks")
    _settle()
    assert _labels(window) == ["Home", "Library > Albums", "Library"]
    _back(window)
    assert window.library_workspace.library_view == "albums"
    _back(window)
    assert window.current_workspace() == Workspace.HOME
    _forward(window)
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.library_workspace.library_view == "albums"


def test_back_returns_to_reviews_list_and_state(window: MainWindow) -> None:
    review = window.review_page
    controller = window.review_queue_controller
    _go(window, Workspace.REVIEW)
    controller.set_review_state_filter("approved")
    _settle()
    _go(window, Workspace.HOME)
    _go(window, Workspace.REVIEW)
    controller.set_review_state_filter("skipped")
    review.review_queue_tabs.setCurrentWidget(review.intake_inbox)
    _settle()
    _go(window, Workspace.LIBRARY)
    assert _labels(window)[-1] == "Library"
    assert _labels(window)[-2].startswith("Review > ")

    _back(window)
    assert review.review_queue_tabs.currentWidget() is review.intake_inbox
    assert window._review_state_filter == "skipped"
    _back(window)
    # The proposals list, where the second visit began, with the state it was left in.
    assert review.review_queue_tabs.currentIndex() == 0
    assert window._review_state_filter == "skipped"
    _back(window)
    assert window.current_workspace() == Workspace.HOME
    _back(window)
    assert window.current_workspace() == Workspace.REVIEW
    assert review.review_queue_tabs.currentIndex() == 0
    assert window._review_state_filter == "approved"


def test_back_returns_to_activitys_journal_tab_and_analytics_tab(window: MainWindow) -> None:
    _go(window, Workspace.ACTIVITY)
    window.activity_workspace.show_journal()
    window.history_controller.history_tabs.setCurrentIndex(1)
    _settle()
    open_workspace(window, Workspace.ANALYTICS)
    _settle()
    window.analytics_workspace.show_tab("collection")
    _settle()
    _go(window, Workspace.HOME)

    _back(window)
    assert window.analytics_workspace.current_tab() == "collection"
    _back(window)
    assert window.analytics_workspace.current_tab() == "overview"
    _back(window)
    assert window.current_workspace() == Workspace.ACTIVITY
    assert window.activity_workspace.journal_shown
    assert window.history_controller.history_tabs.currentIndex() == 1
    _back(window)
    assert not window.activity_workspace.journal_shown


def test_analytics_history_records_pages_even_within_one_group(window: MainWindow) -> None:
    open_workspace(window, Workspace.ANALYTICS)
    _settle()
    workspace = window.analytics_workspace
    for page in ("genres", "time", "accuracy", "genre_explorer"):
        workspace.show_tab(page)
        _settle()
        assert _labels(window)[-1].endswith(workspace.current_title())
    for page in ("accuracy", "time", "genres", "overview"):
        _back(window)
        assert workspace.current_tab() == page
    for page in ("genres", "time", "accuracy", "genre_explorer"):
        _forward(window)
        assert workspace.current_tab() == page


def test_back_from_settings_with_unsaved_changes_asks_first(window: MainWindow) -> None:
    _go(window, Workspace.LIBRARY)
    retention = window.settings_workspace.open_field("backup_retention_days")
    _go(window, Workspace.SETTINGS)
    assert isinstance(retention, QSpinBox)
    retention.setValue(retention.value() + 5)
    _settle()
    assert window.settings_form.has_unsaved_settings()

    _back(window)
    prompt = window._settings_leave_prompt
    assert prompt is not None and prompt.isVisible()
    assert window.current_workspace() == Workspace.SETTINGS
    # Keep editing: nothing moves.
    prompt.findChild(QWidget, "settingsUnsavedKeepButton").click()  # type: ignore[union-attr]
    _settle()
    assert window.current_workspace() == Workspace.SETTINGS
    assert window.top_bar.back_button.toolTip().startswith("Back to Library")

    _back(window)
    prompt = window._settings_leave_prompt
    assert prompt is not None
    prompt.findChild(QWidget, "settingsUnsavedDiscardButton").click()  # type: ignore[union-attr]
    _settle()
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.top_bar.forward_button.toolTip().startswith("Forward to Settings")
    assert not window.settings_form.has_unsaved_settings()


# -- keys and mouse ---------------------------------------------------------------------------


def test_the_keys_and_the_mouse_buttons_walk_the_history(qtbot: Any, window: MainWindow) -> None:
    shortcuts = {
        shortcut.objectName(): shortcut
        for shortcut in window.findChildren(QShortcut)
        if shortcut.objectName() in {"historyBackShortcut", "historyForwardShortcut"}
    }
    assert shortcuts["historyBackShortcut"].key().toString() == BACK_SHORTCUT
    assert shortcuts["historyForwardShortcut"].key().toString() == FORWARD_SHORTCUT
    _go(window, Workspace.LIBRARY)
    _go(window, Workspace.REVIEW)

    shortcuts["historyBackShortcut"].activated.emit()
    _settle()
    assert window.current_workspace() == Workspace.LIBRARY
    shortcuts["historyForwardShortcut"].activated.emit()
    _settle()
    assert window.current_workspace() == Workspace.REVIEW

    # The keys themselves, outside Help.
    window.activateWindow()
    window.navigation.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is window.navigation, timeout=3000)
    qtbot.keyClick(window.navigation, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    _settle()
    assert window.current_workspace() == Workspace.LIBRARY
    qtbot.keyClick(window.navigation, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
    _settle()
    assert window.current_workspace() == Workspace.REVIEW

    # The mouse's back (XButton1) and forward (XButton2) buttons, over a page and over a table.
    QTest.mouseClick(window.workspace_stack.currentWidget(), Qt.MouseButton.XButton1)
    _settle()
    assert window.current_workspace() == Workspace.LIBRARY
    QTest.mouseClick(window.library_page.inventory_table.viewport(), Qt.MouseButton.XButton2)
    _settle()
    assert window.current_workspace() == Workspace.REVIEW
    QTest.mouseClick(window.top_bar, Qt.MouseButton.XButton1)
    _settle()
    assert window.current_workspace() == Workspace.LIBRARY


def test_the_history_keeps_fifty_places(window: MainWindow) -> None:
    order = (Workspace.LIBRARY, Workspace.REVIEW, Workspace.ACTIVITY, Workspace.HOME)
    for step in range(60):
        window.navigation.setCurrentRow(int(order[step % len(order)]))
    _settle()
    history = window.navigation_controller.history
    assert len(history.entries) == 50
    assert history.index == 49
