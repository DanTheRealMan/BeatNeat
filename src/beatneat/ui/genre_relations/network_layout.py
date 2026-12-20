"""The genre network's force-directed layout, in plain Python (no Qt), off the GUI thread.

A Fruchterman-Reingold layout (1991) on a grid, so each step costs about the number of nodes,
not its square: repulsion only between nodes in neighbouring cells, attraction along the links
(stronger for stronger links), a pull towards each family's centre so families read as
clusters, and a weak pull towards the middle. It starts from the families placed round a
circle, with every node scattered near its family by a random generator seeded from the data
version, and cools over a fixed number of steps; a last pass pushes overlapping nodes apart.
The same data therefore always gives the same picture, and the result is kept per data version
(``layout_cache``), so reopening the view or resizing the window never recomputes it.

Positions are in the unit square (0-1 both ways); the view scales, pans and zooms them.
"""

from __future__ import annotations

import math
import random
import zlib
from collections import defaultdict
from dataclasses import dataclass
from typing import Final

from beatneat.ui.genre_relations.models import GenreGraph, Subgenre

MAX_NODES: Final = 160
EDGES_PER_NODE: Final = 3.0
ITERATIONS: Final = 220


@dataclass(frozen=True, slots=True)
class NetworkNode:
    key: str
    label: str
    family: str
    family_index: int
    tracks: int
    x: float
    y: float
    radius: float
    subgenre: Subgenre


@dataclass(frozen=True, slots=True)
class NetworkEdge:
    source: int
    target: int
    weight: float


@dataclass(frozen=True, slots=True)
class NetworkPlan:
    version: str
    nodes: tuple[NetworkNode, ...]
    edges: tuple[NetworkEdge, ...]
    hidden_nodes: int
    hidden_edges: int
    seed: int
    iterations: int
    max_weight: float

    def neighbours(self) -> dict[int, set[int]]:
        linked: dict[int, set[int]] = defaultdict(set)
        for edge in self.edges:
            linked[edge.source].add(edge.target)
            linked[edge.target].add(edge.source)
        return linked


def seed_for(version: str) -> int:
    """The layout's random seed: a stable checksum of the data version."""

    return zlib.crc32(version.encode("utf-8")) & 0x7FFFFFFF


def _choose_edges(
    index: dict[str, int], graph: GenreGraph, limit: int, kinds: frozenset[str] | None = None
) -> tuple[list[NetworkEdge], int]:
    weights: dict[tuple[int, int], float] = defaultdict(float)
    for link in graph.links:
        if kinds is not None and link.kind not in kinds:
            continue
        a, b = index.get(link.source), index.get(link.target)
        if a is None or b is None or a == b or link.weight <= 0:
            continue
        weights[(min(a, b), max(a, b))] += link.weight
    ranked = sorted(weights.items(), key=lambda item: (-item[1], item[0]))
    chosen = dict(ranked[:limit])
    # Every node keeps its strongest link, so nothing linked floats alone.
    strongest: dict[int, tuple[float, tuple[int, int]]] = {}
    for pair, weight in ranked:
        for end in pair:
            if end not in strongest:
                strongest[end] = (weight, pair)
    for weight, pair in strongest.values():
        chosen.setdefault(pair, weight)
    edges = [NetworkEdge(a, b, weight) for (a, b), weight in sorted(chosen.items())]
    return edges, len(weights) - len(edges)


