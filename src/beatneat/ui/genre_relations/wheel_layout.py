"""The genre wheel's layout, in plain Python (no Qt), so it runs off the GUI thread.

Families take the outer ring in the library's family order (their colours' fixed order). Each
subgenre is a spoke: one angular slot, so labels never overlap, as long as the view asks for no
more spokes than fit (``capacity``, from the label height at the spokes' radius). When the
library has more subgenres than fit, each family keeps its largest and folds the rest into one
"+N more" spoke, with room shared out by how many subgenres each family has.

The links between subgenres are drawn with hierarchical edge bundling (Holten, 2006): each link
follows the tree subgenre → family → centre → family → subgenre as a cubic B-spline, pulled
towards a straight line by ``BUNDLING`` (0.85: strongly bundled), so links between the same two
families travel together. Geometry is in unit coordinates: the spokes' inner ends lie on the
circle of radius 1 around the origin, angles run clockwise from twelve o'clock, and y grows
downwards, as on screen. The view scales it to pixels.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from beatneat.ui.genre_palette import family_slots
from beatneat.ui.genre_relations.models import GenreGraph, Query, Subgenre

BUNDLING: Final = 0.85
FAMILY_RADIUS: Final = 0.55
# The angular room left between two families, in spokes.
FAMILY_GAP: Final = 0.8
MAX_LINKS: Final = 480

type Point = tuple[float, float]
type Bezier = tuple[float, float, float, float, float, float, float, float]


@dataclass(frozen=True, slots=True)
class Spoke:
    key: str
    label: str
    family: str
    slot: int
    angle: float
    tracks: int
    query: Query
    members: tuple[str, ...]
    top_artists: tuple[str, ...]
    more: bool = False


@dataclass(frozen=True, slots=True)
class FamilyArc:
    family: str
    slot: int
    start: float
    end: float
    tracks: int
    query: Query
    spokes: tuple[str, ...]
    subgenres: int


@dataclass(frozen=True, slots=True)
class BundledLink:
    key: str
    source: str
    target: str
    weight: float
    segments: tuple[Bezier, ...]


@dataclass(frozen=True, slots=True)
class WheelPlan:
    version: str
    capacity: int
    spokes: tuple[Spoke, ...]
    families: tuple[FamilyArc, ...]
    links: tuple[BundledLink, ...]
    hidden_links: int
    folded_subgenres: int
    max_weight: float
    slot_angle: float

    def spoke(self, key: str) -> Spoke:
        for spoke in self.spokes:
            if spoke.key == key:
                return spoke
        raise KeyError(key)


def point_at(angle: float, radius: float) -> Point:
    """The point at ``angle`` (clockwise from twelve o'clock) and ``radius``; y grows down."""

    return (radius * math.sin(angle), -radius * math.cos(angle))


def spoke_key(name: str) -> str:
    return f"sub|{name}"


def more_key(family: str) -> str:
    return f"more|{family}"


def _allocate(counts: Mapping[str, int], available: int) -> dict[str, int]:
    """Spokes per family: every family at least one (two when it has two or more and room
    allows), the rest shared by largest remainder in proportion to the family's subgenres."""

    total = sum(counts.values())
    if total <= available:
        return dict(counts)
    allocation = {family: min(count, 1) for family, count in counts.items()}
    spare = available - sum(allocation.values())
    for family, count in counts.items():
        if spare <= 0:
            break
        if count >= 2:
            allocation[family] += 1
            spare -= 1
    if spare > 0:
        wanting = {family: counts[family] - allocation[family] for family in counts}
        weight = sum(wanting.values())
        if weight:
            shares = {family: spare * want / weight for family, want in wanting.items()}
            for family, share in shares.items():
                allocation[family] += int(share)
            spare = available - sum(allocation.values())
            order = sorted(
                counts, key=lambda family: (-(shares[family] - int(shares[family])), family)
            )
            for family in order:
                if spare <= 0:
                    break
                if allocation[family] < counts[family]:
                    allocation[family] += 1
                    spare -= 1
    return {family: min(counts[family], allocation[family]) for family in counts}


def _bspline_beziers(points: Sequence[Point]) -> tuple[Bezier, ...]:
    """A clamped uniform cubic B-spline through ``points``' hull, as Bézier segments."""

    padded = [points[0], points[0], *points, points[-1], points[-1]]
    segments: list[Bezier] = []
    for index in range(len(padded) - 3):
        (ax, ay), (bx, by), (cx, cy), (dx, dy) = padded[index : index + 4]
        segments.append(
            (
                (ax + 4 * bx + cx) / 6,
                (ay + 4 * by + cy) / 6,
                (2 * bx + cx) / 3,
                (2 * by + cy) / 3,
                (bx + 2 * cx) / 3,
                (by + 2 * cy) / 3,
                (bx + 4 * cx + dx) / 6,
                (by + 4 * cy + dy) / 6,
            )
        )
    return tuple(segments)


def bundle(points: Sequence[Point], strength: float = BUNDLING) -> tuple[Bezier, ...]:
    """Holten's straightening: each control point moves towards the line between the ends."""

    count = len(points)
    (sx, sy), (ex, ey) = points[0], points[-1]
    straightened = [
        (
            strength * x + (1 - strength) * (sx + index / (count - 1) * (ex - sx)),
            strength * y + (1 - strength) * (sy + index / (count - 1) * (ey - sy)),
        )
        for index, (x, y) in enumerate(points)
    ]
    return _bspline_beziers(straightened)


def capacity_for(radius_px: float, line_height: float, families: int) -> int:
    """How many spokes fit around a circle of ``radius_px`` with one label line each."""

    if radius_px <= 0 or line_height <= 0:
        return max(1, families)
    slots = int(2 * math.pi * radius_px / (line_height * 1.08))
    return max(families, slots - math.ceil(FAMILY_GAP * families))


def plan_wheel(
    graph: GenreGraph,
    capacity: int,
    *,
    max_links: int = MAX_LINKS,
    strength: float = BUNDLING,
    kinds: frozenset[str] | None = None,
) -> WheelPlan:
    """Spokes, family arcs and bundled links (of ``kinds``, every kind when None) for at most
    ``capacity`` spokes."""

    family_order = graph.family_names()
    slots = family_slots(family_order, graph.neutral)
    family_info = {family.name: family for family in graph.families}
    by_family: dict[str, list[Subgenre]] = defaultdict(list)
    for subgenre in graph.subgenres:
        if subgenre.family in family_info and subgenre.tracks > 0:
            by_family[subgenre.family].append(subgenre)
    for members in by_family.values():
        members.sort(key=lambda subgenre: (-subgenre.tracks, subgenre.name.casefold()))
    shown_families = [
        family for family in family_order if by_family.get(family) or family_info[family].tracks
    ]
    counts = {family: max(1, len(by_family.get(family, []))) for family in shown_families}
    allocation = _allocate(counts, max(len(shown_families), capacity))

    spokes: list[Spoke] = []
    groups: list[tuple[str, list[Spoke]]] = []
    folded = 0
    owner: dict[str, str] = {}
    for family in shown_families:
        members = by_family.get(family, [])
        info = family_info[family]
        allowed = allocation[family]
        group: list[Spoke] = []
        if not members:
            group.append(
                Spoke(
                    spoke_key(family),
                    family,
                    family,
                    slots[family],
                    0.0,
                    info.tracks,
                    info.query,
                    (family,),
                    (),
                )
            )
        else:
            keep = members if allowed >= len(members) else members[: max(0, allowed - 1)]
            for subgenre in keep:
                key = spoke_key(subgenre.name)
                owner[subgenre.name] = key
                group.append(
                    Spoke(
                        key,
                        subgenre.name,
                        family,
                        slots[family],
                        0.0,
                        subgenre.tracks,
                        subgenre.query,
                        (subgenre.name,),
                        subgenre.top_artists,
                    )
                )
            rest = members[len(keep) :]
            if rest:
                folded += len(rest)
                key = more_key(family)
                for subgenre in rest:
                    owner[subgenre.name] = key
                artists: list[str] = []
                for subgenre in rest:
                    artists.extend(a for a in subgenre.top_artists[:1] if a not in artists)
                group.append(
                    Spoke(
                        key,
                        f"+{len(rest):,} more",
                        family,
                        slots[family],
                        0.0,
                        sum(subgenre.tracks for subgenre in rest),
                        graph.combine([subgenre.query for subgenre in rest]),
                        tuple(subgenre.name for subgenre in rest),
                        tuple(artists[:3]),
                        more=True,
                    )
                )
        groups.append((family, group))

    total_slots = sum(len(group) for _family, group in groups) + FAMILY_GAP * len(groups)
    slot_angle = 2 * math.pi / max(1.0, total_slots)
    cursor = FAMILY_GAP * slot_angle / 2
    arcs: list[FamilyArc] = []
    positioned: dict[str, Spoke] = {}
    for family, group in groups:
        start = cursor
        placed: list[Spoke] = []
        for spoke in group:
            angle = cursor + slot_angle / 2
            placed_spoke = Spoke(
                spoke.key,
                spoke.label,
                spoke.family,
                spoke.slot,
                angle,
                spoke.tracks,
                spoke.query,
                spoke.members,
                spoke.top_artists,
                spoke.more,
            )
            placed.append(placed_spoke)
            positioned[spoke.key] = placed_spoke
            cursor += slot_angle
        spokes.extend(placed)
        info = family_info[family]
        arcs.append(
            FamilyArc(
                family,
                slots[family],
                start,
                cursor,
                info.tracks,
                info.query,
                tuple(spoke.key for spoke in placed),
                len(by_family.get(family, [])) or 1,
            )
        )
        cursor += FAMILY_GAP * slot_angle

    # Links on the visible spokes (a folded subgenre's links go to its family's "+N more").
    weights: dict[tuple[str, str], float] = defaultdict(float)
    for link in graph.links:
        if kinds is not None and link.kind not in kinds:
            continue
        source, target = owner.get(link.source), owner.get(link.target)
        if source is None or target is None or source == target or link.weight <= 0:
            continue
        pair = (source, target) if source < target else (target, source)
        weights[pair] += link.weight
    ranked = sorted(weights.items(), key=lambda item: (-item[1], item[0]))
    kept = ranked[:max_links]
    family_anchor = {arc.family: point_at((arc.start + arc.end) / 2, FAMILY_RADIUS) for arc in arcs}
    links: list[BundledLink] = []
    for (source, target), weight in kept:
        a, b = positioned[source], positioned[target]
        start_point = point_at(a.angle, 1.0)
        end_point = point_at(b.angle, 1.0)
        if a.family == b.family:
            route = [start_point, family_anchor[a.family], end_point]
        else:
            route = [
                start_point,
                family_anchor[a.family],
                (0.0, 0.0),
                family_anchor[b.family],
                end_point,
            ]
        links.append(
            BundledLink(f"link|{source}|{target}", source, target, weight, bundle(route, strength))
        )
    links.sort(key=lambda link: (link.weight, link.key))
    return WheelPlan(
        version=graph.version,
        capacity=capacity,
        spokes=tuple(spokes),
        families=tuple(arcs),
        links=tuple(links),
        hidden_links=max(0, len(ranked) - len(kept)),
        folded_subgenres=folded,
        max_weight=max((weight for _pair, weight in kept), default=0.0),
        slot_angle=slot_angle,
    )


__all__ = [
    "BUNDLING",
    "FAMILY_GAP",
    "MAX_LINKS",
    "BundledLink",
    "FamilyArc",
    "Spoke",
    "WheelPlan",
    "bundle",
    "capacity_for",
    "more_key",
    "plan_wheel",
    "point_at",
    "spoke_key",
]
