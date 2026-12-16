"""Tool-planned batches for large write operations (0.7.82 part B, roadmap item 28).

Until 0.7.82 the ledger planned the batches of every large write: ``dupes-0761/
run_album_aware.py`` packed folder-connected components under the 256-group / 1,000-path limits
and ran a split-expansion loop (up to five previews, each adding the audio files of the folders a
preview refused as ``album_split_selection``; six of twelve batches needed it), the artist-name
unification starved on refusals it counted against every 256-file window again
(``target_collision``), and ``restore_albums.py`` sent one ``duplicates.restore`` per copy (2,264
calls). The tool now plans its own batches:

* ``plan_batches`` packs **components**: items connected by a shared unit key (an album unit, a
  duplicate cluster, an identity such as one stored fingerprint) are one component, and a
  component is never split across batches. Components are packed in their order (the first
  item's key, case-folded, so the plan is deterministic and folder-local) until the next one
  would exceed the target size; a component larger than the target but within the operation's
  hard maximum gets a batch of its own; one beyond the hard maximum is returned as
  ``oversized`` (refused, never split).
* ``RefusalMemory`` remembers the item-level refusals of earlier planned runs (operation, item,
  refusal code, the item's state identity), bounded (0.7.94 part A: the ``batch_refusal_memory``
  table; until then one app-settings document). A refusal is
  **standing** while the item's identity is unchanged: the next plan skips the item instead of
  spending window capacity on it or failing a batch (``retry_refused`` takes them in again).
  A planned run that writes or restores an item clears its entry.

0.7.87: a planned duplicates removal of over 80,000 files set one component of over 50,000
files and 8,000 duplicate groups aside as ``oversized`` (mixed folders and chart collections
linked its albums), silently, so the run removed only a small share of the copies. With a
:class:`SplitPolicy` a component beyond the hard maximum is **split along its natural units**
(:func:`split_component`): the *atomic* units (whole albums) are never split; the other units
(the duplicate groups, *links*) are kept whole wherever the limits allow. Albums of one *affinity*
(the same album and album artist: an album's copies in two folders, its loose copies in a mixed
folder) are joined first, then batches grow from a seed album to the albums sharing the most
groups with it. A group whose albums land in different batches is a :class:`CutLink`, reported
with its reason (``group_spans_batches``; ``group_albums_exceed_batch`` when its albums alone
exceed one batch) and either **held** (``cut="hold"``: its files in every batch are named so
their albums stay whole, but never grouped, kept or removed) or **planned in parts**
(``cut="parts"``: each batch decides the copies it holds). Nothing is dropped silently: an album
beyond the hard maximum is returned as ``oversized`` with ``album_too_large``.

Nothing here touches media or Plex; the operations live in ``automation/batched_operations.py``.
"""

from __future__ import annotations

import hashlib
import heapq
import json
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.models import BatchRefusalMemoryModel

# Until 0.7.94 (part A) the refusal memory was this app-settings document; migration 0075 moved
# its entries into the batch_refusal_memory table.
REFUSAL_MEMORY_KEY: Final = "batch-refusal-memory-v1"
_MEMORY_CHUNK: Final = 500
# The document holds at most this many refusals; the oldest (last seen) go first.
MAX_REMEMBERED_REFUSALS: Final = 50_000
_MAX_MESSAGE: Final = 300


@dataclass(frozen=True, slots=True)
class PlanItem:
    """One item a batch may hold.

    ``key`` identifies the item (a path, a removal's operation id). ``units`` are the keys that
    connect it to other items: two items sharing a unit are one component. ``weight`` counts
    against the batch's size (files), ``groups`` against its second limit (duplicate groups).
    """

    key: str
    units: tuple[str, ...] = ()
    weight: int = 1
    groups: int = 0


@dataclass(frozen=True, slots=True)
class PlannedBatch:
    index: int
    items: tuple[str, ...]
    weight: int
    groups: int
    components: tuple[tuple[str, ...], ...]
    # 0.7.87: the items of groups another batch holds part of (cut="hold": named so their
    # albums stay whole, never grouped) and the split component this batch came from.
    held: tuple[str, ...] = ()
    split_component: int | None = None

    def document(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "index": self.index,
            "item_count": len(self.items),
            "weight": self.weight,
            "groups": self.groups,
            "component_count": len(self.components),
        }
        if self.split_component is not None:
            document["split_component"] = self.split_component
            document["held_count"] = len(self.held)
        return document


