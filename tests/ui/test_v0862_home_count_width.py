"""0.8.62: Home's counts under "Also waiting for you" show whole at five digits and more.

In 0.8.61, the duplicate groups count "22,755" lost its first digit, after
0.8.60 had given each count the width of its text plus the label's contents margins. A count's
``tone`` (the damaged files' red) also matches the application's chip rule (``QLabel[tone=…]``,
``padding: 2px 6px``), so the count had a frame; and a QLabel with a frame and the default
indent (-1) lays its text out half an "x" narrower on its aligned side. Right-aligned, a count
whose column was exactly as wide as its text lost that much of its first digit, at every Text
size, while the label's width and its contents rect said the text fit.

These tests measure each count against the rect QLabel lays its text out in, in the label's own
font after the style sheet polished it, at every Text size in both themes, through a switch of
the window's keyed sheet, and in pixels: a count's ink in the card's capture is as wide as the
same text drawn unclipped. Synthetic counts only.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter
from PySide6.QtWidgets import QApplication, QLabel

from beatneat.ui.appearance import (
    TEXT_SIZE_CHOICES,
    apply_appearance,
    apply_window_appearance,
    install_window_appearance,
    keyed_window_stylesheet,
    set_application_style_sheet,
    window_restyler,
)
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.home_decisions import COUNT_COLUMN, DecisionsPanel
from beatneat.ui.theme import type_sizes

QUEUES = ("duplicates", "past_removals", "damaged", "intake", "checkup")
TEXT_SIZES = tuple(value for _name, value in TEXT_SIZE_CHOICES)
THEMES = ("light", "midnight")
LARGE_COUNTS = (22_755, 100_000, 1_234_567)


def _settle() -> None:
    for _ in range(6):
        QApplication.processEvents()


def _panel(qtbot: Any, qapp: QApplication, theme: str, text_size: str) -> DecisionsPanel:
    register_bundled_fonts()
    apply_appearance(qapp, theme, text_size)
    panel = DecisionsPanel()
    qtbot.addWidget(panel)
    panel.resize(1000, 1400)
    panel.show()
    _settle()
    return panel


def _set_queues(panel: DecisionsPanel, counts: Mapping[str, int | None]) -> None:
    for key, count in counts.items():
        if key == "damaged":
            panel.set_damaged(count, 0)
        elif key == "checkup":
            panel.set_checkup(count, None)
        else:
            panel.set_queue(key, count)
    _settle()


def _shown_numbers(panel: DecisionsPanel) -> dict[str, QLabel]:
    numbers = {}
    for key, row in panel.queue_rows().items():
        number = row.findChild(QLabel, "homeDecisionQueueNumber")
        assert number is not None, key
        if row.isVisibleTo(panel):
            numbers[key] = number
    return numbers


def _text_room(label: QLabel) -> int:
    """The width QLabel lays its text out in: its contents rect, less its margin on both sides
    and its indent on the aligned side (Qt: an indent of -1 on a label with a frame is half the
    width of an "x" less the margin)."""

    room = label.contentsRect().width() - 2 * label.margin()
    indent = label.indent()
    if indent < 0 and label.frameWidth():
        indent = label.fontMetrics().horizontalAdvance("x") // 2 - label.margin()
    sides = label.alignment() & (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignRight)
    if indent > 0 and sides != Qt.AlignmentFlag(0):
        room -= indent
    return room


def _assert_whole(number: QLabel, context: object) -> None:
    """The count's text fits where QLabel draws it, in the label's font after polish."""

    number.ensurePolished()
    text = number.text()
    assert text and "…" not in text and not number.wordWrap(), context
    advance = number.fontMetrics().horizontalAdvance(text)
    exact = math.ceil(QFontMetricsF(number.font()).horizontalAdvance(text))
    assert max(advance, exact) <= number.contentsRect().width(), (context, text)
    room = _text_room(number)
    assert max(advance, exact) <= room, (context, text, exact, room)
    elided = number.fontMetrics().elidedText(text, Qt.TextElideMode.ElideLeft, room)
    assert elided == text, (context, text, elided)


def _ink_width(image: QImage, rect: QRect) -> int:
    """The width of the ink in ``rect`` of ``image`` (device pixels): the columns with a pixel
    far from the rect's top-left pixel, the background."""

    background = image.pixelColor(rect.topLeft())
    columns = []
    for x in range(rect.left(), rect.right() + 1):
        for y in range(rect.top(), rect.bottom() + 1):
            colour = image.pixelColor(x, y)
            distance = (
                abs(colour.red() - background.red())
                + abs(colour.green() - background.green())
                + abs(colour.blue() - background.blue())
            )
            if distance > 180:
                columns.append(x)
                break
    return columns[-1] - columns[0] + 1 if columns else 0


def _unclipped_ink_width(number: QLabel, ratio: float, background: QColor) -> int:
    """The ink width of the count's text drawn with nothing to clip it."""

    font = QFont(number.font())
    advance = QFontMetricsF(font).horizontalAdvance(number.text())
    width, height = math.ceil(advance) + 40, number.height() + 20
    image = QImage(math.ceil(width * ratio), math.ceil(height * ratio), QImage.Format.Format_RGB32)
    image.setDevicePixelRatio(ratio)
    image.fill(background)
    painter = QPainter(image)
    painter.setFont(font)
    painter.setPen(number.palette().color(number.foregroundRole()))
    box = QRectF(20, 10, advance, number.height())
    painter.drawText(box, Qt.AlignmentFlag.AlignRight, number.text())
    painter.end()
    return _ink_width(image, QRect(0, 0, image.width(), image.height()))


