"""Click a relationship mark, then resolve the actual Show tracks request in Library."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import Qt
from tests.ui.test_v0864_genre_sequencing_ui import WAIT, _ready, _section, _stream_pick
from tests.unit.application.genre_history_support import Track, build_library

from beatneat.db.repositories import InventoryRepository
from beatneat.domain.analytics import AnalyticsFilters, slice_from_drill
from beatneat.domain.library import InventoryFilter
from beatneat.ui import review_messages as msg
from beatneat.ui.genre_relations import explorer
from beatneat.ui.genre_relations.base import RelationView
from beatneat.ui.genres_time_data import GenreHistorySource


@pytest.fixture
def music(qtbot, tmp_path):
    tracks = [
        *(Track("DJ Paper", None, "Set", f"Cut {i}", 1990, ("House",)) for i in range(4)),
        Track("Copper", None, "Set", "Fifth", 1990, ("House",)),
        Track("DJ Paper", None, "Deep", "Sixth", 1991, ("Ambient",)),
        *(Track("DJ Paper", None, "Rock", f"Rock {i}", 1980, ("Rock",)) for i in range(22)),
    ]
    factory, ids = build_library(tmp_path, tracks)
    section = _section(
        qtbot, GenreHistorySource(lambda: factory), factory=factory, loader=explorer.FiguresLoader()
    )
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)

    def check(expected, filters=None):
        _ready(qtbot, section)
        opened.clear()
        section.show_button.click()
        (drill,) = opened
        scope = InventoryFilter(analytics=slice_from_drill(drill, filters or AnalyticsFilters()))
        with factory() as session:
            rows = InventoryRepository(session).list_page(
                limit=100, offset=0, inventory_filter=scope
            )
            assert {row.id for row in rows} == set(expected), section.show_button.text()
        assert section.selection_plan().tracks == len(expected)
        assert section.show_button.text() == msg.GTIME_SHOW_TOTAL(n=len(expected))
        assert section.show_button.accessibleName() == section.show_button.text()

    try:
        yield section, ids, check
    finally:
        for relation in section.findChildren(RelationView):
            relation.release_threads()
        section.shutdown()


def _view(qtbot, section, name="tree"):
    section.show_view(name)
    body = section.card(name).content
    view = body.view
    qtbot.waitUntil(
        lambda: body.panel.isEnabled() and view.plan() is not None and not view.arranging(),
        timeout=WAIT,
    )
    return view


def _click(qtbot, view, key, modifiers=Qt.KeyboardModifier.NoModifier):
    qtbot.waitUntil(lambda: key in view.mark_order() and not view.arranging(), timeout=WAIT)
    point = view.mark_centre(key).toPoint()
    assert view.mark_at(point) == key
    qtbot.mouseClick(view, Qt.MouseButton.LeftButton, modifiers, point)


@pytest.mark.parametrize("mode", ["tidy", "radial"])
def test_tree_click_replaces_an_earlier_chart_and_opens_each_level(qtbot, music, mode):
    section, ids, check = music
    section.selection.select_only(_stream_pick(section))
    check(ids[6:])
    view = _view(qtbot, section)
    view.set_mode(mode)
    view.expand_all()
    _click(qtbot, view, "artist|House|DJ Paper")
    check(ids[:4])
    _click(qtbot, view, "sub|Electronic|House")
    check(ids[:5])
    _click(qtbot, view, "family|Electronic")
    check(ids[:6])
    _click(qtbot, view, "artist|House|Copper")
    check(ids[4:5])
    _click(qtbot, view, "artist|Ambient|DJ Paper")
    check(ids[5:6])


def test_range_and_analytics_filters_replace_the_old_tree_scope(qtbot, music):
    section, ids, check = music
    view = _view(qtbot, section)
    family = "family|Electronic"
    _click(qtbot, view, family)
    check(ids[:6])
    section.set_year_range(1990)
    assert not section.show_button.isEnabled()
    _click(qtbot, _view(qtbot, section), family)
    check(ids[:5])
    section.set_year_range(None)
    filters = AnalyticsFilters(genres=("ambient",))
    section.set_filters(filters)
    assert not section.show_button.isEnabled()
    _click(qtbot, _view(qtbot, section), family)
    check(ids[5:6], filters)
    section.set_filters(AnalyticsFilters())
    _click(qtbot, _view(qtbot, section), family)
    check(ids[:6])


def test_same_mark_recounts_and_rejects_late_answers_from_old_filters(qtbot, music):
    from beatneat.ui.genres_time_section import _Counted

    section, ids, check = music
    key = "sub|Electronic|House"
    view = _view(qtbot, section)
    _click(qtbot, view, key)
    check(ids[:5])
    old_generation = section._generation
    old_keys = section.selection.identity()
    answer = section.selection_plan().drill
    filters = AnalyticsFilters(genres=("house",))
    section.set_filters(filters)
    _click(qtbot, _view(qtbot, section), key)
    assert section.selection.identity() == old_keys
    assert not section.show_button.isEnabled()
    section._counted(_Counted(old_keys, True, (answer, 26), (), old_generation))
    assert not section.show_button.isEnabled()
    check(ids[:5], filters)


def test_combined_folder_year_and_genre_filters(qtbot, tmp_path, music):
    section, ids, check = music
    filters = AnalyticsFilters(
        folders=(str(tmp_path / "Music"),), genres=("house",), year_from=1990, year_to=1990
    )
    section.set_filters(filters)
    view = _view(qtbot, section)
    view.expand_all()
    _click(qtbot, view, "artist|House|DJ Paper")
    check(ids[:4], filters)
    _click(qtbot, view, "family|Electronic")
    check(ids[:5], filters)
    section.set_filters(AnalyticsFilters(folders=(str(tmp_path / "Missing"),)))
    assert not section.show_button.isEnabled()
    qtbot.waitUntil(lambda: view.isEnabled() and not view.mark_order(), timeout=WAIT)
    assert not section.selection.picks()


def test_switching_views_keeps_picks_until_escape_or_a_new_selection(qtbot, music):
    section, ids, check = music
    section.selection.select_only(_stream_pick(section))
    tree = _view(qtbot, section)
    check(ids[6:])
    qtbot.keyClick(tree, Qt.Key.Key_Escape)
    assert not section.show_button.isEnabled()
    _click(qtbot, tree, "family|Electronic")
    check(ids[:6])
    wheel = _view(qtbot, section, "wheel")
    check(ids[:6])
    house = next(key for key in wheel.mark_order() if key.endswith("|House"))
    assert wheel.select_key(house)
    check(ids[:5])
    assert tree.selected_key() is None


def test_ctrl_combines_distinct_tracks_and_clear_resets_the_view(qtbot, music):
    section, ids, check = music
    section.selection.select_only(_stream_pick(section))
    view = _view(qtbot, section)
    view.expand_all()
    _click(qtbot, view, "artist|House|DJ Paper", Qt.KeyboardModifier.ControlModifier)
    check(ids[6:] + ids[:4])
    _click(qtbot, view, "artist|House|Copper", Qt.KeyboardModifier.ControlModifier)
    check(ids[6:] + ids[:5])
    _click(qtbot, view, "artist|House|Copper", Qt.KeyboardModifier.ControlModifier)
    check(ids[6:] + ids[:4])
    assert view.selected_key() == "artist|House|DJ Paper"
    _click(qtbot, view, "sub|Electronic|House", Qt.KeyboardModifier.ControlModifier)
    check(ids[6:] + ids[:5])
    section.clear_button.click()
    assert view.selected_key() is None
    assert not section.show_button.isEnabled()
    qtbot.keyClick(view, Qt.Key.Key_Space)
    check(ids[:5])
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    assert not section.show_button.isEnabled()


def test_tree_table_replaces_previous_choice_and_drops_stale_rows(qtbot, music):
    section, ids, check = music
    section.selection.select_only(_stream_pick(section))
    _view(qtbot, section)
    panel = section.card("tree").content.panel
    panel.show_table(True)
    table = panel.table
    index = next(
        i for i in range(table.rowCount()) if table.key_of_row(i) == "artist|House|DJ Paper"
    )
    table.selectRow(index)
    check(ids[:4])
    section.clear_button.click()
    assert not table.selectedIndexes()
    table.selectRow(index)
    check(ids[:4])
    panel.set_data(None)
    assert not table.rowCount()
    assert not section.show_button.isEnabled()


def test_escape_clears_a_table_selection(qtbot, music):
    section, ids, check = music
    _view(qtbot, section)
    section.table_button.click()
    table = section.card("tree").content.panel.table
    table.sortItems(3, Qt.SortOrder.DescendingOrder)
    index = next(
        i for i in range(table.rowCount()) if table.key_of_row(i) == "artist|House|DJ Paper"
    )
    table.selectRow(index)
    check(ids[:4])
    qtbot.keyClick(table, Qt.Key.Key_Escape)
    assert not section.show_button.isEnabled()
    assert not table.selectedIndexes()


@pytest.mark.parametrize("toggle_off", [True, False])
def test_clicking_selected_table_row_toggles_or_replaces_other_picks(qtbot, music, toggle_off):
    section, ids, check = music
    section.selection.select_only(_stream_pick(section))
    _view(qtbot, section)
    section.table_button.click()
    table = section.card("tree").content.panel.table
    i = next(i for i in range(table.rowCount()) if table.key_of_row(i) == "artist|House|DJ Paper")
    point = table.visualItemRect(table.item(i, 0)).center()
    ctrl = Qt.KeyboardModifier.ControlModifier
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, ctrl, point)
    check(ids[6:] + ids[:4])
    modifiers = ctrl if toggle_off else Qt.KeyboardModifier.NoModifier
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, modifiers, point)
    check(ids[6:] if toggle_off else ids[:4])


def test_flow_changes_only_filters_table_rows_and_drops_hidden_pick(qtbot):
    from tests.genre_relations_fixtures import sankey_data

    from beatneat.ui.genre_relations.panels import SankeyPanel

    panel = SankeyPanel()
    qtbot.addWidget(panel)
    panel.resize(720, 480)
    panel.show()
    try:
        data = sankey_data()
        panel.set_data(data)
        view = panel.view
        qtbot.waitUntil(lambda: view.plan() is not None and not view.arranging(), timeout=WAIT)
        panel.show_table(True)
        _, rows, keys = view.table()
        stays = {k for row, k in zip(rows, keys, strict=True) if row[0] == "Stayed"}
        assert stays and view.select_key(next(iter(stays)))
        panel.changes_button.click()
        assert view.selection() is None
        assert panel.table.rowCount() == len(keys) - len(stays)
        assert set(view.table()[2]) == set(keys) - stays
        panel.all_button.click()
        assert panel.table.rowCount() == len(keys)
    finally:
        panel.view.release_threads()


def test_switching_flow_unit_cannot_open_previous_tracks(qtbot, music):
    section, ids, check = music
    view = _view(qtbot, section, "sankey")
    panel = section.card("sankey").content.panel
    key = next(k for k in view.mark_order() if k.startswith("node|") and "Rock" in k)
    assert view.select_key(key)
    check(ids[6:])
    panel.albums_button.click()
    assert panel.unit() == "albums"
    assert not section.show_button.isEnabled()
    assert not section.selection.picks()


@pytest.mark.parametrize("toggle_last_off", [True, False])
def test_flow_unit_drops_only_flow_picks_even_after_ctrl_toggle(qtbot, music, toggle_last_off):
    section, ids, check = music
    tree = _view(qtbot, section)
    _click(qtbot, tree, "sub|Electronic|House")
    view = _view(qtbot, section, "sankey")
    panel = section.card("sankey").content.panel
    first, second = [k for k in view.mark_order() if k.startswith("node|")][:2]
    for key in [first, second] + ([second] if toggle_last_off else []):
        _click(qtbot, view, key, Qt.KeyboardModifier.ControlModifier)
    assert len(section.selection.picks()) == (2 if toggle_last_off else 3)
    panel.albums_button.click()
    assert section.selection.keys() == {("external", "tree", "sub|Electronic|House")}
    check(ids[:5])


def test_new_figures_disable_old_rows_until_layout_lands(qtbot, music, monkeypatch):
    from dataclasses import replace

    section, _ids, _check = music
    view = _view(qtbot, section)
    panel = section.card("tree").content.panel
    panel.show_table(True)
    previous = view._graph
    # Keep the second layout pending after reading the new figures.
    monkeypatch.setattr(view._runner, "replace_when_idle", lambda _job: None)
    panel.set_data(replace(previous, version=previous.version + ":next"))
    assert view.arranging()
    assert not panel.table.isEnabled() or not panel.table.rowCount()
    assert not view.isEnabled() or not view.mark_order()


def test_network_find_refreshes_its_matches_after_filter_changes(qtbot, music):
    section, ids, check = music
    view = _view(qtbot, section, "network")
    panel = section.card("network").content.panel
    panel.find_edit.setText("House")
    qtbot.keyClick(panel.find_edit, Qt.Key.Key_Return)
    check(ids[:5])
    filters = AnalyticsFilters(genres=("ambient",))
    section.set_filters(filters)
    _view(qtbot, section, "network")
    assert not view.matches()
    assert not section.show_button.isEnabled()
    section.set_filters(AnalyticsFilters())
    _view(qtbot, section, "network")
    assert view.matches() == ["node|House"]
    qtbot.keyClick(panel.find_edit, Qt.Key.Key_Return)
    check(ids[:5])


def test_unopenable_tree_row_cannot_leave_previous_tracks_ready_to_open(qtbot, music):
    from dataclasses import replace

    section, ids, check = music
    view = _view(qtbot, section)
    panel = section.card("tree").content.panel
    graph = view._graph
    # Long names can be shown and counted, but their query cannot be sent to Library.
    rows = tuple(
        replace(item, query=None) if item.name == "House" else item for item in graph.subgenres
    )
    panel.set_data(replace(graph, subgenres=rows, version=graph.version + ":blocked"))
    _click(qtbot, view, "family|Electronic")
    check(ids[:6])
    panel.show_table(True)
    table = panel.table
    table.selectRow(
        next(i for i in range(table.rowCount()) if table.key_of_row(i) == "sub|Electronic|House")
    )
    assert not section.show_button.isEnabled()
    assert not section.selection.picks()


@pytest.mark.parametrize("name", ["wheel", "network", "sankey"])
def test_each_table_row_selects_its_own_query_even_when_not_drawn(qtbot, name):
    from tests.genre_relations_fixtures import genre_graph, sankey_data

    from beatneat.ui.genre_relations.panels import NetworkPanel, SankeyPanel, WheelPanel

    if name == "sankey":
        panel = SankeyPanel()
        data = sankey_data()
        panel.set_data(data)
        expected = [
            row.query for row in sorted(data.nodes, key=lambda n: (n.decade, -n.count, n.family))
        ]
        expected += [
            row.query
            for row in sorted(
                data.flows, key=lambda f: (f.source_decade, -f.count, f.source_family)
            )
        ]
    else:
        graph = genre_graph()
        if name == "wheel":
            panel = WheelPanel()
        else:
            panel = NetworkPanel()
            panel.network._max_nodes = 5
        panel.set_data(graph)
        by_name = {row.name: row.query for row in graph.subgenres}
        expected = [by_name[row[0]] for row in panel.view.table()[1]]

    qtbot.addWidget(panel)
    panel.resize(720, 480)
    panel.show()
    try:
        view = panel.view
        qtbot.waitUntil(lambda: view.plan() is not None and not view.arranging(), timeout=WAIT)
        panel.show_table(True)
        table = panel.table
        assert len(expected) == table.rowCount()
        table.sortItems(1, Qt.SortOrder.DescendingOrder)
        for i in range(table.rowCount()):
            original = table.item(i, 0).data(int(Qt.ItemDataRole.UserRole) + 2)
            table.selectRow(i)
            selection = view.selection()
            assert selection is not None
            assert selection.query == expected[original]
            if selection.key not in view.marks():
                assert view.emphasis() is None or view.emphasis() & view.marks().keys()
    finally:
        view.release_threads()