# 0.7.87: why a component (or one album of a split component) was not planned.
OVERSIZED_MESSAGES: Final[Mapping[str, str]] = {
    "component_too_large": (
        "The files' albums and duplicate groups form one component larger than one batch "
        "(the hard maximum). The oversized-batch setting leaves this group out of the plan."
    ),
    "album_too_large": (
        "One whole album (with the groups of its tracks) is larger than one batch by itself; an "
        "album is never split, so it was not planned."
    ),
}


@dataclass(frozen=True, slots=True)
class OversizedComponent:
    items: tuple[str, ...]
    weight: int
    groups: int
    code: str = "component_too_large"

    def document(self, *, sample: int = 20) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": OVERSIZED_MESSAGES.get(self.code, ""),
            "item_count": len(self.items),
            "weight": self.weight,
            "groups": self.groups,
            "items": list(self.items[:sample]),
            "truncated": len(self.items) > sample,
        }


type CutMode = Literal["hold", "parts"]
CUT_REASONS: Final[Mapping[str, str]] = {
    "group_spans_batches": (
        "The group's albums landed in different batches of a component split along whole "
        "albums: no batch within the limits held every album this group links."
    ),
    "group_albums_exceed_batch": (
        "The albums this group links hold more files (or groups) than one batch, so no batch "
        "can hold the whole group with its albums."
    ),
}


@dataclass(frozen=True, slots=True)
class SplitPolicy:
    """How :func:`plan_batches` splits a component beyond the hard maximum (0.7.87).

    ``atomic(unit)`` names the units that are never split (whole albums); every other unit is a
    *link* (a duplicate group), kept whole where the limits allow. ``affinity`` maps an item key
    to a key (the folded album and album artist): atoms of one key that share a link are joined
    first. ``cut``: ``hold`` (the items of a link that spans batches are held in every batch) or
    ``parts`` (each batch plans the part of it that it holds).
    """

    atomic: Callable[[str], bool]
    affinity: Mapping[str, str] = field(default_factory=dict)
    cut: CutMode = "hold"


@dataclass(frozen=True, slots=True)
class CutLink:
    """A link (duplicate group) whose atoms landed in different batches of a split component."""

    unit: str
    items: tuple[str, ...]
    batches: tuple[int, ...]
    weight: int
    reason: str
    held: bool

    def document(self, *, sample: int = 20) -> dict[str, Any]:
        return {
            "unit": self.unit,
            "code": self.reason,
            "message": CUT_REASONS.get(self.reason, ""),
            "status": "refused_held" if self.held else "planned_in_parts",
            "item_count": len(self.items),
            "batches": list(self.batches),
            "album_files": self.weight,
            "items": list(self.items[:sample]),
            "truncated": len(self.items) > sample,
        }


@dataclass(frozen=True, slots=True)
class SplitComponent:
    """One component beyond the hard maximum and the batches it was split into."""

    index: int
    item_count: int
    weight: int
    groups: int
    atoms: int
    batches: tuple[int, ...]
    cut_links: int
    held_items: int
    sample: tuple[str, ...] = ()

    def document(self) -> dict[str, Any]:
        return {
            "code": "component_split",
            "index": self.index,
            "item_count": self.item_count,
            "weight": self.weight,
            "groups": self.groups,
            "albums_and_loose_files": self.atoms,
            "batch_count": len(self.batches),
            "batches": list(self.batches),
            "groups_spanning_batches": self.cut_links,
            "held_items": self.held_items,
            "items": list(self.sample),
        }


@dataclass(frozen=True, slots=True)
class BatchPlan:
    batches: tuple[PlannedBatch, ...]
    oversized: tuple[OversizedComponent, ...]
    component_count: int
    # 0.7.87: the components split along whole albums and the links that span batches.
    split: tuple[SplitComponent, ...] = ()
    cut: tuple[CutLink, ...] = ()


class _Union:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))

    def find(self, index: int) -> int:
        while self.parent[index] != index:
            self.parent[index] = self.parent[self.parent[index]]
            index = self.parent[index]
        return index

    def union(self, left: int, right: int) -> None:
        a, b = self.find(left), self.find(right)
        if a != b:
            self.parent[max(a, b)] = min(a, b)


