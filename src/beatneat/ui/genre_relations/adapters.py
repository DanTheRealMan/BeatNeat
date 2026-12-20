"""The data layer's figures (``application/genre_history``) as the relationship views' models.

* :func:`sankey_from_flows`: ``GenreFlows`` → ``SankeyData`` (ribbons count members, or their
  albums);
* :func:`relation_graph`: ``GenreTaxonomyTree`` and/or ``GenreGraph`` → one ``GenreGraph`` model
  for the wheel, the network and the tree (families, their genres with top artists, the links).

A mark's ``query`` is a tuple of the data layer's ``GenreMark``s; several marks combine into one
flat tuple. The shell turns a selection's marks into the Library drill-down and its exact count
with ``genre_history.reads.selection`` (off the GUI thread).

Family colours follow ``GenreFamily.order`` (the data layer's fixed display order), with
"Other" and "No genre" neutral, exactly as the change-over-time views colour them.

Pure: nothing here reads the database or touches Qt.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any, Final, Literal

from beatneat.application.genre_history.models import (
    GenreFamily,
    GenreFlows,
    GenreTaxonomyTree,
    GraphNode,
)
from beatneat.application.genre_history.models import GenreGraph as DataGraph
from beatneat.domain.genre_marks import (
    NO_GENRE_FAMILY,
    OTHER_FAMILY,
    UNKNOWN_PERIOD,
    GenreMark,
    YearSpan,
)
from beatneat.ui import review_messages as words
from beatneat.ui.genre_relations.models import (
    FamilySummary,
    GenreGraph,
    GenreLink,
    Query,
    SankeyData,
    SankeyFlow,
    SankeyNode,
    Subgenre,
    combine_as_tuple,
)
from beatneat.ui.genres_time_models import short_name

FlowMeasure = Literal["members", "albums"]
NEUTRAL_FAMILIES: Final = frozenset({NO_GENRE_FAMILY, OTHER_FAMILY})
RELATION_KINDS: Final = frozenset({"subgenre", "influence", "fusion"})
TOGETHER: Final = "together"


def decade_label(decade: str, span: YearSpan | None = None) -> str:
    """``1970`` → ``1970s``; an unknown year in words; 0.8.64: a decade only partly inside the
    year range ``span`` names the years it counts (``1975-1979``, with an en dash)."""

    if decade == UNKNOWN_PERIOD:
        return "Unknown year"
    if not decade.isdigit():
        return decade
    if span is not None:
        from beatneat.ui.genres_time_models import period_label

        return period_label(int(decade), span.first, span.last)[0]
    return f"{decade}s"


def span_rules(span: YearSpan | None) -> dict[str, Any]:
    """A mark's year range (0.8.64): its basis and years, or nothing for every year."""

    if span is None:
        return {}
    return {"basis": span.basis, "year_from": span.first, "year_to": span.last}


def ordered_families(families: Iterable[GenreFamily]) -> list[GenreFamily]:
    """The families in their fixed display order (stable colours)."""

    return sorted(families, key=lambda family: (family.order, family.label.casefold()))


def neutral_labels(families: Iterable[GenreFamily]) -> tuple[str, ...]:
    return tuple(family.label for family in families if family.family_id in NEUTRAL_FAMILIES)


def _family_labels(families: Iterable[GenreFamily]) -> dict[str, str]:
    return {family.family_id: family.label for family in families}


def _sentence(parts: Sequence[str]) -> str:
    if not parts:
        return ""
    text = "; ".join(parts) + "."
    return text[0].upper() + text[1:]


