"""0.8.64: the Genre explorer's year range, its full-height views and its choices that say why.

* the range: typing a year (the start never passes the end), the strip's handles (keys and the
  pointer), All years, a drag across a time chart (past a few pixels; a click stays a click),
  Esc and a double-click on empty space (back one step), the Year choice (the numbers kept,
  within that year's years), the Analytics filter (the strip keeps to its years and says so),
  the selection (years still inside kept, the rest dropped) and Show N tracks (exactly what
  Library lists for the range);
* the relationship views take the panel's whole height (the wheel's list beside it too);
* each view enables only the shared choices it follows; a disabled one looks disabled in both
  themes, says why in its tooltip and accessible description, and in the view's note when
  clicked;
* the taxonomy tree fits the view (rows close up to a least spacing) and otherwise scrolls with
  a visible scroll bar, after Expand all and Collapse all too; the library's name is whole;
  Radial zooms instead (no scroll bar);
* a segment is wide enough for its checked (bold) words, at any text size;
* the year strip draws counts by height (square root) and one towering year never flattens the
  rest; hovering a year names its count;
* the explorer opens at the saved Year choice (``genres_over_time_year``);
* review fixes (T1012): two ranges of the same size never share a relationship layout or its
  marks; the tree's root counts the range's tracks; a Flow bar opens exactly its tracks; a kept
  or reselected cell opens the shown figure's marks, never an earlier range's or Year's; the
  band view's artists come from the latest range; a read from before a library change is never
  kept; a range covering every dated year still leaves the undated tracks out.

Synthetic data only.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QHelpEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QToolTip, QWidget
from tests.genre_relations_fixtures import genre_graph, sankey_data
from tests.unit.application.genre_history_support import Track, build_library, library_count

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.domain.genre_marks import GenreMark, YearSpan
from beatneat.ui.genre_relations.adapters import relation_graph, sankey_from_flows
from beatneat.ui.genre_relations.base import LAYOUTS, RelationView
from beatneat.ui.genre_relations.explorer import FiguresLoader, register_relation_views
from beatneat.ui.genre_relations.host import RelationFigures
from beatneat.ui.genre_relations.network_view import GenreNetworkView
from beatneat.ui.genre_relations.panels import TreePanel, WheelPanel
from beatneat.ui.genre_relations.sankey_view import GenreSankeyView
from beatneat.ui.genre_relations.style import caption_font, strong_font
from beatneat.ui.genre_relations.tree_layout import ROOT
from beatneat.ui.genre_relations.tree_view import LEAST_ROW_LINES, TaxonomyTreeView
from beatneat.ui.genre_relations.wheel_view import GenreWheelView
from beatneat.ui.genres_band_evolution import BandEvolutionView
from beatneat.ui.genres_time_charts import ZOOM_DRAG_PIXELS, GenreChart, cell_pick
from beatneat.ui.genres_time_data import GenreHistorySource
from beatneat.ui.genres_time_models import ArtistChoice, YearCounts
from beatneat.ui.genres_time_section import (
    GenresTimeSection,
    GenreViewSpec,
    LifecycleView,
    SwarmView,
)
from beatneat.ui.genres_time_source import SyntheticGenresSource
from beatneat.ui.genres_time_wiring import genres_time_section
from beatneat.ui.genres_years import TALL_YEAR_LIMIT, bar_reference
from beatneat.ui.segment_width import (
    ROOM_PROPERTY,
    checked_words_width,
    keep_room_for_checked_words,
)
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

EN_DASH = chr(0x2013)


def _section(
    qtbot: Any, theme: str = "midnight", *, source: Any = None, relations: bool = False
) -> GenresTimeSection:
    section = GenresTimeSection(
        source or SyntheticGenresSource(scale=60_000), background=lambda: False
    )
    qtbot.addWidget(section)
    if relations:
        register_relation_views(section, GenreViewSpec, object(), loader=_Loader(section))
    section.setStyleSheet(stylesheet_for_theme(theme))
    section.resize(1400, 1000)
    section.show()
    qtbot.waitExposed(section)
    section.shown()
    return section


class _Loader(FiguresLoader):
    """The relationship views' figures from fixtures (no database)."""

    def request(
        self, factory: Any, filters: Any, basis: str = "original", span: Any = None
    ) -> RelationFigures | None:
        return RelationFigures(sankey_data(), None, genre_graph())


@pytest.fixture(autouse=True)
def _fresh() -> Any:
    LAYOUTS.clear()
    CUBES.clear()
    yield
    LAYOUTS.clear()
    CUBES.clear()


def _chart(section: GenresTimeSection, view: str) -> Any:
    section.show_view(view)
    card = section.card(view)
    assert card is not None
    content = card.content
    if isinstance(content, BandEvolutionView):
        return content.charts[0]
    if isinstance(content, (LifecycleView, SwarmView)):
        return content.chart
    return content


def _flush(qtbot: Any) -> None:
    for _ in range(4):
        qtbot.wait(5)


