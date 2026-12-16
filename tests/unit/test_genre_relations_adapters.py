"""Genres over time, relationship views: the data layer's figures as the views' models.

Marks travel as each mark's query (the data layer's ``GenreMark``s, combined flat), decades read
as "1970s", family colours follow ``GenreFamily.order`` with Other and No genre neutral, the
sankey's albums measure keeps every ribbon inside its bars, and the wheel, network and tree share
one graph built from the taxonomy tree (artists) and the genre graph (links).
"""

from __future__ import annotations

from dataclasses import replace

from beatneat.application.genre_history.models import (
    FlowLink,
    FlowMember,
    FlowNode,
    GenreFamily,
    GraphEdge,
    GraphNode,
)
from beatneat.application.genre_history.samples import (
    SAMPLE_FAMILIES,
    sample_flows,
    sample_graph,
    sample_taxonomy,
)
from beatneat.domain.genre_marks import GenreMark
from beatneat.ui.genre_palette import OTHER_SLOT, family_slots
from beatneat.ui.genre_relations.adapters import (
    decade_label,
    neutral_labels,
    ordered_families,
    relation_graph,
    sankey_from_flows,
)
from beatneat.ui.genre_relations.sankey_layout import plan_sankey


def test_decades_read_as_words() -> None:
    assert decade_label("1970") == "1970s"
    assert decade_label("unknown") == "Unknown year"


def test_families_order_by_their_fixed_order_with_other_and_no_genre_neutral() -> None:
    shuffled = tuple(reversed(SAMPLE_FAMILIES))
    labels = [family.label for family in ordered_families(shuffled)]
    assert labels == ["Rock", "Pop", "Country", "Other", "No genre"]
    neutral = neutral_labels(shuffled)
    assert set(neutral) == {"Other", "No genre"}
    slots = family_slots(labels, neutral)
    assert slots["Rock"] == 0 and slots["Country"] == 2 and slots["Other"] == OTHER_SLOT


def test_the_sankey_model_keeps_marks_and_counts_members_or_albums() -> None:
    flows = sample_flows()
    members = sankey_from_flows(flows)
    assert members.decades == ("1970s", "1980s")
    assert members.unit == "artists" and members.level == "artists"
    (flow,) = members.flows
    assert flow.query == (flows.links[0].mark,)
    assert (flow.source_family, flow.target_family) == ("Rock", "Pop")
    assert flow.count == 1 and flow.tracks == 5
    assert flow.top_members == ("Fleetwood Mac",)
    node = next(node for node in members.nodes if node.family == "Rock")
    (mark,) = node.query  # type: ignore[misc]
    assert isinstance(mark, GenreMark)
    assert (mark.kind, mark.family, mark.period, mark.grain) == ("cell", "rock", "1970", "decade")
    albums = sankey_from_flows(flows, measure="albums")
    assert albums.unit == "albums" and albums.level == "albums"
    assert [flow.count for flow in albums.flows] == [2]
    assert all(node.count == 2 for node in albums.nodes)
    assert albums.version != members.version


def test_album_counts_keep_every_ribbon_inside_its_bars() -> None:
    flows = sample_flows()
    mark = flows.links[0].mark
    extra = FlowLink(
        "1970", "rock", "1980", "rock", 3, 7, 20, (FlowMember("Someone", "someone", 5, 4),), mark
    )
    bigger = replace(
        flows,
        links=(*flows.links, extra),
        nodes=(
            FlowNode("1970", "rock", "Rock", 4, 30),
            FlowNode("1980", "pop", "Pop", 1, 2),
            FlowNode("1980", "rock", "Rock", 3, 20),
        ),
    )
    plan = plan_sankey(sankey_from_flows(bigger, measure="albums"), min_flow_share=0.0)
    outgoing: dict[str, int] = {}
    for link in plan.flows:
        outgoing[link.source] = outgoing.get(link.source, 0) + link.count
    for key, total in outgoing.items():
        assert total <= plan.nodes[key].count


def test_one_graph_for_the_wheel_network_and_tree() -> None:
    graph = relation_graph(
        taxonomy=sample_taxonomy(), graph=sample_graph(), families=SAMPLE_FAMILIES
    )
    assert [family.name for family in graph.families] == ["Rock"]
    names = {subgenre.name: subgenre for subgenre in graph.subgenres}
    assert set(names) == {"Hard Rock", "Rock"}
    hard = names["Hard Rock"]
    assert hard.top_artists == ("AC/DC",) and hard.artist_tracks == (2,)
    assert hard.artist_queries[0][0].kind == "lane"  # type: ignore[index]
    kinds = {link.kind for link in graph.links}
    assert kinds == {"together", "subgenre"}
    together = next(link for link in graph.links if link.kind == "together")
    assert together.tracks == 2 and together.lift == 2.5
    assert together.query[0].kind == "pair"  # type: ignore[index]
    shared_only = relation_graph(graph=sample_graph(), kinds=("together",))
    assert {link.kind for link in shared_only.links} == {"together"}
    assert shared_only.version != graph.version


def test_repeated_genre_labels_are_told_apart_by_family() -> None:
    base = sample_graph()
    jazz = GenreFamily("jazz", "Jazz", "Jazz.", 4)
    nodes = (
        *base.nodes,
        GraphNode("fusion jazz", "Fusion", "jazz", 3, 0, GenreMark("genre", genre="fusion jazz")),
        GraphNode("fusion rock", "Fusion", "rock", 2, 0, GenreMark("genre", genre="fusion rock")),
    )
    edges = (
        *base.edges,
        GraphEdge("fusion jazz", "fusion rock", "together", 1, 1.2, 0.3, None),
    )
    graph = relation_graph(
        graph=replace(base, nodes=nodes, edges=edges, families=(*base.families, jazz))
    )
    names = {subgenre.name for subgenre in graph.subgenres}
    assert {"Fusion (Jazz)", "Fusion (Rock)"} <= names
    assert any(
        {link.source, link.target} == {"Fusion (Jazz)", "Fusion (Rock)"} for link in graph.links
    )
