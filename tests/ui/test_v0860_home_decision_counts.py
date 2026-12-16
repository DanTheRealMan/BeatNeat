"""0.8.60: Home's Your decisions shows every count whole.

Under "Also waiting for you" the counts sat in a 52 px column, and four-digit counts such as
1,494, 2,208, 2,080 and 7,722 lost their first digit. Each count column is now as wide as the
widest count it shows, in the font the counts have now, and the rows keep one column. The
stages' counts on the vertical path follow the same rule. Where the card is too narrow for a
row's button beside its count and words, the button takes a line of its own.
"""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from beatneat.ui.appearance import apply_appearance
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.home_decisions import COMPACT_WIDTH, MINIMUM_WIDTH, DecisionsPanel

# 0.8.63: and the files an older version of the integrity audit checked. 0.8.64: and the BPM and
# key suggestions the overnight measurement left to review.
QUEUES = (
    "duplicates",
    "past_removals",
    "damaged",
    "outdated",
    "measured_suggestions",
    "intake",
    "checkup",
)
COUNTS = (0, 7, 1_494, 22_208, 1_234_567, None)
TEXT_SIZES = ("medium", "large")


def _settle() -> None:
    for _ in range(6):
        QApplication.processEvents()


def _panel(qtbot: Any, qapp: QApplication, text_size: str, width: int) -> DecisionsPanel:
    register_bundled_fonts()
    apply_appearance(qapp, "light", text_size)
    panel = DecisionsPanel()
    qtbot.addWidget(panel)
    panel.resize(width, 1400)
    panel.show()
    _settle()
    return panel


def _set_queues(panel: DecisionsPanel, counts: dict[str, int | None]) -> None:
    for key, count in counts.items():
        if key == "damaged":
            panel.set_damaged(count, 0)
        elif key == "checkup":
            panel.set_checkup(count, None)
        else:
            panel.set_queue(key, count)
    _settle()


def _numbers(panel: DecisionsPanel) -> dict[str, QLabel]:
    numbers = {}
    for key, row in panel.queue_rows().items():
        number = row.findChild(QLabel, "homeDecisionQueueNumber")
        assert number is not None, key
        numbers[key] = number
    return numbers


def _words(row: QWidget) -> QLabel:
    words = row.findChild(QLabel, "homeDecisionQueueWords")
    assert words is not None
    return words


def _whole(number: QLabel) -> bool:
    # 0.8.62: against the rect QLabel lays the text out in, not the label's width: its contents
    # rect less its margin and, by default once it has a frame, half an "x" of indent on the
    # aligned side (which cut off part of "22,755"; test_v0862_home_count_width.py).
    room = number.contentsRect().width() - 2 * number.margin()
    indent = number.indent()
    if indent < 0 and number.frameWidth():
        indent = number.fontMetrics().horizontalAdvance("x") // 2 - number.margin()
    return room - max(0, indent) >= number.fontMetrics().horizontalAdvance(number.text())


@pytest.mark.parametrize("text_size", TEXT_SIZES)
def test_every_queue_count_is_whole_and_the_counts_keep_one_column(
    qtbot: Any, qapp: QApplication, text_size: str
) -> None:
    panel = _panel(qtbot, qapp, text_size, 1000)
    for count in COUNTS:
        _set_queues(panel, dict.fromkeys(QUEUES, count))
        rows = panel.queue_rows()
        numbers = _numbers(panel)
        # A queue at 0, or not read yet, drops out; the others show the count whole.
        assert all(row.isHidden() == (not count) for row in rows.values()), count
        if count:
            assert {number.text() for number in numbers.values()} == {f"{count:,}"}
            assert all(_whole(number) for number in numbers.values()), count
        assert len({number.width() for number in numbers.values()}) == 1, count
    # Mixed counts: the column is as wide as the widest, and every row's count is whole.
    _set_queues(
        panel,
        {
            "duplicates": 7,
            "past_removals": 1_494,
            "damaged": 22_208,
            "intake": 1_234_567,
            "checkup": None,
        },
    )
    numbers = _numbers(panel)
    shown = [numbers[key] for key in ("duplicates", "past_removals", "damaged", "intake")]
    assert all(_whole(number) for number in shown)
    assert len({number.width() for number in numbers.values()}) == 1
    widest = max(number.fontMetrics().horizontalAdvance(number.text()) for number in shown)
    assert numbers["duplicates"].width() >= widest
    # Small counts keep the column at its narrowest, so the words don't move for them.
    _set_queues(panel, dict.fromkeys(QUEUES, 7))
    assert {number.width() for number in _numbers(panel).values()} == {52}


