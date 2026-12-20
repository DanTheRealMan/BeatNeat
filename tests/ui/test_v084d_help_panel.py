"""0.8.4 part D: the Help side panel.

F1 and ? open it beside the workspace (it pushes, never covers) on the focused control's topic,
else the workspace's; the top-bar Help button toggles it; Escape returns to where you were. It
searches every topic and setting, lists the workspace's keys, links related topics, the settings
that govern the screen, the state badges (the Legend, generated from the state map), the tour,
the setup guide and the full guide. Setting info buttons open their explanation here.

0.8.59: the page opens answer first (``tests/ui/test_v0859_help_card.py`` covers the card); these
tests read it through its parts: the cards that link topics, the settings rows, the More menu.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QWidget
from tests.ui.lazy_pages import build_everything

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.design_system import (
    COVER_STATE_VOCABULARY,
    STATE_VOCABULARY,
    LegendView,
    StateBadge,
    state_badge_text,
    state_glyph_shape,
)
from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS
from beatneat.ui.first_run import FirstRunDialog
from beatneat.ui.help_panel import PANEL_WIDTH, HelpPanel, KeyHint
from beatneat.ui.help_topics import (
    CONTROL_TOPICS,
    EVERYWHERE_KEYS,
    RELATED_TOPICS,
    STATE_BADGES_TOPIC_ID,
    TOPIC_KEYS,
    WORKSPACE_TOPICS,
    has_help_topic,
    help_topic,
    help_topics,
    search_help,
    setting_for_link,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

# Workspace pages other parts of 0.8.4 add (Home, part B): absent from this branch's window.


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    qtbot.waitExposed(window)
    return window


def _press(qtbot: Any, widget: QWidget, key: Qt.Key, text: str = "") -> None:
    widget.setFocus(Qt.FocusReason.OtherFocusReason)
    QApplication.processEvents()
    if text:
        qtbot.keyClicks(widget, text)
    else:
        qtbot.keyClick(widget, key)
    QApplication.processEvents()


def _links(panel: HelpPanel, name: str) -> list[QPushButton]:
    # 0.8.59: the page's later parts are built after its first frame; a page's widgets are
    # shown by their layout on the next event loop pass.
    panel.ensure_built()
    QApplication.processEvents()
    return [button for button in panel.findChildren(QPushButton, name) if not button.isHidden()]


def _searched(qtbot: Any, panel: HelpPanel, text: str) -> None:
    # 0.8.59: the search runs off the GUI thread.
    panel.search_box.setText(text)
    qtbot.waitUntil(lambda: panel.search_settled, timeout=10_000)


def test_f1_opens_help_beside_the_workspace_on_the_workspace_topic(
    qtbot: Any, window: MainWindow
) -> None:
    panel = window.help_panel
    stack_width = window.workspace_stack.width()
    assert panel.isHidden()

    window.navigation.setCurrentRow(Workspace.REVIEW)
    _press(qtbot, window.review_page.review_table, Qt.Key.Key_F1)

    qtbot.waitUntil(panel.isVisible)
    assert panel.objectName() == "helpPanel"
    assert panel.topic_id == "review" and panel.page_kind == "topic"
    assert panel.width() == PANEL_WIDTH == 400
    # It pushes the workspace aside instead of covering it.
    qtbot.waitUntil(lambda: window.workspace_stack.width() <= stack_width - PANEL_WIDTH + 2)
    assert panel.geometry().left() >= window.workspace_stack.geometry().right()
    assert window.top_bar.help_button.isChecked()
    titles = [label.text() for label in panel.findChildren(QLabel, "helpTopicTitle")]
    assert titles == [help_topic("review").title]
    # 0.8.59: the answer, then three things to know.
    points = [label.text() for label in panel.findChildren(QLabel, "helpTopicPoint")]
    assert "Approving writes nothing." in points
    assert any("listen to the song and approve it again" in point for point in points)

    # Escape closes it and returns to the control that had the focus.
    _press(qtbot, panel.search_box, Qt.Key.Key_Escape)
    assert panel.isHidden()
    assert not window.top_bar.help_button.isChecked()
    assert window.focusWidget() is window.review_page.review_table


def test_f1_opens_the_focused_controls_topic_and_a_settings_explanation(
    qtbot: Any, window: MainWindow
) -> None:
    panel = window.help_panel
    audit = window.findChild(QPushButton, "auditSelectedButton")
    assert audit is not None
    audit.setEnabled(True)

    _press(qtbot, audit, Qt.Key.Key_F1)

    assert panel.topic_id == "audio-integrity"

    window.navigation.setCurrentRow(Workspace.SETTINGS)
    control = window.findChild(QWidget, "plexSyncModeComboBox")
    assert control is not None
    window.settings_workspace.reveal(control)
    _press(qtbot, control, Qt.Key.Key_F1)

    assert panel.page_kind == "setting"
    assert [reference.field for reference in panel.setting_references] == ["plex_sync_mode"]
    # 0.8.59: the setting's card: its choices and what never changes.
    panel.ensure_built()
    never = panel.findChild(QLabel, "helpCalloutText")
    assert never is not None and never.accessibleName().startswith("Never changes:")


def test_question_mark_opens_help_but_types_in_a_text_field(qtbot: Any, window: MainWindow) -> None:
    panel = window.help_panel
    window.navigation.setCurrentRow(Workspace.REVIEW)

    _press(qtbot, window.review_page.review_search_box, Qt.Key.Key_Question, text="?")

    assert window.review_page.review_search_box.text() == "?"
    assert panel.isHidden()

    _press(qtbot, window.review_page.review_table, Qt.Key.Key_Question)

    assert panel.isVisible() and panel.topic_id == "review"
    shortcuts = {
        shortcut.key().toString(): shortcut.context()
        for shortcut in window.findChildren(QShortcut)
        if shortcut.objectName().startswith("helpShortcut")
    }
    assert shortcuts == {
        "F1": Qt.ShortcutContext.ApplicationShortcut,
        "?": Qt.ShortcutContext.WindowShortcut,
        # 0.8.58: the full guide.
        "Ctrl+F1": Qt.ShortcutContext.WindowShortcut,
    }


def test_f1_opens_research_help_from_its_tools_page(qtbot: Any, window: MainWindow) -> None:
    window.tools_wiring.show_research_page()
    assert window.current_workspace() == Workspace.TOOLS

    _press(qtbot, window.research_workspace.back_button, Qt.Key.Key_F1)

    assert window.help_panel.isVisible()
    assert window.help_panel.topic_id == "deep-research"


def test_the_help_button_toggles_the_panel_and_it_follows_the_workspace(
    qtbot: Any, window: MainWindow
) -> None:
    panel = window.help_panel
    button = window.findChild(QPushButton, "helpButton")
    assert button is not None and button is window.top_bar.help_button
    assert button.text() == "Help" and button.isCheckable()

    button.click()

    assert panel.isVisible() and button.isChecked()
    # The window opens on Home, whose topic is the overview.
    assert window.current_workspace() == Workspace.HOME
    assert panel.topic_id == "overview" and panel.contextual

    window.navigation.setCurrentRow(Workspace.REVIEW)
    assert panel.topic_id == "review"

    # A page the user chose stays when the workspace changes.
    related = _links(panel, "helpRelatedTopicLink")
    # 0.8.59: the Settings group's cards follow the page's settings rows.
    review_related = [
        topic_id
        for group, ids in sorted(RELATED_TOPICS["review"], key=lambda item: item[0] == "Settings")
        for topic_id in ids
    ]
    assert [link.title for link in related] == [help_topic(rid).title for rid in review_related]
    labels = panel.findChildren(QLabel, "helpSectionLabel")
    assert {label.accessibleName() for label in labels} >= {
        "Do next",
        "Understand",
        "Settings for this page",
        "Words used here",
    }
    related[0].click()
    assert panel.topic_id == review_related[0] and not panel.contextual
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    assert panel.topic_id == review_related[0]
    back = panel.findChild(QPushButton, "helpBackButton")
    assert back is not None and back.isEnabled()
    assert back.accessibleName() == f"Back to {help_topic('review').title}"
    back.click()
    assert panel.topic_id == "review"

    button.click()
    assert panel.isHidden() and not button.isChecked()


def test_a_topic_lists_its_keys_and_every_link(qtbot: Any, window: MainWindow) -> None:
    panel = window.help_panel
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.top_bar.help_button.click()

    # 0.8.58: the footer's Ctrl+F1 hint sits outside the page. 0.8.59: the page lists six
    # keys at first (a tall panel all of them), then every key and the keys everywhere.
    panel.ensure_built()
    for name in ("helpShowAllKeysLink", "helpEverywhereKeysLink"):
        for link in _links(panel, name):
            link.click()
    QApplication.processEvents()
    hints = [hint.spec for hint in panel.content.findChildren(KeyHint) if hint.isVisibleTo(panel)]
    assert hints == [*TOPIC_KEYS["review"], *EVERYWHERE_KEYS]
    caps = [label.text() for label in panel.findChildren(QLabel, "keyCap")]
    assert "J" in caps and "F1" in caps and "Ctrl" in caps
    # 0.8.5: Review's topic lists exactly Review's own keys, in order. 0.8.58 (option D): P is
    # the previous proposal, K keeps the file as it is (the K key setting) and / searches.
    # 0.8.65: grouped by task (move, decide, look closer, write).
    assert [spec.keys for spec in TOPIC_KEYS["review"]] == [
        ("J",),
        ("P",),
        ("/",),
        ("A",),
        ("K",),
        ("S",),
        ("U",),
        ("C",),
        ("E",),
        ("Ctrl", "Enter"),
    ]
    for name in ("relatedSettingsMore", "helpTourLink"):
        assert len(_links(panel, name)) == 1, name
    assert (
        _links(panel, "relatedSettingsMore")[0].text()
        == f"Show all {len(help_topic('review').settings)} settings"
    )
    assert _links(panel, "helpTourLink")[0].text() == "Take the tour"
    # The state badges, the setup, the tour and About are in the header's More menu.
    assert [action.text() for action in panel.more_button.menu().actions() if action.text()] == [
        "Take the tour again",
        "Set up BeatNeat",
        "What each state badge means",
        "About BeatNeat",
    ]
    # 0.8.58: the full guide is the footer's button, under the page (with the book icon).
    assert panel.full_guide_button.text() == "Open the full guide"
    assert not panel.page_scroll.isAncestorOf(panel.full_guide_button)
    # Links are text: no action icon is drawn on them (0.8.59: the header's arrows and Close,
    # Go to this setting and Ask the Assistant carry theirs).
    iconic = {
        "helpBackButton",
        "helpForwardButton",
        "helpCloseButton",
        "helpOpenSettingLink",
        "helpAssistantButton",
        "relatedSettingsMore",
    }
    assert all(
        link.icon().isNull()
        for link in panel.findChildren(QPushButton)
        if link is not panel.full_guide_button and link.objectName() not in iconic
    )


def test_the_settings_that_govern_a_screen_open_their_explanation_and_the_setting(
    qtbot: Any, window: MainWindow
) -> None:
    panel = window.help_panel
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.top_bar.help_button.click()

    _links(panel, "relatedSettingsMore")[0].click()

    assert panel.page_kind == "topic"
    entries = _links(panel, "helpSettingRow")
    review = next(section for section in DOCUMENTATION_SECTIONS if section.section_id == "review")
    # 0.8.59: each with its value now.
    # A setting by its name (a button: the link's words).
    assert sorted(
        entry.title if hasattr(entry, "title") else entry.text() for entry in entries
    ) == sorted(
        reference.topic
        if (reference := setting_for_link(link))
        else link.display.replace("&", "&&")
        for link in review.settings_links
    )

    entries[0].click()

    assert panel.page_kind == "setting"
    reference = panel.setting_references[0]
    _links(panel, "helpOpenSettingLink")[0].click()

    assert window.workspace_stack.currentWidget() is window.settings_workspace
    focused = window.focusWidget()
    assert focused is not None and focused.objectName() == reference.control


def test_the_full_guide_and_the_setup_open_from_help(qtbot: Any, window: MainWindow) -> None:
    panel = window.help_panel
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.top_bar.help_button.click()

    panel.full_guide_button.click()

    assert window.workspace_stack.currentWidget() is window.documentation_workspace
    # 0.8.61: the rail marks Documentation, its row below Settings.
    assert window.current_workspace() == Workspace.DOCUMENTATION
    assert window.navigation.currentRow() == Workspace.DOCUMENTATION
    current = window.documentation_workspace.contents.currentItem()
    assert current is not None and current.data(0, Qt.ItemDataRole.UserRole) == "library"

    panel.show_topic("overview")
    _links(panel, "helpSetupLink")[0].click()

    dialogs = [dialog for dialog in window.findChildren(FirstRunDialog) if dialog.isVisible()]
    assert len(dialogs) == 1
    assert panel.isHidden()
    dialogs[0].reject()


def test_the_state_badges_are_generated_from_the_state_map(qtbot: Any, window: MainWindow) -> None:
    panel = window.help_panel
    window.top_bar.help_button.click()

    panel.legend_action.trigger()
    panel.ensure_built()

    assert panel.topic_id == STATE_BADGES_TOPIC_ID
    assert len(panel.findChildren(LegendView)) == 1
    badges = panel.findChildren(StateBadge)
    # Each badge shows its word beside its painted glyph, in its tone and emphasis; its
    # accessible name is the word alone ("glyph word" stays for plain-text places).
    assert [
        (
            badge.text(),
            badge.glyph_shape,
            badge.accessibleName(),
            badge.property("tone"),
            badge.property("emphasis"),
            badge.toolTip(),
        )
        for badge in badges
    ] == [
        (
            state.word,
            state_glyph_shape(state),
            state.word,
            state.tone,
            state.emphasis,
            state.meaning,
        )
        # The Albums view's cover states follow the track states, built the same way.
        for state in (*STATE_VOCABULARY, *COVER_STATE_VOCABULARY)
    ]
    assert all(state_badge_text(state).endswith(state.word) for state in STATE_VOCABULARY)
    # Amber means "this changes files": the intro never ties it to a state.
    intro = panel.findChild(QLabel, "legendIntro")
    assert intro is not None
    assert "blocked prerequisites" not in intro.text()
    assert "amber marks only the controls and summaries that change files" in intro.text()
    texts = {label.text() for label in panel.findChildren(QLabel)}
    assert {state.meaning for state in STATE_VOCABULARY} <= texts
    # The search finds a state word.
    assert any(result.topic_id == STATE_BADGES_TOPIC_ID for result in search_help("approved"))


def test_search_finds_topics_then_settings(qtbot: Any, window: MainWindow) -> None:
    panel = window.help_panel
    window.top_bar.help_button.click()
    search = panel.findChild(QLineEdit, "helpSearchEdit")
    assert search is not None

    _searched(qtbot, panel, "undo")

    assert panel.search_results.isVisible()
    assert panel.search_result_titles[0] == help_topic("apply").title
    status = panel.findChild(QLabel, "helpSearchStatus")
    assert status is not None and status.text().endswith("results for undo")

    _searched(qtbot, panel, "moderate evidence")

    assert "Moderate evidence" in panel.search_result_titles
    row = panel.search_result_titles.index("Moderate evidence")
    panel.set_current_result(row)
    qtbot.keyClick(search, Qt.Key.Key_Return)

    assert panel.page_kind == "setting"
    assert panel.page_title == "About Moderate evidence"
    assert search.text() == ""

    _searched(qtbot, panel, "zzzz no such words")
    assert status.text() == "No results for zzzz no such words"
    assert panel.search_result_titles == ()


def test_every_named_widget_and_topic_exists(qtbot: Any, window: MainWindow) -> None:
    """Help names its widgets by objectName: a missing one fails here."""

    # 0.8.x: the pages built on first open hold named widgets too.
    build_everything(window)
    for name in CONTROL_TOPICS:
        assert window.findChild(QWidget, name) is not None, name
    pages = {
        window.workspace_stack.widget(index).objectName()
        for index in range(window.workspace_stack.count())
    }
    # Every page of the stack has a topic, Home included (the overview until it has its own).
    assert pages == set(WORKSPACE_TOPICS)
    assert len(pages) == len(Workspace)
    assert WORKSPACE_TOPICS["homeWorkspace"] == "overview"
    topic_ids = {topic.topic_id for topic in help_topics()}
    assert {section.section_id for section in DOCUMENTATION_SECTIONS} < topic_ids
    for topic_id in (
        *CONTROL_TOPICS.values(),
        *WORKSPACE_TOPICS.values(),
        *RELATED_TOPICS,
        *(
            related
            for groups in RELATED_TOPICS.values()
            for _group, ids in groups
            for related in ids
        ),
        *TOPIC_KEYS,
    ):
        assert has_help_topic(topic_id), topic_id
    for topic in help_topics():
        assert topic.intro.strip(), topic.topic_id
        assert topic.search_text.strip(), topic.topic_id


def test_the_workspace_keys_help_names_are_real_shortcuts(qtbot: Any, window: MainWindow) -> None:
    shortcuts = {shortcut.key().toString() for shortcut in window.findChildren(QShortcut)}
    for spec in EVERYWHERE_KEYS:
        if spec.keys[0] == "Ctrl":
            assert spec.text in shortcuts, spec.text
    assert {"F1", "?"} <= shortcuts
    # Ctrl+1 to Ctrl+7 follow the rail: Home, Library, Review, Duplicates, History,
    # Analytics (0.8.6), Settings.
    workspace_keys = [
        (spec.text, spec.action)
        for spec in EVERYWHERE_KEYS
        if spec.keys[0] == "Ctrl" and spec.keys[-1].isdigit()
    ]
    assert workspace_keys == [
        ("Ctrl+1", "Home"),
        ("Ctrl+2", "Library"),
        ("Ctrl+3", "Review"),
        ("Ctrl+4", "Duplicates"),
        ("Ctrl+5", "Tools"),
        ("Ctrl+6", "Activity"),
        ("Ctrl+7", "Analytics"),
        ("Ctrl+8", "Settings"),
        ("Ctrl+9", "Documentation"),
    ]
    for sequence, action in workspace_keys:
        shortcut = next(
            shortcut
            for shortcut in window.findChildren(QShortcut)
            if shortcut.key().toString() == sequence
        )
        shortcut.activated.emit()
        assert window.navigation.currentItem().text() == action


def test_help_texts_use_no_internal_rule_codes() -> None:
    import re

    code = re.compile(r"\(([a-z]{2})\)")
    for topic in help_topics():
        assert not code.search(topic.intro), topic.topic_id
    for specs in (EVERYWHERE_KEYS, *TOPIC_KEYS.values()):
        for spec in specs:
            assert not code.search(spec.action)
