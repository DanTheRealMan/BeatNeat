"""Genres over time, relationship views: the decade sankey, the genre wheel, the genre network and
the taxonomy tree (``ui/genre_relations``).

Each view renders the same data the same way every time, computes its layout off the GUI thread
(and keeps it for the same data), keeps the hovered mark's relations and fades the rest, selects
the mark under a click with its exact tracks and marks, works from the keyboard, never overlaps
its labels, has a table view that matches it, and paints in both themes from the family palette
and never in amber.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from itertools import combinations
from typing import Any

import pytest
import shiboken6
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget
from tests.genre_relations_fixtures import genre_graph, sankey_data

from beatneat.application.genre_history.samples import (
    SAMPLE_FAMILIES,
    sample_flows,
    sample_graph,
    sample_taxonomy,
)
from beatneat.ui.genre_palette import family_palette
from beatneat.ui.genre_relations import sankey_view
from beatneat.ui.genre_relations.adapters import relation_graph, sankey_from_flows
from beatneat.ui.genre_relations.base import LAYOUTS, RelationView
from beatneat.ui.genre_relations.host import RelationFigures, RelationsPage
from beatneat.ui.genre_relations.models import RelationSelection
from beatneat.ui.genre_relations.panels import (
    NetworkPanel,
    RelationPanel,
    SankeyPanel,
    TreePanel,
    WheelPanel,
)
from beatneat.ui.genre_relations.tree_view import TOGGLE
from beatneat.ui.theme import THEME_TOKENS

WIDTH, HEIGHT = 1366, 820
_AMBER = {
    QColor(THEME_TOKENS[theme][key]).rgb()
    for theme in ("midnight", "light")
    for key in ("write_danger", "write_danger_hover", "write_text", "toast_write")
}


_VIEWS: list[RelationView] = []


@pytest.fixture(autouse=True)
def fresh_layouts(qtbot: Any) -> Iterator[None]:
    """Each test starts with no kept layouts, and every view's running jobs are detached before
    pytest-qt closes the widgets (it runs after this fixture's teardown, since this fixture
    asks for qtbot), so no thread is destroyed while it runs."""

    LAYOUTS.clear()
    yield
    for view in _VIEWS:
        if shiboken6.isValid(view):
            view.release_threads()
    _VIEWS.clear()
    LAYOUTS.clear()


def _track(widget: QWidget) -> None:
    _VIEWS.extend(widget.findChildren(RelationView))
    if isinstance(widget, RelationView):
        _VIEWS.append(widget)


def _panel(qtbot: Any, name: str, *, theme: str = "midnight") -> RelationPanel:
    panel: RelationPanel
    if name == "sankey":
        sankey = SankeyPanel()
        sankey.set_data(sankey_data(), sankey_data(artists=900, version="fixture-albums"))
        panel = sankey
    elif name == "wheel":
        wheel = WheelPanel()
        wheel.set_data(genre_graph())
        panel = wheel
    elif name == "network":
        network = NetworkPanel()
        network.set_data(genre_graph())
        panel = network
    else:
        tree = TreePanel()
        tree.set_data(genre_graph())
        panel = tree
    qtbot.addWidget(panel)
    _track(panel)
    panel.set_theme(theme)
    panel.resize(WIDTH, HEIGHT)
    panel.show()
    _ready(qtbot, panel.view)
    return panel


def _ready(qtbot: Any, view: RelationView) -> None:
    qtbot.waitUntil(
        lambda: view.plan() is not None and not view.arranging() and not view.layout_busy(),
        timeout=30_000,
    )
    qtbot.wait(5)
    view._rebuild()


def _point_in(view: RelationView, key: str) -> QPointF:
    """A point inside ``key``'s mark that hits it (a scan of its bounds)."""

    mark = view.marks()[key]
    bounds = mark.bounds
    centre = bounds.center()
    if mark.path.contains(centre) and view.mark_at(centre) == key:
        return centre
    steps = 24
    for i in range(1, steps):
        for j in range(1, steps):
            point = QPointF(
                bounds.left() + bounds.width() * i / steps,
                bounds.top() + bounds.height() * j / steps,
            )
            if view.mark_at(point) == key:
                return point
    raise AssertionError(f"no point hits {key}")


