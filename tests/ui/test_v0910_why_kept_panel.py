"""0.9.10: the panel "Why this copy is kept" at every width, by keyboard and in both themes."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QVBoxLayout, QWidget
from tests.duplicate_group_fixtures import CASES, DOWNLOAD, HELD, SAMPLER, STANDARD, audited

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.duplicate_why import WhyView, why_view
from beatneat.ui.duplicate_why_panel import DuplicateWhyPanel, WrapLabel, steps_text
from beatneat.ui.duplicates_presenter import group_view
from beatneat.ui.duplicates_workspace import DuplicatesCallbacks, DuplicatesWorkspace
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.theme import stylesheet_for_theme

THEMES = ("midnight", "light")
WIDTHS = (300, 480, 600)


@pytest.fixture(params=("medium", "large"))
def size(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture(params=THEMES)
def styled(request: pytest.FixtureRequest, qapp: QApplication, size: str) -> Iterator[str]:
    sheet = qapp.styleSheet()
    register_bundled_fonts()
    qapp.setStyleSheet(stylesheet_for_theme(request.param, size))
    yield request.param
    qapp.setStyleSheet(sheet)


def _views() -> dict[str, WhyView]:
    views = {
        name: why_view(case(), held=HELD if name == "blocked" else "")
        for name, case in CASES.items()
    }
    views["cleared"] = why_view(CASES["owner"](), unchecked=frozenset({DOWNLOAD.path}))
    return views


def _settled() -> None:
    for _ in range(4):
        QApplication.processEvents()


def _place(qtbot: Any, width: int) -> tuple[QScrollArea, DuplicateWhyPanel]:
    """The panel in a scroll area whose inside is as wide as the panel's own place."""

    area = QScrollArea()
    qtbot.addWidget(area)
    area.setWidgetResizable(True)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    inside = QWidget()
    layout = QVBoxLayout(inside)
    layout.setContentsMargins(0, 0, 0, 0)
    panel = DuplicateWhyPanel(inside)
    layout.addWidget(panel)
    layout.addStretch(1)
    area.setWidget(inside)
    area.resize(width, 700)
    area.show()
    qtbot.waitExposed(area)
    return area, panel


def _cut(panel: DuplicateWhyPanel) -> list[str]:
    """The words that have less room than they need."""

    cut = [
        label.words()
        for label in panel.findChildren(WrapLabel)
        if label.isVisible() and label.heightForWidth(label.width()) > label.height()
    ]
    for button in (panel.steps_button, panel.settings_link, panel.more_removed):
        if button.isVisible() and button.heightForWidth(button.width()) > button.height():
            cut.append(button.text())
    for table in panel.steps_tables:
        if table.isVisible() and table.verticalScrollBar().maximum() > 0:
            cut.append(table.accessibleName())
    for part in panel.findChildren(QWidget):
        if part.isVisible() and not isinstance(part.parent(), QScrollArea):
            right = part.mapTo(panel, QPoint(part.width(), 0)).x()
            if right > panel.width():
                cut.append(f"{part.objectName()} ends at {right} of {panel.width()}")
    return cut


@pytest.mark.parametrize("width", WIDTHS)
def test_nothing_is_cut_and_nothing_scrolls_sideways(qtbot: Any, styled: str, width: int) -> None:
    area, panel = _place(qtbot, width)
    for name, view in _views().items():
        for opened in (False, True):
            panel.set_steps_open(opened)
            panel.show_view(view)
            _settled()
            assert area.horizontalScrollBar().maximum() == 0, (name, opened)
            assert _cut(panel) == [], (name, opened)


@pytest.mark.parametrize("width", WIDTHS)
def test_the_bars_start_at_zero_on_one_scale(qtbot: Any, width: int) -> None:
    _area, panel = _place(qtbot, width)
    panel.show_view(why_view(CASES["owner"]()))
    _settled()
    picture = panel.removed_rows[1].picture
    assert picture is not None and picture.bars
    mine, kept = (side.bar for side in picture.sides)
    assert mine is not None and kept is not None
    assert (mine.share, kept.share) == (0.5, 1.0)
    assert mine.width() == kept.width()
    assert mine.mapTo(panel, QPoint(0, 0)).x() == kept.mapTo(panel, QPoint(0, 0)).x()
    if width == 300:  # The label stands above, and the bar takes the whole width.
        assert mine.width() >= panel.removed_rows[1].reason.width() - 24  # its frame
        assert picture.sides[0].label.y() < mine.y()