def plan_network(
    graph: GenreGraph,
    *,
    max_nodes: int = MAX_NODES,
    edges_per_node: float = EDGES_PER_NODE,
    iterations: int = ITERATIONS,
    seed: int | None = None,
    kinds: frozenset[str] | None = None,
) -> NetworkPlan:
    """Lay out the largest ``max_nodes`` subgenres and their strongest links (of ``kinds``;
    every kind when None)."""

    family_order = {family: index for index, family in enumerate(graph.family_names())}
    candidates = sorted(
        (subgenre for subgenre in graph.subgenres if subgenre.tracks > 0),
        key=lambda subgenre: (-subgenre.tracks, subgenre.name.casefold()),
    )
    chosen = candidates[:max_nodes]
    hidden_nodes = len(candidates) - len(chosen)
    count = len(chosen)
    used_seed = seed_for(graph.version) if seed is None else seed
    if count == 0:
        return NetworkPlan(graph.version, (), (), hidden_nodes, 0, used_seed, 0, 0.0)
    index = {subgenre.name: position for position, subgenre in enumerate(chosen)}
    edges, hidden_edges = _choose_edges(index, graph, int(edges_per_node * count), kinds)
    max_weight = max((edge.weight for edge in edges), default=0.0)
    largest = max(subgenre.tracks for subgenre in chosen)
    radii = [0.010 + 0.024 * math.sqrt(subgenre.tracks / largest) for subgenre in chosen]
    families = [family_order.get(subgenre.family, len(family_order)) for subgenre in chosen]

    rng = random.Random(used_seed)  # nosec B311 - the layout's seed, not a secret
    family_count = max(1, len(set(families)))
    family_members: dict[int, list[int]] = defaultdict(list)
    for node, family in enumerate(families):
        family_members[family].append(node)
    centres: dict[int, tuple[float, float]] = {}
    for position, family in enumerate(sorted(family_members)):
        angle = 2 * math.pi * position / family_count
        ring = 0.0 if family_count == 1 else 0.32
        centres[family] = (0.5 + ring * math.sin(angle), 0.5 - ring * math.cos(angle))
    xs = [0.0] * count
    ys = [0.0] * count
    for family, members in family_members.items():
        spread = 0.05 + 0.12 * math.sqrt(len(members) / count)
        cx, cy = centres[family]
        for node in members:
            angle = rng.uniform(0.0, 2 * math.pi)
            distance = spread * math.sqrt(rng.random())
            xs[node] = cx + distance * math.cos(angle)
            ys[node] = cy + distance * math.sin(angle)

    k = 0.75 * math.sqrt(1.0 / count)
    k2 = k * k
    cell = 2.0 * k
    temperature = 0.08
    cooling = temperature / max(1, iterations)
    edge_list = [
        (edge.source, edge.target, 0.35 + 0.65 * edge.weight / max_weight) for edge in edges
    ]
    for _step in range(iterations):
        dx = [0.0] * count
        dy = [0.0] * count
        grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for node in range(count):
            grid[(math.floor(xs[node] / cell), math.floor(ys[node] / cell))].append(node)
        for (gx, gy), members in grid.items():
            nearby = [
                other
                for ox in (gx - 1, gx, gx + 1)
                for oy in (gy - 1, gy, gy + 1)
                for other in grid.get((ox, oy), ())
            ]
            for node in members:
                x, y = xs[node], ys[node]
                fx = fy = 0.0
                for other in nearby:
                    if other == node:
                        continue
                    ddx = x - xs[other]
                    ddy = y - ys[other]
                    distance2 = ddx * ddx + ddy * ddy
                    if distance2 < 1e-12:
                        ddx, ddy, distance2 = 1e-4 * (1 + node % 7), 1e-4 * (1 + other % 5), 1e-8
                    if distance2 > 4 * k2:
                        continue
                    force = k2 / distance2
                    fx += ddx * force
                    fy += ddy * force
                dx[node] += fx
                dy[node] += fy
        for a, b, strength in edge_list:
            ddx = xs[a] - xs[b]
            ddy = ys[a] - ys[b]
            distance = math.sqrt(ddx * ddx + ddy * ddy) or 1e-6
            force = distance * strength / k
            fx, fy = ddx * force, ddy * force
            dx[a] -= fx
            dy[a] -= fy
            dx[b] += fx
            dy[b] += fy
        sums: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
        for node in range(count):
            total = sums[families[node]]
            total[0] += xs[node]
            total[1] += ys[node]
            total[2] += 1
        for node in range(count):
            sx, sy, members_count = sums[families[node]]
            fx = (sx / members_count - xs[node]) * 0.9 / k
            fy = (sy / members_count - ys[node]) * 0.9 / k
            dx[node] += fx + (0.5 - xs[node]) * 0.4 / k
            dy[node] += fy + (0.5 - ys[node]) * 0.4 / k
        for node in range(count):
            length = math.sqrt(dx[node] * dx[node] + dy[node] * dy[node])
            if length > 0:
                step = min(length, temperature)
                xs[node] += dx[node] / length * step
                ys[node] += dy[node] / length * step
        temperature = max(0.002, temperature - cooling)

    # Push overlapping circles apart (a few passes over neighbouring cells).
    gap = 0.006
    for _pass in range(80):
        moved = False
        grid = defaultdict(list)
        size = max(radii) * 2 + gap
        for node in range(count):
            grid[(math.floor(xs[node] / size), math.floor(ys[node] / size))].append(node)
        for node in range(count):
            gx, gy = math.floor(xs[node] / size), math.floor(ys[node] / size)
            for ox in (gx - 1, gx, gx + 1):
                for oy in (gy - 1, gy, gy + 1):
                    for other in grid.get((ox, oy), ()):
                        if other <= node:
                            continue
                        ddx = xs[other] - xs[node]
                        ddy = ys[other] - ys[node]
                        distance = math.sqrt(ddx * ddx + ddy * ddy) or 1e-6
                        wanted = radii[node] + radii[other] + gap
                        if distance < wanted:
                            push = (wanted - distance) / 2
                            ux, uy = ddx / distance, ddy / distance
                            xs[node] -= ux * push
                            ys[node] -= uy * push
                            xs[other] += ux * push
                            ys[other] += uy * push
                            moved = True
        if not moved:
            break

    # Fit into the unit square, keeping the aspect ratio and a margin for the circles.
    pad = max(radii) + 0.01
    min_x = min(x - r for x, r in zip(xs, radii, strict=True))
    max_x = max(x + r for x, r in zip(xs, radii, strict=True))
    min_y = min(y - r for y, r in zip(ys, radii, strict=True))
    max_y = max(y + r for y, r in zip(ys, radii, strict=True))
    span = max(max_x - min_x, max_y - min_y, 1e-6)
    scale = (1.0 - 2 * pad) / span
    offset_x = (1.0 - (max_x - min_x) * scale) / 2
    offset_y = (1.0 - (max_y - min_y) * scale) / 2
    nodes = tuple(
        NetworkNode(
            subgenre.name,
            subgenre.name,
            subgenre.family,
            families[node],
            subgenre.tracks,
            round(offset_x + (xs[node] - min_x) * scale, 6),
            round(offset_y + (ys[node] - min_y) * scale, 6),
            round(radii[node] * scale, 6),
            subgenre,
        )
        for node, subgenre in enumerate(chosen)
    )
    return NetworkPlan(
        graph.version,
        nodes,
        tuple(edges),
        hidden_nodes,
        hidden_edges,
        used_seed,
        iterations,
        max_weight,
    )


__all__ = [
    "EDGES_PER_NODE",
    "ITERATIONS",
    "MAX_NODES",
    "NetworkEdge",
    "NetworkNode",
    "NetworkPlan",
    "plan_network",
    "seed_for",
]