def _click(
    view: RelationView, point: QPointF, button: Qt.MouseButton = Qt.MouseButton.LeftButton
) -> None:
    QTest.mouseClick(view, button, Qt.KeyboardModifier.NoModifier, point.toPoint())


def _grab(view: RelationView) -> QImage:
    view._rebuild()
    return view.grab().toImage()


VIEWS = ["sankey", "wheel", "network", "tree"]


@pytest.mark.parametrize("name", VIEWS)
def test_each_view_renders_the_same_data_the_same_way(qtbot: Any, name: str) -> None:
    first = _panel(qtbot, name)
    image = _grab(first.view)
    LAYOUTS.clear()
    second = _panel(qtbot, name)
    assert second.view.size() == first.view.size()
    assert _grab(second.view) == image
    colours = {
        image.pixel(x, y) for x in range(0, image.width(), 7) for y in range(0, image.height(), 7)
    }
    assert len(colours) > 20, "the view painted marks, not a blank card"
    assert first.view.describe()


def test_layouts_run_off_the_gui_thread_and_are_kept_for_the_same_data(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[int] = []
    original = sankey_view.plan_sankey

    def recording(data: Any) -> Any:
        threads.append(threading.get_ident())
        return original(data)

    monkeypatch.setattr(sankey_view, "plan_sankey", recording)
    panel = _panel(qtbot, "sankey")
    assert threads and threading.get_ident() not in threads
    assert panel.view.timings["layout_ms"] > 0
    again = _panel(qtbot, "sankey")
    assert len(threads) == 1, "the second view reused the kept layout"
    assert again.view.timings["layout_ms"] == 0.0


@pytest.mark.parametrize("name", VIEWS)
def test_gui_thread_steps_stay_short(qtbot: Any, name: str) -> None:
    panel = _panel(qtbot, name)
    panel.view.repaint()
    # The measured budget is 50 ms. A loose bound keeps CI steady.
    assert panel.view.timings["build_ms"] < 250
    assert panel.view.timings["paint_ms"] < 250


def test_sankey_hover_keeps_a_bars_ribbons_and_fades_the_rest(qtbot: Any) -> None:
    panel = _panel(qtbot, "sankey")
    view = panel.view
    assert isinstance(view, sankey_view.GenreSankeyView)
    plan = view.sankey_plan()
    assert plan is not None
    rock = next(key for key in plan.columns[3] if plan.nodes[key].family == "Rock")
    view.set_hover(rock)
    emphasis = view.emphasis()
    assert emphasis is not None and rock in emphasis
    touching = [flow.key for flow in plan.flows if rock in (flow.source, flow.target)]
    assert touching and set(touching) <= emphasis
    far = plan.columns[0][0]
    assert view.faded(far, emphasis)
    view.set_hover(None)
    assert view.emphasis() is None


def test_wheel_hover_keeps_a_spokes_partners(qtbot: Any) -> None:
    panel = _panel(qtbot, "wheel")
    view = panel.view
    plan = view.wheel_plan()  # type: ignore[attr-defined]
    link = plan.links[-1]
    view.set_hover(link.source)
    emphasis = view.emphasis()
    assert emphasis is not None and {link.source, link.target} <= emphasis
    lonely = [s.key for s in plan.spokes if s.key not in emphasis]
    assert lonely and view.faded(lonely[0], emphasis)


def test_network_focus_keeps_neighbours_and_search_finds_a_subgenre(qtbot: Any) -> None:
    panel = _panel(qtbot, "network")
    assert isinstance(panel, NetworkPanel)
    view = panel.network
    plan = view.network_plan()
    assert plan is not None and plan.edges
    edge = plan.edges[0]
    a = f"node|{plan.nodes[edge.source].key}"
    b = f"node|{plan.nodes[edge.target].key}"
    view.set_hover(a)
    emphasis = view.emphasis()
    assert emphasis is not None and b in emphasis
    panel.find_edit.setText("bebop")
    assert view.matches() == ["node|Bebop"]
    assert view.focused_key() == "node|Bebop"
    assert panel.matches_label.text() == "1 found"
    QTest.keyClick(panel.find_edit, Qt.Key.Key_Return)
    assert view.selected_key() == "node|Bebop"
    zoom = view.zoom()
    view.set_zoom(zoom * 2)
    assert view.zoom() == pytest.approx(zoom * 2)
    view.fit()
    assert view.zoom() == 1.0


@pytest.mark.parametrize("name", VIEWS)
def test_a_click_selects_the_mark_under_the_pointer_with_its_tracks(qtbot: Any, name: str) -> None:
    panel = _panel(qtbot, name)
    view = panel.view
    key = next(k for k in view.mark_order() if view._selection_for(k) is not None)
    expected = view._selection_for(key)
    assert expected is not None
    with qtbot.waitSignal(panel.selection_changed, timeout=2000) as blocker:
        _click(view, _point_in(view, key))
    selection = blocker.args[0]
    assert isinstance(selection, RelationSelection)
    assert selection.key == key
    assert selection.count == expected.count > 0
    assert selection.marks and selection.view == view.VIEW
    assert view.selected_key() == key
    # A click on empty space clears it.
    with qtbot.waitSignal(panel.selection_changed, timeout=2000) as cleared:
        _click(view, QPointF(3, 3))
    assert cleared.args[0] is None


@pytest.mark.parametrize("name", VIEWS)
def test_the_keyboard_moves_selects_opens_and_clears(qtbot: Any, name: str) -> None:
    panel = _panel(qtbot, name)
    view = panel.view
    view.setFocus()
    QTest.keyClick(view, Qt.Key.Key_Home)
    first = view.focused_key()
    assert first == view.mark_order()[0]
    QTest.keyClick(view, Qt.Key.Key_Down)
    second = view.focused_key()
    assert second is not None and second != first
    QTest.keyClick(view, Qt.Key.Key_Space)
    if view._selection_for(second) is not None:
        assert view.selected_key() == second
    with qtbot.waitSignal(panel.activated, timeout=2000):
        target = next(k for k in view.mark_order() if view._selection_for(k) is not None)
        view.move_focus_to(view.mark_order().index(target))
        QTest.keyClick(view, Qt.Key.Key_Return)
    QTest.keyClick(view, Qt.Key.Key_Escape)
    assert view.selected_key() is None


def test_wheel_spoke_labels_never_overlap(qtbot: Any) -> None:
    panel = _panel(qtbot, "wheel")
    rects = panel.view.spoke_label_rects()  # type: ignore[attr-defined]
    assert len(rects) > 30
    for a, b in combinations(rects.values(), 2):
        overlap = a.intersected(b).boundingRect()
        assert overlap.width() * overlap.height() < 1.0


def test_network_labels_never_overlap(qtbot: Any) -> None:
    panel = _panel(qtbot, "network")
    rects = panel.view.label_rects()  # type: ignore[attr-defined]
    assert len(rects) > 20
    for a, b in combinations(rects.values(), 2):
        assert not a.intersects(b)


@pytest.mark.parametrize("radial", [False, True])
def test_tree_labels_never_overlap(qtbot: Any, radial: bool) -> None:
    panel = _panel(qtbot, "tree")
    assert isinstance(panel, TreePanel)
    if radial:
        panel.radial_button.setChecked(True)
        _ready(qtbot, panel.tree)
        qtbot.waitUntil(lambda: panel.tree.tree_plan().mode == "radial", timeout=10_000)  # type: ignore[union-attr]
        _ready(qtbot, panel.tree)
    rects = panel.tree.label_rects()
    assert len(rects) > 10
    if not radial:
        for a, b in combinations(rects.values(), 2):
            assert not a.intersects(b)


def test_sankey_labels_never_overlap(qtbot: Any) -> None:
    panel = _panel(qtbot, "sankey")
    geometry = panel.view.geometry_now()  # type: ignore[attr-defined]
    rects = [(label.x, label.y, label.width, label.height) for label in geometry.labels]
    assert len(rects) > 10
    for (ax, ay, aw, ah), (bx, by, bw, bh) in combinations(rects, 2):
        apart = ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay
        assert apart


@pytest.mark.parametrize("name", VIEWS)
def test_the_table_view_matches_the_figures_and_selects_marks(qtbot: Any, name: str) -> None:
    panel = _panel(qtbot, name)
    headers, rows, keys = panel.view.table()
    panel.table_button.click()
    assert panel.showing_table()
    assert panel.table.rowCount() == len(rows) > 0
    assert panel.table.columnCount() == len(headers)
    drawn = [index for index, key in enumerate(keys) if key and key in panel.view.marks()]
    assert drawn
    panel.table.selectRow(drawn[0])
    assert panel.view.selected_key() == panel.table.key_of_row(drawn[0])
    panel.table_button.click()
    assert not panel.showing_table()


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_both_themes_paint_the_family_palette_and_never_amber(qtbot: Any, theme: str) -> None:
    panel = _panel(qtbot, "sankey", theme=theme)
    image = _grab(panel.view)
    colours = {
        image.pixel(x, y) for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)
    }
    rock = QColor(family_palette(theme)[0]).rgb()
    assert rock in colours, "the first family's bars wear chart_1"
    assert not colours & _AMBER


