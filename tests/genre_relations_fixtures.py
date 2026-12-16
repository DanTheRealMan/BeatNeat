"""Invented genre data for the relationship views' tests (no library, no database).

The families, subgenres and decades are real genre words; every artist is an invented name. The
numbers are made up but shaped like a real library: a few large families, long tails of small
subgenres, artists whose main family drifts from decade to decade. Everything is deterministic.
"""

from __future__ import annotations

import random
from collections import defaultdict
from itertools import pairwise

from beatneat.ui.genre_relations.models import (
    FamilySummary,
    GenreGraph,
    GenreLink,
    SankeyData,
    SankeyFlow,
    SankeyNode,
    Subgenre,
)

# The ten families plus Other, in their fixed order.
FAMILIES: dict[str, tuple[str, ...]] = {
    "Rock": (
        "Classic Rock",
        "Hard Rock",
        "Alternative Rock",
        "Psychedelic Rock",
        "Punk Rock",
        "Progressive Rock",
        "Indie Rock",
        "Garage Rock",
        "Soft Rock",
        "Grunge",
        "Glam Rock",
        "Southern Rock",
        "Folk Rock",
        "Surf Rock",
        "Post-Punk",
        "Shoegaze",
        "Rockabilly",
        "Blues Rock",
        "Stoner Rock",
        "Art Rock",
    ),
    "Metal": (
        "Heavy Metal",
        "Thrash Metal",
        "Death Metal",
        "Black Metal",
        "Doom Metal",
        "Power Metal",
        "Nu Metal",
        "Metalcore",
        "Glam Metal",
        "Progressive Metal",
    ),
    "Pop": (
        "Synth-Pop",
        "Dance-Pop",
        "Pop Rock",
        "Teen Pop",
        "Power Pop",
        "Electropop",
        "Indie Pop",
        "Bubblegum",
        "Baroque Pop",
        "Dream Pop",
        "Sophisti-Pop",
        "Europop",
    ),
    "Electronic": (
        "House",
        "Techno",
        "Trance",
        "Drum and Bass",
        "Ambient",
        "Downtempo",
        "Dubstep",
        "Electro",
        "IDM",
        "Breakbeat",
        "Synthwave",
        "Deep House",
    ),
    "Hip hop": (
        "Boom Bap",
        "Gangsta Rap",
        "Trap",
        "Conscious Hip Hop",
        "Alternative Hip Hop",
        "Old School Hip Hop",
        "Jazz Rap",
        "Trip Hop",
        "Crunk",
    ),
    "Soul & R&B": (
        "Soul",
        "Funk",
        "Contemporary R&B",
        "Neo Soul",
        "Motown",
        "Disco",
        "Quiet Storm",
        "New Jack Swing",
        "Gospel",
    ),
    "Jazz & blues": (
        "Bebop",
        "Cool Jazz",
        "Swing",
        "Fusion",
        "Smooth Jazz",
        "Delta Blues",
        "Chicago Blues",
        "Electric Blues",
        "Vocal Jazz",
        "Big Band",
    ),
    "Folk & country": (
        "Outlaw Country",
        "Country Pop",
        "Bluegrass",
        "Americana",
        "Singer-Songwriter",
        "Contemporary Folk",
        "Celtic",
        "Indie Folk",
        "Honky Tonk",
    ),
    "Classical": ("Baroque", "Romantic", "Opera", "Chamber Music", "Minimalism", "Choral"),
    "Latin & world": ("Salsa", "Bossa Nova", "Reggaeton", "Roots Reggae", "Ska", "Afrobeat"),
    "Other": ("Soundtrack", "Comedy", "Holiday", "Spoken Word"),
}
NEUTRAL = ("Other",)
FAMILY_WEIGHT = {
    "Rock": 30,
    "Metal": 6,
    "Pop": 18,
    "Electronic": 11,
    "Hip hop": 9,
    "Soul & R&B": 8,
    "Jazz & blues": 6,
    "Folk & country": 6,
    "Classical": 2,
    "Latin & world": 2,
    "Other": 2,
}
DECADES = ("1950s", "1960s", "1970s", "1980s", "1990s", "2000s", "2010s", "2020s")
# How strongly each family belongs to each decade (rough shapes of a library over time).
ERA: dict[str, tuple[float, ...]] = {
    "Rock": (0.3, 1.2, 2.0, 1.8, 1.6, 1.0, 0.7, 0.5),
    "Metal": (0.0, 0.05, 0.6, 1.8, 1.4, 1.2, 0.9, 0.7),
    "Pop": (0.4, 1.0, 1.0, 1.8, 1.4, 1.5, 1.6, 1.4),
    "Electronic": (0.0, 0.05, 0.3, 0.9, 1.6, 1.8, 1.7, 1.5),
    "Hip hop": (0.0, 0.0, 0.05, 0.6, 1.6, 1.9, 1.8, 1.6),
    "Soul & R&B": (0.6, 1.8, 1.9, 1.1, 1.2, 1.0, 0.8, 0.7),
    "Jazz & blues": (2.0, 1.5, 0.9, 0.6, 0.5, 0.4, 0.3, 0.3),
    "Folk & country": (0.8, 1.4, 1.3, 1.0, 1.1, 1.0, 1.0, 0.9),
    "Classical": (1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0),
    "Latin & world": (0.3, 0.6, 1.2, 1.0, 0.9, 1.0, 1.3, 1.5),
    "Other": (0.6, 0.8, 0.8, 0.9, 1.0, 1.0, 1.0, 1.0),
}
_SYLLABLES = (
    "ka",
    "lo",
    "mi",
    "ra",
    "ven",
    "tor",
    "sa",
    "ni",
    "bel",
    "dor",
    "fen",
    "ga",
    "lu",
    "mar",
    "no",
    "pe",
    "qui",
    "ros",
    "ta",
    "vi",
    "wen",
    "zo",
    "and",
    "el",
    "is",
    "ur",
)
_SECOND = ("Hollow", "Velvet", "Static", "Paper", "Silver", "Northern", "Quiet", "Electric")
_THIRD = ("Lanterns", "Machines", "Rivers", "Saints", "Echoes", "Arcade", "Union", "Choir")