def _mouse(widget: QWidget, kind: QEvent.Type, point: QPointF, buttons: Any) -> None:
    button = Qt.MouseButton.LeftButton if kind != QEvent.Type.MouseMove else Qt.MouseButton.NoButton
    event = QMouseEvent(
        kind,
        point,
        widget.mapToGlobal(point),
        button,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(widget, event)


def _drag(widget: QWidget, start: QPointF, end: QPointF, steps: int = 5) -> None:
    held = Qt.MouseButton.LeftButton
    _mouse(widget, QEvent.Type.MouseButtonPress, start, held)
    for step in range(1, steps + 1):
        point = start + (end - start) * (step / steps)
        _mouse(widget, QEvent.Type.MouseMove, point, held)
    _mouse(widget, QEvent.Type.MouseButtonRelease, end, Qt.MouseButton.NoButton)


def _type_range(section: GenresTimeSection, first: int, last: int) -> None:
    section.years.start_box.setValue(first)
    section.years.end_box.setValue(last)
    section.years.apply_now()


# ---- the range ----------------------------------------------------------------------------------
def test_typing_years_zooms_every_time_chart_and_names_partial_decades(qtbot: Any) -> None:
    section = _section(qtbot)
    assert section.years.bounds() == (1950, 2025)
    _type_range(section, 1975, 1994)
    assert section.year_range() == (1975, 1994)
    stream = _chart(section, "stream")
    _flush(qtbot)
    keys = [period.key for period in stream.figure.timeline.periods]
    assert keys == [str(year) for year in range(1975, 1995)]
    grid = _chart(section, "decades")
    _flush(qtbot)
    periods = grid.figure.timeline.periods
    assert [period.label for period in periods] == [
        f"1975{EN_DASH}1979",
        "1980s",
        f"1990{EN_DASH}1994",
    ]
    assert "Only 1975 to 1979 of the 1970s" in periods[0].note
    tip = next(
        grid.tooltip_html(index)
        for index, target in enumerate(grid.targets())
        if target.column == 0
    )
    assert "Only 1975 to 1979" in tip
    lines = _chart(section, "lifecycle")
    _flush(qtbot)
    assert lines.figure.timeline.periods[0].key == "1975"
    # The bar says what the range holds in words.
    assert "1975 to 1994" in section.years.note.text()


def test_the_start_never_passes_the_end(qtbot: Any) -> None:
    section = _section(qtbot)
    _type_range(section, 1975, 1994)
    years = section.years
    assert years.start_box.maximum() == 1994 and years.end_box.minimum() == 1975
    years.start_box.setValue(2010)  # beyond the end: the box keeps to it
    assert years.start_box.value() == 1994
    years.apply_now()
    assert section.year_range() == (1994, 1994)
    assert years.start_box.accessibleName() == "Start year"
    assert years.end_box.accessibleName() == "End year"


def test_the_handles_move_by_keys_and_the_window_moves_by_the_pointer(qtbot: Any) -> None:
    section = _section(qtbot)
    _type_range(section, 1975, 1994)
    strip = section.years.strip
    start, end = strip.start_handle, strip.end_handle
    assert start.accessibleName() == "Start of the year range"
    assert end.accessibleName() == "End of the year range"
    start.setFocus()
    for _ in range(3):
        QTest.keyClick(start, Qt.Key.Key_Right)
    section.years.apply_now()
    assert section.year_range() == (1978, 1994)
    assert start.accessibleDescription() == "1978"
    QTest.keyClick(end, Qt.Key.Key_PageDown)
    section.years.apply_now()
    assert section.year_range() == (1978, 1984)
    # The window between the handles moves as one: ten years later, the same width.
    y = strip.height() / 2
    middle = (strip.x_of(1978) + strip.x_of(1985)) / 2
    shift = strip.x_of(1988) - strip.x_of(1978)
    _drag(strip, QPointF(middle, y), QPointF(middle + shift, y))
    assert section.year_range() == (1988, 1994)
    # The handles at the strip's ends: every dated year. The library has tracks without a
    # year, so the range stays (it leaves them out, as the note says); All years is every year.
    QTest.keyClick(start, Qt.Key.Key_Home)
    QTest.keyClick(end, Qt.Key.Key_End)
    section.years.apply_now()
    assert section.year_range() == (1950, 2025)
    assert "no original release year, so the range leaves them out" in section.years.note.text()
    section.years.all_button.click()
    assert section.year_range() is None


def test_all_years_resets_the_range(qtbot: Any) -> None:
    section = _section(qtbot)
    assert not section.years.all_button.isEnabled()
    section.set_year_range(1960, 1970)
    assert section.years.all_button.isEnabled()
    section.years.all_button.click()
    assert section.year_range() is None
    assert not section.years.all_button.isEnabled()
    stream = _chart(section, "stream")
    _flush(qtbot)
    assert stream.figure.timeline.periods[0].key == "1950"


def test_a_drag_across_a_chart_zooms_and_esc_or_a_double_click_goes_back(qtbot: Any) -> None:
    section = _section(qtbot)
    chart: GenreChart = _chart(section, "stream")
    _flush(qtbot)
    assert chart.zoomable()
    xs, plot = chart._xs, chart._plot
    y = plot.center().y()
    _drag(chart, QPointF(xs[25], y), QPointF(xs[44], y))
    assert section.year_range() == (1975, 1994)
    _flush(qtbot)
    # A drag inside the zoomed chart narrows it again.
    chart = _chart(section, "stream")
    xs, plot = chart._xs, chart._plot
    _drag(chart, QPointF(xs[5], y), QPointF(xs[9], y))
    assert section.year_range() == (1980, 1984)
    _flush(qtbot)
    # A press that moves less than the drag distance is a click: it selects.
    chart = _chart(section, "stream")
    target = next(t for t in chart.targets() if t.pick is not None)
    centre = target.centre
    _drag(chart, centre, centre + QPointF(ZOOM_DRAG_PIXELS - 3, 0), steps=2)
    assert section.year_range() == (1980, 1984)
    assert len(section.selection) == 1
    # Esc clears the selection first, then goes back one step.
    chart.setFocus()
    QTest.keyClick(chart, Qt.Key.Key_Escape)
    assert len(section.selection) == 0
    QTest.keyClick(chart, Qt.Key.Key_Escape)
    assert section.year_range() == (1975, 1994)
    _flush(qtbot)
    # A double-click on empty space (under the plot) goes back another step: every year.
    chart = _chart(section, "stream")
    below = QPoint(round(chart.width() / 2), round(chart._plot.bottom() + 8))
    QTest.mouseDClick(chart, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, below)
    assert section.year_range() is None


def test_the_year_choice_keeps_the_numbers_within_its_years(qtbot: Any) -> None:
    section = _section(qtbot)
    section.set_year_range(1975, 1994)
    section.set_basis("release")
    assert section.year_range() == (1975, 1994)
    assert section.year_span() == YearSpan(1975, 1994, "release")
    # The invented library was added in 2025 and 2026: the range keeps to those years.
    section.set_basis("added")
    assert section.years.bounds() == (2025, 2026)
    assert section.year_range() == (2025, 2025)


def test_the_analytics_years_filter_narrows_the_strip_and_says_so(qtbot: Any) -> None:
    section = _section(qtbot)
    section.set_filters(AnalyticsFilters(year_from=1980, year_to=1999))
    assert section.years.bounds() == (1980, 1999)
    assert "Analytics filter keeps release years 1980 to 1999" in section.years.note.text()
    assert not section.years.note.isHidden()
    section.set_year_range(1970, 1990)
    assert section.year_range() == (1980, 1990)


def test_a_new_range_keeps_the_selected_years_inside_it_and_drops_the_rest(qtbot: Any) -> None:
    section = _section(qtbot)
    stream = _chart(section, "stream")
    _flush(qtbot)
    picks = {
        target.pick.key[2]: target.pick
        for target in stream.targets()
        if target.pick is not None and target.row == 0
    }
    grid = _chart(section, "decades")
    _flush(qtbot)
    decades = {
        target.pick.key[2]: target.pick
        for target in grid.targets()
        if target.pick is not None and target.row == 0
    }
    section.selection.set_picks([picks["1980"], picks["2000"], decades["1980"], decades["1990"]])
    section.set_year_range(1975, 1994)
    kept = {(pick.key[2], pick.key[3]) for pick in section.selection.picks()}
    assert kept == {("1980", "year"), ("1980", "decade")}


def test_show_tracks_counts_exactly_what_library_lists_for_a_range(
    qtbot: Any, tmp_path: Path
) -> None:
    factory, _ids = build_library(tmp_path)
    section = _section(qtbot, source=GenreHistorySource(lambda: factory))
    assert section.years.bounds() is not None
    section.set_year_range(1977, 1984)
    span = section.year_span()
    assert span is not None
    for view in ("stream", "decades"):
        chart = _chart(section, view)
        _flush(qtbot)
        for target in chart.targets():
            pick = target.pick
            if pick is None or not pick.marks:
                continue
            assert all(getattr(mark, "span", None) == span for mark in pick.marks)
            section.selection.select_only(pick)
            qtbot.waitUntil(lambda: section.selection_plan().kind == "marks", timeout=5000)
            plan = section.selection_plan()
            assert plan.tracks == library_count(factory, list(pick.marks)) == pick.tracks
            assert section.show_button.text() == (
                f"Show {plan.tracks:,} " + ("track" if plan.tracks == 1 else "tracks")
            )
    # The grid's first decade is only partly inside: its label and its count say so.
    grid = _chart(section, "decades")
    assert grid.figure.timeline.periods[0].label == f"1977{EN_DASH}1979"


# ---- the full height ----------------------------------------------------------------------------
def _ready(qtbot: Any, view: RelationView) -> None:
    qtbot.waitUntil(
        lambda: view.plan() is not None and not view.arranging() and not view.layout_busy(),
        timeout=30_000,
    )
    _flush(qtbot)


@pytest.mark.parametrize("name", ["wheel", "tree", "network", "sankey"])
def test_the_relationship_views_fill_the_panel_height(qtbot: Any, name: str) -> None:
    section = _section(qtbot, relations=True)
    heights: list[int] = []
    for height in (900, 1400):
        section.resize(1600, height)
        section.show_view(name)
        card = section.card(name)
        assert card is not None
        view = card.content.view
        _ready(qtbot, view)
        viewport = section.scroll_area.viewport()
        bottom = card.mapTo(viewport, QPoint(0, card.height())).y()
        # The card reaches the bottom of the panel (no empty band) and nothing scrolls.
        assert viewport.height() - bottom < 24, (name, height, viewport.height(), bottom)
        assert section.scroll_area.verticalScrollBar().maximum() == 0
        heights.append(view.height())
        if name == "wheel":
            panel = card.content.panel
            assert isinstance(panel, WheelPanel)
            assert panel.side_list.height() >= view.height() - 4
    assert heights[1] > heights[0] + 400, heights
    for view in section.findChildren(RelationView):
        view.release_threads()


# ---- the choices that do not apply --------------------------------------------------------------
# (Count, Year, Families or Styles, the year range) per view.
FOLLOWS: dict[str, tuple[bool, bool, bool, bool]] = {
    "stream": (True, True, True, True),
    "decades": (True, True, True, True),
    "lifecycle": (True, True, True, True),
    "families": (True, True, False, True),
    "every": (False, True, False, True),
    "names": (False, False, False, False),
    "fingerprints": (False, True, False, True),
    "band": (False, True, False, True),
    "moodtempo": (False, True, False, True),
    "keywheel": (False, True, False, True),
    "played": (False, True, True, True),
    "sankey": (False, True, False, True),
    "wheel": (False, True, False, True),
    "tree": (False, True, False, True),
    "network": (False, True, False, True),
}


def test_each_view_enables_the_choices_it_follows_and_says_why_for_the_rest(qtbot: Any) -> None:
    section = _section(qtbot, relations=True)
    assert set(section.view_ids()) == set(FOLLOWS)
    for view, wanted in FOLLOWS.items():
        section.show_view(view)
        controls = (section.measure, section.basis, section.level)
        found = (*(control.isEnabled() for control in controls), section.years.applies)
        assert found == wanted, view
        visible = (*(control.isVisible() for control in controls), section.years.isVisible())
        assert visible == wanted, view
        for control, enabled in zip(controls, wanted, strict=False):
            if enabled:
                assert not control.accessibleDescription(), view
                continue
            assert control.toolTip(), view
            assert control.accessibleDescription() == control.toolTip(), view
            assert "doesn't change" in control.toolTip(), view
        if not wanted[3]:
            assert section.years.toolTip() and section.years.start_box.accessibleDescription()
            assert not section.years.start_box.isEnabled()
    # A choice temporarily unavailable in its own view still explains the reason.
    section.show_view("stream")
    section.choices["level"].set_applies(False, "Reading styles.")
    assert not section.choice_note.isVisible()
    button = section.level.button("subgenres")
    assert button is not None and not button.isEnabled()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert section.choice_note.isVisible()
    assert section.choice_note.text() == "Reading styles."
    section.show_view("network")
    assert not section.choice_note.isVisible() and not section.level.isVisible()
    section.show_view("stream")
    assert section.level.isEnabled() and section.level.isVisible()


def _contrast(first: str, second: str) -> float:
    def luminance(colour: QColor) -> float:
        def channel(value: float) -> float:
            return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

        return (
            0.2126 * channel(colour.redF())
            + 0.7152 * channel(colour.greenF())
            + 0.0722 * channel(colour.blueF())
        )

    one, two = sorted((luminance(QColor(first)), luminance(QColor(second))), reverse=True)
    return (one + 0.05) / (two + 0.05)


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_a_disabled_choice_looks_disabled_in_both_themes(qtbot: Any, theme: str) -> None:
    section = _section(qtbot, theme)
    section.show_view("stream")
    _flush(qtbot)
    enabled = (section.measure.grab().toImage(), section.basis.grab().toImage())
    for key in ("measure", "basis"):
        section.choices[key].set_applies(False, "Reading plays.")
    _flush(qtbot)
    disabled = (section.measure.grab().toImage(), section.basis.grab().toImage())
    assert enabled[0] != disabled[0]
    assert enabled[1] != disabled[1]
    sheet = stylesheet_for_theme(theme)
    assert "QWidget#genresSegmented QPushButton:disabled" in sheet
    assert "QComboBox:disabled" in sheet
    tokens = THEME_TOKENS[theme]
    # The disabled words stay readable (muted on the surface), and differ from enabled ones.
    assert _contrast(tokens["muted"], tokens["surface"]) >= 3.0
    assert tokens["muted"] != tokens["text"]


def test_the_years_are_read_on_a_worker_and_the_newest_choice_wins(qtbot: Any) -> None:
    source = SyntheticGenresSource(scale=60_000)
    section = GenresTimeSection(source, background=lambda: True)
    qtbot.addWidget(section)
    section.resize(1400, 1000)
    section.show()
    section.shown()
    qtbot.waitUntil(section.years.has_counts, timeout=10_000)
    assert section.years.bounds() == (1950, 2025)
    # Two choices in a row: the strip ends with the second one's years.
    section.set_basis("added")
    section.set_basis("release")
    qtbot.waitUntil(lambda: "years:release" in source.calls, timeout=10_000)
    qtbot.waitUntil(lambda: not section._years_runner.busy, timeout=10_000)
    _flush(qtbot)
    counts = section.years.counts()
    assert counts is not None and counts.basis == "release"
    section.shutdown()


# ---- the taxonomy tree: fit, scroll, the library's name ---------------------------------------
def _tree_panel(qtbot: Any, width: int, height: int) -> TreePanel:
    panel = TreePanel()
    panel.set_data(genre_graph())
    qtbot.addWidget(panel)
    panel.set_theme("midnight")
    panel.resize(width, height)
    panel.show()
    qtbot.waitExposed(panel)
    _ready(qtbot, panel.tree)
    return panel


def _rows(panel: TreePanel) -> tuple[str, str]:
    plan = panel.tree.tree_plan()
    assert plan is not None
    ordered = sorted(plan.visible, key=lambda key: plan.positions[key][1])
    return ordered[0], ordered[-1]


def _inside(panel: TreePanel, key: str) -> bool:
    point = panel.tree.node_point(key)
    return point is not None and 0 <= point.y() <= panel.tree.height()


def test_the_tidy_tree_fits_or_scrolls_and_every_node_stays_reachable(qtbot: Any) -> None:
    panel = _tree_panel(qtbot, 1400, 460)
    view = panel.tree
    least = QFontMetricsF(caption_font(view.font())).height() * LEAST_ROW_LINES
    # Expand all: far taller than the view, so the rows keep their least spacing and it scrolls.
    panel.expand_button.click()
    qtbot.waitUntil(lambda: view.collapsed() == frozenset(), timeout=10_000)
    _ready(qtbot, view)
    content, room = view.scroll_room()
    assert content > room
    assert view.scroll_bar.isVisibleTo(view)
    assert view.scroll_bar.maximum() >= round(content - room) - 1
    assert view.scroll_bar.geometry().right() == view.width() - 1
    assert view._row >= least - 0.01
    first, last = _rows(panel)
    assert _inside(panel, first) and not _inside(panel, last)
    # The scroll bar reaches the last row; Page Up goes back a page (the bar follows).
    view.scroll_bar.setValue(view.scroll_bar.maximum())
    assert _inside(panel, last) and not _inside(panel, first)
    view.setFocus()
    before = view.scroll_bar.value()
    QTest.keyClick(view, Qt.Key.Key_PageUp)
    assert 0 <= view.scroll_bar.value() < before
    # Collapse all: the families fit, with no scroll bar.
    panel.collapse_button.click()
    qtbot.waitUntil(lambda: "family|Rock" in view.collapsed(), timeout=10_000)
    _ready(qtbot, view)
    assert not view.scroll_bar.isVisibleTo(view)
    plan = view.tree_plan()
    assert plan is not None
    assert all(_inside(panel, key) for key in plan.visible)
    # A tall view: the first view (families open) fits whole, its rows at least the least spacing.
    panel.resize(1400, 1400)
    panel.tree.reset_open()
    _ready(qtbot, view)
    content, room = view.scroll_room()
    plan = view.tree_plan()
    assert plan is not None
    if content <= room:
        assert not view.scroll_bar.isVisibleTo(view)
        assert all(_inside(panel, key) for key in plan.visible)
    assert view._row >= least - 0.01
    view.release_threads()


def test_the_library_name_is_whole_and_radial_zooms_instead_of_scrolling(qtbot: Any) -> None:
    panel = _tree_panel(qtbot, 1920, 900)
    view = panel.tree
    layout = view.tree_layout()
    assert layout is not None
    root = layout.model.items[ROOT]
    caption = caption_font(view.font())
    wanted = view._label_width(root, QFontMetricsF(caption), QFontMetricsF(strong_font(caption)))
    rect = view.label_rects()[ROOT]
    assert rect.width() >= wanted + 5.9, (rect.width(), wanted)
    assert rect.left() >= 0
    panel.radial_button.setChecked(True)
    qtbot.waitUntil(lambda: view.tree_plan() is not None and view.mode() == "radial")
    _ready(qtbot, view)
    qtbot.waitUntil(lambda: view.tree_plan().mode == "radial", timeout=10_000)  # type: ignore[union-attr]
    _ready(qtbot, view)
    view._rebuild()
    assert not view.scroll_bar.isVisibleTo(view)
    assert panel.fit_button.isVisibleTo(panel)
    point = view.node_point(ROOT)
    assert point is not None and view.rect().contains(point.toPoint())
    # Each name round the circle has the room it is painted in (bold, its count after two
    # spaces), up to the leaves' room.
    bold = QFontMetricsF(strong_font(caption))
    leaf_room = min(170.0, min(view.width(), view.height()) * 0.2)
    widths = view._label_widths
    assert widths
    for key, width in widths.items():
        name, detail = view._label_text(layout.model.items[key])
        painted = bold.horizontalAdvance(f"{name}  {detail}" if detail else name) + 6
        assert width >= min(leaf_room, painted) - 0.01, key
    view.release_threads()


# ---- the segments' checked words ----------------------------------------------------------------
def _segments(widget: QWidget) -> list[QPushButton]:
    return [
        button
        for button in widget.findChildren(QPushButton)
        if button.property(ROOM_PROPERTY) is not None
    ]


def _fits(button: QPushButton, padding: float) -> bool:
    bold = QFont(button.font())
    bold.setWeight(QFont.Weight.Bold)
    return button.width() >= QFontMetricsF(bold).horizontalAdvance(button.text()) + padding


@pytest.mark.parametrize(
    ("section_id", "expected"),
    [("tree", {"Taxonomy tree", "Tidy", "Radial"}), ("stream", {"Families", "Styles"})],
)
def test_a_segment_has_room_for_its_checked_words_at_any_text_size(
    qtbot: Any, section_id: str, expected: set[str]
) -> None:
    section = _section(qtbot, relations=True)
    section.show_view(section_id)
    _flush(qtbot)
    if section_id == "stream":
        section.resize(1196, 640)
        _flush(qtbot)
        assert section.group_bar.count() == 7
        assert (
            section.choices["level"].geometry().center().y() < section.group_bar.geometry().bottom()
        )
    segments = [button for button in _segments(section) if button.isVisibleTo(section)]
    texts = {button.text() for button in segments}
    assert expected <= texts, texts
    for button in segments:
        assert _fits(button, 20), (button.text(), button.width())
    # A larger text size: the least widths follow the font.
    font = QFont(section.font())
    font.setPointSizeF(font.pointSizeF() * 1.4)
    section.setFont(font)
    _flush(qtbot)
    for button in segments:
        assert button.minimumWidth() == checked_words_width(button), button.text()
        assert _fits(button, 20), (button.text(), button.width())
    for view in section.findChildren(RelationView):
        view.release_threads()


def test_the_helper_keeps_a_squeezed_segment_wide_enough(qtbot: Any) -> None:
    holder = QWidget()
    qtbot.addWidget(holder)
    holder.setStyleSheet(
        "QPushButton { padding: 4px 14px; } QPushButton:checked { font-weight: 600; }"
    )
    row = QHBoxLayout(holder)
    buttons = [QPushButton(text) for text in ("Tracks", "Albums")]
    for button in buttons:
        button.setCheckable(True)
        keep_room_for_checked_words(button, 28)
        row.addWidget(button)
    buttons[0].setChecked(True)
    holder.resize(40, 40)  # far too narrow: the least widths hold
    holder.show()
    qtbot.waitExposed(holder)
    for button in buttons:
        assert button.width() >= checked_words_width(button)
        assert _fits(button, 28)


# ---- the strip's heights ------------------------------------------------------------------------
def test_one_towering_year_never_flattens_the_rest() -> None:
    even = [1000] * 40
    assert bar_reference(even) == 1000
    skewed = [200] * 30 + [5000 + 100 * i for i in range(21)] + [300] * 25
    assert bar_reference(skewed) == max(skewed)  # a busy era sets the scale itself
    spike = [*skewed, 60_000]
    near_top = sorted(spike)[int(0.95 * (len(spike) - 1))]
    assert bar_reference(spike) == round(near_top * TALL_YEAR_LIMIT) < 60_000
    assert bar_reference([5, 90, 7]) == 90  # a few years: the largest
    assert bar_reference([]) == 1


def test_the_strip_draws_counts_by_height_and_names_them(qtbot: Any) -> None:
    section = _section(qtbot)
    strip = section.years.strip
    counts = [(year, 400) for year in range(1950, 1965)]
    counts += [(year, 6000 + 150 * (year - 1965)) for year in range(1965, 1986)]
    counts += [(year, 500) for year in range(1986, 2026)]
    counts.append((2026, 80_000))  # one towering year
    strip.set_counts(counts, 1950, 2026)
    full = strip.bar_height(10**9)
    assert strip.bar_height(80_000) == full
    # The 1965-1985 era stays tall and the quiet years stay visible (square root of the share).
    assert strip.bar_height(9000) > 0.8 * full
    assert 0.15 * full < strip.bar_height(400) < 0.35 * full
    assert strip.bar_height(500) > strip.bar_height(400)
    # Hovering a year names its count.
    x = (strip.x_of(1975) + strip.x_of(1976)) / 2
    point = QPoint(round(x), strip.height() // 2)
    event = QHelpEvent(QEvent.Type.ToolTip, point, strip.mapToGlobal(point))
    QApplication.sendEvent(strip, event)
    assert QToolTip.text() == "1975: 7,500 tracks"
    QToolTip.hideText()


# ---- the saved Year choice ----------------------------------------------------------------------
def test_the_explorer_opens_at_the_given_year_choice(qtbot: Any) -> None:
    source = SyntheticGenresSource(scale=20_000)
    section = GenresTimeSection(source, background=lambda: False, basis="added")
    qtbot.addWidget(section)
    section.resize(1400, 1000)
    section.show()
    section.shown()
    assert section.basis.currentData() == "added"
    qtbot.waitUntil(section.years.has_counts, timeout=10_000)
    years = [call for call in source.calls if call.startswith("years:")]
    assert years and set(years) == {"years:added"}
    counts = section.years.counts()
    assert counts is not None and counts.basis == "added"
    # Anything else keeps the first choice.
    other = GenresTimeSection(source, background=lambda: False, basis="nonsense")
    qtbot.addWidget(other)
    assert other.basis.currentIndex() == 0
    section.shutdown()
    other.shutdown()


@pytest.mark.parametrize("saved", ["release", "added"])
def test_the_window_opens_the_explorer_at_the_saved_year_setting(
    qtbot: Any, tmp_path: Path, saved: str
) -> None:
    factory, _ids = build_library(tmp_path)
    window = SimpleNamespace(
        _session_factory=factory,
        _cache_dir=None,
        _defer_startup_work=False,
        _user_settings=SimpleNamespace(genres_over_time_year=saved),
    )
    parent = QWidget()
    qtbot.addWidget(parent)
    section = genres_time_section(window).build(parent)
    assert isinstance(section, GenresTimeSection)
    assert section.basis.currentData() == saved
    for view in section.findChildren(RelationView):
        view.release_threads()
    section.shutdown()


# ---- review fixes (T1012) ------------------------------------------------------------------------
def _song(
    title: str,
    year: int | None,
    *,
    artist: str = "The Example",
    genre: str = "Rock",
    added: int = 2025,
) -> Track:
    return Track(artist, None, f"Album {year}", title, year, (genre,), added=added)


def _open(qtbot: Any, source: Any, *, background: bool = False) -> GenresTimeSection:
    section = GenresTimeSection(source, background=lambda: background)
    qtbot.addWidget(section)
    section.resize(1400, 1000)
    section.show()
    section.shown()
    return section


@pytest.mark.parametrize("name", ["tree", "wheel", "network"])
def test_two_ranges_of_equal_size_never_share_a_relationship_layout(
    qtbot: Any, tmp_path: Path, name: str
) -> None:
    factory, _ids = build_library(
        tmp_path, (_song("First", 1980, genre="Rock"), _song("Second", 1990, genre="Jazz"))
    )
    spans = (YearSpan(1980, 1980, "release"), YearSpan(1990, 1990, "release"))
    first, second = (
        relation_graph(taxonomy=reads.read_taxonomy(factory, span=span)) for span in spans
    )
    assert len(first.subgenres) == len(second.subgenres) == 1
    assert first.version != second.version
    view: Any = {"tree": TaxonomyTreeView, "wheel": GenreWheelView, "network": GenreNetworkView}[
        name
    ]()
    qtbot.addWidget(view)
    view.resize(1000, 600)
    view.show()

    def labels() -> set[str]:
        plan = view.plan()
        if name == "tree":
            return {item.label for item in plan.model.items.values()}
        if name == "wheel":
            return {spoke.label for spoke in plan.spokes}
        return {node.label for node in plan.nodes}

    for graph, other in ((first, second), (second, first)):
        view.set_data(graph)
        qtbot.waitUntil(lambda: view.plan() is not None and not view.layout_busy(), timeout=8000)
        view.grab()  # paints the new figure's layout (never the last one's)
        assert graph.subgenres[0].name in labels()
        assert other.subgenres[0].name not in labels()
    view.release_threads()


def test_flow_redraws_each_ranges_decades_and_marks(qtbot: Any, tmp_path: Path) -> None:
    factory, _ids = build_library(
        tmp_path,
        (
            _song("First start", 1978, artist="First Artist"),
            _song("First end", 1981, artist="First Artist"),
            _song("Second start", 1989, artist="Second Artist"),
            _song("Second end", 1992, artist="Second Artist"),
        ),
    )
    first = sankey_from_flows(reads.read_flows(factory, span=YearSpan(1975, 1984, "release")))
    later = YearSpan(1988, 1995, "release")
    second = sankey_from_flows(reads.read_flows(factory, span=later))
    assert (len(first.nodes), len(first.flows)) == (len(second.nodes), len(second.flows))
    assert first.version != second.version
    view = GenreSankeyView()
    qtbot.addWidget(view)
    view.resize(1000, 600)
    view.show()
    view.set_data(first)
    qtbot.waitUntil(lambda: view.sankey_plan() is not None and not view.layout_busy())
    view.set_data(second)
    qtbot.waitUntil(lambda: not view.layout_busy())
    plan = view.sankey_plan()
    assert plan is not None
    assert plan.decades == second.decades
    assert plan.flows[0].query[0].span == later
    view.release_threads()


def test_a_flow_bar_opens_exactly_the_tracks_it_counts(tmp_path: Path) -> None:
    factory, ids = build_library(
        tmp_path,
        (
            _song("Traveller A", 1978, artist="Traveller"),
            _song("Traveller B", 1981, artist="Traveller"),
            _song("Stationary", 1979, artist="One Decade Only"),
            _song("Beyond range", 1974, artist="Traveller"),
        ),
    )
    flows = reads.read_flows(factory, span=YearSpan(1978, 1981, "release"))
    node = next(node for node in flows.nodes if node.decade == "1970")
    bar = sankey_from_flows(flows).nodes[0]
    opened = reads.selection(factory, bar.query)
    assert opened.tracks == node.tracks == bar.tracks == 1
    assert [row.id for row in reads.selection_page(factory, opened)] == [ids[0]]


def test_the_tree_root_counts_only_the_ranges_tracks(tmp_path: Path) -> None:
    factory, _ids = build_library(
        tmp_path, (_song("Inside", 1980), _song("Outside", 1990), _song("Unknown", None))
    )
    taxonomy = reads.read_taxonomy(factory, span=YearSpan(1980, 1980, "release"))
    assert sum(family.tracks for family in taxonomy.families) == 1
    assert relation_graph(taxonomy=taxonomy).total_tracks == 1
    whole = reads.read_taxonomy(factory)
    assert relation_graph(taxonomy=whole).total_tracks == 3


def test_a_kept_folded_cell_opens_the_redrawn_figures_marks(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setattr("beatneat.ui.genres_time_section.SUBGENRE_SERIES", 1)
    factory, _ids = build_library(
        tmp_path,
        (
            *(_song(f"Earlier {i}", 1970) for i in range(5)),
            _song("Kept rock", 1980),
            *(_song(f"Kept hard rock {i}", 1980, genre="Hard Rock") for i in range(2)),
        ),
    )
    section = _open(qtbot, GenreHistorySource(lambda: factory))
    section.set_basis("release")
    section.set_level("subgenres")
    chart = section.chart("stream")
    assert chart is not None

    def other_in_1980() -> Any:
        timeline = chart.figure.timeline
        period = next(i for i, item in enumerate(timeline.periods) if item.key == "1980")
        other = next(item for item in timeline.series if item.other)
        found = cell_pick(timeline, other, period)
        assert found is not None
        return found

    before = other_in_1980()
    assert before.tracks == 2  # the two Hard Rock tracks (Rock is the named style)
    section.selection.select_only(before)
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks")
    # Within 1979-1980 Hard Rock is named and the Rock track folds into "Other".
    section.set_year_range(1979, 1980)
    after = other_in_1980()
    assert after.key == before.key and after.tracks == 1 and after.marks != before.marks
    assert section.selection.picks()[0].marks == after.marks
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks")
    assert section.selection_plan().tracks == 1
    section.shutdown()


def test_a_cell_selected_again_after_a_year_change_opens_its_own_tracks(
    qtbot: Any, tmp_path: Path
) -> None:
    factory, ids = build_library(
        tmp_path,
        (
            _song("Older release", 2018, added=2020),
            _song("Later addition", 2020, added=2022),
            _song("Latest release", 2023, added=2024),
        ),
    )
    section = _open(qtbot, GenreHistorySource(lambda: factory))
    section.set_basis("release")
    section.set_year_range(2020, 2021)
    chart = section.chart("stream")
    assert chart is not None

    def rock_in_2020() -> Any:
        timeline = chart.figure.timeline
        row = next(row for row in timeline.series if row.key == "rock")
        period = next(i for i, item in enumerate(timeline.periods) if item.key == "2020")
        found = cell_pick(timeline, row, period)
        assert found is not None
        return found

    section.selection.select_only(rock_in_2020())
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks")
    section.set_basis("added")
    assert not section.selection.picks()
    pick = rock_in_2020()
    assert pick.marks[0].span == YearSpan(2020, 2021, "added")
    section.selection.select_only(pick)
    # The same key with new marks: never the release-year answer, even before the new count.
    assert section.selection_plan().kind == "counting"
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks")
    with qtbot.waitSignal(section.drill_requested, timeout=3000) as emitted:
        section.show_button.click()
    (drill,) = emitted.args
    mark = GenreMark.decoded(drill["facets"][0]["value"])
    opened = reads.selection(factory, [mark])
    assert [row.id for row in reads.selection_page(factory, opened)] == [ids[0]]
    section.shutdown()


def test_band_suggestions_come_from_the_latest_range(qtbot: Any) -> None:
    from threading import Event

    started, release = Event(), Event()
    calls: list[Any] = []

    class Source(SyntheticGenresSource):
        def artists(self, filters: Any, *, years: Any = None) -> Any:
            calls.append(years)
            if years is None:
                started.set()
                assert release.wait(8)
            name = "Whole library" if years is None else f"Year {years.first}"
            return (ArtistChoice(name.casefold(), name, 1),)

    section = _open(qtbot, Source(scale=1000), background=True)
    try:
        qtbot.waitUntil(section.years.has_counts, timeout=8000)
        section.show_view("band")
        qtbot.waitUntil(started.is_set, timeout=8000)
        section.set_year_range(1979, 1981)
        section.set_year_range(1989, 1991)
    finally:
        release.set()
        qtbot.waitUntil(lambda: not section._runner.busy and not section._wanted, timeout=8000)
    assert calls == [None, YearSpan(1989, 1991, "original")]
    assert section._artists is not None
    assert [choice.name for choice in section._artists] == ["Year 1989"]
    section.shutdown()


def test_a_strip_read_from_before_a_library_change_is_never_kept(qtbot: Any) -> None:
    from threading import Event

    started, release = Event(), Event()
    calls: list[str] = []

    class Source(SyntheticGenresSource):
        def year_counts(self, filters: Any, basis: str) -> YearCounts:
            calls.append(basis)
            if len(calls) == 1:
                started.set()
                assert release.wait(8)
            year = 1980 if len(calls) == 1 else 1990
            return YearCounts(basis, ((year, len(calls)),), 0)

    section = _open(qtbot, Source(scale=1000), background=True)
    try:
        qtbot.waitUntil(started.is_set, timeout=8000)
        section.hide()
        section.mark_stale()  # a write changed the library while the tab is hidden
    finally:
        release.set()
        qtbot.waitUntil(lambda: not section._years_runner.busy, timeout=8000)
    assert not section._year_counts  # the old read was dropped, not kept
    section.show()
    section.shown()
    qtbot.waitUntil(lambda: not section._years_runner.busy and section.years.has_counts())
    assert (len(calls), section.years.bounds()) == (2, (1990, 1990))
    section.shutdown()


def test_relationship_figures_from_before_a_library_change_are_never_kept() -> None:
    loader = FiguresLoader()
    figures = RelationFigures(sankey_data(), None, genre_graph())
    key = loader.key(object(), AnalyticsFilters())
    loader._done("figures", (key, figures, 0))
    assert loader._cache[key] is figures
    loader.forget()
    loader._done("figures", (key, figures, 0))  # read before the write
    assert not loader._cache
    loader._done("figures", (key, figures, 1))
    assert loader._cache[key] is figures


def test_a_range_covering_every_dated_year_still_leaves_undated_tracks_out(
    qtbot: Any, tmp_path: Path
) -> None:
    factory, _ids = build_library(tmp_path, (_song("Dated", 1980), _song("Undated", None)))
    section = _open(qtbot, GenreHistorySource(lambda: factory))
    section.set_basis("release")
    assert section.years.bounds() == (1980, 1980)
    counts = section.years.counts()
    assert counts is not None and counts.unknown == 1
    section.set_year_range(1980, 1980)
    assert section.year_span() == YearSpan(1980, 1980, "release")
    assert "1 track has no release year" in section.years.note.text()
    assert section.years.all_button.isEnabled()
    section.years.all_button.click()
    assert section.year_span() is None
    section.shutdown()


def test_a_range_covering_every_year_is_every_year_without_undated_tracks(
    qtbot: Any, tmp_path: Path
) -> None:
    factory, _ids = build_library(tmp_path, (_song("First", 1980), _song("Second", 1985)))
    section = _open(qtbot, GenreHistorySource(lambda: factory))
    section.set_basis("release")
    counts = section.years.counts()
    assert counts is not None and counts.unknown == 0
    section.set_year_range(1980, 1985)
    assert section.year_range() is None
    section.shutdown()


def test_a_kept_cell_of_another_view_takes_the_new_range(qtbot: Any, tmp_path: Path) -> None:
    factory, _ids = build_library(
        tmp_path, (_song("Kept", 1980), _song("Also kept", 1980), _song("Later", 1995))
    )
    section = _open(qtbot, GenreHistorySource(lambda: factory))
    section.set_basis("release")
    stream = section.chart("stream")
    assert stream is not None
    timeline = stream.figure.timeline
    row = next(row for row in timeline.series if row.key == "rock")
    period = next(i for i, item in enumerate(timeline.periods) if item.key == "1980")
    year = cell_pick(timeline, row, period)
    assert year is not None and year.tracks == 2
    section.selection.select_only(year)
    section.show_view("decades")  # Grid draws decades, not this year
    section.set_year_range(1975, 1994)
    (kept,) = section.selection.picks()
    assert kept.key == year.key
    # The range keeps to the strip's years (1980-1994): the kept marks hold it.
    assert section.year_span() == YearSpan(1980, 1994, "release")
    assert {mark.span for mark in kept.marks} == {section.year_span()}
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks")
    assert section.selection_plan().tracks == library_count(factory, list(kept.marks)) == 2
    section.shutdown()


# ---- one Table control per view ----------------------------------------------------------------
def _table_controls(section: GenresTimeSection) -> list[QPushButton]:
    return [
        button
        for button in section.findChildren(QPushButton)
        if button.text() in {"Table", "Chart"} and button.isVisibleTo(section)
    ]


def test_each_view_has_one_table_control_that_opens_its_table(qtbot: Any) -> None:
    section = _section(qtbot, relations=True)
    empty: list[str] = []
    for view in section.view_ids():
        section.show_view(view)
        _flush(qtbot)
        assert _table_controls(section) == [section.table_button], view
        card = section.card(view)
        assert card is not None
        content = card.content
        if hasattr(content, "show_own_table"):
            _ready(qtbot, content.view)
        section.table_button.click()
        _flush(qtbot)
        assert card.showing_table(), view
        assert section.table_button.text() == "Chart"
        assert _table_controls(section) == [section.table_button], view
        if hasattr(content, "show_own_table"):
            rows = content.panel.table.rowCount()
        else:
            rows = card.table.rowCount()
        if not rows:
            empty.append(view)
        section.table_button.click()
        assert not card.showing_table(), view
    assert not empty, empty
    for relation in section.findChildren(RelationView):
        relation.release_threads()


def test_a_relationship_views_table_shows_the_year_range(qtbot: Any, tmp_path: Path) -> None:
    factory, _ids = build_library(
        tmp_path, (_song("Early", 1980, genre="Rock"), _song("Late", 1990, genre="Jazz"))
    )
    section = GenresTimeSection(GenreHistorySource(lambda: factory), background=lambda: False)
    qtbot.addWidget(section)
    register_relation_views(section, GenreViewSpec, factory)
    section.resize(1400, 1000)
    section.show()
    section.shown()
    section.set_basis("release")
    section.set_year_range(1990, 1990)
    section.show_view("tree")
    card = section.card("tree")
    assert card is not None
    panel = card.content.panel
    qtbot.waitUntil(lambda: panel.tree.tree_plan() is not None, timeout=20_000)
    section.table_button.click()
    assert card.showing_table() and panel.showing_table()

    def names() -> set[str]:
        table = panel.table
        return {
            table.item(row, column).text()
            for row in range(table.rowCount())
            for column in range(table.columnCount())
            if table.item(row, column) is not None
        }

    qtbot.waitUntil(lambda: "Jazz" in names(), timeout=20_000)
    assert "Rock" not in names()
    # Another range: the shown table follows it.
    section.set_year_range(1980, 1980)
    qtbot.waitUntil(lambda: "Rock" in names() and "Jazz" not in names(), timeout=20_000)
    assert section.table_button.text() == "Chart"
    for relation in section.findChildren(RelationView):
        relation.release_threads()
    section.shutdown()


def test_each_heading_centres_the_read_status_and_table_with_its_buttons(qtbot: Any) -> None:
    section = _section(qtbot, relations=True)
    section.resize(2560, 1000)
    for view in FOLLOWS:
        section.show_view(view)
        section.status_label.setText("Read in 0.1 s")
        QApplication.processEvents()
        widgets = (
            section.title_label,
            section.chart_switch,
            section.mode_switch,
            section.status_label,
            section.table_button,
        )
        positions = [w.geometry().center().y() for w in widgets if w.isVisible()]
        assert section.status_label.isVisible() and section.table_button.isVisible()
        assert max(positions) - min(positions) <= 1, (view, positions)


def test_small_window_gives_the_extra_controls_row_back_to_the_chart(qtbot: Any) -> None:
    from beatneat.ui.fonts import register_bundled_fonts

    register_bundled_fonts()
    section = _section(qtbot, relations=True)
    section.setStyleSheet(stylesheet_for_theme("midnight", font_size="large"))
    section.setFixedSize(956, 389)
    section.show_view("stream")
    _flush(qtbot)
    full = section.pane.y()
    for view in ("moodtempo", "keywheel", "fingerprints"):
        section.show_view(view)
        _flush(qtbot)
        assert section.basis.isVisible() and section.years.isVisible()
        assert not section.measure.isVisible() and not section.level.isVisible()
        assert section.pane.y() <= full - 24, (view, full, section.pane.y())
    section.show_view("played")
    assert section.level.isVisible() and not section.measure.isVisible()