def components(items: Sequence[PlanItem]) -> list[list[PlanItem]]:
    """The connected components of ``items`` (shared unit keys), in a deterministic order:
    items by their key (case-folded), components by their first item."""

    ordered = sorted(
        {item.key: item for item in items}.values(),
        key=lambda item: (item.key.casefold(), item.key),
    )
    union = _Union(len(ordered))
    owner: dict[str, int] = {}
    for index, item in enumerate(ordered):
        for unit in item.units:
            if unit in owner:
                union.union(owner[unit], index)
            else:
                owner[unit] = index
    grouped: dict[int, list[PlanItem]] = {}
    for index, item in enumerate(ordered):
        grouped.setdefault(union.find(index), []).append(item)
    return [grouped[root] for root in sorted(grouped)]


def plan_batches(
    items: Sequence[PlanItem],
    *,
    max_weight: int,
    hard_max_weight: int,
    max_groups: int | None = None,
    hard_max_groups: int | None = None,
    split: SplitPolicy | None = None,
) -> BatchPlan:
    """Pack whole components into batches (see the module).

    0.7.87: with ``split`` a component beyond the hard maximum is split along its atomic units
    (:func:`split_component`) into batches of its own instead of being set aside as
    ``oversized``.
    """

    if max_weight < 1 or hard_max_weight < max_weight:
        raise ValueError("A batch holds at least one item, within the hard maximum.")
    if max_groups is not None and (hard_max_groups is None or hard_max_groups < max_groups):
        raise ValueError("A group limit needs a hard group maximum at least as large.")
    batches: list[PlannedBatch] = []
    oversized: list[OversizedComponent] = []
    split_components: list[SplitComponent] = []
    cut_links: list[CutLink] = []
    current: list[list[PlanItem]] = []
    weight = groups = 0

    def close() -> None:
        nonlocal current, weight, groups
        if current:
            batches.append(
                PlannedBatch(
                    index=len(batches),
                    items=tuple(item.key for component in current for item in component),
                    weight=weight,
                    groups=groups,
                    components=tuple(
                        tuple(item.key for item in component) for component in current
                    ),
                )
            )
        current, weight, groups = [], 0, 0

    found = components(items)
    for component in found:
        component_weight = sum(max(0, item.weight) for item in component)
        component_groups = sum(max(0, item.groups) for item in component)
        if component_weight > hard_max_weight or (
            hard_max_groups is not None and component_groups > hard_max_groups
        ):
            if split is None:
                oversized.append(
                    OversizedComponent(
                        items=tuple(item.key for item in component),
                        weight=component_weight,
                        groups=component_groups,
                    )
                )
                continue
            # 0.7.87: split along its whole albums into batches of its own.
            close()
            result = split_component(
                component,
                max_weight=max_weight,
                hard_max_weight=hard_max_weight,
                max_groups=max_groups,
                hard_max_groups=hard_max_groups,
                policy=split,
            )
            base = len(batches)
            number = len(split_components)
            for part in result.parts:
                batches.append(
                    PlannedBatch(
                        index=len(batches),
                        items=part.items,
                        weight=part.weight,
                        groups=part.groups,
                        components=(part.items,),
                        held=part.held,
                        split_component=number,
                    )
                )
            cut_links.extend(
                replace(link, batches=tuple(base + value for value in link.batches))
                for link in result.cut
            )
            oversized.extend(result.oversized)
            split_components.append(
                SplitComponent(
                    index=number,
                    item_count=len(component),
                    weight=component_weight,
                    groups=component_groups,
                    atoms=result.atoms,
                    batches=tuple(range(base, len(batches))),
                    cut_links=len(result.cut),
                    held_items=sum(len(part.held) for part in result.parts),
                    sample=tuple(item.key for item in component[:20]),
                )
            )
            continue
        too_big = component_weight > max_weight or (
            max_groups is not None and component_groups > max_groups
        )
        if too_big:
            # Larger than the target, within the hard maximum: a batch of its own.
            close()
            current, weight, groups = [component], component_weight, component_groups
            close()
            continue
        if current and (
            weight + component_weight > max_weight
            or (max_groups is not None and groups + component_groups > max_groups)
        ):
            close()
        current.append(component)
        weight += component_weight
        groups += component_groups
    close()
    return BatchPlan(
        batches=tuple(batches),
        oversized=tuple(oversized),
        component_count=len(found),
        split=tuple(split_components),
        cut=tuple(cut_links),
    )