def _assert_drawn_whole(panel: DecisionsPanel, number: QLabel, context: object) -> None:
    """In the card's capture, the count's ink is as wide as its text drawn unclipped."""

    capture = panel.grab()
    ratio = capture.devicePixelRatio()
    image = capture.toImage().convertToFormat(QImage.Format.Format_RGB32)
    corner = number.mapTo(panel, QPoint(0, 0))
    rect = QRect(
        round(corner.x() * ratio),
        round(corner.y() * ratio),
        math.floor(number.width() * ratio),
        math.floor(number.height() * ratio),
    )
    background = image.pixelColor(rect.topLeft())
    drawn = _ink_width(image, rect)
    expected = _unclipped_ink_width(number, ratio, background)
    assert expected > 0, context
    # One device pixel either way: the text's position within its pixel.
    assert drawn >= expected - 1, (context, number.text(), drawn, expected)


def _assert_one_column(panel: DecisionsPanel, numbers: dict[str, QLabel], context: object) -> None:
    """The counts keep one column: one width, their right edges (where they align) in line."""

    assert len({number.width() for number in numbers.values()}) == 1, context
    rights = {number.mapTo(panel, QPoint(number.width(), 0)).x() for number in numbers.values()}
    assert len(rights) == 1, (context, rights)
    lefts = {number.mapTo(panel, QPoint(0, 0)).x() for number in numbers.values()}
    assert len(lefts) == 1, (context, lefts)


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("text_size", TEXT_SIZES)
def test_counts_of_five_digits_and_more_show_whole_at_every_text_size_in_both_themes(
    qtbot: Any, qapp: QApplication, text_size: str, theme: str
) -> None:
    panel = _panel(qtbot, qapp, theme, text_size)
    heading = type_sizes(text_size)["heading"]
    for count in LARGE_COUNTS:
        _set_queues(panel, dict.fromkeys(QUEUES, count))
        numbers = _shown_numbers(panel)
        assert set(numbers) == set(QUEUES), count
        for key, number in numbers.items():
            context = (theme, text_size, key, count)
            assert number.text() == f"{count:,}", context
            if key != "past_removals":
                # The label's own font after polish: the style sheet's display face, bold, at
                # this Text size's heading size (the sub row's count is the body size).
                assert number.font().pointSizeF() == pytest.approx(heading), context
                assert number.font().weight() == QFont.Weight.DemiBold, context
            _assert_whole(number, context)
            _assert_drawn_whole(panel, number, context)
        _assert_one_column(panel, numbers, (theme, text_size, count))
    # Mixed counts: one column as wide as the widest count, every count whole.
    mixed = {
        "duplicates": 22_755,
        "past_removals": 1_494,
        "damaged": 100_000,
        "intake": 1_234_567,
        "checkup": 7,
    }
    _set_queues(panel, mixed)
    numbers = _shown_numbers(panel)
    for key, number in numbers.items():
        _assert_whole(number, (theme, text_size, key, mixed[key]))
        _assert_drawn_whole(panel, number, (theme, text_size, key, mixed[key]))
    _assert_one_column(panel, numbers, (theme, text_size, "mixed"))


@pytest.mark.parametrize("text_size", TEXT_SIZES)
def test_a_count_that_grows_after_the_card_is_shown_stays_whole(
    qtbot: Any, qapp: QApplication, text_size: str
) -> None:
    panel = _panel(qtbot, qapp, "light", text_size)
    _set_queues(panel, {"duplicates": 1_494, "past_removals": 7})
    numbers = _shown_numbers(panel)
    first = numbers["duplicates"].width()
    for key, number in numbers.items():
        _assert_whole(number, (text_size, key, "first"))
    _assert_one_column(panel, numbers, (text_size, "first"))
    # The duplicate groups grow from four digits to five, then to seven, while shown.
    for count in (22_755, 1_234_567):
        _set_queues(panel, {"duplicates": count})
        numbers = _shown_numbers(panel)
        assert numbers["duplicates"].text() == f"{count:,}"
        for key, number in numbers.items():
            _assert_whole(number, (text_size, key, count))
            _assert_drawn_whole(panel, number, (text_size, key, count))
        _assert_one_column(panel, numbers, (text_size, count))
    assert numbers["duplicates"].width() > first
    # Back to small counts: the column at its narrowest again, so the words don't move.
    _set_queues(panel, {"duplicates": 7})
    assert {number.width() for number in _shown_numbers(panel).values()} == {COUNT_COLUMN}


def test_a_switch_of_the_windows_text_size_or_theme_keeps_the_counts_whole(
    qtbot: Any, qapp: QApplication
) -> None:
    """The window's keyed sheet (production): a switch restyles the shown card in turns."""

    register_bundled_fonts()
    install_window_appearance(qapp, "light", "medium")
    set_application_style_sheet(qapp, keyed_window_stylesheet("light", "medium"))
    panel = DecisionsPanel()
    qtbot.addWidget(panel)
    panel.resize(1000, 1400)
    panel.show()
    _settle()
    _set_queues(panel, {"duplicates": 1_494, "past_removals": 7, "intake": 100_000})
    _set_queues(panel, {"duplicates": 22_755})
    for theme in THEMES:
        for text_size in TEXT_SIZES:
            apply_window_appearance(panel, theme, text_size)
            window_restyler(panel).finish_now()
            _settle()
            numbers = _shown_numbers(panel)
            heading = type_sizes(text_size)["heading"]
            assert numbers["duplicates"].font().pointSizeF() == pytest.approx(heading)
            for key, number in numbers.items():
                _assert_whole(number, (theme, text_size, key))
                _assert_drawn_whole(panel, number, (theme, text_size, key))
            _assert_one_column(panel, numbers, (theme, text_size))