def invented_artist(rng: random.Random, used: set[str]) -> str:
    while True:
        if rng.random() < 0.45:
            name = f"The {rng.choice(_SECOND)} {rng.choice(_THIRD)}"
        else:
            first = "".join(rng.choice(_SYLLABLES) for _ in range(2)).capitalize()
            last = "".join(rng.choice(_SYLLABLES) for _ in range(rng.randint(2, 3))).capitalize()
            name = f"{first} {last}"
        if name not in used:
            used.add(name)
            return name


def query(kind: str, *parts: str) -> tuple[str, ...]:
    """A stand-in for the data layer's track query: easy to compare in tests."""

    return (kind, *parts)


def genre_graph(
    *,
    scale: int = 1000,
    families: int | None = None,
    seed: int = 7,
    version: str = "fixture-1",
) -> GenreGraph:
    """Families, subgenres (with top artists) and shared-track links."""

    rng = random.Random(seed)
    used: set[str] = set()
    chosen = list(FAMILIES)[: families or len(FAMILIES)]
    family_rows: list[FamilySummary] = []
    subgenres: list[Subgenre] = []
    for family in chosen:
        names = FAMILIES[family]
        family_tracks = 0
        for rank, name in enumerate(names):
            tracks = max(
                3, int(scale * FAMILY_WEIGHT[family] / (rank + 1.6) * rng.uniform(0.6, 1.3))
            )
            family_tracks += tracks
            artists = [invented_artist(rng, used) for _ in range(6)]
            counts = sorted(
                (max(1, int(tracks * rng.uniform(0.03, 0.2))) for _ in artists), reverse=True
            )
            subgenres.append(
                Subgenre(
                    name,
                    family,
                    tracks,
                    query("subgenre", name),
                    tuple(artists),
                    tuple(counts),
                    tuple(query("artist", name, artist) for artist in artists),
                )
            )
        family_rows.append(FamilySummary(family, family_tracks, query("family", family)))
    # The fixed display order (stable colours), Other last.
    links: list[GenreLink] = []
    by_family: dict[str, list[Subgenre]] = defaultdict(list)
    for subgenre in subgenres:
        by_family[subgenre.family].append(subgenre)
    for index, a in enumerate(subgenres):
        for b in subgenres[index + 1 :]:
            same = a.family == b.family
            chance = 0.22 if same else 0.018
            if rng.random() < chance:
                weight = float(int(min(a.tracks, b.tracks) * rng.uniform(0.02, 0.25)) + 1)
                links.append(GenreLink(a.name, b.name, weight))
    total = sum(family.tracks for family in family_rows)
    return GenreGraph(
        tuple(family_rows),
        tuple(subgenres),
        tuple(links),
        total,
        version=version,
        root_query=query("all"),
        neutral=NEUTRAL,
    )


def sankey_data(
    *,
    unit: str = "artists",
    artists: int = 1800,
    seed: int = 11,
    version: str = "fixture-sankey-1",
    decades: tuple[str, ...] = DECADES,
) -> SankeyData:
    """Artists' main family per decade, and the flows between consecutive decades."""

    rng = random.Random(seed)
    families = list(FAMILIES)
    used: set[str] = set()
    # Each artist is active over a run of decades and drifts between neighbouring families.
    timeline: dict[str, dict[str, str]] = {}
    for _ in range(artists):
        name = invented_artist(rng, used)
        start = rng.choices(range(len(decades)), weights=(1, 3, 5, 6, 7, 7, 6, 4)[: len(decades)])[
            0
        ]
        length = rng.choice((1, 2, 2, 3, 3, 4))
        weights = [FAMILY_WEIGHT[family] * ERA[family][start] + 0.01 for family in families]
        family = rng.choices(families, weights=weights)[0]
        path: dict[str, str] = {}
        for offset in range(length):
            index = start + offset
            if index >= len(decades):
                break
            if offset and rng.random() < 0.18:
                weights = [FAMILY_WEIGHT[f] * ERA[f][index] + 0.01 for f in families]
                family = rng.choices(families, weights=weights)[0]
            path[decades[index]] = family
        timeline[name] = path
    counts: dict[tuple[str, str], list[str]] = defaultdict(list)
    moves: dict[tuple[str, str, str, str], list[str]] = defaultdict(list)
    for name, path in sorted(timeline.items()):
        for decade, family in path.items():
            counts[(decade, family)].append(name)
        ordered = [decade for decade in decades if decade in path]
        for first, second in pairwise(ordered):
            if decades.index(second) == decades.index(first) + 1:
                moves[(first, path[first], second, path[second])].append(name)
    order = list(FAMILIES)
    nodes = tuple(
        SankeyNode(
            decade,
            family,
            len(members),
            len(members) * 9,
            query("node", decade, family),
            tuple(members[:5]),
        )
        for (decade, family), members in sorted(counts.items())
    )
    flows = tuple(
        SankeyFlow(
            a,
            fa,
            b,
            fb,
            len(members),
            len(members) * 9,
            query("flow", a, fa, b, fb),
            tuple(members[:5]),
        )
        for (a, fa, b, fb), members in sorted(moves.items())
    )
    return SankeyData(
        unit,  # type: ignore[arg-type]
        decades,
        tuple(order),
        nodes,
        flows,
        version=version,
        neutral=NEUTRAL,
    )