# -- splitting a component beyond the hard maximum (0.7.87) -------------------------------------

# A node whose addition completes a link (every other node of it is in the batch) scores this
# much more than one that only shares it.
_COMPLETION_BONUS: Final = 4
# How many unplanned nodes one fill step examines for a node that still fits the batch.
_FILL_SCAN: Final = 256


@dataclass(frozen=True, slots=True)
class SplitPart:
    """One batch of a split component."""

    items: tuple[str, ...]
    held: tuple[str, ...]
    weight: int
    groups: int


@dataclass(frozen=True, slots=True)
class ComponentSplit:
    parts: tuple[SplitPart, ...]
    cut: tuple[CutLink, ...]
    oversized: tuple[OversizedComponent, ...]
    atoms: int


def split_component(
    items: Sequence[PlanItem],
    *,
    max_weight: int,
    hard_max_weight: int,
    max_groups: int | None = None,
    hard_max_groups: int | None = None,
    policy: SplitPolicy,
) -> ComponentSplit:
    """Split ``items`` (one component, or any items) into batches along their atomic units.

    1. **Atoms**: the items joined by atomic units (a whole album's tracks); an item without
       one is an atom of its own (a loose copy). An atom beyond the hard maximum (or with more
       links than the hard group maximum) is not planned (``album_too_large``).
    2. **Nodes**: atoms of one affinity that share a link (the same album's copies in two
       folders, its loose copies) are joined while the result fits the target limits.
    3. **Batches** grow from the first unplanned node (path order) to the node with the
       highest score: one point per link it shares with the batch, ``_COMPLETION_BONUS`` more
       when it is the last node a link misses, while the batch stays within ``max_weight`` and
       ``max_groups`` (the links touching it). A batch with room left and no neighbour that
       fits takes the next unplanned nodes in path order.
    4. A link whose atoms span batches (or touch an atom not planned) is cut; with
       ``policy.cut == "hold"`` its items are held in their batches.
    """

    ordered = sorted(
        {item.key: item for item in items}.values(),
        key=lambda item: (item.key.casefold(), item.key),
    )
    size = len(ordered)
    union = _Union(size)
    owner: dict[str, int] = {}
    item_links: list[tuple[str, ...]] = []
    for index, item in enumerate(ordered):
        links: list[str] = []
        for unit in item.units:
            if policy.atomic(unit):
                if unit in owner:
                    union.union(owner[unit], index)
                else:
                    owner[unit] = index
            else:
                links.append(unit)
        item_links.append(tuple(dict.fromkeys(links)))
    grouped: dict[int, list[int]] = {}
    for index in range(size):
        grouped.setdefault(union.find(index), []).append(index)
    atoms = [grouped[root] for root in sorted(grouped)]
    atom_weight = [sum(max(0, ordered[index].weight) for index in atom) for atom in atoms]
    atom_links = [frozenset(link for index in atom for link in item_links[index]) for atom in atoms]
    atom_affinity: list[str | None] = []
    for atom in atoms:
        counted = Counter(key for index in atom if (key := policy.affinity.get(ordered[index].key)))
        atom_affinity.append(counted.most_common(1)[0][0] if counted else None)
    too_large = {
        number
        for number in range(len(atoms))
        if atom_weight[number] > hard_max_weight
        or (hard_max_groups is not None and len(atom_links[number]) > hard_max_groups)
    }
    link_atoms: dict[str, list[int]] = {}
    for number, links_of_atom in enumerate(atom_links):
        for link in sorted(links_of_atom):
            link_atoms.setdefault(link, []).append(number)
    # 2. Nodes: one affinity's atoms that share a link, within the target limits.
    nodes = _Union(len(atoms))
    node_weight = list(atom_weight)
    node_links: list[frozenset[str]] = list(atom_links)
    for link in sorted(link_atoms, key=lambda value: (link_atoms[value][0], value)):
        first_of: dict[str, int] = {}
        for number in link_atoms[link]:
            key = atom_affinity[number]
            if number in too_large or key is None:
                continue
            if key not in first_of:
                first_of[key] = number
                continue
            left, right = nodes.find(first_of[key]), nodes.find(number)
            if left == right:
                continue
            joined_weight = node_weight[left] + node_weight[right]
            joined_links = node_links[left] | node_links[right]
            if joined_weight > max_weight or (
                max_groups is not None and len(joined_links) > max_groups
            ):
                continue
            nodes.union(left, right)
            root = nodes.find(left)
            node_weight[root] = joined_weight
            node_links[root] = joined_links
    node_of = {
        number: nodes.find(number) for number in range(len(atoms)) if number not in too_large
    }
    roots = sorted(set(node_of.values()))
    position = {root: place for place, root in enumerate(roots)}
    link_nodes: dict[str, list[int]] = {
        link: sorted({node_of[number] for number in found if number in node_of})
        for link, found in link_atoms.items()
    }
    unsatisfiable: set[str] = set()
    for link, found in link_atoms.items():
        members = link_nodes[link]
        if any(number in too_large for number in found):
            unsatisfiable.add(link)
            continue
        if sum(node_weight[node] for node in members) > max_weight:
            unsatisfiable.add(link)
            continue
        if max_groups is not None and len(members) > 1:
            touched: set[str] = set()
            for node in members:
                touched |= node_links[node]
            if len(touched) > max_groups:
                unsatisfiable.add(link)
    # 3. Batches grow from a seed node to the nodes sharing the most links with them.
    batch_of: dict[int, int] = {}
    parts_nodes: list[list[int]] = []
    dead: set[str] = set(unsatisfiable)
    remaining = list(roots)
    while True:
        remaining = [node for node in remaining if node not in batch_of]
        if not remaining:
            break
        builder = _BatchBuilder(
            number=len(parts_nodes),
            batch_of=batch_of,
            dead=dead,
            node_weight=node_weight,
            node_links=node_links,
            link_nodes=link_nodes,
            position=position,
            max_weight=max_weight,
            max_groups=max_groups,
        )
        parts_nodes.append(builder.fill(remaining))
        for link in builder.links:
            if any(other not in batch_of for other in link_nodes[link]):
                dead.add(link)
    # 4. The links that span batches, the held items, the batches.
    atom_batch = {number: batch_of[node] for number, node in node_of.items()}
    cut: list[CutLink] = []
    cut_units: set[str] = set()
    for link, found in link_atoms.items():
        spanned = {atom_batch[number] for number in found if number in atom_batch}
        if not spanned:
            continue  # only in albums not planned (reported as album_too_large)
        if len(spanned) == 1 and not any(number in too_large for number in found):
            continue
        cut_units.add(link)
        cut.append(
            CutLink(
                unit=link,
                items=tuple(
                    ordered[index].key
                    for number in found
                    for index in atoms[number]
                    if link in item_links[index]
                ),
                batches=tuple(sorted(spanned)),
                weight=sum(atom_weight[number] for number in found),
                reason=(
                    "group_albums_exceed_batch" if link in unsatisfiable else "group_spans_batches"
                ),
                held=policy.cut == "hold",
            )
        )
    by_batch: list[list[int]] = [[] for _batch in parts_nodes]
    for number, batch in atom_batch.items():
        by_batch[batch].extend(atoms[number])
    parts: list[SplitPart] = []
    for found_indexes in by_batch:
        indexes = sorted(found_indexes)
        held = [
            index
            for index in indexes
            if policy.cut == "hold" and any(link in cut_units for link in item_links[index])
        ]
        held_set = set(held)
        touching = {
            link for index in indexes if index not in held_set for link in item_links[index]
        }
        parts.append(
            SplitPart(
                items=tuple(ordered[index].key for index in indexes),
                held=tuple(ordered[index].key for index in held),
                weight=sum(max(0, ordered[index].weight) for index in indexes),
                groups=len(touching),
            )
        )
    oversized = tuple(
        OversizedComponent(
            items=tuple(ordered[index].key for index in atoms[number]),
            weight=atom_weight[number],
            groups=len(atom_links[number]),
            code="album_too_large",
        )
        for number in sorted(too_large)
    )
    return ComponentSplit(
        parts=tuple(part for part in parts if part.items),
        cut=tuple(cut),
        oversized=oversized,
        atoms=len(atoms),
    )


