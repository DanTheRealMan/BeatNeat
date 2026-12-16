"""Review probes (0.8.65 genre explorer): paint, hover, hit-test and resize while the figure
changes, through public paths only (no private state written).

Each step paints synchronously (``grab``) and moves the mouse over where the old marks were.
pytest-qt fails the test when a paint or mouse handler raises.

The tree probes raise the reported KeyError (``_paint_labels``, ``item = model_items[key]``)
with v0.8.63's tree view; they pass with v0.8.64's and with this branch's.
"""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import QPoint, QPointF
from PySide6.QtTest import QTest
from tests.genre_relations_fixtures import genre_graph

from beatneat.ui.genre_relations.base import LAYOUTS, RelationView
from beatneat.ui.genre_relations.network_view import GenreNetworkView
from beatneat.ui.genre_relations.tree_view import TaxonomyTreeView
from beatneat.ui.genre_relations.wheel_view import GenreWheelView


def _poke(view: RelationView, points: list[QPointF]) -> None:
    for point in points[:25]:
        QTest.mouseMove(view, QPoint(int(point.x()), int(point.y())))
        view.grab()


def _old_points(view: RelationView) -> list[QPointF]:
    return [mark.bounds.center() for mark in view.marks().values()]


@pytest.mark.parametrize("mode", ["tidy", "radial"])
def test_tree_paint_hover_resize_while_figure_shrinks_and_empties(qtbot: Any, mode: str) -> None:
    LAYOUTS.clear()
    view = TaxonomyTreeView()
    qtbot.addWidget(view)
    view.resize(1000, 640)
    view.show()
    view.set_mode(mode)  # type: ignore[arg-type]
    view.set_data(genre_graph(families=3, version="probe-a"))
    qtbot.waitUntil(lambda: view.tree_plan() is not None and not view.arranging())
    view.expand_all()
    qtbot.waitUntil(lambda: view.tree_plan() is not None and not view.arranging())
    old = _old_points(view)
    assert old
    _poke(view, old[:3])
    first = next(key for key in view.mark_order() if not key.startswith("toggle|"))
    view.select_key(first)
    for graph in (
        genre_graph(families=1, version="probe-b"),
        genre_graph(families=2, seed=9, version="probe-c"),
        None,
        genre_graph(families=1, seed=3, version="probe-d"),
    ):
        view.set_data(graph)
        # Paint, hover and resize while the new layout is still pending.
        view.grab()
        _poke(view, old)
        view.resize(700, 420)
        view.grab()
        _poke(view, old)
        view.resize(1000, 640)
        qtbot.waitUntil(lambda: not view.arranging())
        view.grab()
        _poke(view, old)
        old = _old_points(view) or old
        # A collapse change while hovering, then a new figure before it lands.
        view.collapse_all()
        _poke(view, old)
    view.release_threads()


def test_network_paint_hover_while_figure_shrinks_and_empties(qtbot: Any) -> None:
    LAYOUTS.clear()
    view = GenreNetworkView()
    qtbot.addWidget(view)
    view.resize(900, 640)
    view.show()
    view.set_data(genre_graph(families=4, version="probe-net-a"))
    qtbot.waitUntil(lambda: view.network_plan() is not None and not view.arranging())
    old = _old_points(view)
    assert old
    for graph in (
        genre_graph(families=1, version="probe-net-b"),
        None,
        genre_graph(families=2, seed=5, version="probe-net-c"),
    ):
        _poke(view, old[:2])
        view.set_data(graph)
        view.grab()
        _poke(view, old)
        view.resize(600, 400)
        view.grab()
        view.resize(900, 640)
        qtbot.waitUntil(lambda: not view.arranging())
        view.grab()
        _poke(view, old)
        old = _old_points(view) or old
    view.release_threads()


def test_wheel_paint_hover_while_figure_shrinks_and_empties(qtbot: Any) -> None:
    LAYOUTS.clear()
    view = GenreWheelView()
    qtbot.addWidget(view)
    view.resize(900, 640)
    view.show()
    view.set_data(genre_graph(families=4, version="probe-wheel-a"))
    qtbot.waitUntil(lambda: view.plan() is not None and not view.arranging())
    old = _old_points(view)
    for graph in (
        genre_graph(families=1, version="probe-wheel-b"),
        None,
        genre_graph(families=2, seed=5, version="probe-wheel-c"),
    ):
        _poke(view, old[:2])
        view.set_data(graph)
        view.grab()
        _poke(view, old)
        view.resize(600, 400)
        view.grab()
        view.resize(900, 640)
        qtbot.waitUntil(lambda: not view.arranging())
        view.grab()
        _poke(view, old)
        old = _old_points(view) or old
    view.release_threads()
