"""0.9.13: Activity opened again. All its rows got their look and their places at once then: with
250 rows the window stood still for up to 1.5 s."""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from time import sleep
from typing import Any

import pytest
from PySide6.QtCore import QEventLoop, QPoint, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QStackedWidget, QWidget

from beatneat.application.activity_feed import ActivityEntry
from beatneat.ui import activity_workspace, duplicate_why_panel
from beatneat.ui.activity_workspace import (
    BLOCK_ROWS,
    ActivityCallbacks,
    ActivityRow,
    ActivityWorkspace,
)
from beatneat.ui.duplicate_why_panel import WrapLabel

ROWS = 120
LONG = "A_song_with_a_very_long_name_(live)_" * 6


@pytest.fixture
def pages(qtbot: Any) -> Iterator[QStackedWidget]:
    callbacks = ActivityCallbacks(
        refresh=lambda: None,
        undo=lambda _entry: None,
        revoke=lambda _entry: None,
        resume_scan=lambda _entry: None,
        load_detail=lambda _entry: None,
        open_journal=lambda _tab: None,
        settle_interrupted=lambda: None,
        open_interrupted_in_review=lambda: None,
    )
    stack = QStackedWidget()
    qtbot.addWidget(stack)
    activity = ActivityWorkspace(QLabel("journal"), callbacks)
    activity.incremental = True
    stack.addWidget(activity)
    stack.addWidget(QWidget())
    stack.resize(1000, 800)
    stack.show()
    yield stack


def _feed(rows: int = ROWS) -> list[ActivityEntry]:
    now = datetime.now(UTC)
    return [
        ActivityEntry(
            key=f"row:{number}",
            kind="write",
            filters=("file_changes",),
            title=f"Wrote 3 tracks of Album {number}",
            detail=f"{LONG} · backups verified",
            at=now - timedelta(minutes=number),
            first_at=now - timedelta(minutes=number),
            writes_files=True,
            journal="file",
        )
        for number in range(rows)
    ]