@pytest.mark.parametrize("text_size", TEXT_SIZES)
@pytest.mark.parametrize("width", [1000, COMPACT_WIDTH - 40])
def test_every_stage_count_is_whole(
    qtbot: Any, qapp: QApplication, text_size: str, width: int
) -> None:
    panel = _panel(qtbot, qapp, text_size, width)
    stages = (panel.review_stage, panel.approved_stage, panel.written_stage)
    # Before the first read the counts say so ("—"), never a false 0.
    assert {stage.number.text() for stage in stages} == {"—"}
    assert all(_whole(stage.number) for stage in stages)
    for count in COUNTS:
        if count is None:
            panel.set_written(None, 7)
        else:
            panel.set_pipeline(count, count)
            panel.set_written(count, 7)
        _settle()
        assert panel.compact == (width < COMPACT_WIDTH)
        assert all(_whole(stage.number) for stage in stages), count
        if panel.compact:
            # On the vertical path the stages' counts share one column.
            assert len({stage.number.width() for stage in stages}) == 1, count


@pytest.mark.parametrize("text_size", TEXT_SIZES)
@pytest.mark.parametrize("width", [MINIMUM_WIDTH, 400, COMPACT_WIDTH - 1])
def test_rows_still_fit_the_narrow_and_compact_card(
    qtbot: Any, qapp: QApplication, text_size: str, width: int
) -> None:
    panel = _panel(qtbot, qapp, text_size, 1000)
    panel.set_pipeline(1_234_567, 1_234_567)
    panel.set_written(1_234_567, 7)
    _set_queues(panel, dict.fromkeys(QUEUES, 1_234_567))
    panel.resize(width, 1400)
    # The arrangement follows the width one pass of the event loop after the resize.
    qtbot.waitUntil(lambda: panel.compact)
    _settle()
    for key, row in panel.queue_rows().items():
        number = row.findChild(QLabel, "homeDecisionQueueNumber")
        button = row.findChild(QPushButton)
        assert number is not None and button is not None
        assert _whole(number), (key, width)
        assert button.width() >= button.sizeHint().width(), (key, width)
        assert button.x() >= 0 and button.geometry().right() < row.width(), (key, width)
        words = _words(row).geometry()
        assert words.left() > number.geometry().right(), (key, width)
        # Beside the words, or on a line of its own under them.
        assert button.x() > words.right() or button.y() > words.bottom(), (key, width)
    for stage in (panel.review_stage, panel.approved_stage, panel.written_stage):
        assert _whole(stage.number), (stage.key, width)
        button = stage.button
        if button is not None and not button.isHidden():
            assert button.width() >= button.sizeHint().width(), (stage.key, width)
            assert button.geometry().right() < stage.width(), (stage.key, width)
    # Wide again: every button is back beside its words.
    panel.resize(1000, 1400)
    qtbot.waitUntil(lambda: not panel.compact)
    _settle()
    for row in panel.queue_rows().values():
        button = row.findChild(QPushButton)
        assert button is not None and button.x() > _words(row).geometry().right()
    assert not any(stage.stacked for stage in (panel.review_stage, panel.written_stage))


def test_a_larger_text_size_widens_the_column(qtbot: Any, qapp: QApplication) -> None:
    panel = _panel(qtbot, qapp, "medium", 1000)
    _set_queues(panel, dict.fromkeys(QUEUES, 7_722))
    medium = _numbers(panel)["duplicates"].width()
    apply_appearance(qapp, "light", "large")
    numbers = _numbers(panel)
    qtbot.waitUntil(lambda: all(_whole(number) for number in numbers.values()))
    assert len({number.width() for number in numbers.values()}) == 1
    assert numbers["duplicates"].width() >= medium
