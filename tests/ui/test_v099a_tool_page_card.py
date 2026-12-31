"""0.9.9: the card that says how a step ended, in a narrow window and across a theme change, and
the mark of the table's current cell. Everything is synthetic.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QLabel,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)
from tests.ui.test_v099a_tool_page import _LabelTool, _Service
from tests.ui.tool_pages import audit, open_page

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme
from beatneat.ui.tool_status_line import OutcomeCard, Tone

_LONG = (
    "Repaired 2 files. 3 were left out: their files changed since the check, so BeatNeat did not "
    "touch them."
)


# The windows of a test: nothing else holds them.
_SHOWN: list[QWidget] = []


@pytest.fixture
def app() -> Iterator[QApplication]:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    register_bundled_fonts()
    before = application.styleSheet()
    yield application
    _SHOWN.clear()
    application.setStyleSheet(before)


def _card(qtbot: Any, width: int, text: str, tone: Tone, buttons: int = 2) -> OutcomeCard:
    """A card in a window of ``width``, with the focus, as after a write."""

    host = QWidget()
    qtbot.addWidget(host)
    _SHOWN.append(host)
    column = QVBoxLayout(host)
    column.setContentsMargins(0, 0, 0, 0)
    card = OutcomeCard()
    column.addWidget(card)
    column.addStretch(1)
    host.resize(width, 400)
    card.set_log(True)
    words = ("Open Duplicate albums", "Show them in Activity")[:buttons]
    card.show_outcome(text, tone, [(word, lambda: None) for word in words])
    host.show()
    host.activateWindow()
    qtbot.waitUntil(host.isActiveWindow)
    card.setFocus()
    qtbot.wait(30)
    return card


@pytest.mark.parametrize("size", ["medium", "large"])
def test_the_card_keeps_room_for_its_words_beside_its_buttons(
    qtbot: Any, app: QApplication, size: str
) -> None:
    """At 800 pixels two buttons left the message a column of one word."""

    app.setStyleSheet(stylesheet_for_theme("light", size))
    card = _card(qtbot, 780, _LONG, "ok")
    label = card.message_label
    line = label.fontMetrics().height()
    assert label.height() <= 5 * line, "it reads in a few lines"
    assert label.width() >= 30 * label.fontMetrics().averageCharWidth()
    assert label.height() >= label.heightForWidth(label.width()), "and shows all of them"
    assert card.minimumSizeHint().width() <= 640, "the page is never wider than its window"
    inside = card.rect()
    shown = [button for button in card.findChildren(QPushButton) if button.isVisible()]
    assert len(shown) == 4  # both of the result's, its log and Dismiss
    for button in shown:
        place = QRect(button.mapTo(card, QPoint(0, 0)), button.size())
        assert inside.contains(place) and button.width() >= button.sizeHint().width()


def test_a_short_message_needs_no_more_room_than_its_words(qtbot: Any, app: QApplication) -> None:
    app.setStyleSheet(stylesheet_for_theme("light"))
    card = _card(qtbot, 420, "Done.", "neutral", buttons=0)
    assert card.message_label.minimumWidth() <= 60


def _picture(card: OutcomeCard) -> QImage:
    return card.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)


@pytest.mark.parametrize("tone", ["neutral", "ok", "danger"])
@pytest.mark.parametrize(("first", "then"), [("light", "midnight"), ("midnight", "light")])
def test_an_open_card_follows_the_theme(
    qtbot: Any, app: QApplication, tone: Tone, first: str, then: str
) -> None:
    """It looks as one that opens in the new theme, and nothing of it moves."""

    app.setStyleSheet(stylesheet_for_theme(first))
    card = _card(qtbot, 780, "Repaired 2 files.", tone)
    before = card.size(), card.message_label.pos()
    app.setStyleSheet(stylesheet_for_theme(then))
    qtbot.wait(30)
    assert (card.size(), card.message_label.pos()) == before
    fresh = _card(qtbot, 780, "Repaired 2 files.", tone)
    card.window().activateWindow()
    qtbot.waitUntil(card.window().isActiveWindow)
    seen = _picture(card)
    fresh.window().activateWindow()
    qtbot.waitUntil(fresh.window().isActiveWindow)
    assert seen == _picture(fresh)


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_the_current_cell_has_a_frame_that_is_no_second_check_box(
    qtbot: Any, app: QApplication, tmp_path: Path, theme: str
) -> None:
    """The style drew the focus round the empty text beside the tick: a second, empty box."""

    app.setStyleSheet(stylesheet_for_theme(theme))
    # With the widths that the table has in the app.
    sessions = create_session_factory(create_database(tmp_path / "app.sqlite3"))
    page, _specs = open_page(qtbot, _Service(), _LabelTool(), session_factory=sessions)
    audit(qtbot, page, 5)
    table = page.table
    page.activateWindow()
    qtbot.waitUntil(page.isActiveWindow)
    focus = QColor(THEME_TOKENS[theme]["focus"]).rgb()
    for column in (0, 2):
        table.setCurrentCell(1, column)
        table.setFocus()
        qtbot.waitUntil(table.hasFocus)
        place = table.visualItemRect(table.item(1, column))  # type: ignore[arg-type]
        shot = table.viewport().grab(place).toImage()
        right, bottom = shot.width() - 1, shot.height() - 1
        middle = bottom // 2
        # The frame runs along the cell's own edge...
        assert {shot.pixel(0, middle), shot.pixel(right, middle)} == {focus}
        assert {shot.pixel(right // 2, 0), shot.pixel(right // 2, bottom)} == {focus}
        if column == 0:
            # ...and right of the tick there is nothing but the row's colour.
            tick = QRect(33, 3, shot.width() - 37, shot.height() - 6)
            colours = {
                shot.pixel(x, y)
                for x in range(tick.left(), tick.right())
                for y in range(tick.top(), tick.bottom())
            }
            assert len(colours) == 1
    # Without the focus of the keyboard the frame goes; the selected row stays marked.
    page.audit_button.setFocus(Qt.FocusReason.TabFocusReason)
    QApplication.sendPostedEvents(None, QEvent.Type.UpdateRequest)
    place = table.visualItemRect(table.item(1, 2))  # type: ignore[arg-type]
    assert table.viewport().grab(place).toImage().pixel(0, place.height() // 2) != focus


@pytest.mark.parametrize("theme", ["light", "midnight"])
@pytest.mark.parametrize(
    ("frame", "background"),
    [
        ("toolPageSummary", "raised"),
        ("toolPageScopeCard", "surface"),
        ("toolPageWhy", "surface"),
    ],
)
def test_what_a_tool_puts_in_a_card_shows_the_card_behind_it(
    qtbot: Any, app: QApplication, theme: str, frame: str, background: str
) -> None:
    """A tool's own label, check box or radio button drew a box in the window's colour."""

    app.setStyleSheet(stylesheet_for_theme(theme))
    card = QFrame()
    card.setObjectName(frame)
    qtbot.addWidget(card)
    column = QVBoxLayout(card)
    parts = [QLabel("A label"), QCheckBox("A check box"), QRadioButton("A radio button")]
    for part in parts:
        column.addWidget(part)
    card.resize(400, 200)
    card.show()
    note = QLabel("Why this row came back")
    note.setObjectName("toolPageWhyNote")
    column.addWidget(note)
    QApplication.sendPostedEvents()
    column.activate()
    shot = card.grab().toImage()
    if frame == "toolPageWhy":
        # The page's own note keeps its colour.
        corner = note.geometry().topLeft() + QPoint(4, note.height() // 2)
        assert shot.pixelColor(corner).name() == QColor(THEME_TOKENS[theme]["accent_bg"]).name()
    expected = QColor(THEME_TOKENS[theme][background]).name()
    for part in parts:
        corner = part.geometry().bottomRight()
        assert shot.pixelColor(corner.x() - 2, corner.y() - 1).name() == expected, part.text()


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_a_ticked_box_that_cannot_be_changed_shows_its_tick(
    qtbot: Any, app: QApplication, theme: str
) -> None:
    """Its mark had the colour of the box behind it, so it looked empty."""

    app.setStyleSheet(stylesheet_for_theme(theme))
    shots = []
    for checked in (True, False):
        box = QCheckBox("Always done")
        qtbot.addWidget(box)
        box.setChecked(checked)
        box.setEnabled(False)
        box.show()
        image = box.grab().toImage()
        shots.append([image.pixelColor(x, image.height() // 2) for x in range(3, 15)])
    ticked, empty = shots
    assert ticked != empty
    light = [colour.lightnessF() for colour in ticked]
    assert max(light) - min(light) > 0.3, "the mark stands out from its box"
