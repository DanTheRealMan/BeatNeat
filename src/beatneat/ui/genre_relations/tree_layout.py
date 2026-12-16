"""The taxonomy tree's layout, in plain Python (no Qt): family → subgenre → top artists.

:func:`build_tree` turns the genre graph into tree items once per data version (each family's
largest subgenres, the rest folded into "+N more"; each subgenre's top artists). :func:`plan_tree`
lays out the items that are open, in one of two forms:

* **tidy**: left to right, one column per level, every leaf on its own row and each parent
  centred on its children (positions in columns and rows);
* **radial**: the same tree round a circle, the library at the centre, every leaf at an equal
  angle and each parent at the middle of its children (positions as angle and level).

Siblings' groups are kept a little apart (half a row, or half a leaf's angle). Collapsing a
node hides its children; the plan lists the visible nodes in reading order for the keyboard.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

from beatneat.ui.genre_palette import OTHER_SLOT, family_slots
from beatneat.ui.genre_relations.models import GenreGraph, Query, Subgenre, TreeLevel

SUBGENRES_PER_FAMILY: Final = 10
ARTISTS_PER_SUBGENRE: Final = 6
GROUP_GAP: Final = 0.5
ROOT: Final = "root"

TreeMode = Literal["tidy", "radial"]


@dataclass(frozen=True, slots=True)
class TreeItem:
    key: str
    parent: str | None
    level: TreeLevel
    label: str
    count: int
    family: str
    slot: int
    query: Query
    children: tuple[str, ...] = ()
    folded: tuple[str, ...] = ()

    @property
    def depth(self) -> int:
        return {"root": 0, "family": 1, "subgenre": 2, "more": 2, "artist": 3}[self.level]


@dataclass(frozen=True, slots=True)
class TreeModel:
    version: str
    items: Mapping[str, TreeItem]
    total: int


@dataclass(frozen=True, slots=True)
class TreePlan:
    version: str
    mode: TreeMode
    visible: tuple[str, ...]
    positions: Mapping[str, tuple[float, float]]
    links: tuple[tuple[str, str], ...]
    leaves: int
    depth: int
    collapsed: frozenset[str]


def _artist_items(subgenre: Subgenre, key: str, slot: int, limit: int) -> list[TreeItem]:
    items: list[TreeItem] = []
    for position, artist in enumerate(subgenre.top_artists[:limit]):
        count = subgenre.artist_tracks[position] if position < len(subgenre.artist_tracks) else 0
        query = (
            subgenre.artist_queries[position] if position < len(subgenre.artist_queries) else None
        )
        items.append(
            TreeItem(
                f"artist|{subgenre.name}|{artist}",
                key,
                "artist",
                artist,
                count,
                subgenre.family,
                slot,
                query,
            )
        )
    return items


def build_tree(
    graph: GenreGraph,
    *,
    subgenres_per_family: int = SUBGENRES_PER_FAMILY,
    artists_per_subgenre: int = ARTISTS_PER_SUBGENRE,
) -> TreeModel:
    """Tree items for the graph (stable: the same graph gives the same items)."""

    slots = family_slots(graph.family_names(), graph.neutral)
    items: dict[str, TreeItem] = {}
    family_keys: list[str] = []
    for family in graph.families:
        members = sorted(
            (s for s in graph.subgenres if s.family == family.name and s.tracks > 0),
            key=lambda subgenre: (-subgenre.tracks, subgenre.name.casefold()),
        )
        if not members and not family.tracks:
            continue
        family_key = f"family|{family.name}"
        family_keys.append(family_key)
        slot = slots.get(family.name, OTHER_SLOT)
        keep = members[:subgenres_per_family]
        if len(members) == subgenres_per_family + 1:
            keep = members
        rest = members[len(keep) :]
        children: list[str] = []
        for subgenre in keep:
            key = f"sub|{family.name}|{subgenre.name}"
            artists = _artist_items(subgenre, key, slot, artists_per_subgenre)
            for artist in artists:
                items[artist.key] = artist
            items[key] = TreeItem(
                key,
                family_key,
                "subgenre",
                subgenre.name,
                subgenre.tracks,
                family.name,
                slot,
                subgenre.query,
                tuple(artist.key for artist in artists),
            )
            children.append(key)
        if rest:
            key = f"more|{family.name}"
            items[key] = TreeItem(
                key,
                family_key,
                "more",
                f"+{len(rest):,} more",
                sum(s.tracks for s in rest),
                family.name,
                slot,
                graph.combine([s.query for s in rest]),
                (),
                tuple(s.name for s in rest),
            )
            children.append(key)
        items[family_key] = TreeItem(
            family_key,
            ROOT,
            "family",
            family.name,
            family.tracks,
            family.name,
            slot,
            family.query,
            tuple(children),
        )
    items[ROOT] = TreeItem(
        ROOT,
        None,
        "root",
        graph.root_label,
        graph.total_tracks,
        "",
        OTHER_SLOT,
        graph.root_query,
        tuple(family_keys),
    )
    return TreeModel(graph.version, items, graph.total_tracks)


def default_collapsed(model: TreeModel) -> frozenset[str]:
    """Families open, subgenres closed: the first view shows every family's subgenres."""

    return frozenset(key for key, item in model.items.items() if item.level == "subgenre")


def plan_tree(model: TreeModel, collapsed: frozenset[str], mode: TreeMode = "tidy") -> TreePlan:
    """Positions of the open nodes: tidy (column, row) or radial (angle, level)."""

    items = model.items
    visible: list[str] = []
    links: list[tuple[str, str]] = []
    leaves: list[str] = []

    def visit(key: str) -> None:
        visible.append(key)
        item = items[key]
        if item.children and key not in collapsed:
            for child in item.children:
                links.append((key, child))
                visit(child)
        else:
            leaves.append(key)

    visit(ROOT)
    slot_of: dict[str, float] = {}
    cursor = 0.0
    previous_parent: str | None = None
    for leaf in leaves:
        parent = items[leaf].parent
        if previous_parent is not None and parent != previous_parent:
            cursor += GROUP_GAP
        slot_of[leaf] = cursor
        cursor += 1.0
        previous_parent = parent
    span = max(1.0, cursor)

    def place(key: str) -> float:
        if key in slot_of:
            return slot_of[key]
        item = items[key]
        children = [place(child) for child in item.children]
        slot_of[key] = (children[0] + children[-1]) / 2 if children else 0.0
        return slot_of[key]

    place(ROOT)
    depth = max((items[key].depth for key in visible), default=0)
    positions: dict[str, tuple[float, float]] = {}
    for key in visible:
        item = items[key]
        if mode == "tidy":
            positions[key] = (float(item.depth), slot_of[key])
        else:
            angle = 2 * math.pi * (slot_of[key] + 0.5) / span if len(leaves) > 1 else 0.0
            positions[key] = (angle, float(item.depth))
    return TreePlan(
        model.version,
        mode,
        tuple(visible),
        positions,
        tuple(links),
        len(leaves),
        depth,
        collapsed,
    )


__all__ = [
    "ARTISTS_PER_SUBGENRE",
    "ROOT",
    "SUBGENRES_PER_FAMILY",
    "TreeItem",
    "TreeMode",
    "TreeModel",
    "TreePlan",
    "build_tree",
    "default_collapsed",
    "plan_tree",
]
