"""Read-only ancestry queries over a canonical genre graph."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from graphlib import CycleError, TopologicalSorter
from heapq import heapify, heappop, heappush
from typing import Final

from beatneat.domain.genre_text import genre_key

HIERARCHY_REASON: Final = {"hierarchy": "Genre order differs"}
HIERARCHY_SOURCE: Final = {"musicbrainz_hierarchy": "MusicBrainz genre hierarchy"}


class GenreHierarchy:
    """A directed graph of stable genre identifiers with conservative label matching."""

    def __init__(self, names: Mapping[str, str], edges: Iterable[tuple[str, str]]) -> None:
        ids_by_name: dict[str, list[str]] = {}
        parents: dict[str, set[str]] = {identifier: set() for identifier in names}
        for identifier, name in names.items():
            key = genre_key(name)
            if not key:
                raise ValueError("Genre hierarchy contains a blank name")
            ids_by_name.setdefault(key, []).append(identifier)
        for parent, child in edges:
            if parent not in parents or child not in parents:
                raise ValueError("Genre hierarchy edge references an unknown genre")
            parents[child].add(parent)

        ancestors: dict[str, frozenset[str]] = {}
        try:
            for identifier in TopologicalSorter(parents).static_order():
                direct = parents[identifier]
                ancestors[identifier] = frozenset(direct).union(
                    *(ancestors[parent] for parent in direct)
                )
        except CycleError as exc:
            raise ValueError("Genre hierarchy contains a cycle") from exc

        self._ancestors = ancestors
        self._names = dict(names)
        self._unique_ids = {
            key: identifiers[0] for key, identifiers in ids_by_name.items() if len(identifiers) == 1
        }

    def canonical_names(self) -> tuple[str, ...]:
        """List the unambiguous genre labels that may be selected from the graph."""
        return tuple(
            sorted((self._names[key] for key in self._unique_ids.values()), key=str.casefold)
        )

    def canonical_name(self, value: str) -> str | None:
        """Return the bundled name for an unambiguous normalized label."""
        identifier = self._unique_ids.get(genre_key(value))
        return self._names.get(identifier) if identifier is not None else None

    def branches(self, value: str) -> set[str]:
        """The selectable branches containing one genre, including itself."""
        key = self._unique_ids.get(genre_key(value))
        if key is None:
            return set()
        return {
            self._names[item]
            for item in (key, *self._ancestors[key])
            if genre_key(self._names[item]) in self._unique_ids
        }

    def is_strict_ancestor(self, ancestor: str, descendant: str) -> bool:
        """Whether two unambiguous canonical labels have a strict ancestry relation."""
        ancestor_id = self._unique_ids.get(genre_key(ancestor))
        descendant_id = self._unique_ids.get(genre_key(descendant))
        return (
            ancestor_id is not None
            and descendant_id is not None
            and ancestor_id in self._ancestors[descendant_id]
        )

    def specific_first(self, genres: tuple[str, ...]) -> tuple[str, ...]:
        """Move descendants ahead of ancestors in the slots their group already occupies."""
        if len(genres) < 2:
            return genres
        matched = {
            position: identifier
            for position, genre in enumerate(genres)
            if (identifier := self._unique_ids.get(genre_key(genre))) is not None
        }
        broader: dict[int, set[int]] = {position: set() for position in matched}
        narrower: dict[int, set[int]] = {position: set() for position in matched}
        for position, identifier in matched.items():
            ancestors = self._ancestors[identifier]
            for other, other_id in matched.items():
                if other_id in ancestors:
                    broader[position].add(other)
                    narrower[other].add(position)
        if not any(
            broad < specific for broad, children in narrower.items() for specific in children
        ):
            return genres

        ordered = list(genres)
        remaining = {position for position in matched if broader[position] or narrower[position]}
        while remaining:
            start = remaining.pop()
            group = {start}
            pending = [start]
            while pending:
                position = pending.pop()
                linked = (broader[position] | narrower[position]) & remaining
                remaining.difference_update(linked)
                group.update(linked)
                pending.extend(linked)

            # Use original positions to break ties between equally eligible labels.
            ready = [position for position in group if not narrower[position]]
            heapify(ready)
            for slot in sorted(group):
                position = heappop(ready)
                ordered[slot] = genres[position]
                for parent in broader[position]:
                    narrower[parent].remove(position)
                    if not narrower[parent]:
                        heappush(ready, parent)
        return tuple(ordered)
