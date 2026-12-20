"""Small, hand-made Genres over time figures for the views' tests and previews (no database).

They follow the contract of ``models`` exactly (marks, counts and shares agree with each other),
so a view can be built and tested before it reads a real Library.
"""

from __future__ import annotations

from datetime import UTC, datetime

from beatneat.application.genre_history.models import (
    ArtistEvolution,
    ArtistMatch,
    EvolutionAlbum,
    EvolutionGroup,
    EvolutionLane,
    EvolutionTrack,
    FamilyTotal,
    FlowLink,
    FlowMember,
    FlowNode,
    GenreCoverage,
    GenreDataVersion,
    GenreFamily,
    GenreFlows,
    GenreGraph,
    GenreOverview,
    GenreOverviewRow,
    GenreSeries,
    GenreSpelling,
    GenreTaxonomyTree,
    GraphEdge,
    GraphLimits,
    GraphNode,
    MixShare,
    SeriesCell,
    TaxonomyArtist,
    TaxonomyFamily,
    TaxonomyGenre,
)
from beatneat.domain.genre_marks import GenreMark

SAMPLE_FAMILIES = (
    GenreFamily("rock", "Rock", "Rock music and its many kinds.", 0),
    GenreFamily("pop", "Pop", "Pop music, easy listening and vocal pop.", 2),
    GenreFamily("country", "Country", "Country, bluegrass and Americana.", 3),
    GenreFamily("other", "Other", "Genres no family takes (holiday music, descriptors).", 98),
    GenreFamily("none", "No genre", "Tracks without a real genre.", 99),
)
SAMPLE_VERSION = GenreDataVersion(
    key="inventory=1;identification=1;full;when_alone",
    generations=(("inventory", 1), ("identification", 1)),
    counting="full",
    other="when_alone",
    read_at=datetime(2026, 11, 28, tzinfo=UTC),
    tracks=10,
    seconds=0.01,
)
_LABELS = {family.family_id: family.label for family in SAMPLE_FAMILIES}


def _cell(period: str, key: str, value: float, whole: float) -> SeriesCell:
    return SeriesCell(
        period,
        key,
        value,
        value / whole if whole else 0.0,
        int(value),
        GenreMark("cell", family=key, grain="decade", period=period),
    )


def sample_series() -> GenreSeries:
    """Ten tracks: four Rock and one Pop in the 1970s, two Rock and two Pop in the 1980s, one
    Country of an unknown year."""

    cells = (
        _cell("1970", "rock", 4, 5),
        _cell("1970", "pop", 1, 5),
        _cell("1980", "rock", 2, 4),
        _cell("1980", "pop", 2, 4),
    )
    return GenreSeries(
        level="family",
        grain="decade",
        measure="tracks",
        basis="release",
        counting="full",
        family=None,
        periods=("1970", "1980"),
        keys=("rock", "pop", "country"),
        labels=_LABELS,
        cells=cells,
        unknown=(_cell("unknown", "country", 1, 1),),
        period_totals={"1970": 5, "1980": 4},
        key_totals={"rock": 6, "pop": 3, "country": 0},
        period_marks={
            period: GenreMark("period", grain="decade", period=period)
            for period in ("1970", "1980", "unknown")
        },
        total=10,
        tracks=10,
        unknown_tracks=1,
        families=SAMPLE_FAMILIES,
        version=SAMPLE_VERSION,
    )


def sample_overview() -> GenreOverview:
    rows = (
        GenreOverviewRow(
            "rock",
            "Rock",
            "rock",
            0,
            4,
            0.4,
            (GenreSpelling("Rock", 4, "musicbrainz"),),
            (),
            GenreMark("genre", genre="rock"),
        ),
        GenreOverviewRow(
            "hard rock",
            "Hard Rock",
            "rock",
            1,
            2,
            0.2,
            (GenreSpelling("Hard Rock", 2, "musicbrainz"),),
            ("rock",),
            GenreMark("genre", genre="hard rock"),
        ),
        GenreOverviewRow(
            "pop",
            "Pop",
            "pop",
            0,
            3,
            0.3,
            (GenreSpelling("Pop", 3, "musicbrainz"),),
            (),
            GenreMark("genre", genre="pop"),
        ),
        GenreOverviewRow(
            "country",
            "Country",
            "country",
            0,
            1,
            0.1,
            (GenreSpelling("Country", 1, "musicbrainz"),),
            (),
            GenreMark("genre", genre="country"),
        ),
    )
    return GenreOverview(
        rows=rows,
        top_ten=rows,
        median_tracks=2.5,
        families=(
            FamilyTotal("rock", "Rock", 6, 0.6, 2, GenreMark("family", family="rock")),
            FamilyTotal("pop", "Pop", 3, 0.3, 1, GenreMark("family", family="pop")),
            FamilyTotal("country", "Country", 1, 0.1, 1, GenreMark("family", family="country")),
        ),
        coverage=GenreCoverage(10, 10, 10, 0, 0, 4, 4),
        version=SAMPLE_VERSION,
    )


