"""What the relationship views draw: small frozen view models, independent of Qt.

The data layer (``application/genre_*``) reads the library; ``adapters`` turns its frozen results
into these models, and every view and layout here reads only these. A mark carries the data
layer's own track query (``query``, opaque here): selecting the mark hands that query to the
section's shell, which counts and shows the tracks. The views never read the database.

Names and labels are plain words; counts are whole numbers. ``version`` identifies the data a
model was built from (the data layer's data version plus anything that changes the figures), so
a layout computed once is reused for the same version (``layout_cache``).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal

from beatneat.messages import display_number
from beatneat.ui import review_messages as words

type Query = object
type CombineQueries = Callable[[Sequence[Query]], Query]

SankeyUnit = Literal["artists", "albums", "album artists"]
TreeLevel = Literal["root", "family", "subgenre", "artist", "more"]

UNIT_NOUNS: Final[dict[str, tuple[str, str]]] = {
    "tracks": ("track", "tracks"),
    "artists": ("artist", "artists"),
    "albums": ("album", "albums"),
    "album artists": ("album artist", "album artists"),
    "subgenres": ("subgenre", "subgenres"),
}


_COUNTED = {
    "tracks": words.GRELATIONS_COUNT_TRACKS,
    "artists": words.GRELATIONS_COUNT_ARTISTS,
    "albums": words.GRELATIONS_COUNT_ALBUMS,
    "album artists": words.GRELATIONS_COUNT_ALBUM_ARTISTS,
    "subgenres": words.GRELATIONS_COUNT_SUBGENRES,
}


def decade_name(value: str) -> str:
    """Localize a full decade at display time. Ranges and mark IDs stay as supplied."""
    if value == "Unknown year":
        return words.GRELATIONS_UNKNOWN_YEAR()
    if value.endswith("s") and value[:-1].isdigit():
        return words.GRELATIONS_DECADE(year=value[:-1])
    return value


def unit_name(unit: str) -> str:
    if unit == "album artists":
        return words.GRELATIONS_FLOW_ALBUM_ARTIST_UNIT()
    if unit == "albums":
        return words.GRELATIONS_FLOW_ALBUM_UNIT()
    return words.GRELATIONS_FLOW_ARTIST_UNIT()


def counted(value: int, unit: str) -> str:
    """``1 track``, ``3,204 artists`` (plain words, thousands separated)."""

    message = _COUNTED.get(unit)
    return message(n=value) if message is not None else f"{display_number(value)} {unit}"


def combine_as_tuple(queries: Sequence[Query]) -> Query:
    """Several marks selected at once: their queries in order, a tuple's items spread out
    (a mark's query is a tuple of the data layer's marks, so the result is one flat tuple)."""

    combined: list[object] = []
    for query in queries:
        if isinstance(query, tuple):
            combined.extend(item for item in query if item not in combined)
        elif query is not None and query not in combined:
            combined.append(query)
    return tuple(combined)


@dataclass(frozen=True, slots=True)
class RelationSelection:
    """What one view selected: the shell shows "Show N tracks" and opens ``query``.

    ``count`` is the number of tracks behind the mark (``approximate`` when several marks were
    combined and a track can belong to more than one of them, so the sum may count it twice).
    """

    view: str
    key: str
    kind: str
    label: str
    count: int
    query: Query
    unit: str = "tracks"
    approximate: bool = False
    # What the figure counted (tracks, artists or albums): the Library also counts those.
    level: str = "tracks"
    # A few plain lines for the selection panel (where the members went, the largest ones).
    details: tuple[str, ...] = ()
    # The Library drill consumes the original label. Only the UI reads this wording.
    display_label: str = field(default="", compare=False)

    @property
    def marks(self) -> tuple[object, ...]:
        """The data layer's marks behind the selection (``reads.selection`` takes them)."""

        if isinstance(self.query, tuple):
            return self.query
        return () if self.query is None else (self.query,)


# ---- decade sankey -------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class SankeyNode:
    """One family in one decade: ``count`` artists (or albums) whose main family it was."""

    decade: str
    family: str
    count: int
    tracks: int
    query: Query
    top_members: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SankeyFlow:
    """Artists (or albums) whose main family was ``source_family`` in ``source_decade`` and
    ``target_family`` in ``target_decade`` (the same family when they stayed)."""

    source_decade: str
    source_family: str
    target_decade: str
    target_family: str
    count: int
    tracks: int
    query: Query
    top_members: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SankeyData:
    unit: SankeyUnit
    decades: tuple[str, ...]
    families: tuple[str, ...]
    nodes: tuple[SankeyNode, ...]
    flows: tuple[SankeyFlow, ...]
    version: str = ""
    combine: CombineQueries = field(default=combine_as_tuple, compare=False)
    # Families that always wear the neutral colour ("Other", "No genre").
    neutral: tuple[str, ...] = ()
    # What a ribbon counts, in the selection's words: artists or albums.
    level: str = "artists"
    note: str = ""


# ---- genre wheel, network and tree share one graph -----------------------------------------------
@dataclass(frozen=True, slots=True)
class Subgenre:
    """One genre of the library under its family, with the library's top artists in it."""

    name: str
    family: str
    tracks: int
    query: Query
    top_artists: tuple[str, ...] = ()
    artist_tracks: tuple[int, ...] = ()
    artist_queries: tuple[Query, ...] = ()


@dataclass(frozen=True, slots=True)
class GenreLink:
    """Two subgenres related by ``weight`` (shared tracks or artists, or an influence)."""

    source: str
    target: str
    weight: float
    kind: str = "together"
    tracks: int = 0
    query: Query = None
    lift: float | None = None


@dataclass(frozen=True, slots=True)
class FamilySummary:
    name: str
    tracks: int
    query: Query


@dataclass(frozen=True, slots=True)
class GenreGraph:
    """Families (stable order, largest first), their subgenres and the links between them."""

    families: tuple[FamilySummary, ...]
    subgenres: tuple[Subgenre, ...]
    links: tuple[GenreLink, ...]
    total_tracks: int
    version: str = ""
    root_label: str = "Your library"
    root_query: Query = None
    link_meaning: str = "share tracks"
    combine: CombineQueries = field(default=combine_as_tuple, compare=False)
    neutral: tuple[str, ...] = ()
    note: str = ""

    def family_names(self) -> tuple[str, ...]:
        return tuple(family.name for family in self.families)

    def link_kinds(self) -> frozenset[str]:
        return frozenset(link.kind for link in self.links)


SHARED_KINDS: Final = frozenset({"together", "shared"})
RELATED_KINDS: Final = frozenset({"subgenre", "influence", "fusion"})


def default_kinds(graph: GenreGraph) -> frozenset[str] | None:
    """Shared tracks when the graph has them, else every link it has."""

    present = graph.link_kinds()
    shared = present & SHARED_KINDS
    return shared if shared else None


__all__ = [
    "UNIT_NOUNS",
    "CombineQueries",
    "FamilySummary",
    "GenreGraph",
    "GenreLink",
    "Query",
    "RelationSelection",
    "SankeyData",
    "SankeyFlow",
    "SankeyNode",
    "SankeyUnit",
    "Subgenre",
    "TreeLevel",
    "combine_as_tuple",
    "counted",
    "decade_name",
    "unit_name",
]