class _BatchBuilder:
    """One batch of :func:`split_component` growing from its seed (0.7.87)."""

    def __init__(
        self,
        *,
        number: int,
        batch_of: dict[int, int],
        dead: set[str],
        node_weight: Sequence[int],
        node_links: Sequence[frozenset[str]],
        link_nodes: Mapping[str, Sequence[int]],
        position: Mapping[int, int],
        max_weight: int,
        max_groups: int | None,
    ) -> None:
        self.number = number
        self.batch_of = batch_of
        self.dead = dead
        self.node_weight = node_weight
        self.node_links = node_links
        self.link_nodes = link_nodes
        self.position = position
        self.max_weight = max_weight
        self.max_groups = max_groups
        self.nodes: list[int] = []
        self.links: set[str] = set()
        self.weight = 0
        self.score: dict[int, int] = {}
        self.heap: list[tuple[int, int, int]] = []
        self.rejected: set[int] = set()

    def fits(self, node: int) -> bool:
        if not self.nodes:
            return True
        if self.weight + self.node_weight[node] > self.max_weight:
            return False
        return self.max_groups is None or len(self.links | self.node_links[node]) <= (
            self.max_groups
        )

    def add(self, node: int) -> None:
        self.batch_of[node] = self.number
        self.nodes.append(node)
        self.weight += self.node_weight[node]
        for link in self.node_links[node]:
            self.links.add(link)
            waiting = [other for other in self.link_nodes[link] if other not in self.batch_of]
            completes = len(waiting) == 1 and link not in self.dead
            for other in waiting:
                if other in self.rejected:
                    continue
                gained = 1 + (_COMPLETION_BONUS if completes else 0)
                self.score[other] = self.score.get(other, 0) + gained
                heapq.heappush(self.heap, (-self.score[other], self.position[other], other))

    def _neighbour(self) -> int | None:
        while self.heap:
            negative, _place, node = heapq.heappop(self.heap)
            if node in self.batch_of or node in self.rejected or -negative != self.score.get(node):
                continue
            return node
        return None

    def _next_in_order(self, remaining: Sequence[int]) -> int | None:
        examined = 0
        for node in remaining:
            if node in self.batch_of or node in self.rejected:
                continue
            examined += 1
            if examined > _FILL_SCAN:
                return None
            if self.fits(node):
                return node
            # The batch only grows: a node that does not fit now never will.
            self.rejected.add(node)
        return None

    def fill(self, remaining: Sequence[int]) -> list[int]:
        """The batch's nodes: the first unplanned node, then the best neighbours that fit."""

        self.add(remaining[0])
        while True:
            candidate = self._neighbour()
            if candidate is None:
                candidate = self._next_in_order(remaining)
                if candidate is None:
                    return self.nodes
            if self.fits(candidate):
                self.add(candidate)
            else:
                self.rejected.add(candidate)


