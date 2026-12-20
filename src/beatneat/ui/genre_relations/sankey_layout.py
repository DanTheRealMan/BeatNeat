"""The decade sankey's layout, in plain Python (no Qt), so it runs off the GUI thread.

Two steps:

* :func:`plan_sankey` (size-independent, the costly part): folds the families too small to read
  in a decade into "Other families", hides the flows too thin to read (they stay in the table),
  and orders each decade's families: by default in the fixed family order, top to bottom (the
  design system's rule: a family holds its place in every decade), or, with
  ``order="crossings"``, to cut ribbon crossings (barycentre sweeps left to right and back,
  keeping the order with the least crossing weight).
* :func:`place_sankey` (cheap, on every resize): node rectangles and ribbon bands in pixels.

Both are deterministic: the same data gives the same plan and geometry.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from beatneat.messages import display_number
from beatneat.ui import review_messages as words
from beatneat.ui.genre_relations.models import Query, SankeyData, SankeyFlow, SankeyNode

OTHER_FAMILIES: Final = "Other families"
# A family is folded in a decade when it holds less than this share of the decade's members
# (and at least two families fold, so a single family is never renamed "Other").
MIN_NODE_SHARE: Final = 0.012
# A flow is hidden (still in the table) when thinner than this share of its two decades'
# larger column.
MIN_FLOW_SHARE: Final = 0.004
SWEEPS: Final = 6


@dataclass(frozen=True, slots=True)
class PlanNode:
    key: str
    column: int
    decade: str
    family: str
    count: int
    tracks: int
    query: Query
    top_members: tuple[str, ...]
    folded: tuple[str, ...] = ()

    @property
    def caption(self) -> str:
        """Only a generated group needs a localized name. The family key stays fixed."""
        return words.GRELATIONS_OTHER() if self.other else self.family

    @property
    def other(self) -> bool:
        return bool(self.folded)


@dataclass(frozen=True, slots=True)
class PlanFlow:
    key: str
    source: str
    target: str
    count: int
    tracks: int
    query: Query
    top_members: tuple[str, ...]
    stayed: bool


@dataclass(frozen=True, slots=True)
class SankeyPlan:
    version: str
    unit: str
    decades: tuple[str, ...]
    columns: tuple[tuple[str, ...], ...]
    nodes: Mapping[str, PlanNode]
    flows: tuple[PlanFlow, ...]
    hidden_flows: int = 0
    hidden_members: int = 0
    # The flows too thin to draw (still counted in tooltips, details and the table).
    hidden: tuple[PlanFlow, ...] = ()
    crossings: float = 0.0
    initial_crossings: float = 0.0
    families: tuple[str, ...] = ()
    neutral: tuple[str, ...] = ()
    level: str = "artists"
    note: str = ""

    def node(self, key: str) -> PlanNode:
        return self.nodes[key]


def node_key(decade: str, family: str) -> str:
    return f"node|{decade}|{family}"


def flow_key(source: str, target: str) -> str:
    return f"flow|{source}|{target}"


def _fold_column(
    decade: str,
    column: int,
    nodes: Sequence[SankeyNode],
    combine: Callable[[Sequence[Query]], Query],
    min_share: float,
) -> tuple[list[PlanNode], dict[str, str]]:
    """The column's plan nodes and where each family's flows go (itself or the fold)."""

    total = sum(node.count for node in nodes)
    small = [node for node in nodes if total and node.count < total * min_share]
    if len(small) < 2:
        small = []
    small_names = {node.family for node in small}
    plan: list[PlanNode] = []
    target: dict[str, str] = {}
    for node in nodes:
        if node.family in small_names:
            continue
        key = node_key(decade, node.family)
        target[node.family] = key
        plan.append(
            PlanNode(
                key,
                column,
                decade,
                node.family,
                node.count,
                node.tracks,
                node.query,
                node.top_members,
            )
        )
    if small:
        key = node_key(decade, OTHER_FAMILIES)
        ordered = sorted(small, key=lambda node: (-node.count, node.family.casefold()))
        members: list[str] = []
        for node in ordered:
            members.extend(node.top_members[:2])
        plan.append(
            PlanNode(
                key,
                column,
                decade,
                OTHER_FAMILIES,
                sum(node.count for node in small),
                sum(node.tracks for node in small),
                combine([node.query for node in ordered]),
                tuple(members[:5]),
                tuple(node.family for node in ordered),
            )
        )
        for node in small:
            target[node.family] = key
    return plan, target


def _merge_flows(
    flows: Sequence[SankeyFlow],
    targets: Mapping[str, Mapping[str, str]],
    combine: Callable[[Sequence[Query]], Query],
) -> list[PlanFlow]:
    grouped: dict[tuple[str, str], list[SankeyFlow]] = defaultdict(list)
    for flow in flows:
        source = targets.get(flow.source_decade, {}).get(flow.source_family)
        target = targets.get(flow.target_decade, {}).get(flow.target_family)
        if source is None or target is None or flow.count <= 0:
            continue
        grouped[(source, target)].append(flow)
    merged: list[PlanFlow] = []
    for (source, target), parts in grouped.items():
        parts.sort(key=lambda flow: (-flow.count, flow.source_family, flow.target_family))
        members: list[str] = []
        for part in parts:
            members.extend(member for member in part.top_members if member not in members)
        merged.append(
            PlanFlow(
                flow_key(source, target),
                source,
                target,
                sum(part.count for part in parts),
                sum(part.tracks for part in parts),
                parts[0].query if len(parts) == 1 else combine([part.query for part in parts]),
                tuple(members[:5]),
                stayed=source.split("|", 2)[2] == target.split("|", 2)[2],
            )
        )
    merged.sort(key=lambda flow: flow.key)
    return merged


def crossing_weight(
    columns: Sequence[Sequence[str]], flows: Sequence[PlanFlow], nodes: Mapping[str, PlanNode]
) -> float:
    """The sum of ``count times count`` over every pair of ribbons that cross between decades."""

    position = {key: index for column in columns for index, key in enumerate(column)}
    by_gap: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    for flow in flows:
        source, target = nodes[flow.source], nodes[flow.target]
        if target.column == source.column + 1:
            by_gap[source.column].append((position[flow.source], position[flow.target], flow.count))
    total = 0.0
    for ribbons in by_gap.values():
        ribbons.sort()
        for index, (source_a, target_a, count_a) in enumerate(ribbons):
            for source_b, target_b, count_b in ribbons[index + 1 :]:
                if source_b != source_a and target_b < target_a:
                    total += count_a * count_b
    return total


def _barycentre_sweeps(
    columns: list[list[str]],
    flows: Sequence[PlanFlow],
    nodes: Mapping[str, PlanNode],
    sweeps: int,
) -> list[list[str]]:
    neighbours_left: dict[str, list[tuple[str, int]]] = defaultdict(list)
    neighbours_right: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for flow in flows:
        neighbours_right[flow.source].append((flow.target, flow.count))
        neighbours_left[flow.target].append((flow.source, flow.count))
    best = [list(column) for column in columns]
    best_weight = crossing_weight(best, flows, nodes)
    current = [list(column) for column in columns]

    def reorder(index: int, side: Mapping[str, list[tuple[str, int]]], other: list[str]) -> None:
        place = {key: position for position, key in enumerate(other)}
        column = current[index]
        own = {key: position for position, key in enumerate(column)}

        def centre(key: str) -> tuple[float, int]:
            linked = [
                (place[neighbour], count) for neighbour, count in side[key] if neighbour in place
            ]
            weight = sum(count for _position, count in linked)
            if not weight:
                return (float(own[key]), own[key])
            return (sum(position * count for position, count in linked) / weight, own[key])

        current[index] = sorted(column, key=centre)

    for _sweep in range(sweeps):
        for index in range(1, len(current)):
            reorder(index, neighbours_left, current[index - 1])
        for index in range(len(current) - 2, -1, -1):
            reorder(index, neighbours_right, current[index + 1])
        weight = crossing_weight(current, flows, nodes)
        if weight < best_weight:
            best_weight = weight
            best = [list(column) for column in current]
    return best


def plan_sankey(
    data: SankeyData,
    *,
    min_node_share: float = MIN_NODE_SHARE,
    min_flow_share: float = MIN_FLOW_SHARE,
    sweeps: int = SWEEPS,
    order: str = "family",
) -> SankeyPlan:
    """Fold, filter and order the sankey (deterministic; size-independent).

    ``order="family"`` (the design system's rule) keeps every decade's families in the fixed
    family order, top to bottom, so a family holds its place; ``"crossings"`` reorders each
    decade to cut ribbon crossings (barycentre sweeps)."""

    family_rank = {family: index for index, family in enumerate(data.families)}
    by_decade: dict[str, list[SankeyNode]] = defaultdict(list)
    for node in data.nodes:
        if node.count > 0 and node.decade in data.decades:
            by_decade[node.decade].append(node)
    plan_nodes: dict[str, PlanNode] = {}
    targets: dict[str, dict[str, str]] = {}
    columns: list[list[str]] = []
    for column, decade in enumerate(data.decades):
        nodes = sorted(
            by_decade.get(decade, []),
            key=lambda node: (family_rank.get(node.family, len(family_rank)), node.family),
        )
        folded, routes = _fold_column(decade, column, nodes, data.combine, min_node_share)
        targets[decade] = routes
        for plan_node in folded:
            plan_nodes[plan_node.key] = plan_node
        columns.append([plan_node.key for plan_node in folded])
    merged = _merge_flows(data.flows, targets, data.combine)
    column_totals = [sum(plan_nodes[key].count for key in column) for column in columns]
    visible: list[PlanFlow] = []
    thin: list[PlanFlow] = []
    hidden_flows = hidden_members = 0
    for flow in merged:
        start, end = plan_nodes[flow.source], plan_nodes[flow.target]
        if end.column <= start.column:
            continue
        larger = max(column_totals[start.column], column_totals[end.column])
        if larger and flow.count < larger * min_flow_share:
            hidden_flows += 1
            hidden_members += flow.count
            thin.append(flow)
            continue
        visible.append(flow)
    initial = crossing_weight(columns, visible, plan_nodes)
    ordered = (
        _barycentre_sweeps(columns, visible, plan_nodes, sweeps)
        if visible and order == "crossings"
        else columns
    )
    return SankeyPlan(
        version=data.version,
        unit=data.unit,
        decades=data.decades,
        columns=tuple(tuple(column) for column in ordered),
        nodes=plan_nodes,
        flows=tuple(visible),
        hidden_flows=hidden_flows,
        hidden_members=hidden_members,
        hidden=tuple(thin),
        crossings=crossing_weight(ordered, visible, plan_nodes),
        initial_crossings=initial,
        families=data.families,
        neutral=(*data.neutral, OTHER_FAMILIES),
        level=data.level,
        note=data.note,
    )


# ---- geometry ------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class NodeBox:
    key: str
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True, slots=True)
class Ribbon:
    """A band from the source node's right edge to the target node's left edge."""

    key: str
    x0: float
    y0: float
    x1: float
    y1: float
    thickness: float


@dataclass(frozen=True, slots=True)
class LabelBox:
    key: str
    text: str
    detail: str
    x: float
    y: float
    width: float
    height: float
    align_right: bool


@dataclass(frozen=True, slots=True)
class SankeyGeometry:
    width: float
    height: float
    boxes: tuple[NodeBox, ...]
    ribbons: tuple[Ribbon, ...]
    labels: tuple[LabelBox, ...]
    # Each decade's heading: its words, the column's centre and its members in all.
    headers: tuple[tuple[str, float, int], ...]
    scale: float
    header_height: float
    boxes_by_key: Mapping[str, NodeBox] = field(default_factory=dict)


def place_sankey(
    plan: SankeyPlan,
    width: float,
    height: float,
    *,
    line_height: float,
    text_width: Callable[[str], float],
    node_width: float = 10.0,
    gap: float = 8.0,
    margin: float = 12.0,
) -> SankeyGeometry:
    """Node boxes, ribbons and labels in pixels for a view of ``width`` by ``height``."""

    columns = plan.columns
    count = len(columns)
    header = 2 * line_height + 10.0
    top = margin + header
    available = max(1.0, height - top - margin)
    if count == 0:
        return SankeyGeometry(width, height, (), (), (), (), 0.0, header)
    totals = [sum(plan.nodes[key].count for key in column) for column in columns]
    scale = min(
        (
            max(1.0, available - gap * max(0, len(column) - 1)) / total
            for column, total in zip(columns, totals, strict=True)
            if total
        ),
        default=0.0,
    )

    # Every label sits to the right of its bar, so the last decade keeps room for its labels.
    def label_px(key: str) -> float:
        node = plan.nodes[key]
        return (
            text_width(node.caption) + text_width(" ") + text_width(display_number(node.count)) + 16
        )

    left = margin
    last_labels = max((label_px(key) for key in columns[-1]), default=0.0)
    right = margin + min(last_labels, width * 0.2)
    span = max(1.0, width - left - right - node_width)
    step = span / max(1, count - 1)
    boxes: dict[str, NodeBox] = {}
    headers: list[tuple[str, float, int]] = []
    for column_index, column in enumerate(columns):
        x = left + step * column_index if count > 1 else left + span / 2
        headers.append((plan.decades[column_index], x + node_width / 2, int(totals[column_index])))
        heights = [max(1.0, plan.nodes[key].count * scale) for key in column]
        used = sum(heights) + gap * max(0, len(column) - 1)
        y = top + max(0.0, (available - used) / 2)
        for key, node_height in zip(column, heights, strict=True):
            boxes[key] = NodeBox(key, x, y, node_width, node_height)
            y += node_height + gap
    # Ribbons: within a node, outgoing bands in the order of their targets' heights, incoming in
    # the order of their sources'; each node's bundle is centred on it.
    outgoing: dict[str, list[PlanFlow]] = defaultdict(list)
    incoming: dict[str, list[PlanFlow]] = defaultdict(list)
    for flow in plan.flows:
        outgoing[flow.source].append(flow)
        incoming[flow.target].append(flow)
    out_at: dict[str, float] = {}
    in_at: dict[str, float] = {}
    for key, flows in outgoing.items():
        flows.sort(key=lambda flow: (boxes[flow.target].y, flow.key))
        box = boxes[key]
        used = sum(flow.count * scale for flow in flows)
        cursor = box.y + max(0.0, (box.height - used) / 2)
        for flow in flows:
            out_at[flow.key] = cursor
            cursor += flow.count * scale
    for key, flows in incoming.items():
        flows.sort(key=lambda flow: (boxes[flow.source].y, flow.key))
        box = boxes[key]
        used = sum(flow.count * scale for flow in flows)
        cursor = box.y + max(0.0, (box.height - used) / 2)
        for flow in flows:
            in_at[flow.key] = cursor
            cursor += flow.count * scale
    ribbons = tuple(
        Ribbon(
            flow.key,
            boxes[flow.source].x + node_width,
            out_at[flow.key],
            boxes[flow.target].x,
            in_at[flow.key],
            max(0.75, flow.count * scale),
        )
        for flow in plan.flows
    )
    labels: list[LabelBox] = []
    room = max(24.0, step - node_width - 12.0) if count > 1 else max(24.0, width / 2)
    for column_index, column in enumerate(columns):
        last = column_index == count - 1 and count > 1
        column_room = max(24.0, right - margin - 6.0) if last else room
        previous_bottom = -1e9
        for key in column:
            box = boxes[key]
            node = plan.nodes[key]
            if box.height < line_height * 0.8:
                continue
            text = node.caption
            detail = display_number(node.count)
            text_px = text_width(text) + text_width(" ") + text_width(detail)
            label_width = min(column_room, text_px + 10.0)
            label_height = line_height + 2.0
            centre = box.y + box.height / 2
            if centre - label_height / 2 < previous_bottom:
                continue
            previous_bottom = centre + label_height / 2
            x = box.x + node_width + 6.0
            labels.append(
                LabelBox(
                    key,
                    text,
                    detail,
                    x,
                    centre - label_height / 2,
                    label_width,
                    label_height,
                    align_right=False,
                )
            )
    return SankeyGeometry(
        width,
        height,
        tuple(boxes[key] for column in columns for key in column),
        ribbons,
        tuple(labels),
        tuple(headers),
        scale,
        header,
        boxes,
    )


__all__ = [
    "MIN_FLOW_SHARE",
    "MIN_NODE_SHARE",
    "OTHER_FAMILIES",
    "LabelBox",
    "NodeBox",
    "PlanFlow",
    "PlanNode",
    "Ribbon",
    "SankeyGeometry",
    "SankeyPlan",
    "crossing_weight",
    "flow_key",
    "node_key",
    "place_sankey",
    "plan_sankey",
]