def _a_while(milliseconds: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def _turns(activity: ActivityWorkspace) -> list[int]:
    """How many rows each turn of the window builds, from now on."""

    turns: list[int] = []
    build = activity._continue_render
    activity._render_timer.timeout.disconnect()

    def turn() -> None:
        before = len(activity.rows())
        build()
        turns.append(len(activity.rows()) - before)

    activity._render_timer.timeout.connect(turn)
    return turns


def _built_behind(qtbot: Any, pages: QStackedWidget) -> ActivityWorkspace:
    """Activity, left while its rows were being built: now they all are."""

    activity = pages.widget(0)
    assert isinstance(activity, ActivityWorkspace)
    activity.set_feed(_feed(), datetime.now(UTC))
    pages.setCurrentIndex(1)
    qtbot.waitUntil(lambda: not activity.rendering(), timeout=30_000)
    return activity


def _in_view(activity: ActivityWorkspace) -> list[str]:
    """The rows that the view shows, and where."""

    view = activity.scroll_area.viewport()
    return [
        f"{row.entry.key} at {place}"
        for row in activity.rows()
        if row.isVisible()
        and -row.height() < (place := row.mapTo(view, QPoint(0, 0)).y()) < view.height()
    ]


def _built_at_once(qtbot: Any, like: ActivityWorkspace) -> ActivityWorkspace:
    """The same list, built in one go in a page that shows."""

    other = ActivityWorkspace(QLabel("journal"), like._callbacks)
    qtbot.addWidget(other)
    other.resize(like.size())
    other.show()
    other.set_feed(list(like._entries), datetime.now(UTC))
    _at_rest(other)
    return other


def _at_rest(activity: ActivityWorkspace) -> None:
    """Wait until every row has its height."""

    bar = activity.scroll_area.verticalScrollBar()
    heights = [-1]
    while len(heights) < 3 or len(set(heights[-3:])) > 1:
        _a_while(60)
        heights.append(bar.maximum())


def test_behind_another_page_one_row_is_built_in_a_turn(qtbot: Any, pages: QStackedWidget) -> None:
    activity = pages.widget(0)
    assert isinstance(activity, ActivityWorkspace)
    activity.set_feed(_feed(), datetime.now(UTC))
    assert activity.rendering()
    pages.setCurrentIndex(1)
    turns = _turns(activity)
    qtbot.waitUntil(lambda: not activity.rendering(), timeout=30_000)
    assert max(turns) == 1
    assert [row.entry.key for row in activity.rows()] == [f"row:{n}" for n in range(ROWS)]


def test_the_rows_wait_while_another_page_opens(qtbot: Any, pages: QStackedWidget) -> None:
    activity = pages.widget(0)
    assert isinstance(activity, ActivityWorkspace)
    activity.set_feed(_feed(), datetime.now(UTC))
    pages.setCurrentIndex(1)
    # An opening: turn after turn, each of them long.
    opening = QTimer()
    opening.timeout.connect(lambda: sleep(0.06))
    opening.start(1)
    built = len(activity.rows())
    _a_while(600)
    assert len(activity.rows()) - built <= 1
    opening.stop()
    qtbot.waitUntil(lambda: len(activity.rows()) > built + 3, timeout=10_000)


def test_opened_again_only_the_rows_in_view_are_there_at_once(
    qtbot: Any, pages: QStackedWidget
) -> None:
    activity = _built_behind(qtbot, pages)
    fitted = []
    fit = ActivityRow._fit_height
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ActivityRow, "_fit_height", lambda row: (fitted.append(row), fit(row))[1])
        pages.setCurrentIndex(0)
    shown = [sum(row.isVisible() for row in activity.rows())]
    assert 0 < shown[0] <= 2 * BLOCK_ROWS and not fitted
    bar = activity.scroll_area.verticalScrollBar()
    length, top = bar.maximum(), _in_view(activity)

    # The other blocks follow, one in a turn, and nothing moves.
    bring = activity._bring
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            activity,
            "_bring",
            lambda shelf: (bring(shelf), shown.append(sum(r.isVisible() for r in activity.rows()))),
        )
        qtbot.waitUntil(lambda: shown[-1] == ROWS, timeout=10_000)
    assert max(later - before for before, later in pairwise(shown)) <= BLOCK_ROWS
    _at_rest(activity)
    room = _built_at_once(qtbot, activity)
    assert length == bar.maximum() == room.scroll_area.verticalScrollBar().maximum() > 0
    assert top == _in_view(activity) == _in_view(room)
    for place in (0, bar.maximum() // 2, bar.maximum()):
        bar.setValue(place)
        room.scroll_area.verticalScrollBar().setValue(place)
        _a_while(30)
        assert activity.scroll_area.grab().toImage() == room.scroll_area.grab().toImage()


def test_scrolling_tab_and_a_link_reach_rows_that_are_still_away(
    qtbot: Any, pages: QStackedWidget
) -> None:
    activity = _built_behind(qtbot, pages)
    bar = activity.scroll_area.verticalScrollBar()
    rows = activity.rows()

    def opened() -> None:
        pages.setCurrentIndex(1)
        pages.setCurrentIndex(0)
        activity._render_timer.stop()
        assert not rows[60].isVisible() and not rows[-1].isVisible()

    opened()
    bar.setValue(bar.maximum())
    assert rows[-1].isVisible() and _in_view(activity)[-1].startswith(f"row:{ROWS - 1} ")
    bar.setValue(0)

    opened()
    last = max(number for number, row in enumerate(rows) if row.isVisible())
    rows[last].setFocus()
    for _ in range(20):
        activity.focusNextPrevChild(True)
        if activity.focused_row() == f"row:{last + 1}":
            break
    assert activity.focused_row() == f"row:{last + 1}" and rows[last + 1].isVisible()
    rows[0].setFocus()

    opened()
    activity._reveal(rows[60])
    assert rows[60].isVisible() and activity.focused_row() == "row:60"


def test_the_row_in_view_stays_when_the_window_got_another_width(
    qtbot: Any, pages: QStackedWidget
) -> None:
    activity = _built_behind(qtbot, pages)
    pages.setCurrentIndex(0)
    qtbot.waitUntil(lambda: all(row.isVisible() for row in activity.rows()), timeout=10_000)
    bar = activity.scroll_area.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    pages.setCurrentIndex(1)
    pages.resize(640, 800)
    pages.setCurrentIndex(0)
    _a_while(0)
    first = _in_view(activity)[0].split(" at ")[0]
    qtbot.waitUntil(lambda: all(row.isVisible() for row in activity.rows()), timeout=10_000)
    _at_rest(activity)
    assert _in_view(activity)[0].split(" at ")[0] == first
    room = _built_at_once(qtbot, activity)
    assert bar.maximum() == room.scroll_area.verticalScrollBar().maximum()
    bar.setValue(0)
    assert activity.scroll_area.grab().toImage() == room.scroll_area.grab().toImage()


def test_a_closed_row_has_only_what_it_shows(qtbot: Any, pages: QStackedWidget) -> None:
    activity = _built_behind(qtbot, pages)
    pages.setCurrentIndex(0)
    first, second = activity.rows()[:2]
    for row in (first, second):
        assert not [part for part in row.findChildren(QWidget) if part.isHidden()]
    qtbot.waitUntil(lambda: all(row.isVisible() for row in activity.rows()), timeout=10_000)

    # Opened, Tab goes from its button through what it shows to the next row.
    first.set_expanded(True)
    assert first.expanded and first.journal_button.isVisible()
    first.expand_button.setFocus()
    activity.focusNextPrevChild(True)
    assert QApplication.focusWidget() is first.journal_button
    activity.focusNextPrevChild(True)
    assert QApplication.focusWidget() is second
    first.set_expanded(False)
    assert not first.expanded and not first.journal_button.isVisible()


def test_a_feed_that_arrives_behind_another_page(qtbot: Any, pages: QStackedWidget) -> None:
    activity = pages.widget(0)
    assert isinstance(activity, ActivityWorkspace)
    pages.setCurrentIndex(1)
    activity.set_feed(_feed(), datetime.now(UTC))
    assert activity.rendering()
    # A link to a row builds the rows up to it at once, on another page too.
    activity.finish_render("row:40")
    assert activity.row("row:40") is not None and activity.row("row:41") is None
    pages.setCurrentIndex(0)
    qtbot.waitUntil(
        lambda: not activity.rendering() and all(row.isVisible() for row in activity.rows()),
        timeout=20_000,
    )
    assert len(activity.rows()) == ROWS


def _height(label: WrapLabel, width: int) -> int:
    """What the label needs at a width, measured anew."""

    fresh = WrapLabel(label.objectName(), label)
    fresh.setFont(label.font())
    fresh.set_words(label.words())
    return fresh.heightForWidth(width)


def test_a_label_measures_its_words_once_for_each_width(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    measured: list[int] = []
    whole: Callable[[WrapLabel, int], str] = WrapLabel._break

    def counted(label: WrapLabel, room: int) -> str:
        measured.append(room)
        return whole(label, room)

    monkeypatch.setattr(duplicate_why_panel.WrapLabel, "_break", counted)
    parent = QWidget()
    qtbot.addWidget(parent)
    label = activity_workspace._SongLabel("activityRowDetail", parent)
    label.resize(300, 20)
    label.set_words(LONG)
    measured.clear()
    heights = [label.heightForWidth(width) for width in (300, 180, 300, 180, 300)]
    assert heights == [heights[0], heights[1]] * 2 + [heights[0]] and heights[1] > heights[0]
    assert len(measured) <= 2

    # New words or another font are measured anew.
    label.set_words(LONG * 2)
    assert label.heightForWidth(300) == _height(label, 300) > heights[0]
    font = label.font()
    font.setPointSize(font.pointSize() * 2)
    before = label.sizeHint().width()
    label.setFont(font)
    assert label.heightForWidth(300) == _height(label, 300)
    assert label.sizeHint().width() > before


def test_a_label_keeps_what_it_measured_at_a_few_widths_only(qtbot: Any) -> None:
    parent = QWidget()
    qtbot.addWidget(parent)
    label = activity_workspace._SongLabel("activityRowDetail", parent)
    label.set_words(LONG)
    widths = range(120, 520, 7)  # the border of the window is dragged
    heights = [label.heightForWidth(width) for width in widths]
    assert len(label._measured) <= 16
    assert heights == [_height(label, width) for width in widths]