def resplit_batch(
    batch: PlannedBatch,
    items_by_key: Mapping[str, PlanItem],
    policy: SplitPolicy,
    *,
    max_weight: int,
    hard_max_weight: int,
    max_groups: int | None,
) -> tuple[list[PlannedBatch], list[CutLink]] | None:
    """0.7.87: a batch of a split component split again along its atoms (its preview found
    more groups than the plan counted), with ``max_groups`` lowered; ``None`` when it is one
    atom. Items already held stay held (their links are no longer joined); a link the new split
    cuts is returned (its batches name this batch)."""

    held = set(batch.held)
    items: list[PlanItem] = []
    for key in batch.items:
        item = items_by_key[key]
        if key in held:
            item = replace(item, units=tuple(unit for unit in item.units if policy.atomic(unit)))
        items.append(item)
    result = split_component(
        items,
        max_weight=max_weight,
        hard_max_weight=hard_max_weight,
        max_groups=max_groups,
        policy=policy,
    )
    if len(result.parts) < 2 or result.oversized:
        return None
    parts = [
        PlannedBatch(
            index=batch.index,
            items=part.items,
            weight=part.weight,
            groups=part.groups,
            components=(part.items,),
            held=tuple(key for key in part.items if key in held or key in set(part.held)),
            split_component=batch.split_component,
        )
        for part in result.parts
    ]
    return parts, [replace(link, batches=(batch.index,)) for link in result.cut]