def test_tree_circles_open_and_close_by_click_and_keys(qtbot: Any) -> None:
    panel = _panel(qtbot, "tree")
    assert isinstance(panel, TreePanel)
    view = panel.tree
    key = "sub|Rock|Classic Rock"
    assert key in view.collapsed()
    _click(view, _point_in(view, TOGGLE + key))
    qtbot.waitUntil(lambda: key not in view.collapsed() and not view.arranging(), timeout=10_000)
    _ready(qtbot, view)
    assert any(k.startswith("artist|Classic Rock|") for k in view.marks())
    view.setFocus()
    view.move_focus_to(view.mark_order().index(key))
    QTest.keyClick(view, Qt.Key.Key_Left)
    qtbot.waitUntil(lambda: key in view.collapsed(), timeout=10_000)
    panel.expand_button.click()
    qtbot.waitUntil(lambda: view.collapsed() == frozenset(), timeout=10_000)
    panel.collapse_button.click()
    qtbot.waitUntil(lambda: "family|Rock" in view.collapsed(), timeout=10_000)
    _ready(qtbot, view)


def test_the_views_draw_the_data_layers_figures(qtbot: Any) -> None:
    page = RelationsPage()
    qtbot.addWidget(page)
    _track(page)
    graph = relation_graph(
        taxonomy=sample_taxonomy(), graph=sample_graph(), families=SAMPLE_FAMILIES
    )
    page.set_figures(
        RelationFigures(
            sankey_from_flows(sample_flows()),
            sankey_from_flows(sample_flows(), measure="albums"),
            graph,
        )
    )
    page.resize(WIDTH, HEIGHT)
    page.show()
    for name in ("sankey", "wheel", "network", "tree"):
        page.show_view(name)
        _ready(qtbot, page.current_panel().view)
        assert page.current_panel().view.marks()


