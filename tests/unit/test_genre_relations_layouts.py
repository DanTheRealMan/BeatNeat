"""Genres over time, relationship views: the layouts in plain Python (no Qt) and the palette.

The decade sankey folds small families and thin ribbons and orders families to cut crossings;
the genre wheel never asks for more spokes than fit and bundles links through the families; the
network is deterministic per data version with no overlapping circles; the taxonomy tree gives
every leaf its own row (tidy) or angle (radial). The family palette has seven hues, none amber
or a state colour, assigned by the fixed family order with Other and No genre neutral.
"""

from __future__ import annotations

import math
from itertools import combinations, pairwise

import pytest
from tests.genre_relations_fixtures import genre_graph, sankey_data

from beatneat.ui.genre_palette import (
    FAMILY_SLOTS,
    OTHER_SLOT,
    family_colour,
    family_palette,
    family_slots,
    other_colour,
)
from beatneat.ui.genre_relations.models import GenreLink, combine_as_tuple
from beatneat.ui.genre_relations.network_layout import plan_network, seed_for
from beatneat.ui.genre_relations.sankey_layout import (
    OTHER_FAMILIES,
    crossing_weight,
    place_sankey,
    plan_sankey,
)
from beatneat.ui.genre_relations.tree_layout import (
    ROOT,
    build_tree,
    default_collapsed,
    plan_tree,
)
from beatneat.ui.genre_relations.wheel_layout import (
    capacity_for,
    plan_wheel,
    point_at,
)
from beatneat.ui.theme import THEME_TOKENS

_AMBER = {
    THEME_TOKENS[theme][key].upper()
    for theme in ("midnight", "light")
    for key in ("write_danger", "write_danger_hover", "write_text", "write_soft", "toast_write")
}
_STATES = {
    THEME_TOKENS[theme][key].upper()
    for theme in ("midnight", "light")
    for key in ("ok", "danger", "ok_bg", "danger_bg")
}


# ---- palette ------------------------------------------------------------------------------------
@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_the_family_palette_extends_the_chart_trio_without_amber_or_states(theme: str) -> None:
    palette = family_palette(theme)
    tokens = THEME_TOKENS[theme]
    # The ten families; the shared module owns the values.
    assert len(palette) == FAMILY_SLOTS == 10
    # Rock, Pop and Electronic keep chart_1, chart_2 and chart_3 (design system v7).
    assert (palette[0], palette[2], palette[3]) == (
        tokens["chart_1"],
        tokens["chart_2"],
        tokens["chart_3"],
    )
    assert len(set(palette)) == 10
    assert not {colour.upper() for colour in palette} & (_AMBER | _STATES)
    assert family_colour(theme, 10) == family_colour(theme, OTHER_SLOT) == other_colour(theme)
    assert other_colour(theme) == tokens["chart_other"]


def test_family_slots_follow_the_fixed_order_with_neutral_families_grey() -> None:
    order = ["Rock", "Other", "Metal", "Pop", "Electronic", "Hip hop", "Soul & R&B"]
    order += ["Jazz & blues", "Folk & country", "Classical", "Latin & world", "Spare"]
    slots = family_slots(order, neutral=["Other", "No genre"])
    assert slots["Rock"] == 0
    assert slots["Other"] == OTHER_SLOT
    assert slots["Metal"] == 1
    assert slots["Latin & world"] == 9
    assert slots["Spare"] == OTHER_SLOT
    # Colour follows the family, not a filter: a subset keeps no colours of its own, the view
    # always maps from the full order.
    assert family_slots(order)["Metal"] == 2


def test_combining_marks_flattens_and_keeps_each_once() -> None:
    assert combine_as_tuple([("a",), ("b", "a"), "c", None]) == ("a", "b", "c")


# ---- decade sankey -------------------------------------------------------------------------------
def test_the_sankey_plan_is_deterministic_folds_small_families_and_cuts_crossings() -> None:
    data = sankey_data()
    plan = plan_sankey(data, order="crossings")
    assert plan == plan_sankey(data, order="crossings")
    assert plan.crossings <= plan.initial_crossings
    assert crossing_weight(plan.columns, plan.flows, plan.nodes) == plan.crossings
    keys = [key for column in plan.columns for key in column]
    assert len(keys) == len(set(keys)) == len(plan.nodes)
    folded = [node for node in plan.nodes.values() if node.other]
    assert folded, "the fixture's small families fold in some decades"
    for node in folded:
        assert node.family == OTHER_FAMILIES
        assert len(node.folded) >= 2
    for flow in plan.flows:
        assert plan.nodes[flow.target].column == plan.nodes[flow.source].column + 1
    assert plan.hidden_flows > 0
    assert plan.hidden_members > 0


def test_sankey_decades_keep_the_family_order_unless_asked_to_cut_crossings() -> None:
    data = sankey_data()
    rank = {family: index for index, family in enumerate(data.families)}
    plan = plan_sankey(data)
    for column in plan.columns:
        families = [plan.nodes[key].family for key in column]
        named = [rank[family] for family in families if family != OTHER_FAMILIES]
        assert named == sorted(named)
        if OTHER_FAMILIES in families:
            assert families[-1] == OTHER_FAMILIES
    crossings = plan_sankey(data, order="crossings")
    assert crossings.crossings <= plan.crossings
    assert crossings == plan_sankey(data, order="crossings")