def sample_flows() -> GenreFlows:
    member = FlowMember("Fleetwood Mac", "fleetwood mac", 3, 2)
    link = FlowLink(
        "1970",
        "rock",
        "1980",
        "pop",
        1,
        2,
        5,
        (member,),
        GenreMark(
            "flow", unit="artists", family="rock", period="1970", to_family="pop", to_period="1980"
        ),
    )
    return GenreFlows(
        unit="artists",
        basis="release",
        counting="full",
        decades=("1970", "1980"),
        nodes=(FlowNode("1970", "rock", "Rock", 1, 3), FlowNode("1980", "pop", "Pop", 1, 2)),
        links=(link,),
        members=1,
        left_out=0,
        families=SAMPLE_FAMILIES,
        version=SAMPLE_VERSION,
    )


def sample_graph() -> GenreGraph:
    together = GenreMark("pair", genre="rock", other_genre="hard rock", scope="track")
    return GenreGraph(
        nodes=(
            GraphNode("rock", "Rock", "rock", 4, 1, GenreMark("genre", genre="rock")),
            GraphNode(
                "hard rock", "Hard Rock", "rock", 2, 1, GenreMark("genre", genre="hard rock")
            ),
        ),
        edges=(
            GraphEdge("rock", "hard rock", "together", 2, 2.5, 1.0, together),
            GraphEdge("rock", "hard rock", "subgenre", 0, None, 1.0, None),
        ),
        scope="track",
        limits=GraphLimits(),
        genres_dropped=0,
        edges_dropped=0,
        families=SAMPLE_FAMILIES,
        version=SAMPLE_VERSION,
    )


def sample_taxonomy() -> GenreTaxonomyTree:
    artist = TaxonomyArtist(
        "AC/DC",
        "ac/dc",
        2,
        GenreMark("lane", artists=("AC/DC",), grouping="genre", group="hard rock"),
    )
    genre = TaxonomyGenre(
        "hard rock", "Hard Rock", 2, 1 / 3, 1, (artist,), GenreMark("genre", genre="hard rock")
    )
    return GenreTaxonomyTree(
        families=(
            TaxonomyFamily("rock", "Rock", 6, 0.6, (genre,), 1, GenreMark("family", family="rock")),
        ),
        version=SAMPLE_VERSION,
    )


def sample_evolution() -> ArtistEvolution:
    artists = ("Fleetwood Mac",)
    tracks = (
        EvolutionTrack(1, "Dreams", 1, 2, 1977, ("Rock",), "rock", "rock"),
        EvolutionTrack(2, "Go Your Own Way", 1, 5, 1977, ("Rock", "Pop Rock"), "rock", "rock"),
    )
    album_key = "fleetwood mac\x1frumours"
    group = EvolutionGroup(
        "rock",
        "Rock",
        tracks,
        GenreMark("lane", artists=artists, grouping="family", group="rock", album=album_key),
    )
    album = EvolutionAlbum(
        album_key,
        "Rumours",
        "Fleetwood Mac",
        1977,
        1,
        2,
        (MixShare("rock", "Rock", 2, 1.0, 2),),
        (MixShare("rock", "Rock", 2, 2 / 3, 2), MixShare("pop rock", "Pop Rock", 1, 1 / 3, 1)),
        (),
        (group,),
        GenreMark("album", album=album_key),
    )
    return ArtistEvolution(
        artists=(
            ArtistMatch(
                "fleetwoodmac",
                "Fleetwood Mac",
                ("Fleetwood Mac",),
                2,
                1,
                2,
                2,
                GenreMark("artists", artists=artists),
            ),
        ),
        grouping="family",
        basis="release",
        matching="variants",
        albums=(album,),
        loose_tracks=(),
        lanes=(
            EvolutionLane(
                "rock",
                "Rock",
                {album_key: 2},
                2,
                GenreMark("lane", artists=artists, grouping="family", group="rock"),
            ),
        ),
        tracks=2,
        mark=GenreMark("artists", artists=artists),
        families=SAMPLE_FAMILIES,
        version=SAMPLE_VERSION,
    )


__all__ = [
    "SAMPLE_FAMILIES",
    "SAMPLE_VERSION",
    "sample_evolution",
    "sample_flows",
    "sample_graph",
    "sample_overview",
    "sample_series",
    "sample_taxonomy",
]
