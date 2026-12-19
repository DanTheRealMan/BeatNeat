"""Genres over time: the data each view draws (the contract between the data and the views).

The views show how genres change over time and let the user open the related tracks.

Every type here is a frozen value. The reads (``application/genre_history/reads.py``) build them
off the GUI thread; the views only draw them. Each figure has its own read:

* ``GenreSeries``: families (or one family's genres) per year or decade, by a measure and a
  date basis, with shares and the tracks of an unknown year reported, not hidden;
* ``GenreOverview``: every genre with its family, depth and size, the median and the top ten;
* ``GenreFlows``: decade-to-decade flows of artists' main family, for a sankey;
* ``GenreGraph``: genres as nodes, joined by being on the same tracks (with a lift) and by the
  bundled MusicBrainz relationships (subgenre of, influenced by, fusion of);
* ``GenreTaxonomyTree``: family, then genre, then the genre's top artists;
* ``ArtistEvolution``: one or more artists' albums in release order, each with its cover
  reference, its family, genre and mood mix and its tracks grouped by a choice.

**Selection.** A figure counts a genre even when its full name or the combined names do not
fit a Library facet. Its mark is then None. Each opening carries a ``GenreMark`` and the number
of tracks behind it (``tracks``). ``GenreSelection`` (``reads.selection``) is the Library
drill-down the mark opens, the 0.8.61 mechanism the Analytics charts use: emit its ``drill``
the way ``AnalyticsWorkspace.drill_requested`` does and the Library lists exactly ``tracks``
tracks. Several marks (Ctrl+click) open together: ``reads.selection`` takes several.

**Versions.** ``GenreDataVersion`` names what a figure was read from (the database's change
generations and the settings it used): a view can tell a stale figure from a current one.

Additive changes only after the first commit of this file (new optional fields at the end with
defaults, new types).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Literal

from beatneat.domain.analytics import AnalyticsFilters
from beatneat.domain.genre_fingerprints import FingerprintSpoke, GenreShape
from beatneat.domain.genre_marks import (
    NO_GENRE_FAMILY,
    OTHER_FAMILY,
    UNKNOWN_PERIOD,
    ArtistMatching,
    Counting,
    DateBasis,
    FlowUnit,
    GenreMark,
    Grain,
    LaneGrouping,
    OtherRule,
    PairScope,
    YearSpan,
)

type Measure = Literal["tracks", "albums", "artists", "plays"]
type SeriesLevel = Literal["family", "genre"]
type EdgeKind = Literal["together", "subgenre", "influence", "fusion"]
type MappingSource = Literal[
    "vocabulary", "musicbrainz", "discogs", "alias", "keyword", "descriptor", "none"
]

MEASURES: Final[tuple[Measure, ...]] = ("tracks", "albums", "artists", "plays")
SERIES_LEVELS: Final[tuple[SeriesLevel, ...]] = ("family", "genre")
EDGE_KINDS: Final[tuple[EdgeKind, ...]] = ("together", "subgenre", "influence", "fusion")
# The key of the folded remainder when a series keeps its top genres only.
REST_KEY: Final = "*rest"
# Added after 1d090ab07: the defaults the settings start from (the coordinator's provisional
# answers of 2026-11-28): the original release year, a track's genres sharing it evenly.
DEFAULT_BASIS: Final[DateBasis] = "original"
DEFAULT_COUNTING: Final[Counting] = "split"
DEFAULT_OTHER: Final[OtherRule] = "when_alone"
DEFAULT_MATCHING: Final[ArtistMatching] = "variants"


# ---- shared ---------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class GenreFamily:
    """One major family (``family_id`` a plain lower-case word such as ``rock``; ``none`` for
    the tracks without a real genre, ``other`` for genres no family takes). ``order`` is the
    fixed display order (stable colours); ``description`` is one plain sentence."""

    family_id: str
    label: str
    description: str
    order: int


@dataclass(frozen=True, slots=True)
class GenreDataVersion:
    """What a figure was read from: the change generations of the database (``inventory``,
    ``identification``), the settings that shape the counts (``counting``, ``other``) and when.
    ``key`` is one comparable text of them all. ``tracks`` is how many Library tracks the read
    covered and ``seconds`` how long the shared read took (0.0 when it came from memory).

    0.9.1: a mood, tempo or key measurement writes no tag and moves no generation. A figure that
    counts them names the ones it read in ``measured`` (empty for the others), also in ``key``."""

    key: str
    generations: tuple[tuple[str, int], ...]
    counting: Counting
    other: OtherRule
    read_at: datetime
    tracks: int
    seconds: float
    from_memory: bool = False
    measured: str = ""


@dataclass(frozen=True, slots=True)
class GenreSelection:
    """What one mark (or several) opens in Library: ``drill`` is the Analytics drill-down
    document (``{"kind": "library", "facets": [...], "label": ..., "level": ..., "chart":
    ...}``) the Library's ``open_analytics_drill`` takes, ``filters`` the filter row it opens
    with, ``label`` the Library's chip text, ``tracks`` the exact count the Library lists and
    ``level`` what the figure counted (``tracks``, ``albums`` or ``artists``: the Library then
    also counts those among its rows)."""

    marks: tuple[GenreMark, ...]
    drill: Mapping[str, Any]
    filters: AnalyticsFilters
    label: str
    tracks: int
    level: str = "tracks"


@dataclass(frozen=True, slots=True)
class MixShare:
    """One part of a mix (an album's families, genres or moods): its key, words, weight (by
    the counting rule) and share of the whole (0 to 1)."""

    key: str
    label: str
    value: float
    share: float
    tracks: int


# ---- series ---------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class SeriesCell:
    """One family or genre (``key``) in one period (``period``: "1977", "1970" or
    ``"unknown"``): its ``value`` by the measure (a fraction when a track's genres split),
    its ``share`` of the period's whole (0 to 1) and the ``tracks`` behind it (what its mark
    opens)."""

    period: str
    key: str
    value: float
    share: float
    tracks: int
    mark: GenreMark | None
    # Added after 2f022ece5: with the plays measure, each source's plays in the cell.
    by_source: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PlaysSourceInfo:
    """Added after 2f022ece5. One program's plays in a figure: ``source`` (``plex``,
    ``jriver``, ``kodi``), its name, the tracks with any plays there, their plays, when its copy
    was made (None when unknown) and a sentence when it has none."""

    source: str
    label: str
    tracks: int
    plays: int
    read_at: datetime | None = None
    note: str = ""
    # 0.8.64 (review T1016g): its plays (or, for a figure by the year played, their dates)
    # could not be read for this figure: the figure says so and is not remembered.
    unreadable: bool = False


@dataclass(frozen=True, slots=True)
class GenreSeries:
    """Families, or one family's genres (``family``), per year or per decade.

    ``periods`` are the known periods from the first to the last (every year or decade between,
    empty ones too), ascending; ``keys`` the families in their fixed order, or the genres by
    size (beyond ``top`` they fold into ``REST_KEY``, "Other genres"); ``labels`` name both.
    ``cells`` hold every non-empty cell of a known period; ``unknown`` the cells of an unknown
    year (reported, never dropped); ``period_totals`` each period's whole and ``key_totals``
    each key's across known periods. ``total`` and ``tracks`` cover every track counted, an
    unknown year included; ``unknown_tracks`` those of an unknown year. ``period_marks`` open a
    whole period's tracks. ``note`` explains an empty or partial figure in a sentence (no Plex
    plays read yet, a basis without dates)."""

    level: SeriesLevel
    grain: Grain
    measure: Measure
    basis: DateBasis
    counting: Counting
    family: str | None
    periods: tuple[str, ...]
    keys: tuple[str, ...]
    labels: Mapping[str, str]
    cells: tuple[SeriesCell, ...]
    unknown: tuple[SeriesCell, ...]
    period_totals: Mapping[str, float]
    key_totals: Mapping[str, float]
    period_marks: Mapping[str, GenreMark]
    total: float
    tracks: int
    unknown_tracks: int
    families: tuple[GenreFamily, ...]
    version: GenreDataVersion
    note: str = ""
    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    # Added after 2f022ece5: with the plays measure, every source read and how they combined
    # (``sum``, ``highest`` or ``per_source``; ``plays_source`` when one source was asked for).
    plays_sources: tuple[PlaysSourceInfo, ...] = ()
    plays_combine: str = ""
    plays_source: str | None = None
    # Added in 0.8.64: the Genre explorer's year range the figure was counted in (None:
    # every year).
    span: YearSpan | None = None
    # Added in 0.8.64 (Played in): whose Plex plays a figure by the year played counted (None:
    # everyone in the Plex Home), and each key's tracks across the known periods (a track played
    # in several periods counts once; empty for the other bases, where each track has one).
    plays_account: str | None = None
    key_tracks: Mapping[str, int] = field(default_factory=dict)


# ---- every genre ----------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class GenreSpelling:
    """One spelling of the Library's genre tags that maps to a genre, with its tracks and how
    it was placed (``source``: the app's vocabulary, the MusicBrainz tree, the Discogs styles,
    an alias, a keyword, a descriptor genre, or nothing)."""

    text: str
    tracks: int
    source: MappingSource


@dataclass(frozen=True, slots=True)
class GenreOverviewRow:
    """One genre: its key and words, its family, its ``depth`` below the family's root in the
    family tree (0 the root itself, None when the tree does not reach it), ``tracks`` (each
    track once) and ``share`` of the tracks with a genre, its spellings in the Library and its
    broader genres (``parents``, keys)."""

    genre: str
    label: str
    family: str
    depth: int | None
    tracks: int
    share: float
    spellings: tuple[GenreSpelling, ...]
    parents: tuple[str, ...]
    mark: GenreMark | None


@dataclass(frozen=True, slots=True)
class FamilyTotal:
    family: str
    label: str
    tracks: int
    share: float
    genres: int
    mark: GenreMark


@dataclass(frozen=True, slots=True)
class GenreCoverage:
    """How the Library's genre tags map: tracks with a real genre, those placed in a family (not
    Other), those only in Other and those without a genre; distinct spellings and those the map
    placed."""

    tracks: int
    with_genre: int
    in_family: int
    only_other: int
    without_genre: int
    spellings: int
    spellings_placed: int
    # Added after 1d090ab07: tracks with a genre the map could not place at all (only names
    # it does not know: they count in Other).
    unplaced: int = 0

    @property
    def family_share(self) -> float:
        return self.in_family / self.with_genre if self.with_genre else 0.0


@dataclass(frozen=True, slots=True)
class GenreNameRow:
    """Added after 1d090ab07. One stored genre spelling of the Library, for the board of how
    names become families: its text, its tracks, the genres it names (keys; a list spelling
    such as "Rock/Pop" names several), their families, how its first genre was placed and the
    mark of its tracks."""

    text: str
    tracks: int
    genres: tuple[str, ...]
    families: tuple[str, ...]
    source: MappingSource
    mark: GenreMark | None


@dataclass(frozen=True, slots=True)
class GenreOverview:
    """Every genre (``rows``, most tracks first), the ``top_ten``, the ``median_tracks`` per
    genre, the families' totals and the map's coverage."""

    rows: tuple[GenreOverviewRow, ...]
    top_ten: tuple[GenreOverviewRow, ...]
    median_tracks: float
    families: tuple[FamilyTotal, ...]
    coverage: GenreCoverage
    version: GenreDataVersion
    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    # Added after 1d090ab07: every stored spelling, most tracks first (unplaced ones among
    # them, with source "none").
    names: tuple[GenreNameRow, ...] = ()
    # Added in 0.8.64: the Genre explorer's year range the figure was counted in (None:
    # every year).
    span: YearSpan | None = None


# ---- decade flows -----------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class FlowNode:
    """One family in one decade: the ``members`` whose main family it was (of those in any
    flow), and their tracks of that decade."""

    decade: str
    family: str
    label: str
    members: int
    tracks: int
    # Added after 8376335a9: the bar's own tracks (its members' tracks of the decade).
    mark: GenreMark | None = None


@dataclass(frozen=True, slots=True)
class FlowMember:
    """One member of a flow: its name as most often tagged, its key and its tracks in each of
    the two decades."""

    name: str
    key: str
    tracks_from: int
    tracks_to: int


@dataclass(frozen=True, slots=True)
class FlowLink:
    """Members whose main family was ``from_family`` in ``from_decade`` and ``to_family`` in the
    next decade: how many (``members``), their albums and tracks of the two decades, the first
    members by tracks (``sample``) and the mark of their tracks."""

    from_decade: str
    from_family: str
    to_decade: str
    to_family: str
    members: int
    albums: int
    tracks: int
    sample: tuple[FlowMember, ...]
    mark: GenreMark


@dataclass(frozen=True, slots=True)
class GenreFlows:
    """Decade-to-decade flows for a sankey. A member (``unit``: track artists, or album artists)
    counts in a pair of consecutive decades when it has tracks with a genre in both; its main
    family in a decade is the family with the most weight among its tracks there (ties to the
    family's fixed order). ``left_out`` counts the members active in consecutive decades whose
    tracks in one of them have no genre."""

    unit: FlowUnit
    basis: DateBasis
    counting: Counting
    decades: tuple[str, ...]
    nodes: tuple[FlowNode, ...]
    links: tuple[FlowLink, ...]
    members: int
    left_out: int
    families: tuple[GenreFamily, ...]
    version: GenreDataVersion
    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    # Added in 0.8.64: the Genre explorer's year range the figure was counted in (None:
    # every year).
    span: YearSpan | None = None


@dataclass(frozen=True, slots=True)
class FlowMembers:
    """Every member of one flow (``reads.flow_members``), most tracks first."""

    link: FlowLink
    members: tuple[FlowMember, ...]


# ---- genre graph ------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class GraphLimits:
    """How the graph is pruned to a readable size: at most ``max_nodes`` genres (the largest,
    each with at least ``min_tracks``), at most ``max_edges`` edges (the strongest), a
    together edge only with at least ``min_together`` shared tracks (or albums) and a lift of at
    least ``min_lift``; ``family`` keeps one family's genres; ``relations`` adds the bundled
    MusicBrainz relationships between the kept genres."""

    max_nodes: int = 60
    max_edges: int = 150
    min_tracks: int = 5
    min_together: int = 3
    min_lift: float = 1.0
    family: str | None = None
    relations: bool = True


@dataclass(frozen=True, slots=True)
class GraphNode:
    genre: str
    label: str
    family: str
    tracks: int
    degree: int
    mark: GenreMark | None


@dataclass(frozen=True, slots=True)
class GraphEdge:
    """``source`` and ``target`` (genre keys). ``kind`` ``together``: ``together`` tracks (or
    albums) carry both, ``lift`` is how much more often than chance (observed over expected),
    ``strength`` 0 to 1 within the figure and ``mark`` opens them. The relationship kinds come
    from the bundled MusicBrainz data: ``subgenre`` (source is the broader genre), ``influence``
    (source influenced target), ``fusion`` (target is a fusion of source and others); they have
    no lift, strength 1 and no mark."""

    source: str
    target: str
    kind: EdgeKind
    together: int
    lift: float | None
    strength: float
    mark: GenreMark | None
    # Added after 1d090ab07: the tracks the mark opens (``together`` counts albums when the
    # graph's scope is ``album``).
    tracks: int = 0


@dataclass(frozen=True, slots=True)
class GenreGraph:
    nodes: tuple[GraphNode, ...]
    edges: tuple[GraphEdge, ...]
    scope: PairScope
    limits: GraphLimits
    genres_dropped: int
    edges_dropped: int
    families: tuple[GenreFamily, ...]
    version: GenreDataVersion
    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    # Added in 0.8.64: the Genre explorer's year range the figure was counted in (None:
    # every year).
    span: YearSpan | None = None


# ---- taxonomy tree ----------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class TaxonomyArtist:
    name: str
    key: str
    tracks: int
    mark: GenreMark | None


@dataclass(frozen=True, slots=True)
class TaxonomyGenre:
    genre: str
    label: str
    tracks: int
    share: float
    depth: int | None
    artists: tuple[TaxonomyArtist, ...]
    mark: GenreMark | None


@dataclass(frozen=True, slots=True)
class TaxonomyFamily:
    family: str
    label: str
    tracks: int
    share: float
    genres: tuple[TaxonomyGenre, ...]
    genres_left_out: int
    mark: GenreMark
    # Added after 8376335a9: the family's fixed display order (``GenreFamily.order``).
    order: int = 0


@dataclass(frozen=True, slots=True)
class GenreTaxonomyTree:
    families: tuple[TaxonomyFamily, ...]
    version: GenreDataVersion
    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    # Added after 8376335a9: every family in its fixed order (labels, descriptions, colours),
    # as the other figures carry it in ``families``.
    genre_families: tuple[GenreFamily, ...] = ()
    # Added in 0.8.64: the Genre explorer's year range the figure was counted in (None:
    # every year).
    span: YearSpan | None = None


# ---- artist evolution -------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class ArtistMatch:
    """An artist as the Library spells it: the ``key`` the evolution takes, every spelling
    found (most tracks first), its tracks and albums, and how many tracks name it as the
    artist and as the album artist."""

    key: str
    name: str
    spellings: tuple[str, ...]
    tracks: int
    albums: int
    as_artist: int
    as_album_artist: int
    mark: GenreMark


@dataclass(frozen=True, slots=True)
class AlbumMatch:
    """An album found by name: its key (what a pinned fingerprint takes), title and artist."""

    key: str
    title: str
    artist: str
    tracks: int
    mark: GenreMark


@dataclass(frozen=True, slots=True)
class SongMatch:
    """A song found by name, with its genres as the figures count them."""

    track_id: int
    title: str
    artist: str
    album: str
    genres: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MusicMatches:
    """A search's artists (most tracks first), albums and songs (the closest titles first)."""

    artists: tuple[ArtistMatch, ...] = ()
    albums: tuple[AlbumMatch, ...] = ()
    songs: tuple[SongMatch, ...] = ()


@dataclass(frozen=True, slots=True)
class EvolutionTrack:
    record_id: int
    title: str
    disc: int
    track_number: int | None
    year: int | None
    genres: tuple[str, ...]
    family: str
    group: str


@dataclass(frozen=True, slots=True)
class EvolutionGroup:
    """One group of an album's tracks (``value``: a family id, genre key, style, mood, tempo
    band or key; ``unknown`` without one)."""

    value: str
    label: str
    tracks: tuple[EvolutionTrack, ...]
    mark: GenreMark | None


@dataclass(frozen=True, slots=True)
class EvolutionAlbum:
    """One album of the chosen artists, in release order: its key (``album_key``), title,
    owner, ``year`` (its earliest track's, by the basis; None when unknown), the cover
    reference the Albums view loads thumbnails with (``cover_record_id``: the first track
    embedding a cover; None without one), its tracks, its family, genre and mood mixes and its
    tracks grouped by the chosen grouping."""

    album_key: str
    title: str
    owner: str
    year: int | None
    cover_record_id: int | None
    tracks: int
    families: tuple[MixShare, ...]
    genres: tuple[MixShare, ...]
    moods: tuple[MixShare, ...]
    groups: tuple[EvolutionGroup, ...]
    mark: GenreMark


@dataclass(frozen=True, slots=True)
class EvolutionLane:
    """One group value across the albums (a swim lane): its tracks per album key and in all,
    and the mark of every such track of the chosen artists."""

    value: str
    label: str
    per_album: Mapping[str, int]
    tracks: int
    mark: GenreMark | None


@dataclass(frozen=True, slots=True)
class ArtistEvolution:
    """The chosen artists' albums in release order (``albums``; an unknown year last), the
    tracks without an album title (``loose_tracks``, grouped the same way), the lanes of the
    chosen ``grouping`` and the artists matched."""

    artists: tuple[ArtistMatch, ...]
    grouping: LaneGrouping
    basis: DateBasis
    matching: ArtistMatching
    albums: tuple[EvolutionAlbum, ...]
    loose_tracks: tuple[EvolutionGroup, ...]
    lanes: tuple[EvolutionLane, ...]
    tracks: int
    mark: GenreMark | None
    families: tuple[GenreFamily, ...]
    version: GenreDataVersion
    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    # Added in 0.8.64: the Genre explorer's year range the figure was counted in (None:
    # every year).
    span: YearSpan | None = None


# ---- added after 2f022ece5: the second set of boards ---------------------------------------
@dataclass(frozen=True, slots=True)
class PlayedArtist:
    """One of the most played artists of a family, a genre or a release year."""

    name: str
    plays: float


@dataclass(frozen=True, slots=True)
class OwnedPlayedRow:
    """One family (or genre) of What you own and what you play: its tracks and share of the
    tracks, its plays (combined) and share of the plays, each source's plays, and its mark.
    0.9.1: ``played_mark`` opens the songs played at least once, and ``most_played`` names
    the artists played most."""

    key: str
    label: str
    tracks: float
    track_share: float
    plays: float
    play_share: float
    by_source: Mapping[str, float]
    track_count: int
    mark: GenreMark | None
    played_tracks: int = 0
    _played_ids: tuple[int, ...] = field(default=(), repr=False)
    played_mark: GenreMark | None = None
    most_played: tuple[PlayedArtist, ...] = ()


type PlayPeriod = Literal["all_time", "last_12_months"]


@dataclass(frozen=True, slots=True)
class OwnedReleaseYear:
    year: int | None
    key: str
    owned: float
    played: float
    plays: float
    track_count: int = 0
    played_tracks: int = 0
    _played_ids: tuple[int, ...] = field(default=(), repr=False)
    most_played: tuple[PlayedArtist, ...] = ()
    # Every played artist's plays, so a range of years can name its own most played ones.
    _artists: tuple[PlayedArtist, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class OwnedPlayed:
    level: SeriesLevel
    family: str | None
    rows: tuple[OwnedPlayedRow, ...]
    tracks: float
    plays: float
    sources: tuple[PlaysSourceInfo, ...]
    combine: str
    families: tuple[GenreFamily, ...]
    version: GenreDataVersion
    note: str = ""
    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    # Added in 0.8.64: the Genre explorer's year range the figure was counted in (None:
    # every year).
    span: YearSpan | None = None
    period: PlayPeriod | None = None
    period_note: str = ""
    release_years: tuple[OwnedReleaseYear, ...] = ()
    undated_plays: int | None = None
    track_count: int = 0
    played_tracks: int = 0


@dataclass(frozen=True, slots=True)
class FactCell:
    """One cell of a two-way grid of the tracks' own facts (mood by tempo, key by tempo): the
    two values, the tracks, their family mix and the mark of its tracks."""

    row: str
    column: str
    tracks: int
    families: tuple[MixShare, ...]
    mark: GenreMark
    retained: int = 0


# A key's tempo histogram: 28 fields of 5 beats per minute, from 60 to 200.
TEMPO_FROM: Final = 60
TEMPO_STEP: Final = 5
TEMPO_FIELDS: Final = 28


@dataclass(frozen=True, slots=True)
class KeyWheelMatch:
    key: str
    reason: str


@dataclass(frozen=True, slots=True)
class KeyWheelKey:
    """One key of the wheel. ``tempos``: its tracks in each ``tempo_step`` beats per minute from
    ``tempo_from`` (:class:`KeyWheel`); the first and last field also hold the tempos beyond."""

    key: str
    name: str
    side: str
    matches: tuple[KeyWheelMatch, ...]
    tempos: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class KeyWheelCell:
    key: str
    band: str
    tracks: int
    families: tuple[MixShare, ...]
    marks: tuple[GenreMark, ...]


@dataclass(frozen=True, slots=True)
class KeyWheel:
    """A fixed major/minor wheel and the supported key-and-tempo cells."""

    keys: tuple[KeyWheelKey, ...]
    bands: tuple[tuple[str, str], ...]
    cells: tuple[KeyWheelCell, ...]
    tracks: int
    excluded: int
    no_tempo: int = 0
    no_key: int = 0
    unreadable_key: int = 0
    tempo_from: int = TEMPO_FROM
    tempo_step: int = TEMPO_STEP


@dataclass(frozen=True, slots=True)
class FactGrid:
    """The Mood and tempo landscape (``rows`` moods, ``columns`` tempo bands) or the Key and
    tempo wheel (``rows`` keys). ``unknown`` counts the tracks without either fact; ``family``
    keeps one family's tracks when set."""

    rows_by: LaneGrouping
    columns_by: LaneGrouping
    rows: tuple[str, ...]
    columns: tuple[str, ...]
    labels: Mapping[str, str]
    cells: tuple[FactCell, ...]
    tracks: int
    unknown: int
    family: str | None
    families: tuple[GenreFamily, ...]
    version: GenreDataVersion
    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    # Added in 0.8.64: the Genre explorer's year range the figure was counted in (None:
    # every year).
    span: YearSpan | None = None
    # 0.8.64: how many of the counted tracks' tempo and key are measured (they have no such
    # tag), so the figure can say so.
    measured_tempo: int = 0
    measured_key: int = 0
    key_wheel: KeyWheel | None = None
    retained_tempo: int = 0
    retained_key: int = 0


_NO_FAMILY: Final = frozenset({NO_GENRE_FAMILY, OTHER_FAMILY})


@dataclass(frozen=True, slots=True)
class ArtistFingerprint:
    """One artist's (or pinned album's) genre fingerprint: its tracks and albums, its family and
    genre mixes.

    ``spoke_shares`` and ``family_shares`` are the shares of its songs in each style and family
    of the wheel (``ArtistFingerprints.spokes`` and ``wheel_families``); ``outside_share`` the
    songs in none of those families. ``styles`` gives each specific style's share of the songs
    with a known family, with or without a spoke: what likeness compares.

    A pinned album has ``kind`` ``album``, its title and key in ``artist`` and its artist in
    ``by``. A pinned song gives its artist's fingerprint with ``song``, and the spokes and
    families of that song's genres (``song_spokes``, indexes, and ``song_families``)."""

    artist: ArtistMatch
    families: tuple[MixShare, ...]
    genres: tuple[MixShare, ...]
    spoke_shares: tuple[float, ...] = ()
    likeness_pct: float | None = None
    outside_share: float = 0.0
    family_shares: tuple[float, ...] = ()
    styles: tuple[tuple[str, float], ...] = ()
    kind: Literal["artist", "album"] = "artist"
    by: str = ""
    song: SongMatch | None = None
    song_spokes: tuple[int, ...] = ()
    song_families: tuple[str, ...] = ()

    @property
    def shape(self) -> GenreShape:
        """What likeness compares."""

        known = [item for item in self.families if item.key not in _NO_FAMILY]
        whole = sum(item.share for item in known)
        return GenreShape(
            {item.key: item.share / whole for item in known} if whole else {},
            dict(self.styles),
            1.0 - self.outside_share if self.artist.tracks else 0.0,
        )


@dataclass(frozen=True, slots=True)
class ArtistFingerprints:
    artists: tuple[ArtistFingerprint, ...]
    families: tuple[GenreFamily, ...]
    version: GenreDataVersion
    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    # Added in 0.8.64: the Genre explorer's year range the figure was counted in (None:
    # every year).
    span: YearSpan | None = None

    spokes: tuple[FingerprintSpoke, ...] = ()
    selected_artist: str | None = None
    likeness_explanation: str = ""
    # The families of the wheel, clockwise from the top, and the fingerprints asked for by name.
    wheel_families: tuple[str, ...] = ()
    pinned: tuple[ArtistFingerprint, ...] = ()


@dataclass(frozen=True, slots=True)
class GenreLifecycle:
    """One genre (or family) over the years: its first, peak and last year, its total and its
    value per year (``values``, aligned with ``GenreLifecycles.years``)."""

    key: str
    label: str
    family: str
    first: int | None
    peak: int | None
    last: int | None
    total: float
    tracks: int
    values: tuple[float, ...]
    mark: GenreMark | None


@dataclass(frozen=True, slots=True)
class GenreLifecycles:
    level: SeriesLevel
    basis: DateBasis
    years: tuple[int, ...]
    lines: tuple[GenreLifecycle, ...]
    unknown_tracks: int
    families: tuple[GenreFamily, ...]
    version: GenreDataVersion
    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    # Added in 0.8.64: the Genre explorer's year range the figure was counted in (None:
    # every year).
    span: YearSpan | None = None


@dataclass(frozen=True, slots=True)
class GenreYears:
    """Added in 0.8.64. The tracks per year by one ``basis`` (the Genre explorer's overview
    strip under its year range): ``years`` holds (year, tracks) for every year with tracks,
    ascending; ``unknown`` the tracks without a year by that basis; ``tracks`` every track
    counted (inside the Analytics filters)."""

    basis: DateBasis
    years: tuple[tuple[int, int], ...]
    unknown: int
    tracks: int
    version: GenreDataVersion
    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    # 0.8.64 (review T1016g): the years played could not be read (their plays or dates);
    # review T1016h: whose (each program's name), so the explorer names the one that failed.
    unreadable: bool = False
    unreadable_sources: tuple[str, ...] = ()

    @property
    def first(self) -> int | None:
        return self.years[0][0] if self.years else None

    @property
    def last(self) -> int | None:
        return self.years[-1][0] if self.years else None


@dataclass(frozen=True, slots=True)
class ArtistComparison:
    """Two artists side by side: each one's evolution, over the years both span."""

    left: ArtistEvolution
    right: ArtistEvolution
    first_year: int | None
    last_year: int | None


__all__ = [
    "DEFAULT_BASIS",
    "DEFAULT_COUNTING",
    "DEFAULT_MATCHING",
    "DEFAULT_OTHER",
    "EDGE_KINDS",
    "MEASURES",
    "NO_GENRE_FAMILY",
    "OTHER_FAMILY",
    "REST_KEY",
    "SERIES_LEVELS",
    "UNKNOWN_PERIOD",
    "AlbumMatch",
    "ArtistComparison",
    "ArtistEvolution",
    "ArtistFingerprint",
    "ArtistFingerprints",
    "ArtistMatch",
    "ArtistMatching",
    "Counting",
    "DateBasis",
    "EdgeKind",
    "EvolutionAlbum",
    "EvolutionGroup",
    "EvolutionLane",
    "EvolutionTrack",
    "FactCell",
    "FactGrid",
    "FamilyTotal",
    "FlowLink",
    "FlowMember",
    "FlowMembers",
    "FlowNode",
    "FlowUnit",
    "GenreCoverage",
    "GenreDataVersion",
    "GenreFamily",
    "GenreFlows",
    "GenreGraph",
    "GenreLifecycle",
    "GenreLifecycles",
    "GenreMark",
    "GenreNameRow",
    "GenreOverview",
    "GenreOverviewRow",
    "GenreSelection",
    "GenreSeries",
    "GenreSpelling",
    "GenreTaxonomyTree",
    "GenreYears",
    "Grain",
    "GraphEdge",
    "GraphLimits",
    "GraphNode",
    "LaneGrouping",
    "MappingSource",
    "Measure",
    "MixShare",
    "MusicMatches",
    "OtherRule",
    "OwnedPlayed",
    "OwnedPlayedRow",
    "PairScope",
    "PlaysSourceInfo",
    "SeriesCell",
    "SeriesLevel",
    "SongMatch",
    "TaxonomyArtist",
    "TaxonomyFamily",
    "TaxonomyGenre",
    "YearSpan",
]
