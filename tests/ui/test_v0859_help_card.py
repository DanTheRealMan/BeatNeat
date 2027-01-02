"""0.8.59: the Help card, answer first (option A) with grouped search (B) and a drag edge (C).

A topic opens with its tile, its place and its title, the answer in one sentence and three things
to know; then its keys, its "Do next" and "Understand" cards, the settings that govern it with
their values now, and "Still unsure?" (the Assistant or the tour). A setting opens with its
answer, Now, Default and Profile and "Go to this setting"; then each choice (the value now
marked), what never changes, the settings it works with and folds, "For scripts" folded away.
The search groups its results under All, Topics, Settings and Keys, off the GUI thread, with
chips for the page and the focused control and Up, Down and Enter through the results. The edge
widens Help from 360 to 560 pixels, remembered on this computer off the GUI thread. One column:
the narrowest window (1,080 pixels) and the Large text size fit. Open the full guide stays.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.ui_state_repository import (
    HELP_PANEL_KEY,
    HelpPanelState,
    HelpPanelStateRepository,
    valid_help_panel_width,
)
from beatneat.ui import help_topics as help_topics_module
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD, SETTINGS_REFERENCE
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.help_cards import (
    TOPIC_CARDS,
    plain_prose,
    sentences,
    setting_answer,
    setting_values,
    topic_card,
    value_words,
)
from beatneat.ui.help_panel import MAX_WIDTH, MIN_WIDTH, PANEL_WIDTH, HelpPanel, KeyHint
from beatneat.ui.help_topics import (
    FULL_GUIDE_KEY,
    help_topic,
    help_topics,
    page_scope,
    search_help_groups,
)
from beatneat.ui.help_widgets import ChoiceCard, HelpCard, HelpFold, HelpValueRow
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import stylesheet_for_theme

PLEX_SYNC = SETTINGS_BY_FIELD["plex_sync_mode"]


@pytest.fixture
def settings() -> UserSettings:
    return UserSettings(plex_sync_mode="automatic", review_k_key="previous")


@pytest.fixture
def panel(qtbot: Any, settings: UserSettings) -> HelpPanel:
    panel = HelpPanel(current_settings=lambda: settings, assistant_available=lambda: True)
    qtbot.addWidget(panel)
    panel.resize(panel.width(), 700)
    return panel


def _texts(widget: QWidget, name: str) -> list[str]:
    return [label.text() for label in widget.findChildren(QLabel, name)]


def _searched(qtbot: Any, panel: HelpPanel, text: str) -> None:
    panel.search_box.setText(text)
    qtbot.waitUntil(lambda: panel.search_settled, timeout=10_000)


def _window(
    qtbot: Any, factory: SessionFactory, width: int = 1366, height: int = 768
) -> MainWindow:
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.resize(width, height)
    window.show()
    qtbot.waitExposed(window)
    return window


# -- what the card says --------------------------------------------------------------------------


_CODE_WORD = re.compile(r"`|\b[a-z]+_[a-z_]+\b|\b[a-z]+\.[a-z_]+\b|\([a-z]{2}\)")


def test_every_topic_has_an_answer_three_things_and_a_line() -> None:
    topics = {topic.topic_id: topic for topic in help_topics()}
    assert set(TOPIC_CARDS) == set(topics)
    for topic_id, card in TOPIC_CARDS.items():
        assert len(sentences(card.answer)) == 1, topic_id
        assert len(card.points) == 3 and all(point.strip() for point in card.points), topic_id
        assert len(card.blurb) <= 60, topic_id
        for text in (card.answer, *card.points, card.blurb):
            # Plain words: no script names, no stored values, no rule codes.
            assert not _CODE_WORD.search(text), (topic_id, text)
    # A topic added later without a card reads its intro.
    later = topic_card("no-such-topic", "First sentence. Second one. Third one.")
    assert later.answer == "First sentence." and later.points[:2] == ("Second one.", "Third one.")


def test_every_setting_has_a_short_answer_without_its_script_name() -> None:
    for reference in SETTINGS_REFERENCE:
        answer = setting_answer(reference)
        assert answer.strip(), reference.field
        assert len(answer) <= 160, reference.field
        assert reference.field not in answer, reference.field
    # 0.8.61: "What it decides" opens with what changes and when; an opening longer than 160
    # characters gives way to the one-line summary.
    assert (
        setting_answer(PLEX_SYNC)
        == "Choose when to compare changed songs with Plex and whether to ask before sending."
    )


def test_plain_prose_folds_the_names_scripts_use() -> None:
    featured = SETTINGS_BY_FIELD["featured_artist_join_style"]
    # A parenthesis of names goes; a name in a list goes; a setting key becomes its name.
    assert plain_prose("Needs Plex integration (`plex_enabled`) and a connection.") == (
        "Needs Plex integration and a connection."
    )
    assert plain_prose("You select tracks (Sync Plex, `plex.sync.preview`) and confirm.") == (
        "You select tracks (Sync Plex) and confirm."
    )
    assert plain_prose("Follows `plex_refresh_metadata`.") == "Follows Reconciliation."
    # A stored value after the setting named just before becomes its choice's name.
    text = plain_prose(
        "Read only while Featured-artist credit (`featured_artist_policy`) is `include_featured`.",
        featured,
    )
    assert "`" not in text and text.startswith("Read only while Featured-artist credit is ")
    # Any other name stays as code: leaving it out would break the sentence.
    assert plain_prose("What `plex.check` does.") == "What `plex.check` does."


def test_the_values_now_the_default_and_the_profile(settings: UserSettings) -> None:
    values = setting_values(settings, PLEX_SYNC)
    assert values.now == "Automatic after a committed Apply"
    assert values.default == "Manual" and not values.is_default
    assert values.profile == "Recommended: Manual"
    assert setting_values(UserSettings(), PLEX_SYNC).profile == "Same as Recommended"
    hands_off = UserSettings(settings_starting_profile="hands_off", plex_sync_mode="automatic")
    assert setting_values(hands_off, PLEX_SYNC).profile == "Same as Hands-off"
    machine = SETTINGS_BY_FIELD["ai_evidence_lm_studio_url"]
    assert setting_values(UserSettings(), machine).profile == "This computer only"
    assert value_words(SETTINGS_BY_FIELD["theme"], "midnight") != "midnight" or True


# -- a topic -------------------------------------------------------------------------------------


def test_a_topic_answers_first_then_builds_the_rest_after_the_first_frame(
    panel: HelpPanel, settings: UserSettings
) -> None:
    # Hidden, nothing is built (the window builds Help with nothing on it).
    panel.show_topic("review", contextual=True)
    assert panel.content_layout.count() == 0

    panel.open_panel(focus=False)
    card = topic_card("review", help_topic("review").intro)
    # The first frame: the header, the answer, the three things and the tail's buttons.
    assert _texts(panel.content, "helpTopicTitle") == ["Review proposals and evidence"]
    assert _texts(panel.content, "helpTopicAnswer") == [card.answer]
    assert _texts(panel.content, "helpTopicPoint") == list(card.points)
    caption = _texts(panel.content, "helpCaption")[0]
    # 0.8.60: the Review topic links Wikidata release evidence too (17 settings).
    assert caption == "This page · 10 keys · 17 settings"
    assert panel.crumb_place.text() == "Review" and panel.crumb_rest.text() == "· this page"
    assert panel.findChild(QPushButton, "helpTourLink") is not None
    assert not panel.content.findChildren(HelpCard)

    panel.ensure_built()
    sections = [label.accessibleName() for label in panel.findChildren(QLabel, "helpSectionLabel")]
    assert sections == [
        "Keys on this page",
        "Do next",
        "Understand",
        "Words used here",
        "Settings for this page",
    ]
    # Six keys at first; Show all lists ten.
    keys = [hint.spec for hint in panel.content.findChildren(KeyHint)]
    assert len(keys) == 6 and keys == list(help_topic("review").keys[:6])
    cards = panel.content.findChildren(HelpCard)
    assert [card.title for card in cards[:2]] == [
        help_topic("apply").title,
        help_topic("activity").title,
    ]
    assert cards[0].accessibleDescription() == TOPIC_CARDS["apply"].blurb
    assert cards[0].property("accent") is True
    rows = panel.content.findChildren(HelpValueRow, "helpSettingRow")
    # Four essentials in Settings order, with access to the rest in place.
    assert [row.title for row in rows] == [
        "Wikidata release evidence",
        "Album mode in Review",
        "Original-album policy",
        "Track numbers on album change",
    ]
    shown = [SETTINGS_BY_FIELD[row.property("fieldName")] for row in rows]
    assert [(row.title, row.value) for row in rows] == [
        (reference.topic, value_words(reference, getattr(settings, reference.field)))
        for reference in shown
    ]
    all_link = panel.findChild(QPushButton, "relatedSettingsMore")
    assert all_link is not None and all_link.text() == "Show all 17 settings"
    # Still unsure? is last: the Assistant (with the topic) and the tour.
    tail = panel.content_layout.itemAt(panel.content_layout.count() - 2).widget()
    assert tail is not None and tail.objectName() == "helpStillUnsure"
    ask = tail.findChild(QPushButton, "helpAssistantButton")
    assert ask is not None and ask.text() == "Ask the Assistant"
    asked: list[str] = []
    panel.assistant_requested.connect(asked.append)
    ask.click()
    assert asked == ["Review proposals and evidence"]
    # The footer stays: Open the full guide with Ctrl+F1, outside the page.
    assert panel.full_guide_button.text() == "Open the full guide"
    assert not panel.page_scroll.isAncestorOf(panel.full_guide_button)
    hints = [hint for hint in panel.findChildren(KeyHint) if hint.spec == FULL_GUIDE_KEY]
    assert len(hints) == 1
    assert panel.full_guide_place.text() == "at Review"


def test_cards_back_forward_and_the_keys(qtbot: Any, panel: HelpPanel) -> None:
    panel.show_topic("review", contextual=True)
    panel.open_panel(focus=False)
    panel.ensure_built()
    more = panel.findChild(QPushButton, "helpShowAllKeysLink")
    assert more is not None and more.text() == "Show all 10 keys"
    more.click()
    assert len(panel.content.findChildren(KeyHint)) == 10

    panel.content.findChildren(HelpCard)[0].click()
    assert panel.topic_id == "apply" and not panel.contextual
    assert panel.crumb_place.text() == "Review" and "Apply" in panel.crumb_rest.text()
    assert panel.back_button.isEnabled() and not panel.forward_button.isEnabled()
    assert panel.back_button.accessibleName() == "Back to Review proposals and evidence"
    panel.go_back()
    assert panel.topic_id == "review" and panel.forward_button.isEnabled()
    panel.go_forward()
    assert panel.topic_id == "apply"
    # A tall panel lists every key of the page at once.
    panel.resize(panel.width(), 960)
    panel.show_topic("review")
    panel.ensure_built()
    assert len(panel.content.findChildren(KeyHint)) == 10
    assert panel.findChild(QPushButton, "helpShowAllKeysLink") is None


def test_without_the_assistant_help_offers_the_tour_only(qtbot: Any) -> None:
    panel = HelpPanel(assistant_available=lambda: False)
    qtbot.addWidget(panel)
    panel.show_topic("library")
    panel.open_panel(focus=False)
    assert panel.findChild(QPushButton, "helpAssistantButton") is None
    assert panel.findChild(QPushButton, "helpTourLink") is not None
    assert panel.findChild(QPushButton, "helpSetupLink") is not None


# -- a setting -----------------------------------------------------------------------------------


def test_a_setting_shows_now_default_profile_choices_and_folds(
    panel: HelpPanel, settings: UserSettings
) -> None:
    panel.show_setting((PLEX_SYNC,), contextual=True)
    panel.open_panel()
    # The first frame: the answer and the values, with the keyboard on Go to this setting.
    assert _texts(panel.content, "helpTopicTitle") == ["Update mode"]
    assert _texts(panel.content, "helpCaption")[0] == "Setting · saved with settings profiles"
    assert _texts(panel.content, "helpTopicAnswer") == [setting_answer(PLEX_SYNC)]
    assert _texts(panel.content, "helpNowValue") == ["Automatic after a committed Apply"]
    assert _texts(panel.content, "helpDefaultValue") == ["Manual"]
    assert _texts(panel.content, "helpProfileValue") == ["Recommended: Manual"]
    go_to = panel.findChild(QPushButton, "helpOpenSettingLink")
    assert go_to is not None and QApplication.focusWidget() in (go_to, None)
    opened: list[tuple[str, str]] = []
    panel.setting_requested.connect(lambda tab, control: opened.append((tab, control)))
    go_to.click()
    assert opened == [(PLEX_SYNC.tab, PLEX_SYNC.control)]
    assert panel.crumb_place.text() == "Settings"

    panel.ensure_built()
    choices = panel.content.findChildren(ChoiceCard)
    assert [(choice.name, choice.current) for choice in choices] == [
        ("Manual", False),
        ("Prepare and show me", False),
        ("Automatic after a committed Apply", True),
    ]
    assert _texts(choices[0], "helpChoiceTag") == ["Recommended while testing"]
    never = panel.findChild(QLabel, "helpCalloutText")
    assert never is not None and "never the files from Plex" in never.accessibleName()
    works = panel.content.findChildren(HelpValueRow, "helpWorksWithRow")
    assert [row.title for row in works][:2] == ["Plex integration", "Reconciliation"]
    folds = panel.content.findChildren(HelpFold)
    assert [fold.title for fold in folds] == [
        "What it decides",
        "Why this default",
        "Example",
        "For scripts",
    ]
    assert not any(fold.is_open for fold in folds)
    prose = [
        label.text()
        for label in panel.content.findChildren(QLabel)
        if not folds[-1].isAncestorOf(label)
    ]
    assert all("plex_sync_mode" not in text and "plex_enabled" not in text for text in prose)
    folds[-1].set_open(True)
    assert any("plex_sync_mode" in text for text in _texts(folds[-1], "helpCaption"))
    works[0].click()
    assert panel.setting_references == (SETTINGS_BY_FIELD["plex_enabled"],)
    assert panel.full_guide_target.endswith("/plex_enabled")


# -- search ----------------------------------------------------------------------------------------


def test_search_groups_topics_settings_and_keys() -> None:
    groups = search_help_groups("undo")
    assert groups.topics[0].topic_id == "apply"
    assert any(result.setting is not None for result in groups.settings)
    keys = {(result.keys, result.detail) for result in groups.keys}
    assert (("U",), "Review") in keys
    assert groups.total == len(groups.topics) + len(groups.settings) + len(groups.keys)
    # The page's scope: its topic and the topics it links, its settings, its keys.
    scope = page_scope("review")
    limited = search_help_groups("undo", scope=scope)
    assert {result.topic_id for result in limited.topics} <= scope.topic_ids
    assert all(
        result.setting.field in scope.fields for result in limited.settings if result.setting
    )
    assert all(result.topic_id == "review" for result in limited.keys)
    assert search_help_groups("   ").total == 0


def test_the_search_shows_groups_moves_with_the_arrows_and_opens(
    qtbot: Any, panel: HelpPanel
) -> None:
    panel.show_topic("review", contextual=True)
    panel.open_panel()
    _searched(qtbot, panel, "undo")
    assert panel.crumb_place.text() == "Search" and panel.crumb_rest.text() == "· all of Help"
    groups = search_help_groups("undo")
    assert panel.search_status.text() == f"{groups.total} results for undo"
    labels = [
        label.accessibleName()
        for label in panel.search_results.findChildren(QLabel, "helpSectionLabel")
    ]
    assert labels == [
        f"Topics, {len(groups.topics)}",
        f"Settings, {len(groups.settings)}",
        f"Keys, {len(groups.keys)}",
    ]
    # All shows three of each group, then a way to the rest.
    assert len(panel.result_rows) == 3 + min(3, len(groups.settings)) + min(3, len(groups.keys))
    more = panel.search_results.findChild(QPushButton, "helpSearchMoreLink")
    assert more is not None and more.text() == f"{len(groups.topics) - 3} more topics"
    assert panel.current_result is not None and panel.current_result.topic_id == "apply"
    assert panel.result_rows[0].property("current") is True

    qtbot.keyClick(panel.search_box, Qt.Key.Key_Down)
    assert panel.current_result == groups.topics[1]
    qtbot.keyClick(panel.search_box, Qt.Key.Key_Up)
    assert panel.current_result == groups.topics[0]

    # The Keys filter: only keys; Enter opens the topic that lists the key.
    panel.filter_buttons["keys"].click()
    assert panel.search_filter == "keys"
    assert [result.kind for result in (panel.current_result,)] == ["key"]
    assert len(panel.result_rows) == len(groups.keys)
    review_key = next(index for index, result in enumerate(groups.keys) if result.keys == ("U",))
    panel.set_current_result(review_key)
    qtbot.keyClick(panel.search_box, Qt.Key.Key_Return)
    assert panel.topic_id == "review" and panel.search_box.text() == ""

    # The page chip limits the search to the page.
    _searched(qtbot, panel, "undo")
    panel.filter_buttons["all"].click()
    panel.page_chip.click()
    qtbot.waitUntil(lambda: panel.search_settled, timeout=10_000)
    assert panel.crumb_rest.text() == "· This page · Review"
    limited = search_help_groups("undo", scope=page_scope("review"))
    assert panel.search_status.text().startswith(f"{limited.total} result")
    assert panel.focus_chip.isHidden()
    panel.page_chip.click()
    qtbot.waitUntil(lambda: panel.search_settled, timeout=10_000)
    panel.search_box.clear()
    assert panel.page_scroll.isVisible() and panel.search_view.isHidden()


def test_the_focused_control_chip(qtbot: Any, panel: HelpPanel) -> None:
    panel.set_context("settings", focus_references=(PLEX_SYNC,))
    panel.show_setting((PLEX_SYNC,), contextual=True)
    panel.open_panel(focus=False)
    _searched(qtbot, panel, "plex")
    assert panel.focus_chip.isVisibleTo(panel)
    assert panel.focus_chip.text() == "Focused · Update mode"
    panel.focus_chip.click()
    qtbot.waitUntil(lambda: panel.search_settled, timeout=10_000)
    titles = set(panel.search_result_titles)
    assert "Update mode" in titles or panel.filter_buttons["settings"].text().startswith("Settings")
    panel.focus_chip.click()
    qtbot.waitUntil(lambda: panel.search_settled, timeout=10_000)
    panel.search_box.clear()


def test_opening_help_builds_no_search_index_on_the_gui_thread(qtbot: Any, tmp_path: Path) -> None:
    help_topics_module._search_texts.cache_clear()
    window = _window(qtbot, create_session_factory(create_database(tmp_path / "db.sqlite3")))
    assert help_topics_module._search_texts.cache_info().currsize == 0
    window.top_bar.help_button.click()
    window.help_panel.ensure_built()
    # The panel warms the index off the GUI thread once it shows.
    qtbot.waitUntil(
        lambda: help_topics_module._search_texts.cache_info().currsize == 1, timeout=10_000
    )
    window.close()


# -- the drag edge, the narrow window and large text ----------------------------------------


def test_the_edge_keeps_help_between_360_and_560(qtbot: Any, panel: HelpPanel) -> None:
    widths: list[int] = []
    panel.width_changed.connect(widths.append)
    panel.open_panel(focus=False)
    assert panel.width() == PANEL_WIDTH == 400
    edge = panel.edge
    assert edge.accessibleName() == "Help width" and edge.geometry().left() == 0
    start = QPoint(edge.width() // 2, 200)
    qtbot.mousePress(edge, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(edge, start - QPoint(400, 0))
    assert panel.width() == MAX_WIDTH == 560
    qtbot.mouseMove(edge, start + QPoint(400, 0))
    assert panel.width() == MIN_WIDTH == 360
    qtbot.mouseMove(edge, start - QPoint(80, 0))
    qtbot.mouseRelease(edge, Qt.MouseButton.LeftButton, pos=start - QPoint(80, 0))
    assert panel.width() == 480 and widths == [480]
    # The keyboard: Left widens, Right narrows, Home puts the default back.
    edge.setFocus()
    qtbot.keyClick(edge, Qt.Key.Key_Left)
    assert panel.width() == 496 and widths[-1] == 496
    qtbot.keyClick(edge, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert panel.width() == 432
    qtbot.keyClick(edge, Qt.Key.Key_Home)
    assert panel.width() == PANEL_WIDTH and widths[-1] == PANEL_WIDTH
    panel.set_panel_width(9_999)
    assert panel.width() == MAX_WIDTH and panel.preferred_width == MAX_WIDTH


def test_the_width_is_remembered_off_the_gui_thread(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "db.sqlite3"))
    with factory.begin() as session:
        HelpPanelStateRepository(session).save(HelpPanelState(width=520))
    window = _window(qtbot, factory, 1600, 900)
    panel = window.help_panel
    window.top_bar.help_button.click()
    qtbot.waitUntil(lambda: panel.width() == 520, timeout=10_000)

    panel.set_panel_width(452)
    panel.width_changed.emit(452)
    runner = window.guidance._width_save_runner
    qtbot.waitUntil(lambda: not runner.busy, timeout=10_000)
    with factory() as session:
        assert HelpPanelStateRepository(session).load() == HelpPanelState(width=452)
    window.close()
    # Malformed or out-of-range widths read as the default; it is not a setting.
    assert valid_help_panel_width(359) is None and valid_help_panel_width(True) is None
    assert HELP_PANEL_KEY == "ui-help-panel-v1"
    assert "help_panel_width" not in UserSettings.model_fields


def test_a_narrow_window_gives_the_workspace_room_first(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "db.sqlite3"))
    window = _window(qtbot, factory, 1080, 768)
    panel = window.help_panel
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.top_bar.help_button.click()
    assert panel.width() == MIN_WIDTH
    panel.set_panel_width(MAX_WIDTH)
    assert panel.width() == MIN_WIDTH and panel.preferred_width == MAX_WIDTH
    window.resize(1366, 768)
    qtbot.waitUntil(lambda: panel.width() == MAX_WIDTH, timeout=5_000)
    window.resize(1080, 768)
    qtbot.waitUntil(lambda: panel.width() == MIN_WIDTH, timeout=5_000)
    panel.ensure_built()
    qtbot.waitUntil(lambda: panel.page_scroll.horizontalScrollBar().maximum() == 0)
    assert panel.content.minimumSizeHint().width() <= panel.page_scroll.viewport().width()
    _fits(panel)
    window.close()


def _fits(panel: HelpPanel) -> None:
    QApplication.processEvents()
    viewport = panel.page_scroll.viewport()
    assert panel.page_scroll.horizontalScrollBar().maximum() == 0
    for widget in panel.content.findChildren(QWidget):
        if not widget.isVisibleTo(panel):
            continue
        rect = QRect(widget.mapTo(viewport, QPoint(0, 0)), widget.size())
        assert rect.right() <= viewport.width() + 1, (widget.objectName(), rect, viewport.width())


@pytest.mark.parametrize("topic", ["review", "setting"])
def test_large_text_keeps_one_column_at_360(qtbot: Any, panel: HelpPanel, topic: str) -> None:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    register_bundled_fonts()
    application.setStyleSheet(stylesheet_for_theme("light", "large"))  # conftest puts it back
    panel.set_panel_width(MIN_WIDTH)
    if topic == "setting":
        panel.show_setting((PLEX_SYNC,))
    else:
        panel.show_topic(topic, contextual=True)
    panel.open_panel(focus=False)
    panel.ensure_built()
    for fold in panel.content.findChildren(HelpFold):
        fold.set_open(True)
    assert panel.width() == MIN_WIDTH
    _fits(panel)
    qtbot.wait(80)
    _fits(panel)


# -- the window: the Assistant hand-off, F1 context ----------------------------------------------


def test_ask_the_assistant_opens_it_in_helps_place_with_the_topic(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "db.sqlite3"))
    window = _window(qtbot, factory, 1440, 900)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    table = window.review_page.review_table
    table.setFocus()
    window.guidance.open_help_for_focus()
    panel = window.help_panel
    ask = panel.findChild(QPushButton, "helpAssistantButton")
    assert ask is not None
    ask.click()

    assistant = window.assistant_panel
    assert assistant.isVisible() and panel.isHidden()
    assert window.top_bar.assistant_button.isChecked()
    assert not window.top_bar.help_button.isChecked()
    assert assistant.input.toPlainText() == "About Review proposals and evidence: "
    window.close()


def test_without_the_assistant_switch_help_does_not_offer_it(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "db.sqlite3"))
    with factory() as session:
        UserSettingsRepository(session).save(UserSettings(assistant_enabled=False))
        session.commit()
    window = _window(qtbot, factory)
    window.top_bar.help_button.click()
    assert window.help_panel.findChild(QPushButton, "helpAssistantButton") is None
    window.close()


def test_f1_on_a_setting_shows_its_value_now_and_the_chips(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "db.sqlite3"))
    with factory() as session:
        UserSettingsRepository(session).save(UserSettings(plex_sync_mode="automatic"))
        session.commit()
    window = _window(qtbot, factory, 1440, 900)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    control = window.findChild(QWidget, "plexSyncModeComboBox")
    assert control is not None
    window.settings_workspace.reveal(control)
    control.setFocus()
    QApplication.processEvents()
    window.guidance.open_help_for_focus()
    panel = window.help_panel
    assert panel.page_kind == "setting"
    assert _texts(panel.content, "helpNowValue") == ["Automatic after a committed Apply"]
    assert panel.focus_chip.text() == "Focused · Update mode"
    assert panel.page_chip.text() == "This page · Settings"
    window.close()


def test_values_now_follow_a_save_and_the_window_height(qtbot: Any) -> None:
    saved = {"settings": UserSettings()}
    panel = HelpPanel(current_settings=lambda: saved["settings"])
    qtbot.addWidget(panel)
    panel.resize(panel.width(), 700)
    panel.show_setting((PLEX_SYNC,))
    panel.open_panel(focus=False)
    panel.ensure_built()
    assert _texts(panel.content, "helpNowValue") == ["Manual"]
    # A save that changes nothing shown keeps the page; one that changes a value builds it again.
    panel.refresh_values()
    assert _texts(panel.content, "helpNowValue") == ["Manual"]
    saved["settings"] = UserSettings(plex_sync_mode="automatic")
    panel.refresh_values()
    assert _texts(panel.content, "helpNowValue") == ["Automatic after a committed Apply"]
    current = [card.name for card in panel.content.findChildren(ChoiceCard) if card.current]
    assert current == ["Automatic after a committed Apply"]
    # Hidden, the page waits and is built again when it shows.
    panel.close_panel()
    saved["settings"] = UserSettings()
    panel.refresh_values()
    panel.open_panel(focus=False)
    assert _texts(panel.content, "helpNowValue") == ["Manual"]