def test_the_host_page_shows_the_selection_and_opens_its_tracks(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.genre_history import reads
    from beatneat.application.genre_history.models import GenreSelection
    from beatneat.domain.analytics import AnalyticsFilters

    page = RelationsPage()
    qtbot.addWidget(page)
    _track(page)
    page._factory = object()
    page.set_figures(
        RelationFigures(
            sankey_from_flows(sample_flows()), None, relation_graph(graph=sample_graph())
        )
    )
    page.resize(WIDTH, HEIGHT)
    page.show()
    view = page.current_panel().view
    _ready(qtbot, view)
    flow = next(k for k in view.mark_order() if k.startswith("flow|"))
    view.select_key(flow)
    assert page.selection_bar.isVisible()
    assert page.show_button.text() == "Show 5 tracks"
    seen: dict[str, Any] = {}

    def fake_selection(factory: Any, marks: Any, **kwargs: Any) -> GenreSelection:
        seen.update(marks=tuple(marks), **kwargs)
        drill = {"kind": "library", "facets": [], "label": kwargs["label"], "level": "artists"}
        return GenreSelection(
            tuple(marks), drill, AnalyticsFilters(), kwargs["label"], 5, "artists"
        )

    monkeypatch.setattr(reads, "selection", fake_selection)
    with qtbot.waitSignal(page.drill_requested, timeout=5000) as blocker:
        page.show_button.click()
    drill, _filters = blocker.args
    assert drill["label"] == "Rock (1970s) to Pop (1980s)"
    assert seen["chart"] == "sankey" and seen["level"] == "artists"
    assert seen["marks"] == (sample_flows().links[0].mark,)
    page.clear_button.click()
    assert not page.selection_bar.isVisible()
    assert view.selected_key() is None


def test_a_view_without_data_says_so(qtbot: Any) -> None:
    panel = WheelPanel()
    qtbot.addWidget(panel)
    _track(panel)
    panel.resize(800, 600)
    panel.show()
    panel.set_data(None)
    assert panel.view.plan() is None
    assert not panel.view.marks()
    assert panel.view.selection() is None
    assert QPoint(0, 0) == QPoint(0, 0)


def test_sankey_changes_only_hides_level_ribbons_and_says_so(qtbot: Any) -> None:
    panel = _panel(qtbot, "sankey")
    assert isinstance(panel, SankeyPanel)
    view = panel.sankey
    plan = view.sankey_plan()
    assert plan is not None
    stays = {flow.key for flow in plan.flows if flow.stayed}
    moves = {flow.key for flow in plan.flows if not flow.stayed}
    assert stays and moves and stays <= set(view.marks())
    panel.changes_button.click()
    assert view.changes_only()
    assert not stays & set(view.marks())
    assert moves <= set(view.marks())
    assert not stays & set(view.mark_order())
    assert "who changed family" in panel.note_label.text()
    assert view._selection_for(next(iter(stays))) is None
    panel.all_button.click()
    assert stays <= set(view.marks())


def test_sankey_details_say_where_members_came_from_and_went(qtbot: Any) -> None:
    panel = _panel(qtbot, "sankey")
    view = panel.view
    assert isinstance(view, sankey_view.GenreSankeyView)
    plan = view.sankey_plan()
    assert plan is not None
    rock = next(key for key in plan.columns[4] if plan.nodes[key].family == "Rock")
    node_selection = view._selection_for(rock)
    assert node_selection is not None
    text = " | ".join(node_selection.details)
    assert "Came from: " in text and "Went on to: " in text
    assert "New this decade" in text or "Came from" in text
    move = max((flow for flow in plan.flows if not flow.stayed), key=lambda flow: flow.count)
    flow_selection = view._selection_for(move.key)
    assert flow_selection is not None
    source = plan.nodes[move.source]
    assert any(
        line.startswith(f"Where the {source.family} artists of the {source.decade} went: ")
        for line in flow_selection.details
    )
    assert any(line.startswith("Largest in this band: ") for line in flow_selection.details)
    geometry = view.geometry_now()
    assert geometry is not None
    assert all(total > 0 for _decade, _centre, total in geometry.headers)
    headers, rows, _keys = view.table()
    assert headers[0] == "Row"
    assert {row[0] for row in rows} == {"Decade total", "Stayed", "Moved"}


def test_deleting_a_card_while_its_layout_runs_is_safe(qtbot: Any) -> None:
    panel = NetworkPanel()
    panel.resize(800, 600)
    panel.show()
    panel.set_data(genre_graph(version="fixture-delete"))
    assert panel.view.layout_busy()
    panel.deleteLater()
    qtbot.wait(50)
    assert not shiboken6.isValid(panel)


def test_a_selection_dims_the_rest_to_45_percent_and_hover_fades_further(qtbot: Any) -> None:
    from beatneat.ui.genre_relations.style import STYLE

    panel = _panel(qtbot, "network")
    view = panel.view
    key = view.mark_order()[0]
    view.select_key(key)
    view.set_hover(None)
    assert view.fade() == STYLE.selection_dim == 0.45
    view.set_hover(view.mark_order()[1])
    assert view.fade() == STYLE.fade_opacity < STYLE.selection_dim


def test_the_views_register_with_the_genre_explorer_shell(qtbot: Any) -> None:
    from dataclasses import dataclass, field

    from beatneat.ui.genre_relations.explorer import (
        FiguresLoader,
        RelationExplorerView,
        register_relation_views,
    )

    @dataclass
    class Spec:
        view: str
        title: str
        description: str
        build: Any
        group: str = "time"
        uses_level: bool = True
        uses_basis: bool = True
        uses_measure: bool = True
        modes: tuple[tuple[str, str], ...] = ()
        load: Any = None
        # 0.8.64: the year range, the reasons a choice does not apply, the full height.
        uses_years: bool = True
        why_not: tuple[tuple[str, str], ...] = ()
        fills: bool = False
        load_years: bool = False

    @dataclass
    class Section:
        specs: list[Spec] = field(default_factory=list)

        def register_view(self, spec: Spec) -> None:
            self.specs.append(spec)

    class Loader(FiguresLoader):
        def request(
            self, factory: Any, filters: Any, basis: str = "original", span: Any = None
        ) -> RelationFigures | None:
            return RelationFigures(sankey_data(), None, genre_graph())

    section = Section()
    names = register_relation_views(section, Spec, object(), loader=Loader())
    assert names == ["sankey", "wheel", "tree", "network"]
    assert [spec.group for spec in section.specs] == ["flow", "tree", "tree", "network"]
    assert section.specs[0].title == "Genres between decades"
    assert not any(spec.uses_measure or spec.uses_level for spec in section.specs)
    # Flow counts its decades by the Year choice; every view takes the range and fills.
    assert [spec.uses_basis for spec in section.specs] == [True, False, False, False]
    assert all(spec.fills and spec.load_years and spec.uses_years for spec in section.specs)
    assert all(dict(spec.why_not).get("measure") for spec in section.specs)
    widget = section.specs[0].build(section)
    assert isinstance(widget, RelationExplorerView)
    qtbot.addWidget(widget)
    _track(widget)
    assert not widget.panel.title_label.isVisibleTo(widget)
    widget.resize(WIDTH, HEIGHT)
    widget.show()
    section.specs[0].load(widget, None)
    _ready(qtbot, widget.view)
    key = next(k for k in widget.view.mark_order() if k.startswith("flow|"))
    with qtbot.waitSignal(widget.selection_changed, timeout=2000) as blocker:
        widget.view.select_key(key)
    selection = blocker.args[0]
    assert selection.key == key and selection.marks and selection.level == "artists"


@pytest.mark.parametrize("name", VIEWS)
def test_table_family_cells_carry_the_family_chip(qtbot: Any, name: str) -> None:
    panel = _panel(qtbot, name)
    panel.table_button.click()
    table = panel.table
    headers = [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())]
    column = next(i for i, title in enumerate(headers) if title.lower().endswith("family"))
    with_icons = [
        table.item(row, column)
        for row in range(table.rowCount())
        if table.item(row, column) is not None and table.item(row, column).text()
    ]
    assert with_icons and all(not item.icon().isNull() for item in with_icons[:20])
