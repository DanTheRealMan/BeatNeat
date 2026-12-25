"""0.9.9: Home's Running and next card measures itself by the style that it shows.

A lane that changes its divider (side by side: a line on its left, stacked: a line on top) takes
the room of the new line at once, not at the next theme switch. An icon's room follows the font
that the style sheet and the Text size give its label. The window switched to another theme was
one pixel shorter than the window started in it (test_v0835a_theme_switch_in_turns, on Linux).
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import permutations
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QFrame, QMainWindow, QVBoxLayout, QWidget

from beatneat.ui.appearance import (
    apply_window_appearance,
    install_window_appearance,
    keyed_window_stylesheet,
    set_application_style_sheet,
    window_restyler,
)
from beatneat.ui.home_running import LANES_FROM, IconLabel, Lane, RunningPanel
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.theme_restyle import key_style


@pytest.fixture
def application() -> Iterator[QApplication]:
    instance = QApplication.instance()
    assert isinstance(instance, QApplication)
    before = instance.styleSheet()
    set_application_style_sheet(instance, stylesheet_for_theme("light", "medium"))
    yield instance
    style = key_style(instance)
    if style is not None:
        style.keys = style.base_keys
    set_application_style_sheet(instance, before)


def _card(qtbot: Any, *widgets: QWidget) -> QFrame:
    card = QFrame()
    card.setObjectName("homeRunningJobs")
    layout = QVBoxLayout(card)
    for widget in widgets:
        layout.addWidget(widget)
    qtbot.addWidget(card)
    card.show()
    QApplication.processEvents()
    return card


def _room(widget: QWidget) -> tuple[int, int, int, int]:
    margins = widget.contentsMargins()
    return margins.left(), margins.top(), margins.right(), margins.bottom()


@pytest.mark.parametrize(
    ("dividers", "room"),
    [
        (("left",), (1, 0, 0, 0)),
        (("top",), (0, 1, 0, 0)),
        (("top", "left"), (1, 0, 0, 0)),
        (("left", "top"), (0, 1, 0, 0)),
        (("left", "top", "none"), (0, 0, 0, 0)),
    ],
)
def test_a_lane_has_the_room_of_the_divider_it_shows(
    qtbot: Any, application: QApplication, dividers: tuple[str, ...], room: tuple[int, ...]
) -> None:
    lane = Lane("next", "Next", "arrow")
    card = _card(qtbot, lane)
    for divider in dividers:
        lane.set_divider(divider)
    assert card.isVisible() and _room(lane) == room
    # A theme switch tells every widget that its style changed: nothing moves.
    QCoreApplication.sendEvent(lane, QEvent(QEvent.Type.StyleChange))
    assert _room(lane) == room


def test_the_lanes_of_the_card_follow_its_width(qtbot: Any, application: QApplication) -> None:
    panel = RunningPanel()
    qtbot.addWidget(panel)
    panel.show()
    lanes = (panel.now_lane, panel.next_lane, panel.later_lane)
    wide = ("left", (1, 0, 0, 0))
    stacked = ("top", (0, 1, 0, 0))
    for width, expected in (
        (LANES_FROM + 400, wide),
        (500, stacked),
        (LANES_FROM + 400, wide),
    ):
        panel.resize(width, 400)
        panel._follow_width()
        QApplication.processEvents()
        assert [(lane.property("divider"), _room(lane)) for lane in lanes] == [
            ("none", (0, 0, 0, 0)),
            expected,
            expected,
        ]


def _icons_have_their_room(labels: list[IconLabel]) -> None:
    for label in labels:
        box = _room(label)[2]  # the style sheet's padding and border
        assert _room(label)[0] == box + label._icon_side() + label.ICON_GAP, label.objectName()
        assert label.width() >= label.sizeHint().width(), label.objectName()


def _icons() -> list[IconLabel]:
    names = ("homeRunLaneIcon", "homeRunSoonIcon", "homeRunBadge")
    return [IconLabel("", "clock", name=name) for name in names]


# Small to Large: the label is still narrower than the bigger icon needs when its style changes.
SIZES = list(permutations(("small", "medium", "large"), 2))


@pytest.mark.parametrize(("before", "after"), SIZES)
def test_an_icons_room_follows_the_whole_sheets_text_size(
    qtbot: Any, application: QApplication, before: str, after: str
) -> None:
    set_application_style_sheet(application, stylesheet_for_theme("light", before))
    labels = _icons()
    card = _card(qtbot, *labels)
    _icons_have_their_room(labels)
    set_application_style_sheet(application, stylesheet_for_theme("light", after))
    QApplication.processEvents()
    assert card.isVisible()
    _icons_have_their_room(labels)


@pytest.mark.parametrize(("before", "after"), SIZES)
def test_an_icons_room_follows_the_windows_text_size(
    qtbot: Any, application: QApplication, before: str, after: str
) -> None:
    """The switch as the application does it, in turns (``ui/theme_restyle.py``)."""

    install_window_appearance(application, "light", before)
    set_application_style_sheet(application, keyed_window_stylesheet("light", before))
    window = QMainWindow()
    qtbot.addWidget(window)
    labels = _icons()
    window.setCentralWidget(_card(qtbot, *labels))
    window.show()
    QApplication.processEvents()
    apply_window_appearance(window, "midnight", after)
    qtbot.waitUntil(lambda: not window_restyler(window).active, timeout=10_000)
    QApplication.processEvents()
    _icons_have_their_room(labels)


def test_an_icons_room_follows_a_font_of_its_own(qtbot: Any, application: QApplication) -> None:
    labels = _icons()
    card = _card(qtbot, *labels)
    for label in labels:
        font = label.font()
        font.setPointSizeF(font.pointSizeF() * 2)
        label.setFont(font)
    QApplication.processEvents()
    assert card.isVisible()
    _icons_have_their_room(labels)