def test_the_sankey_keeps_every_member_once_whether_drawn_or_hidden() -> None:
    data = sankey_data()
    plan = plan_sankey(data)
    drawn = sum(flow.count for flow in plan.flows)
    assert drawn + plan.hidden_members == sum(flow.count for flow in data.flows)


@pytest.mark.parametrize("width", [1366.0, 1904.0])
def test_sankey_geometry_fits_the_view_and_ribbons_fit_their_bars(width: float) -> None:
    plan = plan_sankey(sankey_data())
    geometry = place_sankey(
        plan, width, 620.0, line_height=16.0, text_width=lambda text: 7.0 * len(text)
    )
    boxes = geometry.boxes_by_key
    for box in geometry.boxes:
        assert box.x >= 0 and box.x + box.width <= width
        assert geometry.header_height <= box.y and box.y + box.height <= 620.0 + 1e-6
    out_total: dict[str, float] = {}
    in_total: dict[str, float] = {}
    for flow, ribbon in zip(plan.flows, geometry.ribbons, strict=True):
        out_total[flow.source] = out_total.get(flow.source, 0.0) + flow.count * geometry.scale
        in_total[flow.target] = in_total.get(flow.target, 0.0) + flow.count * geometry.scale
        source, target = boxes[flow.source], boxes[flow.target]
        assert source.y - 1e-6 <= ribbon.y0 <= source.y + source.height + 1e-6
        assert target.y - 1e-6 <= ribbon.y1 <= target.y + target.height + 1e-6
    for key, total in [*out_total.items(), *in_total.items()]:
        assert total <= boxes[key].height + 1e-6
    for label in geometry.labels:
        assert label.x >= 0 and label.x + label.width <= width + 1e-6
    by_column: dict[float, list[tuple[float, float]]] = {}
    for label in geometry.labels:
        by_column.setdefault(label.x, []).append((label.y, label.y + label.height))
    for spans in by_column.values():
        for (_top_a, bottom_a), (top_b, _bottom_b) in pairwise(sorted(spans)):
            assert bottom_a <= top_b + 1e-6, "labels of one decade never overlap"


# ---- genre wheel ---------------------------------------------------------------------------------
@pytest.mark.parametrize("capacity", [24, 48, 84, 400])
def test_the_wheel_never_asks_for_more_spokes_than_fit(capacity: int) -> None:
    graph = genre_graph()
    plan = plan_wheel(graph, capacity)
    assert len(plan.spokes) <= max(capacity, len(graph.families))
    families = {spoke.family for spoke in plan.spokes}
    assert families == {family.name for family in graph.families}
    angles = [spoke.angle for spoke in plan.spokes]
    assert angles == sorted(angles)
    for first, second in pairwise(angles):
        assert second - first >= plan.slot_angle - 1e-9
    assert angles[-1] - angles[0] <= 2 * math.pi
    shown = sum(len(spoke.members) for spoke in plan.spokes)
    assert shown == len(graph.subgenres)
    if capacity >= len(graph.subgenres) + 20:
        assert plan.folded_subgenres == 0
        assert not any(spoke.more for spoke in plan.spokes)
    else:
        assert plan.folded_subgenres > 0
        assert all(spoke.label.startswith("+") for spoke in plan.spokes if spoke.more)


def test_wheel_links_join_visible_spokes_and_are_bundled_from_end_to_end() -> None:
    graph = genre_graph()
    plan = plan_wheel(graph, 84)
    spokes = {spoke.key: spoke for spoke in plan.spokes}
    assert plan.links
    for link in plan.links:
        assert link.source in spokes and link.target in spokes and link.source != link.target
        start = point_at(spokes[link.source].angle, 1.0)
        end = point_at(spokes[link.target].angle, 1.0)
        first, last = link.segments[0], link.segments[-1]
        assert math.isclose(first[0], start[0], abs_tol=1e-9)
        assert math.isclose(first[1], start[1], abs_tol=1e-9)
        assert math.isclose(last[6], end[0], abs_tol=1e-9)
        assert math.isclose(last[7], end[1], abs_tol=1e-9)
        # Bundled curves stay inside the circle.
        for segment in link.segments:
            for index in range(0, 8, 2):
                assert math.hypot(segment[index], segment[index + 1]) <= 1.0 + 1e-9
    assert plan == plan_wheel(graph, 84)


def test_wheel_link_kinds_filter_the_links() -> None:
    graph = genre_graph()
    names = [subgenre.name for subgenre in graph.subgenres]
    related = GenreLink(names[0], names[30], 1.0, "influence")
    with_relations = type(graph)(
        graph.families,
        graph.subgenres,
        (*graph.links, related),
        graph.total_tracks,
        version="fixture-relations",
    )
    shared = plan_wheel(with_relations, 400, kinds=frozenset({"together"}))
    influence = plan_wheel(with_relations, 400, kinds=frozenset({"influence"}))
    assert len(influence.links) == 1
    assert len(shared.links) == len(plan_wheel(graph, 400).links)