# ---- decade sankey ------------------------------------------------------------------------------
def sankey_from_flows(flows: GenreFlows, *, measure: FlowMeasure = "members") -> SankeyData:
    """Bars and ribbons of the decade sankey: ribbons count members (artists or album artists),
    or with ``measure="albums"`` their albums."""

    families = ordered_families(flows.families)
    labels = _family_labels(families)

    def label(family: str) -> str:
        return labels.get(family, family)

    unit = (
        "albums"
        if measure == "albums"
        else ("album artists" if flows.unit == "album_artists" else "artists")
    )
    in_albums: dict[tuple[str, str], int] = defaultdict(int)
    out_albums: dict[tuple[str, str], int] = defaultdict(int)
    for link in flows.links:
        out_albums[(link.from_decade, link.from_family)] += link.albums
        in_albums[(link.to_decade, link.to_family)] += link.albums
    nodes: list[SankeyNode] = []
    for node in flows.nodes:
        key = (node.decade, node.family)
        count = max(in_albums[key], out_albums[key]) if measure == "albums" else node.members
        if count <= 0:
            continue
        # The bar's own mark (0.8.64): its members' tracks of the decade, exactly the tracks it
        # counts and the API's node opens. (A figure from before the node mark: the family's
        # artists of that decade, which also counts artists outside every flow.)
        mark = node.mark or GenreMark(
            "cell",
            family=node.family,
            grain="decade",
            period=node.decade,
            counting=flows.counting,
            other=flows.version.other,
            counted="artists",
            **{"basis": flows.basis, **span_rules(flows.span)},
        )
        sample = [
            member.name
            for link in flows.links
            if (link.from_decade, link.from_family) == key
            for member in link.sample[:2]
        ]
        nodes.append(
            SankeyNode(
                decade_label(node.decade, flows.span),
                label(node.family),
                count,
                node.tracks,
                (mark,),
                tuple(dict.fromkeys(sample))[:5],
            )
        )
    links = tuple(
        SankeyFlow(
            decade_label(link.from_decade, flows.span),
            label(link.from_family),
            decade_label(link.to_decade, flows.span),
            label(link.to_family),
            link.albums if measure == "albums" else link.members,
            link.tracks,
            (link.mark,),
            tuple(member.name for member in link.sample[:5]),
        )
        for link in flows.links
        if (link.albums if measure == "albums" else link.members) > 0
    )
    note = ""
    if flows.left_out:
        incomplete = (
            words.GRELATIONS_FLOW_INCOMPLETE_ALBUM
            if flows.unit == "album_artists"
            else words.GRELATIONS_FLOW_INCOMPLETE
        )
        note = incomplete(n=flows.left_out)
    return SankeyData(
        unit=unit,  # type: ignore[arg-type]
        decades=tuple(decade_label(decade, flows.span) for decade in flows.decades),
        families=tuple(family.label for family in families),
        nodes=tuple(nodes),
        flows=links,
        # The year range is part of it: two ranges of the same size never share a layout.
        version=(
            f"{flows.version.key}|flows|{flows.unit}|{flows.basis}|{measure}|{flows.filters!r}"
            f"|{_span_text(flows.span)}"
        ),
        combine=combine_as_tuple,
        neutral=neutral_labels(families),
        level="albums" if measure == "albums" else "artists",
        note=note,
    )


def _span_text(span: YearSpan | None) -> str:
    """A figure's year range in its layout version (``years:all`` without one)."""

    return "years:all" if span is None else f"years:{span.basis}:{span.first}-{span.last}"


# ---- one graph for the wheel, the network and the tree ------------------------------------------
def _unique_labels(entries: Sequence[tuple[str, str, str]]) -> dict[str, str]:
    """Genre key → a label unique in the figure (a repeated label gets its family in brackets)."""

    seen: dict[str, int] = defaultdict(int)
    for _key, label, _family in entries:
        seen[label.casefold()] += 1
    # These views also use the displayed label as their node key. Two names that share
    # the same beginning still need distinct nodes and links.
    labels: dict[str, str] = {}
    used: set[str] = set()
    for key, label, family in entries:
        name = short_name(f"{label} ({family})" if seen[label.casefold()] > 1 else label)
        shown = name
        number = 1
        while shown.casefold() in used:
            number += 1
            suffix = f" ({number})"
            shown = name[: 60 - len(suffix)] + suffix
        labels[key] = shown
        used.add(shown.casefold())
    return labels


def _query(mark: GenreMark | None) -> Query:
    return (mark,) if mark is not None else None


def _all_genres(queries: Sequence[Query]) -> Query:
    """A folded branch cannot open just some of the genres it counts."""

    return None if None in queries else combine_as_tuple(queries)


