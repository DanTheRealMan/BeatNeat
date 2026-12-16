"""0.8.65: the Genre explorer's tree and network skip a mark that is missing something to paint.

A repaint can meet a mark that the layout, a label or the pointer still names while its genre,
its place or its size is already gone (the reported crash was such a label). Clicks and resizes
no longer lead there (``test_review_0865_genre_explorer_paint_probes``), so each gap is made here
by hand: the rest of the picture is painted and nothing is raised.

Synthetic genres only.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from PySide6.QtGui import QImage, QPainter
from tests.genre_relations_fixtures import genre_graph

from beatneat.ui.genre_relations.base import LAYOUTS, RelationView
from beatneat.ui.genre_relations.network_view import GenreNetworkView
from beatneat.ui.genre_relations.tree_layout import ROOT
from beatneat.ui.genre_relations.tree_view import TaxonomyTreeView, TreeLayout


def _shown(qtbot: Any, view: RelationView, families: int, *, mode: str = "") -> None:
    """``view`` with its layout made and nothing of it still running."""

    LAYOUTS.clear()
    qtbot.addWidget(view)
    view.resize(1000, 640)
    view.show()
    if isinstance(view, TaxonomyTreeView):
        view.set_mode(mode)  # type: ignore[arg-type]
    view.set_data(genre_graph(families=families, version="paint-guards"))  # type: ignore[attr-defined]
    qtbot.waitUntil(lambda: bool(view.marks()) and not view.layout_busy(), timeout=10_000)


def _painted(view: RelationView, *, labels_for: set[str] | None = None) -> bytes:
    """What the view paints now, on a picture of its own (an error in it fails the test)."""

    image = QImage(view.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    try:
        if isinstance(view, GenreNetworkView):
            view._paint_labels(painter, view.theme(), labels_for)
        else:
            view._paint(painter, view.theme())
    finally:
        painter.end()
    return bytes(image.constBits())


@pytest.mark.parametrize("hovered", [False, True], ids=["plain", "hovered"])
@pytest.mark.parametrize("labelled", [True, False], ids=["label", "no-label"])
@pytest.mark.parametrize("gone", ["genre", "place", "size"])
@pytest.mark.parametrize("mode", ["tidy", "radial"])
def test_the_tree_skips_a_mark_without_its_genre_place_or_size(
    qtbot: Any, mode: str, gone: str, labelled: bool, hovered: bool
) -> None:
    view = TaxonomyTreeView()
    _shown(qtbot, view, 2, mode=mode)
    layout = view.tree_layout()
    assert layout is not None
    # In the radial tree, a name that turns with its ring (painted from its place and size).
    names = view.label_rects() if mode == "tidy" else view._label_angles
    key = next(
        key
        for key in names
        if key != ROOT and any(child == key for _parent, child in layout.plan.links)
    )
    whole = _painted(view)
    if gone == "genre":
        items = {name: item for name, item in layout.model.items.items() if name != key}
        view._model = replace(layout.model, items=items)
        view._plan = TreeLayout(view._model, layout.plan)
    else:
        del (view._points if gone == "place" else view._radii)[key]
    if not labelled:
        del view._label_rects[key]
    if hovered:
        view._hover = key
    rest = _painted(view)
    assert any(rest) and rest != whole


@pytest.mark.parametrize("labelled", [True, False], ids=["label", "no-label"])
@pytest.mark.parametrize("gone", ["genre", "place"])
def test_the_network_skips_a_label_without_its_genre_or_place(
    qtbot: Any, gone: str, labelled: bool
) -> None:
    view = GenreNetworkView()
    _shown(qtbot, view, 3)
    key, other = list(view._labels)[:2]
    del (view._nodes if gone == "genre" else view._screen)[key]
    if not labelled:
        del view._labels[key]
    for emphasis in (None, {key, other}):
        assert any(_painted(view, labels_for=emphasis))