def test_capacity_grows_with_the_radius_and_never_drops_a_family() -> None:
    assert capacity_for(300, 16, 12) > capacity_for(150, 16, 12)
    assert capacity_for(10, 16, 12) == 12


# ---- genre network -------------------------------------------------------------------------------
def test_the_network_is_deterministic_per_version_and_fits_the_unit_square() -> None:
    graph = genre_graph()
    first = plan_network(graph)
    assert first == plan_network(graph)
    assert first.seed == seed_for(graph.version)
    other = plan_network(genre_graph(version="fixture-2"))
    assert other.seed != first.seed
    for node in first.nodes:
        assert node.x - node.radius >= 0.0 and node.x + node.radius <= 1.0
        assert node.y - node.radius >= 0.0 and node.y + node.radius <= 1.0


def test_network_circles_do_not_overlap_and_every_linked_node_keeps_a_link() -> None:
    graph = genre_graph()
    plan = plan_network(graph, max_nodes=80)
    assert len(plan.nodes) == 80
    assert plan.hidden_nodes == len(graph.subgenres) - 80
    for a, b in combinations(plan.nodes, 2):
        distance = math.hypot(a.x - b.x, a.y - b.y)
        assert distance >= (a.radius + b.radius) * 0.98
    linked_in_graph = set()
    index = {node.key: position for position, node in enumerate(plan.nodes)}
    for link in graph.links:
        if link.source in index and link.target in index:
            linked_in_graph.update((index[link.source], index[link.target]))
    linked = {end for edge in plan.edges for end in (edge.source, edge.target)}
    assert linked == linked_in_graph
    assert len(plan.edges) <= 3 * 80 + 80


def test_network_families_form_clusters() -> None:
    plan = plan_network(genre_graph())
    by_family: dict[str, list[tuple[float, float]]] = {}
    for node in plan.nodes:
        by_family.setdefault(node.family, []).append((node.x, node.y))
    spread_within = []
    for points in by_family.values():
        if len(points) < 3:
            continue
        cx = sum(x for x, _y in points) / len(points)
        cy = sum(y for _x, y in points) / len(points)
        spread_within.append(sum(math.hypot(x - cx, y - cy) for x, y in points) / len(points))
    everything = [(node.x, node.y) for node in plan.nodes]
    cx = sum(x for x, _y in everything) / len(everything)
    cy = sum(y for _x, y in everything) / len(everything)
    spread_all = sum(math.hypot(x - cx, y - cy) for x, y in everything) / len(everything)
    assert sum(spread_within) / len(spread_within) < spread_all


# ---- taxonomy tree -------------------------------------------------------------------------------
def test_the_tree_holds_families_subgenres_folds_and_artists() -> None:
    graph = genre_graph()
    model = build_tree(graph, subgenres_per_family=10, artists_per_subgenre=5)
    items = model.items
    families = [items[key] for key in items[ROOT].children]
    assert [family.label for family in families] == list(graph.family_names())
    rock = items["family|Rock"]
    assert len(rock.children) == 11
    more = items[rock.children[-1]]
    assert more.level == "more" and more.label == "+10 more" and len(more.folded) == 10
    first = items[rock.children[0]]
    assert first.level == "subgenre" and len(first.children) == 5
    artist = items[first.children[0]]
    assert artist.level == "artist" and artist.count > 0 and artist.query is not None


def test_tidy_tree_gives_each_leaf_its_own_row_and_centres_parents() -> None:
    model = build_tree(genre_graph())
    plan = plan_tree(model, default_collapsed(model), "tidy")
    assert plan.visible[0] == ROOT
    leaves = [key for key in plan.visible if key in plan.collapsed or not model.items[key].children]
    rows = [plan.positions[key][1] for key in leaves]
    assert len(rows) == len(set(rows)) == plan.leaves
    assert rows == sorted(rows)
    for parent, child in plan.links:
        assert plan.positions[child][0] == plan.positions[parent][0] + 1
    family = "family|Rock"
    children = [plan.positions[child][1] for child in model.items[family].children]
    assert plan.positions[family][1] == pytest.approx((children[0] + children[-1]) / 2)
    opened = plan_tree(model, default_collapsed(model) - {"sub|Rock|Classic Rock"}, "tidy")
    assert len(opened.visible) == len(plan.visible) + len(
        model.items["sub|Rock|Classic Rock"].children
    )
    closed = plan_tree(model, frozenset({"family|Rock"}), "tidy")
    assert "sub|Rock|Classic Rock" not in closed.visible


def test_radial_tree_spreads_leaves_round_the_circle() -> None:
    model = build_tree(genre_graph())
    plan = plan_tree(model, default_collapsed(model), "radial")
    angles = sorted(
        plan.positions[key][0]
        for key in plan.visible
        if key in plan.collapsed or not model.items[key].children
    )
    assert all(0.0 <= angle < 2 * math.pi for angle in angles)
    assert len(set(angles)) == len(angles)
    assert plan == plan_tree(model, default_collapsed(model), "radial")