def split_batch(batch: PlannedBatch) -> tuple[PlannedBatch, PlannedBatch] | None:
    """Two halves of a batch along its component boundaries (``None`` for one component).

    A preview may find more groups than the plan estimated (one look-alike cluster holding two
    versions' copies); the half batches keep every component whole.
    """

    if len(batch.components) < 2:
        return None
    middle = len(batch.components) // 2
    halves = (batch.components[:middle], batch.components[middle:])
    return tuple(  # type: ignore[return-value]
        PlannedBatch(
            index=batch.index,
            items=tuple(item for component in half for item in component),
            weight=sum(len(component) for component in half),
            groups=0,
            components=half,
        )
        for half in halves
    )


def plan_digest(value: object) -> str:
    """The confirmation digest of a batch plan document."""

    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def state_identity(*parts: object) -> str:
    """A short digest of an item's state (size, modification time, members ...)."""

    return hashlib.sha256(
        json.dumps(list(parts), ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()[:24]


# -- the refusal memory ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Refusal:
    """One item-level refusal of a planned run."""

    item: str
    code: str
    identity: str
    message: str | None = None
    detail: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class StandingRefusal:
    operation: str
    item: str
    code: str
    identity: str
    message: str | None
    first_seen: str
    last_seen: str
    count: int
    detail: Mapping[str, Any] = field(default_factory=dict)

    def document(self) -> dict[str, Any]:
        return {
            "item": self.item,
            "code": self.code,
            "message": self.message,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "count": self.count,
            **({"detail": dict(self.detail)} if self.detail else {}),
        }


def _now() -> datetime:
    return datetime.now(UTC)


class RefusalMemory:
    """The standing refusals of planned runs (0.7.94 part A: the ``batch_refusal_memory`` table
    of migration 0075, one row per operation and item; until then one bounded app-settings
    document of 5.3 MB in a measured library, parsed at every plan and rewritten after every
    plan and every run). The semantics are unchanged: a refusal stands while the item's identity is
    unchanged and it was seen within the age; a write clears it; the oldest go past the bound."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        now: Callable[[], datetime] = _now,
    ) -> None:
        self._session_factory = session_factory
        self._now = now

    @staticmethod
    def _rows(
        session: Session, operation: str, items: Sequence[str]
    ) -> dict[str, BatchRefusalMemoryModel]:
        found: dict[str, BatchRefusalMemoryModel] = {}
        for start in range(0, len(items), _MEMORY_CHUNK):
            chunk = list(items[start : start + _MEMORY_CHUNK])
            for row in session.scalars(
                select(BatchRefusalMemoryModel).where(
                    BatchRefusalMemoryModel.operation == operation,
                    BatchRefusalMemoryModel.item.in_(chunk),
                )
            ):
                found[row.item] = row
        return found

    def remembered(
        self,
        operation: str,
        items: Iterable[str],
        *,
        max_age_days: int,
    ) -> dict[str, StandingRefusal]:
        """Every refusal remembered for ``items`` within the age, whatever its identity (the
        caller compares the identity with the item's state now)."""

        wanted = list(dict.fromkeys(items))
        if not wanted:
            return {}
        cutoff = self._now() - timedelta(days=max(1, max_age_days))
        with self._session_factory() as session:
            rows = self._rows(session, operation, wanted)
            found: dict[str, StandingRefusal] = {}
            for item in wanted:
                row = rows.get(item)
                if row is None:
                    continue
                try:
                    seen_at = datetime.fromisoformat(row.last_seen)
                except ValueError:
                    continue
                if seen_at < cutoff:
                    continue
                detail = _detail(row.detail_document)
                found[item] = StandingRefusal(
                    operation=operation,
                    item=item,
                    code=row.code or "refused",
                    identity=row.identity or "",
                    message=row.message,
                    first_seen=row.first_seen or row.last_seen,
                    last_seen=row.last_seen,
                    count=int(row.count or 1),
                    detail=detail,
                )
        return found

    def standing(
        self,
        operation: str,
        identities: Mapping[str, str],
        *,
        max_age_days: int,
    ) -> dict[str, StandingRefusal]:
        """The refusals of ``identities``' items (item -> its current state identity) that
        still stand: recorded for this operation with the same identity, seen within the age."""

        remembered = self.remembered(operation, identities, max_age_days=max_age_days)
        return {
            item: refusal
            for item, refusal in remembered.items()
            if refusal.identity and refusal.identity == identities[item]
        }

    def record(
        self,
        operation: str,
        refusals: Iterable[Refusal] = (),
        *,
        cleared: Iterable[str] = (),
        max_age_days: int = 30,
    ) -> int:
        """Remember ``refusals``, forget ``cleared`` items; prune entries older than the age
        and beyond the bound. Returns the number of entries kept."""

        refused = list(refusals)
        cleared_items = list(dict.fromkeys(cleared))
        if not refused and not cleared_items:
            return 0
        now = self._now()
        stamp = now.isoformat(timespec="microseconds")
        cutoff = (now - timedelta(days=max(1, max_age_days))).isoformat(timespec="microseconds")
        with self._session_factory.begin() as session:
            for start in range(0, len(cleared_items), _MEMORY_CHUNK):
                session.execute(
                    delete(BatchRefusalMemoryModel).where(
                        BatchRefusalMemoryModel.operation == operation,
                        BatchRefusalMemoryModel.item.in_(
                            cleared_items[start : start + _MEMORY_CHUNK]
                        ),
                    )
                )
            latest: dict[str, Refusal] = {}
            for refusal in refused:
                latest[refusal.item] = refusal
            existing = self._rows(session, operation, list(latest))
            for item, refusal in latest.items():
                previous = existing.get(item)
                same = (
                    previous is not None
                    and previous.identity == refusal.identity
                    and previous.code == refusal.code
                )
                detail = (
                    json.dumps(dict(refusal.detail), ensure_ascii=False, separators=(",", ":"))
                    if refusal.detail
                    else None
                )
                values = {
                    "code": refusal.code,
                    "identity": refusal.identity,
                    "message": (refusal.message or "")[:_MAX_MESSAGE] or None,
                    "detail_document": detail,
                    "first_seen": previous.first_seen if same and previous else stamp,
                    "last_seen": stamp,
                    "count": int(previous.count or 0) + 1 if same and previous else 1,
                }
                if previous is None:
                    session.add(BatchRefusalMemoryModel(operation=operation, item=item, **values))
                else:
                    for name, value in values.items():
                        setattr(previous, name, value)
            session.flush()
            session.execute(
                delete(BatchRefusalMemoryModel).where(BatchRefusalMemoryModel.last_seen < cutoff)
            )
            kept = int(
                session.scalar(select(func.count()).select_from(BatchRefusalMemoryModel)) or 0
            )
            if kept > MAX_REMEMBERED_REFUSALS:
                oldest = (
                    select(BatchRefusalMemoryModel.operation, BatchRefusalMemoryModel.item)
                    .order_by(BatchRefusalMemoryModel.last_seen)
                    .limit(kept - MAX_REMEMBERED_REFUSALS)
                )
                for name, item in session.execute(oldest).all():
                    session.execute(
                        delete(BatchRefusalMemoryModel).where(
                            BatchRefusalMemoryModel.operation == name,
                            BatchRefusalMemoryModel.item == item,
                        )
                    )
                kept = MAX_REMEMBERED_REFUSALS
        return kept

    def summary(self, operation: str | None = None) -> dict[str, Any]:
        """Counts of the remembered refusals by operation and code (read-only)."""

        query = select(
            BatchRefusalMemoryModel.operation, BatchRefusalMemoryModel.code, func.count()
        ).group_by(BatchRefusalMemoryModel.operation, BatchRefusalMemoryModel.code)
        if operation is not None:
            query = query.where(BatchRefusalMemoryModel.operation == operation)
        counts: dict[str, dict[str, int]] = {}
        with self._session_factory() as session:
            for name, code, total in session.execute(query).all():
                counts.setdefault(str(name), {})[str(code or "refused")] = int(total)
        return {name: dict(sorted(codes.items())) for name, codes in sorted(counts.items())}


def _detail(document: str | None) -> dict[str, Any]:
    if not document:
        return {}
    try:
        parsed = json.loads(document)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}