def test_two_pictures_stand_in_line_after_every_change_of_width(qtbot: Any, styled: str) -> None:
    area, panel = _place(qtbot, 700)
    panel.show_view(why_view(CASES["owner"]()))
    starts = set()
    for width in (700, 300, 700):
        area.resize(width, 700)
        _settled()
        if width == 700:
            for row in panel.removed_rows[:2]:
                assert row.picture is not None
                side = row.picture.sides[0]
                starts.add((side.bar or side.value).mapTo(panel, QPoint(0, 0)).x())
    assert len(starts) == 1, starts


def test_a_name_that_decided_shows_as_two_values_not_as_bars(qtbot: Any) -> None:
    _area, panel = _place(qtbot, 600)
    panel.show_view(why_view(CASES["owner"]()))
    _settled()
    picture = panel.removed_rows[0].picture
    assert picture is not None and not picture.bars
    assert [side.value.words() for side in picture.sides] == [
        "Neon Atlas - Afterglow.mp3",
        "01 - Afterglow.mp3",
    ]


def test_the_copies_are_one_tab_stop_with_up_and_down(qtbot: Any) -> None:
    _area, panel = _place(qtbot, 480)
    panel.show_view(why_view(CASES["owner"]()))
    panel.activateWindow()
    _settled()
    rows = panel.rows
    assert len(rows) == 4
    assert [row.focusPolicy() == Qt.FocusPolicy.StrongFocus for row in rows] == [
        True,
        False,
        False,
        False,
    ]
    rows[0].setFocus()
    qtbot.keyClick(rows[0], Qt.Key.Key_Down)
    qtbot.keyClick(rows[1], Qt.Key.Key_Down)
    qtbot.waitUntil(lambda: rows[2].hasFocus())
    assert rows[2].focusPolicy() == Qt.FocusPolicy.StrongFocus
    assert rows[0].focusPolicy() == Qt.FocusPolicy.ClickFocus
    qtbot.keyClick(rows[2], Qt.Key.Key_Up)
    qtbot.waitUntil(lambda: rows[1].hasFocus())
    qtbot.keyClick(rows[1], Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert QApplication.clipboard().text() == rows[1].accessibleName()


def test_a_screen_reader_hears_one_sentence_for_each_copy(qtbot: Any) -> None:
    _area, panel = _place(qtbot, 480)
    for name, view in _views().items():
        panel.show_view(view)
        assert [row.accessibleName() for row in panel.rows] == [
            copy.spoken for copy in (*view.kept, *view.removed)
        ][: len(panel.rows)], name
        assert all(row.accessibleName().endswith((".", "!", "?")) for row in panel.rows), name
    panel.show_view(why_view(CASES["owner"]()))
    panel.set_steps_open(True)
    (table,) = [table for table in panel.steps_tables if not table.isHidden()]
    assert table.accessibleName() == "How the 3 MP3 files were compared, from the top"
    lines = table.accessibleDescription().splitlines()
    assert lines[:2] == ["01 - Afterglow: You keep.", "Neon Atlas - Afterglow: Remove."]
    assert "Bit rate: 1 copy out. 01 - Afterglow: 128 kbps" in " ".join(lines)
    assert "64 kbps (out)" in table.accessibleDescription()


def test_all_words_can_be_selected(qtbot: Any) -> None:
    _area, panel = _place(qtbot, 480)
    panel.set_steps_open(True)
    panel.show_view(why_view(CASES["folder"]()))
    _settled()
    labels = [label for label in panel.findChildren(QLabel) if label.isVisible() and label.text()]
    assert len(labels) > 8
    for label in labels:
        flags = label.textInteractionFlags()
        assert flags & Qt.TextInteractionFlag.TextSelectableByMouse, label.text()
    flags = panel.steps_tables[0].textInteractionFlags()
    assert flags & Qt.TextInteractionFlag.TextSelectableByKeyboard


def test_a_long_name_breaks_after_its_parts_and_copies_without_marks(
    qtbot: Any, qapp: QApplication
) -> None:
    _area, panel = _place(qtbot, 300)
    panel.show_view(why_view(CASES["long_names"]()))
    _settled()
    place = panel.removed_rows[0].place
    assert "\u200b" in place.text() and "\u200b" not in place.words()
    place.setSelection(0, len(place.text()))
    qtbot.keyClick(place, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert qapp.clipboard().text() == place.words()


def test_five_removed_copies_show_then_the_rest_on_demand(qtbot: Any) -> None:
    _area, panel = _place(qtbot, 480)
    view = why_view(CASES["thirty"]())
    panel.show_view(view)
    _settled()
    assert len(view.removed) == 28
    assert len([row for row in panel.removed_rows if row.isVisible()]) == 5
    assert panel.more_removed.isVisible() and panel.more_removed.text() == "Show 23 more copies"
    panel.more_removed.click()
    _settled()
    assert len([row for row in panel.removed_rows if row.isVisible()]) == 28
    assert not panel.more_removed.isVisible()
    assert panel.focusWidget() is panel.removed_rows[5]
    # The same group stays open after its plan was read; another group starts short again.
    panel.show_view(view, same_group=True)
    assert len(panel.rows) == 30
    panel.show_view(why_view(CASES["owner"]()))
    assert len(panel.rows) == 4 and not panel.more_removed.isVisible()


def test_another_group_reuses_the_rows(qtbot: Any) -> None:
    _area, panel = _place(qtbot, 480)
    panel.show_view(why_view(CASES["owner"]()))
    before = [id(row) for row in (*panel.kept_rows, *panel.removed_rows)]
    count = len(panel.findChildren(QWidget))
    for _ in range(5):
        panel.show_view(why_view(CASES["folder"]()))
        panel.show_view(why_view(CASES["owner"]()))
    assert [id(row) for row in (*panel.kept_rows, *panel.removed_rows)] == before
    assert len(panel.findChildren(QWidget)) == count


@pytest.mark.parametrize("size", ["medium"], indirect=True)
def test_the_steps_take_the_colours_of_the_theme(qtbot: Any, qapp: QApplication, size: str) -> None:
    del size
    sheet = qapp.styleSheet()
    try:
        seen = {}
        qapp.setStyleSheet(stylesheet_for_theme("midnight", "medium"))
        _area, panel = _place(qtbot, 600)
        panel.set_steps_open(True)
        panel.show_view(why_view(CASES["owner"]()))
        for theme in THEMES:
            qapp.setStyleSheet(stylesheet_for_theme(theme, "medium"))
            _settled()
            tokens = theme_tokens(panel)
            shown = panel.steps_tables[0].toHtml().lower()
            assert tokens["accent2"].lower() in shown and tokens["accent_bg"].lower() in shown
            seen[theme] = shown
        assert seen["midnight"] != seen["light"]
    finally:
        qapp.setStyleSheet(sheet)


def test_a_narrow_table_of_steps_becomes_a_list(qtbot: Any) -> None:
    _area, panel = _place(qtbot, 700)
    panel.set_steps_open(True)
    view = why_view(CASES["owner"]())
    panel.show_view(view)
    _settled()
    (table,) = [table for table in panel.steps_tables if table.isVisible()]
    assert not table.as_list(table.width())
    assert "Step" in table.toPlainText()
    _narrow, small = _place(qtbot, 300)
    small.set_steps_open(True)
    small.show_view(view)
    _settled()
    (steps,) = [table for table in small.steps_tables if table.isVisible()]
    assert steps.as_list(steps.width())
    text = steps.toPlainText()
    assert "Bit rate" in text and "afterglow: 64 kbps" in text and "Decides" in text
    # The values have the whole width, also under the result.
    assert steps.toHtml().count('colspan="2"') > len([s for s in view.rounds[0].steps if s.values])
    # The same lines for a screen reader in both forms.
    assert table.accessibleDescription() == steps.accessibleDescription()
    assert steps.accessibleDescription() == steps_text(view.rounds[0])


def test_the_links_answer_the_pointer_and_the_keyboard(qtbot: Any) -> None:
    _area, panel = _place(qtbot, 480)
    panel.show_view(why_view(CASES["owner"]()))
    _settled()
    assert panel.steps_button.text() == "Show every step"
    assert not panel.steps_box.isVisible()
    with qtbot.waitSignal(panel.steps_toggled) as toggled:
        qtbot.keyClick(panel.steps_button, Qt.Key.Key_Space)
    assert toggled.args == [True]
    assert panel.steps_box.isVisible() and panel.steps_button.text() != "Show every step"
    with qtbot.waitSignal(panel.settings_requested):
        panel.settings_link.click()
    where = QPoint(3, 3)
    QApplication.sendEvent(
        panel.settings_link,
        QEnterEvent(where, where, panel.settings_link.mapToGlobal(where)),
    )
    assert not panel.settings_link.grab().isNull()
    QApplication.sendEvent(panel.settings_link, QEvent(QEvent.Type.Leave))


# -- the page -------------------------------------------------------------------------------------


@pytest.fixture
def factory(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "test.sqlite3")
    try:
        yield create_session_factory(engine)
    finally:
        engine.dispose()


def _page(qtbot: Any, factory: SessionFactory) -> DuplicatesWorkspace:
    page = DuplicatesWorkspace(factory, DuplicatesCallbacks())
    qtbot.addWidget(page)
    return page


def test_the_opened_steps_are_remembered(qtbot: Any, factory: SessionFactory) -> None:
    page = _page(qtbot, factory)
    assert not page.comparison.why.steps_open  # Closed the first time.
    page.comparison.show_group(group_view(CASES["owner"](), format_duration=str))
    page.comparison.why.steps_button.click()
    page.flush_layout_preferences()
    again = _page(qtbot, factory)
    assert again.comparison.why.steps_open
    again.comparison.show_group(group_view(CASES["owner"](), format_duration=str))
    assert not again.comparison.why.steps_box.isHidden()
    again.comparison.why.steps_button.click()
    again.flush_layout_preferences()
    assert not _page(qtbot, factory).comparison.why.steps_open


def test_the_cards_use_the_panels_short_reasons(qtbot: Any, factory: SessionFactory) -> None:
    view = group_view(CASES["owner"](), format_duration=str)
    page = _page(qtbot, factory)
    page.comparison.show_group(view)
    by_path = {copy.path: copy.reason for copy in view.copies}
    assert by_path[SAMPLER.path] == "Same quality as the MP3 you keep. The file name decides."
    assert by_path[DOWNLOAD.path] == "Lower bit rate than the MP3 you keep."
    shown = {row.copy.path: row.reason.words() for row in page.comparison.why.rows}
    assert shown[SAMPLER.path] == by_path[SAMPLER.path]


def test_a_large_group_makes_only_the_cards_it_shows(qtbot: Any, factory: SessionFactory) -> None:
    page = _page(qtbot, factory)
    page.resize(1100, 760)
    page.show_compared(True)
    page.show()
    page.comparison.show_group(group_view(CASES["thirty"](), format_duration=str))
    _settled()
    cards = page.comparison.cards
    assert len(cards) == 30
    assert sum(card.built for card in cards) < 6
    # Select a deferred copy through the list, even when the rows have been sorted.
    last = cards[-1]
    assert not last.built
    table = page.comparison.copy_table
    row = next(i for i in range(table.rowCount()) if table.item(i, 0).toolTip() == last.copy.path)
    table.setCurrentCell(row, 0)
    _settled()
    assert last.built and last.isVisible()
    path = PureWindowsPath(last.copy.path)
    name = last.findChild(QLabel, "duplicateCopyFile")
    folder = last.findChild(QLabel, "duplicateCopyHeading")
    assert name.isVisible() and name.text() == path.name
    assert folder.isVisible() and folder.text() == " / ".join(path.parts[-3:-1])
    assert name.toolTip() == folder.toolTip() == last.copy.path
    assert sum(card.built for card in cards) < 6


def test_an_empty_choice_shows_no_panel(qtbot: Any) -> None:
    _area, panel = _place(qtbot, 480)
    panel.show_view(None)
    assert not panel.isVisible() and panel.rows == []
    copies = [STANDARD, replace(DOWNLOAD, kbps=128, measured=None)]
    panel.show_view(why_view(audited(copies)))
    assert panel.isVisible() and len(panel.rows) == 2
