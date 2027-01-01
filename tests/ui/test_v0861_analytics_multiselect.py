"""0.8.61: Analytics charts open exactly what they count, and several marks open together.

On the QC library (``tests/unit/application/analytics_qc_support``), in the main window:

* every mark of every Library chart opens Library with exactly the chart's count (tracks; the
  count line says how many albums or artists for an album or artist chart; bytes for space),
  on the Tracks page even when the Library last showed the Albums view;
* Ctrl+click (Cmd+click on a Mac: Qt reports Command as Control) or Space selects marks, which
  are hatched and outlined; Esc clears them; a plain click still opens one mark; Enter, the
  card's "Open N selected in Library" button or the menu (right-click, Menu key, Shift+F10,
  long press) opens them together, and the Library lists the tracks of any of them, each mark a
  chip removed on its own;
* the "Clicking a chart" setting makes a plain click select (double-click or Enter opens);
* the chart's table selects several rows with the chart.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QContextMenuEvent, QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton
from sqlalchemy import func, select
from tests.unit.application.analytics_qc_support import qc_library

from beatneat.application.library_analytics import TABS
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import _inventory_filter_expression
from beatneat.ui.charts import SELECT_MODIFIER, ChartCard, ChartView
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

LIBRARY_TABS = ("overview", "collection", "formats", "lengths", "time", "genres", "artists")


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    engine = create_database(tmp_path / "inventory.sqlite3")
    roots = qc_library(engine, tmp_path)
    return create_session_factory(engine), roots


@pytest.fixture
def window(qtbot: Any, seeded: Any) -> Any:
    factory, _roots = seeded
    opened = MainWindow(factory)
    qtbot.addWidget(opened)
    opened.resize(1440, 960)
    opened.show()
    yield opened
    opened.close()


def _analytics(window: MainWindow, tab: str) -> Any:
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace = window.analytics_workspace
    workspace.show_tab(tab)
    workspace.complete()
    QApplication.processEvents()
    return workspace


def _card(window: MainWindow, metric: str) -> ChartCard:
    for card in window.analytics_workspace.findChildren(ChartCard):
        if card.metric_id == metric:
            return card
    raise AssertionError(f"no card for {metric}")


def _mark_index(view: ChartView, key: str) -> int:
    result = view.result
    assert result is not None
    for index, mark in enumerate(view.marks()):
        if result.rows[mark.row].key == key:
            return index
    raise AssertionError(f"no mark {key}")


def _click(view: ChartView, index: int, modifier: Qt.KeyboardModifier | None = None) -> None:
    point = view.marks()[index].target.center().toPoint()
    QTest.mouseClick(
        view, Qt.MouseButton.LeftButton, modifier or Qt.KeyboardModifier.NoModifier, point
    )


def _listed_bytes(window: MainWindow) -> int:
    c = InventoryRecordModel
    where = _inventory_filter_expression(window.inventory_model.inventory_filter)
    with window._session_factory() as session:
        return int(session.scalar(select(func.coalesce(func.sum(c.size_bytes), 0)).where(where)))


def _decade_rows(window: MainWindow) -> dict[str, float]:
    card = _card(window, "tracks_by_decade")
    assert card.result is not None
    return {row.key: float(row.values[0] or 0) for row in card.result.rows}


def test_every_mark_of_every_library_chart_lists_its_count_in_library(
    window: MainWindow,
) -> None:
    checked = 0
    for tab in LIBRARY_TABS:
        spec = next(item for item in TABS if item.tab == tab)
        for metric in spec.metrics:
            workspace = _analytics(window, tab)
            page = workspace.page(tab)
            if metric not in page.cards:
                continue
            card = page.cards[metric]
            result = card.result
            assert result is not None, metric
            for index, row in enumerate(result.rows):
                drill = row.drill
                if not drill or drill.get("kind") != "library" or not drill.get("facet"):
                    continue
                _analytics(window, tab)
                card._mark_activated(index, 0)
                assert window.current_workspace() == Workspace.LIBRARY
                assert window.library_workspace.library_view == "tracks"
                unit = row.unit or result.unit
                count_line = window.library_page.inventory_filter_count.text()
                value = row.values[0] or 0
                where = (metric, row.key)
                if unit == "tracks":
                    assert window.inventory_model.total_rows == value, where
                    assert count_line.startswith(f"{int(value)} of "), (where, count_line)
                elif unit == "bytes":
                    assert _listed_bytes(window) == value, where
                elif unit in {"albums", "artists"}:
                    noun = unit[:-1] if int(value) == 1 else unit
                    assert count_line.endswith(f"· {int(value):,} {noun}"), (where, count_line)
                elif metric == "longest_tracks":
                    assert window.inventory_model.total_rows == 1, where
                checked += 1
    assert checked > 120


def test_a_drill_down_from_the_albums_view_shows_the_tracks(window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_workspace.show_library_view("albums")
    assert window.library_workspace.library_view == "albums"
    _analytics(window, "time")
    card = _card(window, "tracks_by_decade")
    index = _mark_index(card.view, "1950")
    card._mark_activated(card.view.marks()[index].row, 0)
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.library_workspace.library_view == "tracks", "the filtered tracks are shown"
    assert window.inventory_model.total_rows == 7


def test_ctrl_click_selects_marks_that_open_together_with_removable_chips(
    window: MainWindow,
) -> None:
    _analytics(window, "time")
    decades = _decade_rows(window)
    card = _card(window, "tracks_by_decade")
    view = card.view
    fifties, sixties = _mark_index(view, "1950"), _mark_index(view, "1960")
    _click(view, fifties, Qt.KeyboardModifier.ControlModifier)
    _click(view, sixties, Qt.KeyboardModifier.ControlModifier)
    assert window.current_workspace() == Workspace.ANALYTICS, "Ctrl+click does not open"
    assert view.is_selected(fifties) and view.is_selected(sixties)
    assert card.selection_bar.isVisibleTo(card)
    assert card.open_selection_button.text() == "Open 2 selected in Library"
    assert "2 selected: 1950s, 1960s" in card.selection_label.text()
    assert "2 selected" in view.accessibleDescription()
    # Ctrl+click again takes a mark out.
    _click(view, sixties, Qt.KeyboardModifier.ControlModifier)
    assert not view.is_selected(sixties) and card.selection_count() == 1
    _click(view, sixties, Qt.KeyboardModifier.ControlModifier)
    card.open_selection_button.click()
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.inventory_model.total_rows == decades["1950"] + decades["1960"]
    label = window.library_workspace.analytics_filter_label.text()
    assert label == "From Analytics: Tracks by decade: 1950s, 1960s"
    chips = window.library_workspace.analytics_chips
    assert list(chips) == ["facet:0", "facet:1"]
    assert window.library_workspace.analytics_chip_row.isVisibleTo(window.library_workspace)
    assert chips["facet:0"].accessibleName() == "Remove 1950s"
    assert chips["facet:0"].minimumHeight() >= 24
    chips["facet:0"].click()
    assert window.inventory_model.total_rows == decades["1960"]
    assert (
        window.library_workspace.analytics_filter_label.text()
        == "From Analytics: Tracks by decade: 1960s"
    )
    # One part left: Clear removes it (no chips row for one part).
    assert not window.library_workspace.analytics_chip_row.isVisibleTo(window.library_workspace)
    window.library_workspace.analytics_filter_clear.click()
    assert not window.library_workspace.analytics_filter_chip.isVisibleTo(window.library_workspace)


def test_refresh_keeps_the_search_and_hidden_checks(window: MainWindow) -> None:
    workspace = _analytics(window, "time")
    for menu in (workspace.genres_choice, workspace.folders_choice):
        menu.search.setText("rock")
        menu.set_choices([("a", "Rock", 11), ("b", "Jazz", 9)], {"b"})
        assert not menu.list.item(0).isHidden()
        assert menu.list.item(1).isHidden()
        assert menu.chosen() == ["b"]
        menu.search.clear()
        assert not menu.list.item(1).isHidden()
        assert menu.chosen() == ["b"]


def test_filter_row_filters_are_chips_too(window: MainWindow, seeded: Any) -> None:
    _factory, (outer, _inner, _second) = seeded
    workspace = _analytics(window, "time")
    from beatneat.domain.analytics import AnalyticsFilters

    workspace.set_filters(AnalyticsFilters(folders=(str(outer),), genres=("Rock",)))
    card = _card(window, "tracks_by_decade")
    view = card.view
    _click(view, _mark_index(view, "1950"), Qt.KeyboardModifier.ControlModifier)
    _click(view, _mark_index(view, "1900"), Qt.KeyboardModifier.ControlModifier)
    shown = card.result
    assert shown is not None
    expected = sum(row.values[0] or 0 for row in shown.rows if row.key in {"1950", "1900"})
    card.open_selection()
    assert window.inventory_model.total_rows == expected
    chips = window.library_workspace.analytics_chips
    assert [chip.text().split("  ")[0] for chip in chips.values()] == [
        "1950s",
        "1900s",
        f"Folder: {outer}",
        "Genre: Rock",
    ]
    chips["genre:0"].click()
    assert "Genre" not in window.library_workspace.analytics_filter_label.text()
    assert window.inventory_model.total_rows >= expected


def test_a_plain_click_still_opens_one_mark_and_esc_clears_the_selection(
    window: MainWindow,
) -> None:
    _analytics(window, "time")
    decades = _decade_rows(window)
    card = _card(window, "tracks_by_decade")
    view = card.view
    _click(view, _mark_index(view, "1900"), Qt.KeyboardModifier.ControlModifier)
    view.setFocus()
    QTest.keyClick(view, Qt.Key.Key_Escape)
    assert card.selection_count() == 0 and not card.selection_bar.isVisibleTo(card)
    _click(view, _mark_index(view, "1950"))
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.inventory_model.total_rows == decades["1950"]


def test_keyboard_moves_selects_opens_and_opens_the_menu(window: MainWindow) -> None:
    _analytics(window, "time")
    decades = _decade_rows(window)
    card = _card(window, "tracks_by_decade")
    view = card.view
    view.setFocus()
    QTest.keyClick(view, Qt.Key.Key_Home)
    QTest.keyClick(view, Qt.Key.Key_Space)
    QTest.keyClick(view, Qt.Key.Key_Right)
    QTest.keyClick(view, Qt.Key.Key_Space)
    assert [row for row, _series in view.selected_marks()] == [0, 1]
    # The Menu key and Shift+F10 open the chart's menu at the focused mark.
    QTest.keyClick(view, Qt.Key.Key_Menu)
    menu = card.context_menu
    assert menu is not None
    texts = [action.text() for action in menu.actions()]
    assert texts == ["Deselect 1910s", "Open 2 selected in Library", "Clear selection"]
    menu.close()
    view._menu_at = 0.0
    QTest.keyClick(view, Qt.Key.Key_F10, Qt.KeyboardModifier.ShiftModifier)
    assert card.context_menu is not menu and card.context_menu is not None
    card.context_menu.close()
    QTest.keyClick(view, Qt.Key.Key_Return)
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.inventory_model.total_rows == decades["1900"] + decades["1910"]


def test_the_right_click_and_long_press_menus(window: MainWindow, qtbot: Any) -> None:
    _analytics(window, "time")
    card = _card(window, "tracks_by_decade")
    view = card.view
    index = _mark_index(view, "1950")
    point = view.marks()[index].target.center().toPoint()
    QApplication.sendEvent(
        view,
        QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, view.mapToGlobal(point)),
    )
    menu = card.context_menu
    assert menu is not None
    actions = {action.text(): action for action in menu.actions()}
    assert list(actions) == ["Select 1950s", "Open selected in Library", "Clear selection"]
    assert not actions["Open selected in Library"].isEnabled()
    actions["Select 1950s"].trigger()
    assert view.is_selected(index)
    menu.close()
    # A long press (touch, a one-button mouse) opens the same menu; its release is no click.
    other = _mark_index(view, "1960")
    point = view.marks()[other].target.center().toPoint()
    view._menu_at = 0.0
    press = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(point),
        QPointF(view.mapToGlobal(point)),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(view, press)
    qtbot.waitUntil(lambda: card.context_menu is not menu, timeout=3000)
    long_menu = card.context_menu
    assert long_menu is not None
    assert next(action.text() for action in long_menu.actions()) == "Select 1960s"
    release = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(point),
        QPointF(view.mapToGlobal(point)),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(view, release)
    assert window.current_workspace() == Workspace.ANALYTICS, "the release opened nothing"
    long_menu.close()


def test_the_select_setting_makes_a_plain_click_select(window: MainWindow) -> None:
    workspace = _analytics(window, "time")
    decades = _decade_rows(window)
    workspace.set_plain_click_selects(True)
    card = _card(window, "tracks_by_decade")
    view = card.view
    assert view.plain_click_selects
    _click(view, _mark_index(view, "1950"))
    _click(view, _mark_index(view, "1960"))
    assert window.current_workspace() == Workspace.ANALYTICS
    assert [card.result.rows[row].key for row, _s in view.selected_marks()] == ["1960"]  # type: ignore[union-attr]
    _click(view, _mark_index(view, "1950"), Qt.KeyboardModifier.ControlModifier)
    assert card.selection_count() == 2
    tip = view.tooltip_html(_mark_index(view, "1950"))
    assert "double-click to open" in tip and "Selected (2 in all)" in tip
    point = view.marks()[_mark_index(view, "1900")].target.center().toPoint()
    QTest.mouseDClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.inventory_model.total_rows == decades["1900"]
    # Cards built later take the setting too.
    _analytics(window, "formats")
    assert _card(window, "tracks_by_format").view.plain_click_selects
    workspace.set_plain_click_selects(False)
    assert not _card(window, "tracks_by_format").view.plain_click_selects


def test_selected_marks_are_hatched_and_outlined(window: MainWindow, qtbot: Any) -> None:
    _analytics(window, "formats")
    result = _card(window, "tracks_by_format").view.result
    assert result is not None
    view = ChartView(result)
    qtbot.addWidget(view)
    view.setFixedSize(520, view.sizeHint().height())
    view.show()
    QApplication.processEvents()
    index = _mark_index(view, "mp3")
    mark = view.marks()[index].rect
    before: QImage = view.grab().toImage()
    view.toggle_mark(index)
    after: QImage = view.grab().toImage()

    def changed(y: int, left: int, right: int) -> int:
        return sum(
            1 for x in range(left, right) if before.pixelColor(x, y) != after.pixelColor(x, y)
        )

    left, right = int(mark.left()), int(mark.right())
    # The outline runs along the bar's top edge, just outside the bar's own colour, and the
    # hatch changes some pixels inside it: a selection is never colour alone.
    top = int(mark.top())
    assert max(changed(y, left, right) for y in range(top - 3, top + 1)) > mark.width() / 2
    inside = changed(round(mark.center().y()), left, right)
    assert 0 < inside < right - left
    # Other marks are untouched.
    other = view.marks()[_mark_index(view, "flac")].rect
    assert changed(round(other.center().y()), int(other.left()) + 3, int(other.right()) - 3) == 0


def test_only_marks_that_open_library_tracks_can_be_selected(window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace = window.analytics_workspace
    workspace.show_tab("changes")
    workspace.complete()
    card = _card(window, "changes_by_month")
    view = card.view
    if view.marks():
        assert not view.toggle_mark(0)
        assert card.selection_count() == 0


def test_the_table_selects_rows_with_the_chart(window: MainWindow) -> None:
    _analytics(window, "time")
    decades = _decade_rows(window)
    card = _card(window, "tracks_by_decade")
    view = card.view
    _click(view, _mark_index(view, "1950"), Qt.KeyboardModifier.ControlModifier)
    card.table_button.click()
    table = card.table
    assert card.result is not None
    keys = [card.result.rows[row].key for row in table.selected_figure_rows()]
    assert keys == ["1950"]
    # Ctrl+click a second row in the table: the chart's selection follows.
    row_1960 = next(
        index
        for index in range(table.rowCount())
        if card.result.rows[table.figure_row(index)].key == "1960"
    )
    rect = table.visualRect(table.model().index(row_1960, 0))
    QTest.mouseClick(
        table.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ControlModifier,
        rect.center(),
    )
    assert card.selection_count() == 2
    table.setFocus()
    QTest.keyClick(table, Qt.Key.Key_Return)
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.inventory_model.total_rows == decades["1950"] + decades["1960"]


def test_the_duplicate_tiles_open_the_duplicates_workspace(window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace = window.analytics_workspace
    workspace.show_tab("health")
    workspace.complete()
    row = workspace.page("health").stat_rows["duplicate_kpis"]
    assert row.result is not None
    assert {(item.drill or {}).get("workspace") for item in row.result.rows} == {"duplicates"}


def test_the_caption_names_the_platform_modifier(window: MainWindow) -> None:
    _analytics(window, "overview")
    caption = window.analytics_workspace.findChild(QLabel, "analyticsCaption")
    assert caption is not None and "+click selects several marks" in caption.text()
    assert f"{SELECT_MODIFIER}+click" in caption.text()
    assert window.findChild(QPushButton, "chartOpenSelectionButton") is not None


def test_the_tabs_and_the_filter_menu_share_the_genre_split_until_a_write(
    window: MainWindow,
    qtbot: Any,
) -> None:
    workspace = _analytics(window, "overview")
    shared = workspace.shared
    assert shared is not None
    assert shared._genre, "the Overview read kept the whole Library's genre split"
    workspace._fill_choices()
    qtbot.waitUntil(lambda: workspace._options is not None)
    assert workspace._options.genres
    shared.keep_genre_rows(("before the write",), [])
    workspace.mark_stale()  # a write: cleared, then read again for the shown tab
    assert ("before the write",) not in shared._genre
    assert shared._genre, "the shown tab read it again"