def relation_graph(
    *,
    taxonomy: GenreTaxonomyTree | None = None,
    graph: DataGraph | None = None,
    families: Sequence[GenreFamily] = (),
    kinds: Iterable[str] = (TOGETHER, *sorted(RELATION_KINDS)),
) -> GenreGraph:
    """Families, their genres (with top artists from ``taxonomy``) and the links of ``graph``.

    ``families`` gives the fixed display order when neither figure carries it (the taxonomy
    tree lists its families without their order); ``kinds`` chooses the links kept.
    """

    known = list(families) or list(graph.families if graph is not None else ())
    order = ordered_families(known)
    rank = {family.family_id: index for index, family in enumerate(order)}
    labels = _family_labels(order)
    wanted = set(kinds)

    family_rows: dict[str, FamilySummary] = {}
    subgenres: list[Subgenre] = []
    entries: list[tuple[str, str, str]] = []
    genre_family: dict[str, str] = {}
    counting = "full"
    other = "when_alone"
    # 0.8.64: the year range both figures were counted in (a family's own mark keeps to it).
    span = (graph.span if graph is not None else None) or (
        taxonomy.span if taxonomy is not None else None
    )
    ranged = span_rules(span)
    if taxonomy is not None:
        counting, other = taxonomy.version.counting, taxonomy.version.other
        for family in taxonomy.families:
            labels.setdefault(family.family, family.label)
            rank.setdefault(family.family, len(rank) + 1000)
            for genre in family.genres:
                entries.append((genre.genre, genre.label, family.label))
                genre_family[genre.genre] = family.family
    if graph is not None:
        counting, other = graph.version.counting, graph.version.other
        for node in graph.nodes:
            if node.genre not in genre_family:
                entries.append((node.genre, node.label, labels.get(node.family, node.family)))
                genre_family[node.genre] = node.family
    names = _unique_labels(entries)

    if taxonomy is not None:
        for family in taxonomy.families:
            family_rows[family.family] = FamilySummary(family.label, family.tracks, (family.mark,))
            for genre in family.genres:
                subgenres.append(
                    Subgenre(
                        names[genre.genre],
                        family.label,
                        genre.tracks,
                        _query(genre.mark),
                        tuple(artist.name for artist in genre.artists),
                        tuple(artist.tracks for artist in genre.artists),
                        tuple(_query(artist.mark) for artist in genre.artists),
                    )
                )
    if graph is not None:
        per_family: dict[str, int] = defaultdict(int)
        extra: list[GraphNode] = []
        listed = {subgenre.name for subgenre in subgenres}
        for node in graph.nodes:
            per_family[node.family] += node.tracks
            if names[node.genre] not in listed:
                extra.append(node)
        for node in extra:
            family_label = labels.get(node.family, node.family)
            subgenres.append(
                Subgenre(names[node.genre], family_label, node.tracks, _query(node.mark))
            )
        for family_id, tracks in per_family.items():
            if family_id not in family_rows:
                mark = GenreMark(
                    "family",
                    family=family_id,
                    counting=counting,  # type: ignore[arg-type]
                    other=other,  # type: ignore[arg-type]
                    **ranged,
                )
                family_rows[family_id] = FamilySummary(
                    labels.get(family_id, family_id), tracks, (mark,)
                )

    links: list[GenreLink] = []
    if graph is not None:
        for edge in graph.edges:
            if edge.kind not in wanted:
                continue
            source, target = names.get(edge.source), names.get(edge.target)
            if source is None or target is None or source == target:
                continue
            together = edge.kind == TOGETHER
            links.append(
                GenreLink(
                    source,
                    target,
                    float(edge.together) if together and edge.together else edge.strength,
                    edge.kind,
                    edge.tracks or (edge.together if together else 0),
                    _query(edge.mark),
                    edge.lift,
                )
            )

    ordered_rows = sorted(
        family_rows.items(), key=lambda item: (rank.get(item[0], 10_000), item[1].name.casefold())
    )
    neutral = tuple(row.name for family_id, row in ordered_rows if family_id in NEUTRAL_FAMILIES)
    version_parts = []
    if taxonomy is not None:
        version_parts.append(f"tree:{taxonomy.version.key}:{taxonomy.filters!r}")
    if graph is not None:
        version_parts.append(
            f"graph:{graph.version.key}:{graph.scope}:{graph.limits!r}:{graph.filters!r}"
        )
    version_parts.append("kinds:" + ",".join(sorted(wanted)))
    version_parts.append(_span_text(span))  # two ranges never share a layout
    total = (
        taxonomy.version.tracks
        if taxonomy is not None
        else graph.version.tracks
        if graph is not None
        else 0
    )
    notes = []
    left_out = sum(f.genres_left_out for f in taxonomy.families) if taxonomy is not None else 0
    if left_out:
        notes.append(words.GRELATIONS_NOTE_OMITTED(n=left_out))
    if graph is not None and graph.genres_dropped:
        notes.append(words.GRELATIONS_NOTE_UNLINKED(n=graph.genres_dropped))
    link_meaning = "share tracks" if graph is None or graph.scope == "track" else "share albums"
    return GenreGraph(
        families=tuple(row for _family_id, row in ordered_rows),
        subgenres=tuple(subgenres),
        links=tuple(links),
        total_tracks=total,
        version="|".join(version_parts),
        root_label="Your library",
        root_query=None,
        link_meaning=link_meaning,
        combine=_all_genres,
        neutral=neutral,
        note=_sentence(notes),
    )


__all__ = [
    "NEUTRAL_FAMILIES",
    "RELATION_KINDS",
    "TOGETHER",
    "decade_label",
    "neutral_labels",
    "ordered_families",
    "relation_graph",
    "sankey_from_flows",
]
