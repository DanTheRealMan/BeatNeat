"""Related destinations use the same guide content and order as the contents tree."""

from typing import Any, cast

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from beatneat.ui.action_icons import decorate_action_buttons
from beatneat.ui.documentation_related_widgets import related_widget
from beatneat.ui.documentation_workspace import GUIDE_FOOTERS, DocumentationWorkspace
from beatneat.ui.theme import stylesheet_for_theme


@pytest.mark.parametrize("section", ["library", "fingerprinting"])
def test_related_buttons_keep_their_own_content_after_decoration(qtbot: Any, section: str) -> None:
    panel = related_widget(GUIDE_FOOTERS[section], lambda _section: None)
    qtbot.addWidget(panel)
    decorate_action_buttons(panel)

    buttons = panel.findChildren(QPushButton)
    assert {button.objectName() for button in buttons} == {
        "documentationRelatedCard",
        "documentationRelatedPrevious",
        "documentationRelatedNext",
        "documentationRelatedWord",
    }
    assert all(button.icon().isNull() for button in buttons)
    for card in panel.findChildren(QPushButton, "documentationRelatedCard"):
        # The tile and chevron belong to the card, outside the text in the middle.
        assert sum(not label.pixmap().isNull() for label in card.findChildren(QLabel)) == 2


_WIDE = 1600


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_next_link_fits_its_styled_title_until_the_row_is_too_narrow(
    qtbot: Any, theme: str
) -> None:
    section = QFrame()
    qtbot.addWidget(section)
    section.setObjectName("documentationSection")
    panel = related_widget(GUIDE_FOOTERS["fingerprinting"], lambda _section: None)
    QVBoxLayout(section).addWidget(panel)
    section.setStyleSheet(stylesheet_for_theme(theme, "large"))
    # Wide enough for the styled title in any installed font; the check is that it is
    # sized from the styled font, not that one font fits a given width.
    section.setFixedWidth(_WIDE)
    section.show()
    qtbot.waitExposed(section)

    button = panel.findChild(QPushButton, "documentationRelatedNext")
    assert button is not None
    label = button.findChild(QLabel, "documentationRelatedNextTitle")
    assert label is not None
    title = button.accessibleName()
    assert label.width() >= label.fontMetrics().horizontalAdvance(title)
    assert label.text() == title

    section.setFixedWidth(300)
    qtbot.waitUntil(lambda: label.text().endswith("…"))
    assert button.accessibleName() == title
    section.setFixedWidth(_WIDE)
    qtbot.waitUntil(lambda: label.text() == title)


def test_review_footer_has_keyboard_links_and_reflows(qtbot: Any) -> None:
    guide = DocumentationWorkspace()
    qtbot.addWidget(guide)
    guide.setStyleSheet(stylesheet_for_theme("light"))
    guide.resize(1366, 768)
    guide.show()
    guide.open_section("review")
    guide.build_all()

    panel = next(
        widget
        for widget in guide.findChildren(QWidget, "documentationRelated")
        if widget.property("sectionId") == "review"
    )
    cards = panel.findChildren(QPushButton, "documentationRelatedCard")
    assert [card.property("sectionId") for card in cards[:2]] == ["apply", "activity"]
    assert all(card.toolTip().strip() for card in cards)
    for card in cards:
        summary = card.findChild(QLabel, "documentationRelatedSummary")
        assert summary is not None and summary.text()
        assert summary.height() >= summary.fontMetrics().height()
        assert card.rect().contains(summary.geometry())

    groups = panel.findChild(QWidget, "documentationRelatedGroups")
    assert groups is not None
    grid = groups.layout()
    assert isinstance(grid, QGridLayout)

    def second_group_position() -> tuple[int, int]:
        row, column, _, _ = cast(tuple[int, int, int, int], grid.getItemPosition(1))
        return row, column

    qtbot.waitUntil(lambda: second_group_position() == (0, 1))
    panel.setFixedWidth(420)
    qtbot.waitUntil(lambda: second_group_position() == (1, 0))
    panel.setFixedWidth(680)
    qtbot.waitUntil(lambda: second_group_position() == (0, 1))

    next_button = panel.findChild(QPushButton, "documentationRelatedNext")
    assert next_button is not None
    next_label = next_button.findChild(QLabel, "documentationRelatedNextTitle")
    assert next_label is not None and next_label.text().startswith("Next:")
    assert next_button.rect().contains(next_label.geometry())
    assert next_button.property("sectionId") == "reviewer-decisions"
    next_button.setFocus()
    qtbot.keyClick(next_button, Qt.Key.Key_Space)
    assert guide.contents.currentItem().data(0, Qt.ItemDataRole.UserRole) == "reviewer-decisions"

    chip = next(
        button
        for button in panel.findChildren(QPushButton, "documentationRelatedWord")
        if button.text() == "Held"
    )
    chip.click()
    assert guide.contents.currentItem().data(0, Qt.ItemDataRole.UserRole) == "glossary/state-words"
