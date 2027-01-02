"""The Analytics workspace's figures and Home's library health (0.8.6).

Analytics shows the Library from many sides, one tab at a time (``TABS``). Each figure is a
*metric* (``METRICS``): a chart form, a unit, the rows and series it plots and, for every bar or
point, where its drill-down leads (``Drill``: the matching tracks in Library, Activity, a
workspace). Three sources feed them:

* **the Library's tracks** (``source="library"``): SQL aggregates over the inventory rows the
  Library lists (under the saved roots, available, not hidden), scoped by the filter row
  (``AnalyticsFilters``: folders, genres, years). The grouping expressions are the ones the
  Library's drill-down filter uses (``db/analytics_expressions``), so a bar's count and the
  tracks it opens agree;
* **the statistics snapshots** (``source="snapshots"``, collected since 0.8.4): how the Library
  changed over time, the last snapshot of each local day. They describe the whole Library, so the
  filters do not apply;
* **the journals** (``source="journals"``, ``"plex"``, ``"providers"``): the changes applied
  (tag writes, renames, covers, removals, restores and Undos, counted by the same rules as the
  snapshots' change counts), Plex syncs and repairs, provider lookups and the provider cache.

Every read is bounded SQL in one read transaction and never writes; the desktop runs it off the
GUI thread, the interfaces through ``analytics.metrics``. ``LEFT_OUT`` lists the figures
users ask about that the stored data cannot answer, and why.

0.8.8, for production's size (190,660 tracks; 2 to 16 s a tab and 73 s for Providers on 0.8.6):
one statement reads the Library's tracks per read (``_read_parts``: the figures' parts as
branches over one scan, the small-domain keys in one shared grouping, the albums and the artists
grouped once each), with the database file memory-mapped while it runs (``_mapped``); the
journals are counted by sequence spans from their indexes (``_boundaries``) and the provider
figures from theirs. ``scripts/measure_analytics.py`` times every figure on a database opened
read-only.

0.8.21, Analytics fixes: a group of names that differ only in ASCII case
(genres, artists, folders) is labelled with its *most common* spelling ("Rock" for 18,822 "Rock",
45 "rock" and 23 "ROCK"; before, ``min()`` picked "ROCK"), the same spelling on every figure of a
read (``most_common_spelling``); and a junk genre (the ``junk_genres`` setting, "BadMusic" by
default) counts as "No genre" in every figure, the filter row and the drill-downs.

``read_home_health`` is Home's small read: the latest snapshot's identified, covered and
fingerprinted shares and formats, the change since the snapshot a week before, and the changes
applied per week from the journals.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import PureWindowsPath
from typing import Any, Final, Literal, cast

from sqlalchemy import (
    Connection,
    Select,
    case,
    distinct,
    func,
    literal,
    null,
    select,
    text,
    true,
    union_all,
)
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import CTE, FromClause

from beatneat.application.library_statistics import library_filter
from beatneat.application.parallel_work import in_worker_process
from beatneat.db.analytics_expressions import (
    KEY_EXPRESSIONS,
    LOOSE_KEY,
    LOSSLESS_FORMATS,
    MISSING_TAGS,
    album_completeness_of,
    album_genre_rows_of,
    album_key,
    album_main_genre_from,
    artist_key,
    cover_size_facts,
    disc_key,
    filters_expressions,
    folder_label,
    genre_list,
    genre_of,
    genre_several,
    known_year,
    loose_folder_key,
    missing_tags,
    nonempty,
    root_keys,
    top_folder,
)
from beatneat.db.folded_text import folded_text, text_key
from beatneat.db.inventory_scope import scope_expressions
from beatneat.db.library_statistics_repository import LibraryStatisticsRepository
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.db.settings_repository import junk_genres_in
from beatneat.db.sqlite_mapping import MMAP_LIMIT_BYTES, local_database
from beatneat.domain.analytics import (
    MISSING_FIELDS,
    NO_GENRE_LABEL,
    AnalyticsFilters,
)
from beatneat.domain.genre_text import without_brackets
from beatneat.domain.library import InventoryFilter

type ChartForm = Literal[
    "stats", "bars", "columns", "stacked_columns", "stacked_bars", "line", "area", "segmented"
]
type Unit = Literal[
    "tracks",
    "albums",
    "artists",
    "bytes",
    "seconds",
    "percent",
    "changes",
    "files",
    "lookups",
    "requests",
    "entries",
    "syncs",
    "repairs",
    "groups",
    "copies",
    "genres",
]
type Source = Literal["library", "snapshots", "journals", "plex", "providers"]
type Drill = dict[str, Any]

# The longest top lists and the bars before the rest folds into "Other".
TOP_GENRES: Final = 12
TOP_FOLDERS: Final = 12
TOP_ARTISTS: Final = 15
LONGEST_TRACKS: Final = 10
CHANGE_MONTHS: Final = 12
CHANGE_WEEKS: Final = 12
# Provider requests are read for this month and the ones before (0.8.8; 12 before).
REQUEST_MONTHS: Final = 3
HOME_WEEKS: Final = 8
HOME_TREND_DAYS: Final = 7
# Snapshot series read at most this many snapshots (newest first).
SNAPSHOT_LIMIT: Final = 1_000
MAX_METRICS: Final = 64
_MONTHS: Final = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
NO_HISTORY: Final = (
    "Not enough history yet. BeatNeat saves statistics each day, so this "
    "chart fills in as the days pass."
)


# ---- results --------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class MetricSeries:
    key: str
    label: str
    # Where a mark of this series leads when its row names no drill of its own.
    drill: Drill | None = None
    # Painted in chart-other (the rest, unknown or missing data).
    other: bool = False


@dataclass(frozen=True, slots=True)
class MetricRow:
    key: str
    label: str
    values: tuple[float | None, ...]
    drill: Drill | None = None
    other: bool = False
    # A stat tile's own unit (the metric's otherwise).
    unit: str = ""
    detail: str = ""


@dataclass(frozen=True, slots=True)
class MetricResult:
    metric: str
    title: str
    form: ChartForm
    unit: str
    source: Source
    filtered: bool
    series: tuple[MetricSeries, ...]
    rows: tuple[MetricRow, ...]
    # The whole the rows are shares of (single-series part-to-whole charts), else None.
    total: float | None = None
    note: str = ""
    subtitle: str = ""
    drill_label: str = ""
    # A drill for the whole chart (the card's link), when there is one.
    drill: Drill | None = None

    @property
    def empty(self) -> bool:
        return not any(value for row in self.rows for value in row.values if value)

    def share(self, value: float | None) -> float | None:
        if value is None or not self.total:
            return None
        return value / self.total

    def document(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "title": self.title,
            "subtitle": self.subtitle,
            "form": self.form,
            "unit": self.unit,
            "source": self.source,
            "filtered": self.filtered,
            "series": [
                {"key": item.key, "label": item.label, "drill": item.drill, "other": item.other}
                for item in self.series
            ],
            "rows": [
                {
                    "key": row.key,
                    "label": row.label,
                    "values": list(row.values),
                    "share": self.share(row.values[0]) if len(row.values) == 1 else None,
                    "drill": row.drill,
                    "other": row.other,
                    "unit": row.unit or self.unit,
                    "detail": row.detail,
                }
                for row in self.rows
            ],
            "total": self.total,
            "note": self.note,
            "drill_label": self.drill_label,
            "drill": self.drill,
        }


@dataclass(frozen=True, slots=True)
class AnalyticsResult:
    metrics: tuple[MetricResult, ...]
    filters: AnalyticsFilters
    read_at: datetime
    elapsed_milliseconds: int
    # Header for a filtered desktop page. The public metric documents are unchanged.
    filtered_tracks: int | None = None

    def by_id(self) -> dict[str, MetricResult]:
        return {item.metric: item for item in self.metrics}

    def document(self) -> dict[str, Any]:
        return {
            "metrics": [item.document() for item in self.metrics],
            "filters": self.filters.document(),
            "read_at": self.read_at.isoformat(),
            "elapsed_milliseconds": self.elapsed_milliseconds,
        }


# ---- drills -----------------------------------------------------------------------------------
def library_drill(dimension: str, value: str, label: str) -> Drill:
    """The tracks of one bar in Library (the facet; the filters are the caller's)."""

    return {"kind": "library", "facet": {"dimension": dimension, "value": value}, "label": label}


def history_drill(tab: str, label: str) -> Drill:
    return {"kind": "history", "tab": tab, "label": label}


def workspace_drill(workspace: str, label: str) -> Drill:
    return {"kind": "workspace", "workspace": workspace, "label": label}


def pipeline_drill(pipeline: str, label: str) -> Drill:
    return {"kind": "library_pipeline", "pipeline": pipeline, "label": label}


ALL_TRACKS_DRILL: Final[Drill] = {"kind": "library", "facet": None, "label": "Every track"}
# 0.8.61: the tracks with a known length (an average or a median length's own tracks).
TIMED_TRACKS_DRILL: Final[Drill] = library_drill("timed", "yes", "Tracks with a length")
# 0.8.61: what a figure counted (its unit), as a drill-down's ``level``: the Library then counts
# the same albums or artists among the tracks it lists.
_LEVELS: Final[dict[str, str]] = {"albums": "albums", "artists": "artists"}


def drill_level(unit: str) -> str:
    return _LEVELS.get(unit, "tracks")


def _leveled(row: MetricRow, unit: str) -> MetricRow:
    """``row`` whose Library drill-down names what the figure counted (``level``)."""

    drill = row.drill
    if drill is None or drill.get("kind") != "library" or "level" in drill:
        return row
    return replace(row, drill={**drill, "level": drill_level(row.unit or unit)})


# ---- labels -----------------------------------------------------------------------------------
BITRATE_LABELS: Final[dict[str, str]] = {
    "under_128": "Under 128 kbps",
    "128_to_191": "128 to 191 kbps",
    "192_to_255": "192 to 255 kbps",
    "256_to_319": "256 to 319 kbps",
    "320_to_499": "320 to 499 kbps",
    "500_and_over": "500 kbps or more",
    "unknown": "Unknown",
}
LENGTH_LABELS: Final[dict[str, str]] = {
    "under_1_min": "Under 1 min",
    "1_to_2_min": "1 to 2 min",
    "2_to_3_min": "2 to 3 min",
    "3_to_4_min": "3 to 4 min",
    "4_to_5_min": "4 to 5 min",
    "5_to_7_min": "5 to 7 min",
    "7_to_10_min": "7 to 10 min",
    "10_to_20_min": "10 to 20 min",
    "20_min_and_over": "20 min or more",
    "unknown": "Unknown",
}
IDENTIFICATION_LABELS: Final[dict[str, str]] = {
    "identified": "Identified",
    "ambiguous": "Ambiguous",
    "unresolved": "Unresolved",
    "failed": "Failed",
    "blocked": "Blocked",
    "querying": "Researching",
    "queued": "Queued",
    "not_started": "Not identified yet",
}
FINGERPRINT_LABELS: Final[dict[str, str]] = {
    "ready": "Fingerprinted",
    "not_started": "Not fingerprinted",
    "queued": "Queued",
    "running": "Fingerprinting",
    "blocked": "Blocked",
    "failed": "Failed",
    "too_short": "Too short",
}
INTEGRITY_LABELS: Final[dict[str, str]] = {
    "pass": "Passed",  # nosec B105 # an audio check verdict's label, not a password
    "attention": "Needs attention",
    "fail": "Failed",
    # 0.8.63: a saved verdict from an older audit version (domain/audit_currency).
    "outdated": "Checked by an older version",
    "not_checked": "Not checked",
}
CONFIDENCE_LABELS: Final[dict[str, str]] = {
    "certain": "Certain",
    "likely": "Likely",
    "review": "Needs review",
    "unmatched": "Unmatched",
    "none": "No research yet",
}
_PICTURE_NOT_READABLE: Final = "Picture not readable"
COVER_LABELS: Final[dict[str, str]] = {
    "embedded": "Embedded cover",
    "reviewed": "Cover chosen, not written yet",
    "none": "No cover",
    # 0.9.10: the file's tags could not be read either.
    "unreadable": _PICTURE_NOT_READABLE,
}
# 0.8.37 (part LE): the embedded cover's shorter side (``db/analytics_expressions``'s
# ``cover_size_key``); "no_cover" is not charted (the Covers chart counts those tracks).
COVER_SIZE_LABELS: Final[dict[str, str]] = {
    "under_300": "Under 300 px",
    "300_to_499": "300 to 499 px",
    "500_to_999": "500 to 999 px",
    "1000_to_1499": "1000 to 1499 px",
    "1500_and_over": "1500 px or more",
    "unreadable": _PICTURE_NOT_READABLE,
    "not_read": "Size not read yet",
}
COMPLETENESS_LABELS: Final[dict[str, str]] = {
    "complete": "Complete",
    "missing_tracks": "Missing tracks",
    "no_track_total": "No track count",
}
COMPILATION_LABELS: Final[dict[str, str]] = {
    "single_artist": "Single-artist albums",
    "various_artists": "Compilations (Various Artists)",
}
MISSING_LABELS: Final[dict[str, str]] = {
    "title": "Title",
    "artist": "Artist",
    "album": "Album",
    "album_artist": "Album artist",
    "year": "Year",
    "genre": "Genre",
    "track_number": "Track number",
    "cover": "Cover",
}
CHANNEL_LABELS: Final[dict[str, str]] = {
    "1": "Mono",
    "2": "Stereo",
    "more": "More than two",
    "unknown": "Unknown",
}
PROVIDER_LABELS: Final[dict[str, str]] = {
    "acoustid": "AcoustID",
    "musicbrainz": "MusicBrainz",
    "discogs": "Discogs",
    "coverartarchive": "Cover Art Archive",
    "cover_art_archive": "Cover Art Archive",
    "itunes": "iTunes",
    "deezer": "Deezer",
    "lastfm": "Last.fm",
    "playlist-copies": "Playlist copies",
}
_UNKNOWN_KEYS: Final = frozenset(
    {"unknown", "none", "no_track_total", "other", "unreadable", "not_read"}
)


def format_label(key: str) -> str:
    return "No extension" if key == "none" else key.upper()


def sample_rate_label(key: str) -> str:
    if key.isdigit():
        return f"{int(key) / 1000:g} kHz"
    return {"other": "Other", "unknown": "Unknown"}.get(key, key)


def decade_label(key: str) -> str:
    return "Unknown year" if key == "unknown" else f"{key}s"


def month_label(key: str) -> str:
    """``2026-11`` -> ``Nov 2026``."""

    try:
        year, month = key.split("-")
        return f"{_MONTHS[int(month) - 1]} {year}"
    except (ValueError, IndexError):
        return key


def day_label(key: str) -> str:
    """``2026-11-08`` -> ``8 Nov 2026``."""

    try:
        day = date.fromisoformat(key)
    except ValueError:
        return key
    return f"{day.day} {_MONTHS[day.month - 1]} {day.year}"


def provider_label(key: str) -> str:
    return PROVIDER_LABELS.get(key.casefold(), key)


def percent_text(value: float, total: float) -> str:
    """``59.5%`` (as the charts write a share), ``0%`` without a total."""

    rounded = round(value / total * 100, 1) if total else 0.0
    return f"{rounded:.0f}%" if rounded == int(rounded) else f"{rounded:.1f}%"


# ---- spellings -----------------------------------------------------------------------------------
# A genre is grouped by its text key (``db/folded_text``: letter case and the ways to write an
# accent aside), here and in SQL. Each group is labelled with its most common spelling.
def spelling_key(text: str) -> str:
    """What the genres group by, here and with ``text_key`` in SQL."""

    return folded_text(text)


def _uniform_case(text: str) -> bool:
    return text in {text.upper(), text.lower()}


def most_common_spelling(counts: Mapping[str, float]) -> str:
    """The spelling with the most tracks; on a tie a mixed-case one ("Rock") before one in
    capitals or lower case, then the first by name."""

    return min(counts, key=lambda spelling: (-counts[spelling], _uniform_case(spelling), spelling))


def spelling_groups(
    counts: Iterable[tuple[str, float]], key: Callable[[str], str] = spelling_key
) -> dict[str, dict[str, float]]:
    """``{key: {spelling: count}}``: the spellings grouped as ``text_key`` groups them."""

    groups: dict[str, dict[str, float]] = {}
    for spelling, count in counts:
        group = groups.setdefault(key(spelling), {})
        group[spelling] = group.get(spelling, 0.0) + count
    return groups


# ---- the catalogue -----------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class MetricSpec:
    metric: str
    title: str
    form: ChartForm
    unit: Unit
    source: Source
    description: str
    compute: Callable[[_Context, MetricSpec], MetricResult] = field(repr=False, compare=False)
    # The parts of the one read of the Library's tracks this figure uses (0.8.8).
    parts: tuple[str, ...] = field(default=(), repr=False, compare=False)

    @property
    def filtered(self) -> bool:
        return self.source == "library"

    def document(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "title": self.title,
            "form": self.form,
            "unit": self.unit,
            "source": self.source,
            "filtered": self.filtered,
            "description": self.description,
            "tabs": [tab.tab for tab in TABS if self.metric in tab.metrics],
        }


@dataclass(frozen=True, slots=True)
class AnalyticsTab:
    tab: str
    title: str
    metrics: tuple[str, ...]
    description: str
    group: str


# Figures users ask about that the stored data cannot answer (said in Analytics' Help, the
# user guide and analytics.catalog).
LEFT_OUT: Final[tuple[tuple[str, str], ...]] = (
    (
        "Codec inside a container",
        "The Library rows store the file format, not the codec, so formats are counted by file "
        "type: an M4A holding AAC and one holding ALAC are both M4A (and ALAC is not counted as "
        "lossless).",
    ),
    (
        "MusicBrainz ID coverage",
        "The Library rows do not keep the MusicBrainz IDs written to the tags; Health shows how "
        "many tracks are identified and how confidently instead.",
    ),
    (
        "Studio and live albums",
        "No stored fact says whether an album is a studio or a live recording; guessing from "
        "titles would mislabel albums.",
    ),
    (
        "Writes by field",
        "The journals record the values each write set, not which of them differed from the "
        "file's tags before it, so a count per field would count unchanged values.",
    ),
    (
        "Plex plays and ratings per track",
        "Plex keeps plays and ratings in its own database; Analytics reads only BeatNeat's "
        "database and makes no Plex request. Plex shows the ratings and plays carried from "
        "removed copies, which BeatNeat records.",
    ),
    (
        "Provider cache hit rate",
        "Cache hits are counted per run in memory and not stored; Providers shows the cached "
        "answers and the lookups instead.",
    ),
)


# ---- one read of the Library's tracks ------------------------------------------------------------
# 0.8.8: every Library figure of one read comes from ONE SQL statement. The filtered tracks are read
# once, with only the columns the requested figures need (``analytics_rows``, a CTE materialized
# when more than one branch reads it), and the figures' *parts* are branches of a UNION ALL over
# it, in one uniform row shape: ``part``, ``k``, ``label``, ``label2`` and ``_VALUES`` numbers.
#
# * The *cube* (``_CUBE_KEYS``): one GROUP BY over every small-domain key the read needs (format,
#   bit rate, length band, release year, states ...) with the tracks, bytes and playing time of
#   each combination; each figure's groups are its key's marginal sums, and the totals the sum of
#   all. SQLite groups by sorting, so one sort replaces one per figure.
# * The albums (``album_rows``: one row per album and genre) and the artists (``artist_rows``: one
#   row per artist, with the first year, tracks and name), shared by the album count, the albums'
#   main genres, the artist count, the artists' first decades and the top artists.
# * The rest: genres, folders, decades' albums and artists, completeness, compilations, missing
#   tags, duplicates, the median and the longest tracks.
#
# Before, each figure scanned the inventory on its own; production's rows carry about 3 KB of
# fingerprint text before the pipeline columns, so each scan read the whole table (0.5 to 0.8 s at
# 190,660 tracks) and a tab took 2 to 8 s. The grouping expressions are the drill-down's
# (``db/analytics_expressions``), computed over the same rows, so a bar's count and the tracks it
# opens still agree.
_VALUES: Final = 8
type _Row = tuple[Any, ...]  # (key, label, label2, value 0 .. value 7)
_EMPTY_ROW: Final[_Row] = (None,) * (3 + _VALUES)


def _number(row: _Row, index: int) -> float:
    value = row[3 + index]
    return float(value or 0)


# Keys of the cube (each a column of ``analytics_rows`` and a part of the same name), at most
# _CUBE_KEYS_PER_GROUPING per GROUP BY so the combinations stay few.
_CUBE_KEYS: Final[tuple[str, ...]] = (
    "format",
    "bitrate_band",
    "sample_rate",
    "channels",
    "length_band",
    "year_key",
    "identification",
    "fingerprint",
    "integrity",
    "confidence",
    "cover",
    "first_scanned_month",
    # 0.8.37 (part LE): one indexed lookup of the cover facts per track.
    "cover_size",
)
_CUBE_KEYS_PER_GROUPING: Final = 5
_ALBUM_PARTS: Final = frozenset({"album_count", "album_genre"})
_ARTIST_PARTS: Final = frozenset({"artist_count", "artist_debut", "top_artists", "decade_artists"})
# The columns each part reads from the inventory (``_Context.column`` names them).
_PART_COLUMNS: Final[dict[str, tuple[str, ...]]] = {
    **{key: (key, "size", "seconds") for key in _CUBE_KEYS},
    "totals": ("size", "seconds"),
    "track_count": ("id",),
    "album_count": ("album_key", "genre"),
    "album_genre": ("album_key", "genre"),
    "artist_count": ("artist_key",),
    "artist_debut": ("artist_key", "year"),
    "top_artists": ("artist_key", "artist"),
    "decade_albums": ("decade", "album_key"),
    "decade_artists": ("decade", "artist_key"),
    "compilation": ("compilation", "album_key"),
    "lengths": ("seconds", "id"),
    "longest": ("id", "title", "artist", "seconds"),
    "genre": ("genre_list", "id", "genre_several"),
    "completeness": ("album_key", "disc", "track_number", "track_total"),
    "missing": ("missing_tags",),
    "origin_verdict": ("origin_verdict",),
    "duplicates": ("fingerprint_id", "size"),
    "folders": ("folder", "path", "size"),
}


def _arm(
    part: str,
    *,
    key: Any = None,
    label: Any = None,
    label2: Any = None,
    values: Sequence[Any] = (),
) -> list[ColumnElement[Any]]:
    """One branch's columns in the uniform row shape (missing ones are NULL)."""

    def column(value: Any) -> ColumnElement[Any]:
        return null() if value is None else value

    padded = [*values, *([None] * (_VALUES - len(values)))]
    return [
        literal(part).label("part"),
        column(key).label("k"),
        column(label).label("label"),
        column(label2).label("label2"),
        *(column(value).label(f"v{index}") for index, value in enumerate(padded)),
    ]


def _cube_select(keys: Sequence[str], rows: CTE) -> Select[Any]:
    """One grouping of the cube: the tracks, bytes, playing time and timed tracks of each
    combination of ``keys`` (``k`` is the combination as a JSON array, ``label`` the key names)."""

    r = rows.c
    columns = [r[key] for key in keys]
    statement = select(
        *_arm(
            "cube",
            key=func.json_array(*columns) if columns else None,
            label=literal(",".join(keys)) if keys else None,
            values=(
                func.count(),
                func.coalesce(func.sum(r.size), 0),
                func.coalesce(func.sum(r.seconds), 0.0),
                func.count(r.seconds),
            ),
        )
    ).select_from(rows)
    return statement.group_by(*columns) if columns else statement


def _album_selects(parts: Iterable[str], albums: CTE) -> list[Select[Any]]:
    """The album count and the albums' main genres from one row per album and genre
    (``album_genre_rows_of``'s columns)."""

    wanted = sorted(set(parts) & _ALBUM_PARTS)
    if len(wanted) > 1:
        albums = albums.prefix_with("MATERIALIZED")
    selects: list[Select[Any]] = []
    for part in wanted:
        if part == "album_count":
            selects.append(
                select(*_arm(part, values=(func.count(distinct(albums.c.album_key)),))).select_from(
                    albums
                )
            )
        else:
            # Grouped as the genres are; labelled with the tracks' most common spelling later.
            ranked = album_main_genre_from(albums)
            selects.append(
                select(*_arm(part, key=func.min(ranked.c.genre), values=(func.count(),))).group_by(
                    text_key(ranked.c.genre)
                )
            )
    return selects


def _artist_columns(wanted: Iterable[str], tracks: Any, year: Any) -> list[Any]:
    """The per-artist aggregates the artist parts need (``tracks``, ``first_year``) from track
    counts and years. The top artists' names are their most common spellings, read on their own
    (``_per_artist_selects``)."""

    columns = [tracks.label("tracks")]
    if "artist_debut" in wanted:
        columns.append(func.min(year).label("first_year"))
    return columns


def _shared_groups(rows: CTE, artist_parts: Iterable[str]) -> tuple[CTE, CTE]:
    """The albums' and the artists' rows from ONE grouping of the tracks by album, genre as
    spelled and artist (a few rows per album), when a read wants both: one sort of the tracks,
    not two."""

    r = rows.c
    year = r.year if "artist_debut" in artist_parts else None
    tracks = (
        select(
            r.album_key.label("album_key"),
            r.genre.label("genre"),
            r.artist_key.label("artist_key"),
            *_artist_columns(artist_parts, func.count(), year),
        )
        .group_by(r.album_key, r.genre, r.artist_key)
        .cte("track_groups")
        .prefix_with("MATERIALIZED")
    )
    t = tracks.c
    albums = (
        select(
            t.album_key.label("album_key"),
            func.min(t.genre).label("genre"),
            func.sum(t.tracks).label("tracks"),
        )
        .where(t.album_key.is_not(None))
        .group_by(t.album_key, text_key(t.genre))
        .cte("album_rows")
    )
    first_year = t.first_year if "artist_debut" in artist_parts else None
    artists = (
        select(
            t.artist_key.label("artist_key"),
            *_artist_columns(artist_parts, func.sum(t.tracks), first_year),
        )
        .where(t.artist_key.is_not(None))
        .group_by(t.artist_key)
        .cte("artist_rows")
    )
    return albums, artists


def _artist_selects(
    parts: Iterable[str], rows: CTE, artists_of: CTE | None = None
) -> list[Select[Any]]:
    """The artist count, their first decades, the top artists and the artists of each decade
    from one grouping of the tracks by artist (and decade, when the decades are wanted), or from
    the per-artist rows ``artists_of`` (``_shared_groups``)."""

    r = rows.c
    wanted = sorted(set(parts) & _ARTIST_PARTS)
    by_decade = "decade_artists" in wanted
    per_artist = [part for part in wanted if part != "decade_artists"]
    if artists_of is not None:
        if len(per_artist) > 1:
            artists_of = artists_of.prefix_with("MATERIALIZED")
        return _per_artist_selects(per_artist, artists_of, rows)
    keys = [r.artist_key, r.decade] if by_decade else [r.artist_key]
    columns: list[ColumnElement[Any]] = [r.artist_key.label("artist_key")]
    if by_decade:
        columns.append(r.decade.label("decade"))
    columns.append(func.count().label("tracks"))
    if "artist_debut" in wanted:
        columns.append(func.min(r.year).label("first_year"))
    grouped = select(*columns).where(r.artist_key.is_not(None)).group_by(*keys).cte("artist_rows")
    if by_decade and per_artist:
        # One row per artist and decade; the artists' rows are their sums and minimums.
        grouped = grouped.prefix_with("MATERIALIZED")
        g = grouped.c
        merged = [g.artist_key.label("artist_key"), func.sum(g.tracks).label("tracks")]
        if "artist_debut" in wanted:
            merged.append(func.min(g.first_year).label("first_year"))
        artists = select(*merged).group_by(g.artist_key).cte("artist_totals")
    else:
        artists = grouped
    if len(per_artist) > 1:
        artists = artists.prefix_with("MATERIALIZED")
    selects: list[Select[Any]] = []
    if by_decade:
        # The artists with tracks from each decade (an artist counts in several).
        selects.append(
            select(*_arm("decade_artists", key=grouped.c.decade, values=(func.count(),))).group_by(
                grouped.c.decade
            )
        )
    return selects + _per_artist_selects(per_artist, artists, rows)


def _per_artist_selects(parts: Sequence[str], artists: CTE, rows: CTE) -> list[Select[Any]]:
    """The artist count, the first decades and the top artists from one row per artist; the top
    artists' spellings (``label2`` "spelling": their tracks per spelling) from the tracks."""

    a = artists.c
    selects: list[Select[Any]] = []
    for part in parts:
        if part == "artist_count":
            selects.append(select(*_arm(part, values=(func.count(),))).select_from(artists))
        elif part == "artist_debut":
            # The decade of each artist's earliest known year (artist_debut_of's rule: an artist
            # without a known year has no first decade).
            decade = a.first_year.op("/")(10).op("*")(10)
            selects.append(
                select(*_arm(part, key=decade, values=(func.count(),)))
                .where(a.first_year.is_not(None))
                .group_by(decade)
            )
        else:
            top = (
                select(a.artist_key, a.tracks)
                .order_by(a.tracks.desc(), a.artist_key)
                .limit(TOP_ARTISTS)
                .cte("top_artists")
            )
            selects.append(select(*_arm(part, key=top.c.artist_key, values=(top.c.tracks,))))
            r = rows.c
            selects.append(
                select(
                    *_arm(
                        part,
                        key=r.artist_key,
                        label=r.artist,
                        label2=literal("spelling"),
                        values=(func.count(),),
                    )
                )
                .where(r.artist_key.in_(select(top.c.artist_key)))
                .group_by(r.artist_key, r.artist)
            )
    return selects


def genre_track_counts(part: str, rows: Any, junk: Sequence[str]) -> list[Select[Any]]:
    """The genre counts over ``rows`` (columns ``id``, ``genre_list`` and ``genre_several``,
    ``analytics_expressions.genre_several``) in the parts' row shape, for ``fold_genre_counts``
    (``label`` names the kind of row), from ONE read of the tracks' genre entries:

    * ``one``: the tracks whose genres list holds no comma (one genre each), per spelling
      (``key`` NULL for an empty one) with their count;
    * ``several``: one row, whose ``key`` is a JSON list of the spellings of each track whose
      genres list holds a comma (every track with several genres, and harmlessly a one-genre
      track with a comma in its name), trimmed as above (null for an empty one).

    ``fold_genre_counts`` counts each track once per genre, and once in "No genre" when it has
    no real genre (0.8.61: before, a track with a real genre and an empty or junk entry counted
    under "No genre" too, and a genre written twice in one track counted twice). 0.8.36 part
    LM: a track counts under each of its genres.

    Speed: the one read groups every entry by spelling, as 0.8.60's did, and only the few comma
    tracks (about 4 % on production) are told apart, by track, in that same grouping; they come
    back folded into one row. Grouping every track per track cost about 0.6 s a read on
    production, another read of the tracks for the comma tracks about 0.1 s, a row per comma
    track's entry another 0.1 s to fetch, and testing the comma once per entry rather than once
    per track (``genre_several``) about 0.05 s."""

    r = rows.c
    each = func.json_each(r.genre_list).table_valued("value").alias("genre_each")
    tag = func.nullif(func.trim(each.c.value), "")
    track = case((r.genre_several == 1, r.id), else_=null())
    grouped = (
        select(track.label("track"), tag.label("tag"), func.count().label("tracks"))
        .select_from(rows.join(each, true()))
        .group_by(track, tag)
        .cte(f"{part}_genre_groups")
        .prefix_with("MATERIALIZED")
    )
    g = grouped.c
    one = select(*_arm(part, key=g.tag, label=literal("one"), values=(g.tracks,))).where(
        g.track.is_(None)
    )
    per_track = (
        select(func.json_group_array(g.tag).label("tags"))
        .where(g.track.is_not(None))
        .group_by(g.track)
        .subquery(f"{part}_several_tracks")
    )
    listed = (
        literal("[")
        .op("||")(func.coalesce(func.group_concat(per_track.c.tags, ","), ""))
        .op("||")(literal("]"))
    )
    several = select(*_arm(part, key=listed, label=literal("several"))).select_from(per_track)
    return [one, several]


def fold_genre_counts(
    rows: Iterable[_Row], junk: Sequence[str] = ()
) -> tuple[tuple[tuple[str, float], ...], float, float]:
    """``genre_track_counts``' rows as ``(genres, no genre, junk)``: each genre once, labelled
    with the spelling most of its tracks use, and the tracks with no genre (junk ones
    included). ``junk`` are the junk genres (one is no genre). Each spelling is folded once
    (the comma tracks repeat a few thousand spellings)."""

    junk_keys = {spelling_key(name) for name in junk}
    junk_names: set[str] = set()
    folded_of: dict[str, str] = {}
    net: dict[str, float] = {}
    label_counts: dict[str, float] = {}
    none = junk_tracks = 0.0

    def fold(name: str) -> str:
        found = folded_of.get(name)
        if found is None:
            found = folded_of[name] = spelling_key(name)
            # "<Unknown>" is Unknown, as the facet that opens "No genre" reads it.
            if found in junk_keys or without_brackets(found) in junk_keys:
                junk_names.add(found)
        return found

    for key, kind, _label2, *values in rows:
        if kind == "several":
            for spellings in json.loads(str(key)) if key else []:
                real: set[str] = set()
                named = False
                for entry in spellings:
                    if entry is None:
                        continue
                    named = True
                    name = str(entry)
                    folded = fold(name)
                    if folded not in junk_names:
                        real.add(folded)
                        label_counts[name] = label_counts.get(name, 0.0) + 1
                for folded in real:
                    net[folded] = net.get(folded, 0.0) + 1
                if not real:
                    none += 1
                    junk_tracks += 1 if named else 0
            continue
        value = float(values[0] or 0)
        if key is None:
            none += value
            continue
        name = str(key)
        folded = fold(name)
        if folded in junk_names:
            none += value
            junk_tracks += value
        else:
            net[folded] = net.get(folded, 0.0) + value
            label_counts[name] = label_counts.get(name, 0.0) + value
    grouped = spelling_groups(label_counts.items())
    found = tuple(
        (most_common_spelling(grouped[folded]), total)
        for folded, total in net.items()
        if total > 0 and folded in grouped
    )
    return found, none, junk_tracks


def _part_select(part: str, rows: CTE, junk: Sequence[str] = ()) -> Select[Any]:
    """The UNION ALL branch of one of the other parts over the filtered tracks ``rows``."""

    r = rows.c
    if part == "track_count":
        return select(*_arm(part, values=(func.count(),))).select_from(rows)
    if part == "origin_verdict":
        verdict = r.origin_verdict
        return (
            select(*_arm(part, key=verdict, values=(func.count(),)))
            .where(verdict.is_not(None))
            .group_by(verdict)
        )
    if part == "decade_albums":
        return select(
            *_arm(part, key=r.decade, values=(func.count(distinct(r.album_key)),))
        ).group_by(r.decade)
    if part == "compilation":
        return select(
            *_arm(part, key=r.compilation, values=(func.count(distinct(r.album_key)),))
        ).group_by(r.compilation)
    if part == "lengths":
        # Uncorrelated: each reads every timed row, not the branch's own.
        timed = (
            select(func.count())
            .select_from(rows)
            .where(r.seconds.is_not(None))
            .correlate(None)
            .scalar_subquery()
        )
        median = (
            select(r.seconds)
            .where(r.seconds.is_not(None))
            .order_by(r.seconds)
            .limit(1)
            .offset((timed - 1).self_group().op("/")(2))
            .correlate(None)
            .scalar_subquery()
        )

        def first_id(order: Any) -> Any:
            # 0.8.61: the longest and the shortest track themselves (their tiles open them).
            return (
                select(r.id)
                .where(r.seconds.is_not(None))
                .order_by(order, r.id)
                .limit(1)
                .correlate(None)
                .scalar_subquery()
            )

        return select(
            *_arm(
                part,
                values=(
                    func.max(r.seconds),
                    func.min(r.seconds),
                    func.avg(r.seconds),
                    func.count(r.seconds),
                    func.count(),
                    median,
                    first_id(r.seconds.desc()),
                    first_id(r.seconds),
                ),
            )
        ).select_from(rows)
    if part == "longest":
        longest = (
            select(r.id, r.title, r.artist, r.seconds)
            .where(r.seconds.is_not(None))
            .order_by(r.seconds.desc(), r.id)
            .limit(LONGEST_TRACKS)
            .subquery("longest")
        )
        return select(
            *_arm(
                part,
                key=longest.c.id,
                label=longest.c.title,
                label2=longest.c.artist,
                values=(longest.c.seconds,),
            )
        )
    if part == "completeness":
        complete = album_completeness_of(r.album_key, r.disc, r.track_number, r.track_total)
        return select(*_arm(part, key=complete.c.state, values=(func.count(),))).group_by(
            complete.c.state
        )
    if part == "missing":
        return select(
            *_arm(
                part,
                values=tuple(
                    func.coalesce(
                        func.sum(case((r.missing_tags.op("&")(1 << index) != 0, 1), else_=0)), 0
                    )
                    for index in range(len(MISSING_TAGS))
                ),
            )
        ).select_from(rows)
    if part == "duplicates":
        groups = (
            select(
                r.fingerprint_id,
                func.count().label("copies"),
                (func.sum(r.size) - func.max(r.size)).label("reclaimable"),
            )
            .where(r.fingerprint_id.is_not(None))
            .group_by(r.fingerprint_id)
            .having(func.count() > 1)
            .subquery("duplicate_groups")
        )
        # The groups first (a few thousand), then their fingerprints' algorithm: joining every
        # track's fingerprint row first read one page per track.
        counted = (
            select(groups.c.copies, groups.c.reclaimable)
            .select_from(groups)
            .join(FingerprintModel, FingerprintModel.id == groups.c.fingerprint_id)
            .where(FingerprintModel.algorithm.not_in(("unavailable", "manual")))
            .subquery("counted_groups")
        )
        return select(
            *_arm(
                part,
                values=(
                    func.count(),
                    func.coalesce(func.sum(counted.c.copies - 1), 0),
                    func.coalesce(func.sum(counted.c.reclaimable), 0),
                ),
            )
        ).select_from(counted)
    if part == "folders":
        spelling = folder_spelling(r.folder, r.path)
        return select(
            *_arm(
                part,
                key=r.folder,
                label=spelling,
                values=(func.coalesce(func.sum(r.size), 0), func.count()),
            )
        ).group_by(r.folder, spelling)
    raise ValueError(f"Unknown Analytics part: {part!r}")


def folder_spelling(folder: Any, path: Any) -> ColumnElement[Any]:
    """The folder's own spelling in a track's stored path: the path's first ``length(folder)``
    characters (the normalized path keeps the stored path's length; a loose file's key is longer
    than its path, so it keeps the whole path)."""

    return cast(ColumnElement[Any], func.substr(path, 1, func.length(folder)))


def _folder_groups(rows: Iterable[_Row]) -> list[tuple[str, str, float, float]]:
    """``(key, most common spelling, bytes, tracks)`` per folder from its rows per spelling."""

    spellings: dict[str, dict[str, float]] = {}
    sizes: dict[str, list[float]] = {}
    for key, spelling, _label2, size, count, *_rest in rows:
        key_text = str(key)
        found = spellings.setdefault(key_text, {})
        found[str(spelling)] = found.get(str(spelling), 0.0) + float(count or 0)
        totals = sizes.setdefault(key_text, [0.0, 0.0])
        totals[0] += float(size or 0)
        totals[1] += float(count or 0)
    return [
        (key, most_common_spelling(found), sizes[key][0], sizes[key][1])
        for key, found in spellings.items()
    ]


class SharedReads:
    """0.8.61: what Analytics reads of the same library share until the next write: the genre
    split of the whole Library (``genre_track_counts``' rows over every track, no filter), which
    the Overview, Genres and filter-menu reads all need. The desktop's Analytics keeps one and
    clears it with its own figures (``AnalyticsWorkspace.mark_stale``: a write completed, or the
    junk genres changed); a key of the Library's roots and the junk genres guards the rest.
    The reads run one at a time off the GUI thread; a lock keeps them safe anyway."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._genre: dict[tuple[object, ...], list[_Row]] = {}

    def genre_rows(self, key: tuple[object, ...]) -> list[_Row] | None:
        with self._lock:
            found = self._genre.get(key)
            return None if found is None else list(found)

    def keep_genre_rows(self, key: tuple[object, ...], rows: Sequence[_Row]) -> None:
        with self._lock:
            self._genre = {key: list(rows)}

    def clear(self) -> None:
        with self._lock:
            self._genre = {}


def _genre_share_key(base: InventoryFilter, junk: Sequence[str]) -> tuple[object, ...]:
    """What the whole Library's genre split depends on: its roots, files and availability,
    and the junk genres."""

    roots = tuple((str(root.path), root.recursive) for root in base.scope_roots)
    files = tuple(str(path) for path in base.scope_files)
    return (roots, files, base.scope_required, base.include_unavailable, tuple(junk))


class _Context:
    """One Analytics read: the session, the Library's scope and the filters, and the figure
    parts it needs (read together on first use, ``part``)."""

    def __init__(
        self,
        session: Session,
        filters: AnalyticsFilters,
        now: datetime,
        parts: Iterable[str] = (),
        factory: sessionmaker[Session] | None = None,
        shared: SharedReads | None = None,
        metric_ids: Sequence[str] = (),
    ) -> None:
        self.session = session
        self.metric_ids = metric_ids
        # 0.8.36 (part RB): read connections of their own for a long scan cut in spans
        # (``_spans_read``); None reads everything on ``session``.
        self.factory = factory
        self.filters = filters
        self.now = now
        self.base: InventoryFilter = library_filter(session)
        # The genres counted as no genre (the junk_genres setting).
        self.junk: tuple[str, ...] = junk_genres_in(session)
        self.where: list[ColumnElement[bool]] = [
            *scope_expressions(self.base, InventoryRecordModel),
            *filters_expressions(InventoryRecordModel, filters, self.junk),
        ]
        self.roots: list[tuple[str, str]] = _root_keys(self.base)
        self.statements = 0
        self._tables: dict[str, bool] = {}
        self._cache: dict[str, Any] = {}
        self._wanted: set[str] = set(parts)
        self._parts: dict[str, list[_Row]] = {}
        # 0.8.61: the whole Library's genre split, shared with the other reads (no filter).
        self.shared = shared if not filters.active else None
        self.genre_key = _genre_share_key(self.base, self.junk)
        if self.shared is not None and "genre" in self._wanted:
            kept = self.shared.genre_rows(self.genre_key)
            if kept is not None:
                self._parts["genre"] = kept

    def table_exists(self, name: str) -> bool:
        if name not in self._tables:
            self._tables[name] = (
                self.session.execute(
                    text("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = :name"),
                    {"name": name},
                ).first()
                is not None
            )
        return self._tables[name]

    def cached(self, key: str, compute: Callable[[], Any]) -> Any:
        if key not in self._cache:
            self._cache[key] = compute()
        return self._cache[key]

    # -- the Library's tracks ------------------------------------------------------------------
    def column(self, name: str) -> ColumnElement[Any]:
        """One column of ``analytics_rows`` over the inventory."""

        c = InventoryRecordModel
        simple: dict[str, Callable[[], Any]] = {
            "size": lambda: c.size_bytes,
            "seconds": lambda: case((c.duration_seconds > 0, c.duration_seconds), else_=None),
            "album_key": lambda: album_key(c),
            "artist_key": lambda: artist_key(c),
            "genre": lambda: genre_of(c, self.junk),
            "genre_tag": lambda: nonempty(c.genre),
            # 0.8.36 part LM: every genre of the track (a JSON array).
            "genre_list": lambda: genre_list(c),
            # 0.8.61: whether the track's genres list holds a comma (genre_track_counts).
            "genre_several": lambda: genre_several(c),
            "year": lambda: known_year(c),
            "year_key": lambda: KEY_EXPRESSIONS["year"](c),
            "artist": lambda: nonempty(c.artist),
            "title": lambda: func.coalesce(nonempty(c.title), c.filename),
            "id": lambda: c.id,
            "disc": lambda: disc_key(c),
            "track_number": lambda: c.track_number,
            "track_total": lambda: c.track_total,
            "missing_tags": lambda: missing_tags(c, self.junk),
            "fingerprint_id": lambda: c.current_fingerprint_id,
            "folder": lambda: top_folder(c, self.roots),
            "path": lambda: c.path,
        }
        if name in simple:
            return cast(ColumnElement[Any], simple[name]())
        return KEY_EXPRESSIONS[name](c)

    def part(self, name: str) -> list[_Row]:
        """The rows of one figure part (every wanted part is read in the same statement)."""

        if name not in self._parts:
            missing = sorted((self._wanted | {name}) - set(self._parts))
            self._parts.update(_read_parts(self, missing))
            if self.shared is not None and "genre" in missing:
                self.shared.keep_genre_rows(self.genre_key, self._parts["genre"])
        return self._parts[name]

    def first(self, name: str) -> _Row:
        rows = self.part(name)
        return rows[0] if rows else _EMPTY_ROW

    def totals(self) -> dict[str, float]:
        """The filtered tracks' count, bytes, playing time and timed tracks."""

        row = self.first("totals")
        return {
            name: _number(row, index)
            for index, name in enumerate(("tracks", "bytes", "seconds", "timed"))
        }

    def albums(self) -> float:
        return _number(self.first("album_count"), 0)

    def artists(self) -> float:
        return _number(self.first("artist_count"), 0)


def _root_keys(base: InventoryFilter) -> list[tuple[str, str]]:
    """The Library's roots as ``(normalized key, label)`` without a trailing separator, longest
    key first (a track under nested roots belongs to the innermost; the drill-downs' own rule,
    ``root_keys``)."""

    return root_keys(base.scope_roots)


def _rows_cte(ctx: _Context, columns: Iterable[str], *, materialized: bool) -> CTE:
    names = set(columns)
    selected = [
        ctx.column(name).label(name) for name in sorted(names - {"cover_size", "origin_verdict"})
    ]
    inventory = InventoryRecordModel
    source: FromClause = inventory.__table__
    if "cover_size" in names:
        facts, current, key = cover_size_facts(inventory)
        fallback = case((inventory.artwork_count > 0, "not_read"), else_="no_cover")
        band = case((facts.c.inventory_record_id.is_not(None), key), else_=fallback)
        selected.append(band.label("cover_size"))
        source = source.outerjoin(facts, current)
    if "origin_verdict" in names:
        from beatneat.db.lossy_origin_repository import origin_verdict_facts

        cache, is_current, verdict = origin_verdict_facts()
        selected.append(verdict.label("origin_verdict"))
        source = source.outerjoin(cache, is_current)
    rows = select(*selected).select_from(source).where(*ctx.where).cte("analytics_rows")
    return rows.prefix_with("MATERIALIZED") if materialized else rows


def _read_parts(ctx: _Context, parts: Sequence[str]) -> dict[str, list[_Row]]:
    """Read ``parts`` in one statement: one scan of the filtered tracks, one branch per part
    (the cube's keys, the album parts and the artist parts each share one branch or CTE)."""

    unknown = [part for part in parts if part not in _PART_COLUMNS]
    if unknown:
        raise ValueError("Unknown Analytics part: " + ", ".join(unknown))
    wanted = set(parts)
    found: dict[str, list[_Row]] = {part: [] for part in wanted}
    if "origin_verdict" in wanted:
        from beatneat.db.lossy_origin_repository import origin_verdict_facts

        cache, _, _ = origin_verdict_facts()
        if not ctx.table_exists(cache.name) or not ctx.session.scalar(
            select(literal(1)).select_from(cache).limit(1)
        ):
            wanted.remove("origin_verdict")
    if not wanted:
        return found
    cube_keys = [key for key in _CUBE_KEYS if key in wanted]
    groupings = [
        cube_keys[index : index + _CUBE_KEYS_PER_GROUPING]
        for index in range(0, len(cube_keys), _CUBE_KEYS_PER_GROUPING)
    ]
    if not groupings and "totals" in wanted:
        groupings = [[]]
    others = sorted(wanted - set(_CUBE_KEYS) - {"totals"} - _ALBUM_PARTS - _ARTIST_PARTS)
    album_parts, artist_parts = wanted & _ALBUM_PARTS, wanted & _ARTIST_PARTS
    shared = bool(album_parts) and bool(artist_parts) and "decade_artists" not in artist_parts
    readers = len(groupings) + len(others)
    readers += 1 if shared else bool(album_parts) + bool(artist_parts)
    columns = [column for part in wanted for column in _PART_COLUMNS[part]]
    rows = _rows_cte(ctx, columns, materialized=readers > 1 or bool({"lengths", "genre"} & wanted))
    branches = [_cube_select(keys, rows) for keys in groupings]
    if shared:
        albums, artists = _shared_groups(rows, artist_parts)
        branches += _album_selects(album_parts, albums)
        branches += _artist_selects(artist_parts, rows, artists)
    else:
        if album_parts:
            albums = album_genre_rows_of(rows.c.album_key, rows.c.genre).cte("album_rows")
            branches += _album_selects(album_parts, albums)
        if artist_parts:
            branches += _artist_selects(artist_parts, rows)
    for part in others:
        # 0.8.61: the genre count is several branches (genre_track_counts).
        if part == "genre":
            branches += genre_track_counts(part, rows, ctx.junk)
        else:
            branches.append(_part_select(part, rows, ctx.junk))
    statement = branches[0] if len(branches) == 1 else union_all(*branches)
    cube: list[_Row] = []
    ctx.statements += 1
    for row in ctx.session.execute(statement):
        if row[0] == "cube":
            cube.append(tuple(row[1:]))
        else:
            found[str(row[0])].append(tuple(row[1:]))
    found.update(_cube_parts(cube, wanted))
    return found


def _cube_parts(cube: Sequence[_Row], wanted: set[str]) -> dict[str, list[_Row]]:
    """Each cube key's groups (its marginal sums: tracks, bytes) and the totals."""

    sums: dict[str, dict[str, list[float]]] = {}
    totals = [0.0, 0.0, 0.0, 0.0]
    # Every grouping covers every track once: the totals are one grouping's sums.
    first = cube[0][1] if cube else None
    for key, names, _label2, tracks, size, seconds, timed, *_rest in cube:
        if names == first:
            for index, value in enumerate((tracks, size, seconds, timed)):
                totals[index] += float(value or 0)
        if not names:
            continue
        for name, value in zip(str(names).split(","), json.loads(str(key)), strict=True):
            group = sums.setdefault(name, {}).setdefault(str(value), [0.0, 0.0])
            group[0] += float(tracks or 0)
            group[1] += float(size or 0)
    parts: dict[str, list[_Row]] = {
        name: [
            (key, None, None, tracks, size) for key, (tracks, size) in sums.get(name, {}).items()
        ]
        for name in wanted & set(_CUBE_KEYS)
    }
    if "totals" in wanted or parts:
        parts["totals"] = [(None, None, None, *totals)]
    return parts


def _single(
    ctx: _Context,
    spec: MetricSpec,
    rows: Sequence[MetricRow],
    *,
    total: float | None = None,
    note: str = "",
    subtitle: str = "",
    drill_label: str = "See tracks",
    series_label: str = "",
    drill: Drill | None = None,
) -> MetricResult:
    card = drill if drill is not None else (ALL_TRACKS_DRILL if spec.filtered else None)
    if card is not None and card.get("kind") == "library" and "level" not in card:
        card = {**card, "level": drill_level(spec.unit)}
    return MetricResult(
        metric=spec.metric,
        title=spec.title,
        form=spec.form,
        unit=spec.unit,
        source=spec.source,
        filtered=spec.filtered,
        series=(MetricSeries("value", series_label or spec.unit.capitalize()),),
        rows=tuple(_leveled(row, spec.unit) for row in rows),
        total=total,
        note=note,
        subtitle=subtitle,
        drill_label=drill_label,
        drill=card,
    )


def _ranked(
    groups: Iterable[tuple[str, float]],
    *,
    dimension: str,
    label: Callable[[str], str],
    order: Sequence[str] | None = None,
    keep_zero: bool = False,
) -> list[MetricRow]:
    """Rows for keyed groups: in ``order`` (ordered bands) or largest first, unknown last."""

    values = dict(groups)
    keys = (
        [key for key in order if keep_zero or values.get(key)]
        if order is not None
        else sorted(values, key=lambda key: (key in _UNKNOWN_KEYS, -values[key], key))
    )
    if order is not None:
        keys += sorted(key for key in values if key not in order and values[key])
    return [
        MetricRow(
            key,
            label(key),
            (values.get(key, 0.0),),
            drill=library_drill(dimension, key, label(key)),
            other=key in _UNKNOWN_KEYS,
        )
        for key in keys
    ]


def _groups(ctx: _Context, dimension: str, measure: str = "tracks") -> list[tuple[str, float]]:
    """``(key, value)`` per group of the filtered tracks (``measure``: tracks or bytes; a
    decade's albums or artists)."""

    if dimension == "lossless":
        # A format is lossless or not, so the formats' counts add up to the drill-down's.
        counts = {"lossless": 0.0, "lossy": 0.0}
        for row in ctx.part("format"):
            counts["lossless" if str(row[0]) in LOSSLESS_FORMATS else "lossy"] += _number(row, 0)
        return [(key, value) for key, value in counts.items() if value]
    if dimension == "decade" and measure in {"albums", "artists"}:
        return [(str(row[0]), _number(row, 0)) for row in ctx.part(f"decade_{measure}")]
    if dimension == "decade":
        # A known year's decade is its year rounded down to ten (decade_key's rule).
        decades: dict[str, float] = {}
        for row in ctx.part("year_key"):
            year = str(row[0])
            decade = year if year == "unknown" else str(int(year) // 10 * 10)
            decades[decade] = decades.get(decade, 0.0) + _number(row, 0)
        return list(decades.items())
    part = "year_key" if dimension == "year" else dimension
    index = 1 if measure == "bytes" else 0
    return [(str(row[0]), _number(row, index)) for row in ctx.part(part)]


def _keyed(
    dimension: str,
    label: Callable[[str], str],
    *,
    order: Sequence[str] | None = None,
    measure: str = "tracks",
    subtitle: str = "",
) -> Callable[[_Context, MetricSpec], MetricResult]:
    def compute(ctx: _Context, spec: MetricSpec) -> MetricResult:
        rows = _ranked(
            _groups(ctx, dimension, measure), dimension=dimension, label=label, order=order
        )
        total = ctx.totals()["bytes" if measure == "bytes" else "tracks"]
        return _single(ctx, spec, rows, total=total, subtitle=subtitle)

    return compute


# ---- library metrics ----------------------------------------------------------------------------
def _kpis(ctx: _Context, spec: MetricSpec) -> MetricResult:
    totals = ctx.totals()
    average = totals["seconds"] / totals["timed"] if totals["timed"] else None
    rows = (
        MetricRow("tracks", "Tracks", (totals["tracks"],), ALL_TRACKS_DRILL, unit="tracks"),
        MetricRow("albums", "Albums", (ctx.albums(),), ALL_TRACKS_DRILL, unit="albums"),
        MetricRow("artists", "Artists", (ctx.artists(),), ALL_TRACKS_DRILL, unit="artists"),
        MetricRow("size", "Size", (totals["bytes"],), ALL_TRACKS_DRILL, unit="bytes"),
        MetricRow(
            "playing_time", "Playing time", (totals["seconds"],), ALL_TRACKS_DRILL, unit="seconds"
        ),
        MetricRow(
            "average_length", "Average length", (average,), TIMED_TRACKS_DRILL, unit="seconds"
        ),
    )
    return _single(ctx, spec, rows)


def _length_kpis(ctx: _Context, spec: MetricSpec) -> MetricResult:
    row = ctx.first("lengths")
    longest, shortest, average, timed, count, median, longest_id, shortest_id = row[3:11]

    def track_drill(record_id: Any, label: str) -> Drill | None:
        # 0.8.61: the track itself (before: "20 min or more" and "Under 1 min", which held no
        # track at all when the longest was shorter than 20 minutes or the shortest longer
        # than one).
        return None if record_id is None else library_drill("track", str(int(record_id)), label)

    untimed = float(int(count or 0) - int(timed or 0))
    rows = (
        MetricRow(
            "longest",
            "Longest",
            (None if longest is None else float(longest),),
            track_drill(longest_id, "The longest track"),
            unit="seconds",
        ),
        MetricRow(
            "shortest",
            "Shortest",
            (None if shortest is None else float(shortest),),
            track_drill(shortest_id, "The shortest track"),
            unit="seconds",
        ),
        # 0.8.61: the tracks an average or a median covers (before: every track, those without
        # a length too).
        MetricRow(
            "average",
            "Average",
            (None if average is None else float(average),),
            TIMED_TRACKS_DRILL,
            unit="seconds",
        ),
        MetricRow(
            "median",
            "Median",
            (None if median is None else float(median),),
            TIMED_TRACKS_DRILL,
            unit="seconds",
        ),
        MetricRow(
            "unknown",
            "Without a length",
            (untimed,),
            library_drill("length_band", "unknown", "Unknown length"),
            unit="tracks",
        ),
    )
    return _single(ctx, spec, rows)


def _longest_tracks(ctx: _Context, spec: MetricSpec) -> MetricResult:
    found = sorted(ctx.part("longest"), key=lambda row: (-_number(row, 0), int(row[0])))
    rows = []
    for record_id, name, artist, seconds, *_rest in found:
        label = f"{name} — {artist}" if artist else str(name)
        rows.append(
            MetricRow(
                str(record_id),
                label,
                (float(seconds),),
                drill=library_drill("track", str(record_id), label),
            )
        )
    return _single(ctx, spec, rows, series_label="Length")


def _genre_rows(
    groups: Sequence[tuple[str | None, float]],
    *,
    dimension: str,
    top: int,
    none_detail: str = "",
) -> list[MetricRow]:
    named = [(str(genre), value) for genre, value in groups if genre is not None]
    none = sum(value for genre, value in groups if genre is None)
    named.sort(key=lambda item: (-item[1], item[0].casefold()))
    rows = [
        MetricRow(genre, genre, (value,), drill=library_drill(dimension, genre, genre))
        for genre, value in named[:top]
    ]
    rest = sum(value for _genre, value in named[top:])
    if rest:
        rows.append(
            MetricRow(
                "__other__",
                f"Other genres ({len(named) - top:,})",
                (rest,),
                drill=None,
                other=True,
                detail="Open the table for every genre.",
            )
        )
    if none:
        rows.append(
            MetricRow(
                "",
                NO_GENRE_LABEL,
                (none,),
                drill=library_drill(dimension, "", NO_GENRE_LABEL),
                other=True,
                detail=none_detail,
            )
        )
    return rows


@dataclass(frozen=True, slots=True)
class _GenreCounts:
    """The tracks per genre (spellings folded, labelled with the most common one), the tracks
    with no genre (junk ones included) and those with a junk genre."""

    named: tuple[tuple[str, float], ...]
    none: float
    junk: float

    def groups(self) -> list[tuple[str | None, float]]:
        groups: list[tuple[str | None, float]] = list(self.named)
        return [*groups, (None, self.none)] if self.none else groups

    def labels(self) -> dict[str, str]:
        """``{spelling key: label}``: how every figure of the read spells each genre."""

        return {spelling_key(label): label for label, _value in self.named}


def _genre_counts(ctx: _Context) -> _GenreCounts:
    def compute() -> _GenreCounts:
        # 0.8.61: each track once per genre and once in "No genre" (genre_track_counts).
        named, none, junk = fold_genre_counts(ctx.part("genre"), ctx.junk)
        return _GenreCounts(named, none, junk)

    return cast(_GenreCounts, ctx.cached("genre_counts", compute))


def _junk_names(ctx: _Context) -> str:
    """The junk genres in quotation marks: ``"BadMusic"``."""

    left, right = "“", "”"
    return ", ".join(f"{left}{name}{right}" for name in ctx.junk)


def _junk_detail(ctx: _Context, junk: float) -> str:
    """The "No genre" bar's note: how many of its tracks have a junk genre."""

    if not junk or not ctx.junk:
        return ""
    kind = "a junk genre" if len(ctx.junk) == 1 else "junk genres"
    return f"Includes {int(junk):,} tracks tagged {_junk_names(ctx)}, {kind} counted as no genre."


def _album_genre_groups(ctx: _Context) -> list[tuple[str | None, float]]:
    """The albums per main genre, each labelled as the tracks spell it."""

    labels = _genre_counts(ctx).labels()
    groups: list[tuple[str | None, float]] = []
    for row in ctx.part("album_genre"):
        name = None if row[0] is None else str(row[0])
        if name is not None:
            name = labels.get(spelling_key(name), name)
        groups.append((name, _number(row, 0)))
    return groups


def _tracks_by_genre(ctx: _Context, spec: MetricSpec) -> MetricResult:
    counts = _genre_counts(ctx)
    return _single(
        ctx,
        spec,
        _genre_rows(
            counts.groups(),
            dimension="genre",
            top=TOP_GENRES,
            none_detail=_junk_detail(ctx, counts.junk),
        ),
        total=ctx.totals()["tracks"],
    )


def _albums_by_genre(ctx: _Context, spec: MetricSpec) -> MetricResult:
    groups = _album_genre_groups(ctx)
    total = sum(value for _name, value in groups)
    return _single(
        ctx,
        spec,
        _genre_rows(
            groups,
            dimension="album_genre",
            top=TOP_GENRES,
            none_detail="Albums whose tracks have no genre, or only a junk one."
            if ctx.junk
            else "",
        ),
        total=total,
        subtitle="Each album counts once, under its most common genre.",
        drill_label="See the albums' tracks",
    )


def _genre_kpis(ctx: _Context, spec: MetricSpec) -> MetricResult:
    counts = _genre_counts(ctx)
    albums = _album_genre_groups(ctx)
    tracks = ctx.totals()["tracks"]
    album_total = sum(value for _name, value in albums)
    albums_without = sum(value for name, value in albums if name is None)
    tracks_detail = f"{percent_text(counts.none, tracks)} of tracks"
    if counts.junk:
        tracks_detail += (
            f" · {int(counts.junk):,} with the junk genre{'s' if len(ctx.junk) > 1 else ''} "
            + _junk_names(ctx)
        )
    rows = (
        MetricRow(
            "genres",
            "Genres",
            (float(len(counts.named)),),
            ALL_TRACKS_DRILL,
            unit="genres",
            detail="Spellings that differ only in capitals count once.",
        ),
        MetricRow(
            "tracks_without",
            "Tracks with no genre",
            (counts.none,),
            library_drill("genre", "", NO_GENRE_LABEL),
            unit="tracks",
            detail=tracks_detail,
        ),
        MetricRow(
            "albums_without",
            "Albums with no genre",
            (albums_without,),
            library_drill("album_genre", "", NO_GENRE_LABEL),
            unit="albums",
            detail=f"{percent_text(albums_without, album_total)} of albums",
        ),
    )
    return _single(ctx, spec, rows)


def _decade_rows(groups: Sequence[tuple[str, float]], dimension: str) -> list[MetricRow]:
    values = dict(groups)
    known = sorted((key for key in values if key != "unknown"), key=int)
    rows = [
        MetricRow(
            key,
            decade_label(key),
            (values[key],),
            drill=library_drill(dimension, key, decade_label(key)),
        )
        for key in known
    ]
    if values.get("unknown"):
        rows.append(
            MetricRow(
                "unknown",
                "Unknown year",
                (values["unknown"],),
                drill=library_drill(dimension, "unknown", "Unknown year"),
                other=True,
            )
        )
    return rows


def _tracks_by_decade(ctx: _Context, spec: MetricSpec) -> MetricResult:
    groups = _groups(ctx, "decade")
    return _single(ctx, spec, _decade_rows(groups, "decade"), total=ctx.totals()["tracks"])


def _albums_by_decade(ctx: _Context, spec: MetricSpec) -> MetricResult:
    rows = _decade_rows(_groups(ctx, "decade", "albums"), "decade")
    return _single(
        ctx,
        spec,
        rows,
        subtitle="An album with tracks from several decades counts in each.",
        drill_label="See the tracks",
    )


def _artists_by_decade(ctx: _Context, spec: MetricSpec) -> MetricResult:
    groups = _groups(ctx, "decade", "artists")
    rows = [row for row in _decade_rows(groups, "decade") if row.key != "unknown"]
    return _single(
        ctx,
        spec,
        rows,
        total=ctx.artists(),
        subtitle="Share of artists with tracks from each decade; an artist can count in several.",
    )


def _artists_by_debut(ctx: _Context, spec: MetricSpec) -> MetricResult:
    groups = sorted(
        (str(int(row[0])), _number(row, 0))
        for row in ctx.part("artist_debut")
        if row[0] is not None
    )
    total = sum(value for _key, value in groups)
    return _single(
        ctx,
        spec,
        _decade_rows(groups, "artist_debut_decade"),
        total=total,
        subtitle="Each artist counts once, in the decade of their earliest track.",
        drill_label="See their tracks",
    )


def _tracks_by_year(ctx: _Context, spec: MetricSpec) -> MetricResult:
    groups = dict(_groups(ctx, "year"))
    unknown = groups.pop("unknown", 0.0)
    years = sorted(int(key) for key in groups)
    rows: list[MetricRow] = []
    if years:
        for year in range(years[0], years[-1] + 1):
            key = str(year)
            rows.append(
                MetricRow(key, key, (groups.get(key, 0.0),), drill=library_drill("year", key, key))
            )
    note = f"{int(unknown):,} tracks have no year." if unknown else ""
    return _single(ctx, spec, rows, note=note, drill_label="See tracks")


def _top_artists(ctx: _Context, spec: MetricSpec) -> MetricResult:
    parts = ctx.part("top_artists")
    found = sorted(
        (row for row in parts if row[2] is None), key=lambda row: (-_number(row, 0), str(row[0]))
    )
    spellings: dict[str, dict[str, float]] = {}
    for row in parts:
        if row[2] is not None and row[1] is not None:
            names = spellings.setdefault(str(row[0]), {})
            names[str(row[1])] = names.get(str(row[1]), 0.0) + _number(row, 0)
    rows = []
    for row in found:
        key = str(row[0])
        name = most_common_spelling(spellings[key]) if spellings.get(key) else key
        rows.append(
            MetricRow(key, name, (_number(row, 0),), drill=library_drill("artist", key, name))
        )
    return _single(ctx, spec, rows, total=ctx.totals()["tracks"], drill_label="See tracks")


def _album_completeness(ctx: _Context, spec: MetricSpec) -> MetricResult:
    groups = [(str(row[0]), _number(row, 0)) for row in ctx.part("completeness")]
    rows = _ranked(
        groups,
        dimension="album_completeness",
        label=lambda key: COMPLETENESS_LABELS.get(key, key),
        order=("complete", "missing_tracks", "no_track_total"),
    )
    return _single(
        ctx,
        spec,
        rows,
        total=sum(value for _key, value in groups),
        subtitle="Complete: every track number up to the track count, on each disc present.",
        drill_label="See the albums' tracks",
    )


def _compilations(ctx: _Context, spec: MetricSpec) -> MetricResult:
    groups = [item for item in _groups(ctx, "compilation") if item[0] != "no_album"]
    rows = _ranked(
        groups,
        dimension="compilation",
        label=lambda key: COMPILATION_LABELS.get(key, key),
        order=("single_artist", "various_artists"),
    )
    return _single(
        ctx,
        spec,
        rows,
        total=sum(value for _key, value in groups),
        drill_label="See the albums' tracks",
    )


def _missing_fields(ctx: _Context, spec: MetricSpec) -> MetricResult:
    row = ctx.first("missing")
    counts = {name: _number(row, index) for index, name in enumerate(MISSING_TAGS)}
    counts["cover"] = dict(_groups(ctx, "cover")).get("none", 0.0)
    rows = [
        MetricRow(
            name,
            MISSING_LABELS[name],
            (counts.get(name, 0.0),),
            drill=library_drill(
                "missing",
                name,
                NO_GENRE_LABEL if name == "genre" else f"Without {MISSING_LABELS[name].lower()}",
            ),
            detail=f"A junk genre ({_junk_names(ctx)}) counts as no genre, as on the Genres tab."
            if name == "genre" and ctx.junk
            else "",
        )
        for name in MISSING_FIELDS
    ]
    rows.sort(key=lambda item: -(item.values[0] or 0))
    return _single(
        ctx,
        spec,
        rows,
        total=ctx.totals()["tracks"],
        subtitle="Share of tracks without each tag, or without any cover.",
    )


def _cover_sizes(ctx: _Context, spec: MetricSpec) -> MetricResult:
    """0.8.37 (part LE): the tracks with an embedded cover by its shorter side, from the stored
    cover facts (width and height since 0.8.14), and how many of them have their size read."""

    groups = dict(_groups(ctx, "cover_size"))
    without_cover = groups.pop("no_cover", 0)
    rows = _ranked(
        groups.items(),
        dimension="cover_size",
        label=lambda key: COVER_SIZE_LABELS.get(key, key),
        order=_order(COVER_SIZE_LABELS),
    )
    total = sum(groups.values())
    unread = groups.get("not_read", 0.0)
    measured = total - unread - groups.get("unreadable", 0.0)
    subtitle = (
        f"Sizes read for {measured:,.0f} of {total:,.0f} tracks with a cover "
        f"({percent_text(measured, total)})"
        if total
        else ""
    )
    note = (
        "Read cover facts (Tools) reads the sizes not read yet; a scan reads them for MP3 files."
        if unread
        else ""
    )
    if without_cover and not total:
        note = "None of the tracks in this view has an embedded cover."
    # No total: a figure's total is the filtered tracks; this one counts only those with a cover.
    return _single(ctx, spec, rows, subtitle=subtitle, note=note)


def _duplicate_kpis(ctx: _Context, spec: MetricSpec) -> MetricResult:
    row = ctx.first("duplicates")
    open_duplicates = workspace_drill("duplicates", "Open Duplicates")
    rows = (
        MetricRow(
            "groups",
            "Groups with the same fingerprint",
            (_number(row, 0),),
            open_duplicates,
            unit="groups",
        ),
        MetricRow(
            "extra_copies", "Extra copies", (_number(row, 1),), open_duplicates, unit="copies"
        ),
        MetricRow(
            "reclaimable",
            "Space the extra copies use",
            (_number(row, 2),),
            open_duplicates,
            unit="bytes",
            detail="If you keep the largest copy of each group.",
        ),
    )
    return _single(
        ctx,
        spec,
        rows,
        subtitle=(
            "Only matching audio fingerprints in this view count here. "
            "Duplicates compares the whole library and also uses other evidence."
        ),
        drill_label="Open Duplicates",
        drill=open_duplicates,
    )


def _storage_by_folder(ctx: _Context, spec: MetricSpec) -> MetricResult:
    sizes: dict[str, float] = {}
    labels: dict[str, str] = {}
    direct: dict[str, tuple[str, float]] = {}
    for key_text, path, value, _tracks in _folder_groups(ctx.part("folders")):
        kind, label_text = folder_label(key_text, path, ctx.roots)
        if kind == "direct":
            _label, before = direct.get(key_text, (label_text, 0.0))
            direct[key_text] = (label_text, before + value)
        elif kind == "loose":
            # A file outside every root counts under its own folder.
            parent_key = loose_folder_key(key_text[len(LOOSE_KEY) :])
            sizes[parent_key] = sizes.get(parent_key, 0.0) + value
            labels.setdefault(parent_key, str(PureWindowsPath(label_text).parent))
        else:
            sizes[key_text] = sizes.get(key_text, 0.0) + value
            labels.setdefault(key_text, label_text)
    ranked = sorted(sizes.items(), key=lambda item: (-item[1], item[0]))
    # 0.8.61: a bar opens the tracks the chart counted in it (``top_folder``): with nested
    # roots, a folder's tracks below an inner root are that root's own bars, not this one's.
    rows = [
        MetricRow(
            labels[key],
            labels[key],
            (value,),
            drill=library_drill("top_folder", key, labels[key]),
        )
        for key, value in ranked[:TOP_FOLDERS]
    ]
    rest = sum(value for _key, value in ranked[TOP_FOLDERS:])
    if rest:
        rows.append(
            MetricRow(
                "__other__", f"Other folders ({len(ranked) - TOP_FOLDERS:,})", (rest,), other=True
            )
        )
    for root_key, (root_label, value) in sorted(direct.items(), key=lambda item: item[1][0]):
        rows.append(
            MetricRow(
                f"{root_label}::direct",
                f"Files directly in {root_label}",
                (value,),
                drill=library_drill("top_folder", root_key, f"Files directly in {root_label}"),
                other=True,
                detail="Files that sit in the root folder itself.",
            )
        )
    return _single(
        ctx,
        spec,
        rows,
        total=ctx.totals()["bytes"],
        subtitle="The folders directly below each Library root.",
    )


def _first_scanned(ctx: _Context, spec: MetricSpec) -> MetricResult:
    groups = dict(_groups(ctx, "first_scanned_month"))
    groups.pop("unknown", None)
    rows = [
        MetricRow(
            key,
            month_label(key),
            (groups[key],),
            drill=library_drill("first_scanned_month", key, month_label(key)),
        )
        for key in sorted(groups)
    ]
    return _single(
        ctx,
        spec,
        rows,
        subtitle="When BeatNeat first scanned each track (not when it joined your library).",
    )


# ---- snapshot metrics --------------------------------------------------------------------------
def _snapshot_days(ctx: _Context, paths: Sequence[str]) -> list[Any]:
    """The last snapshot of each local day, oldest first, with ``paths`` selected."""

    repository = LibraryStatisticsRepository(ctx.session)
    rows = repository.page(metric_paths=tuple(paths), limit=SNAPSHOT_LIMIT, descending=True)
    by_day: dict[str, Any] = {}
    for row in rows:
        by_day.setdefault(row.local_date, row)
    return [by_day[day] for day in sorted(by_day)]


def _snapshot_result(
    spec: MetricSpec,
    series: Sequence[MetricSeries],
    rows: Sequence[MetricRow],
    *,
    drill: Drill | None,
    subtitle: str = "",
) -> MetricResult:
    return MetricResult(
        metric=spec.metric,
        title=spec.title,
        form=spec.form,
        unit=spec.unit,
        source=spec.source,
        filtered=False,
        series=tuple(series),
        rows=tuple(rows),
        note="" if len(rows) >= 2 else NO_HISTORY,
        subtitle=subtitle or "One point a day, from the statistics BeatNeat saves each day.",
        drill_label=str((drill or {}).get("label", "")),
        drill=drill,
    )


def _library_size_over_time(ctx: _Context, spec: MetricSpec) -> MetricResult:
    days = _snapshot_days(ctx, ())
    rows = [
        MetricRow(day.local_date, day_label(day.local_date), (float(day.track_count),))
        for day in days
    ]
    return _snapshot_result(spec, (MetricSeries("tracks", "Tracks"),), rows, drill=ALL_TRACKS_DRILL)


def _health_over_time(ctx: _Context, spec: MetricSpec) -> MetricResult:
    days = _snapshot_days(ctx, ("identification.identified", "covers.with_cover"))
    rows = []
    for day in days:
        tracks = float(day.track_count)
        identified = day.selected.get("identification.identified")
        covered = day.selected.get("covers.with_cover")
        rows.append(
            MetricRow(
                day.local_date,
                day_label(day.local_date),
                (
                    None
                    if not tracks or identified is None
                    else round(float(identified) / tracks * 100, 2),
                    None
                    if not tracks or covered is None
                    else round(float(covered) / tracks * 100, 2),
                ),
            )
        )
    series = (
        MetricSeries(
            "identified", "Identified", library_drill("identification", "identified", "Identified")
        ),
        MetricSeries(
            "with_cover", "With a cover", library_drill("missing", "cover", "Without a cover")
        ),
    )
    return _snapshot_result(spec, series, rows, drill=None)


def _backlog_over_time(ctx: _Context, spec: MetricSpec) -> MetricResult:
    paths = (
        "proposals.pipeline.review",
        "proposals.pipeline.approved",
        "proposals.pipeline.attention",
    )
    days = _snapshot_days(ctx, paths)
    rows = [
        MetricRow(
            day.local_date,
            day_label(day.local_date),
            tuple(
                None if day.selected.get(path) is None else float(day.selected[path])
                for path in paths
            ),
        )
        for day in days
    ]
    series = (
        MetricSeries("review", "Waiting for review", workspace_drill("review", "Open Review")),
        MetricSeries("approved", "Approved, not written", workspace_drill("review", "Open Review")),
        MetricSeries(
            "attention", "Need attention", pipeline_drill("unresolved", "Unresolved tracks")
        ),
    )
    return _snapshot_result(spec, series, rows, drill=workspace_drill("review", "Open Review"))


# ---- journal metrics --------------------------------------------------------------------------
# The changes applied, by the snapshots' rules (application/library_statistics._CHANGE_COUNTS).
# 0.8.8: the journals are append-only (a later event has a later sequence, and an event's
# occurred_at is its write time), so a span of time is a span of sequences. Each span's first
# sequence is found by a binary search over the primary key (``_boundaries``: a few dozen
# one-row reads per journal), and the events are counted by sequence from the event-type indexes,
# never reading a row: production's journal rows carry 1 to 2 KB payloads before occurred_at, and
# bucketing every row by its local month read them all (the Changes tab took 16 s at 667,363 file
# events). Undos are told apart through the journals' partial Undo indexes (an Apply's count is
# every commit's less the Undos'). A moved file is counted at its Apply's move step
# (TARGET_PROMOTED), not at its commit: an Apply rolled back after its move would count, and
# recovery restores such an Apply, which is rare.
# (journal, the Undo transaction kind) of the two transaction journals.
_TRANSACTION_JOURNALS: Final[tuple[tuple[str, str], ...]] = (
    ("file_transaction_events", "file_undo"),
    ("artwork_transaction_events", "artwork_undo"),
)
_SMALL_JOURNALS: Final[tuple[str, ...]] = ("filename_rename_events", "duplicate_recovery_events")
_FAR_PAST: Final = "0000-00-00"


def _stamp(moment: datetime) -> str:
    """A journal time (``occurred_at`` is stored as UTC text and compares as text)."""

    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")


def _table_exists(session: Session, name: str) -> bool:
    return (
        session.execute(
            text("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = :name"),
            {"name": name},
        ).first()
        is not None
    )


def _boundaries(
    session: Session,
    table: str,
    stamps: Sequence[str],
    *,
    key: str = "sequence",
    time: str = "occurred_at",
) -> list[int]:
    """For each stamp, the first ``key`` of ``table`` whose ``time`` is at or after it (one past
    the last row when none is): a binary search over the key in one statement.

    ``table`` is appended to in time order (a journal: ``sequence`` and ``occurred_at``; the
    provider requests: ``rowid`` and ``created_at``), so its times ascend with the key.
    """

    low, high = session.execute(
        text(
            f"SELECT (SELECT MIN({key}) FROM {table}), (SELECT MAX({key}) FROM {table})"  # nosec B608 # fixed tables and columns
        )
    ).one()
    if low is None:
        return [1] * len(stamps)
    found = (
        f"COALESCE((SELECT {time} FROM {table} WHERE {key} >= (lo + hi) / 2 "  # nosec B608 # fixed tables and columns
        f"ORDER BY {key} LIMIT 1) >= stamp, 1)"
    )
    marks = ", ".join(f"({index}, :stamp{index})" for index in range(len(stamps)))
    statement = (
        f"WITH RECURSIVE marks(k, stamp) AS (VALUES {marks}), "  # nosec B608 # fixed SQL, bound values
        "search(k, stamp, lo, hi) AS (SELECT k, stamp, :low, :high FROM marks UNION ALL "
        f"SELECT k, stamp, CASE WHEN {found} THEN lo ELSE (lo + hi) / 2 + 1 END, "
        f"CASE WHEN {found} THEN (lo + hi) / 2 ELSE hi END FROM search WHERE lo < hi) "
        "SELECT k, lo FROM search WHERE lo >= hi"
    )
    parameters: dict[str, Any] = {"low": int(low), "high": int(high) + 1}
    parameters.update({f"stamp{index}": stamp for index, stamp in enumerate(stamps)})
    bounds = [int(high) + 1] * len(stamps)
    for index, sequence in session.execute(text(statement), parameters):
        bounds[int(index)] = int(sequence)
    return bounds


def _bucket(column: str, bounds: Sequence[int]) -> tuple[str, dict[str, int]]:
    """The span index of ``column`` (a sequence) between ``bounds``, and its parameters."""

    whens = " ".join(
        f"WHEN {column} >= :bound{index} THEN {index}" for index in reversed(range(len(bounds)))
    )
    return f"CASE {whens} END", {f"bound{index}": bound for index, bound in enumerate(bounds)}


def _counted(
    session: Session, statement: str, parameters: Mapping[str, Any]
) -> dict[tuple[str, int], int]:
    return {
        (str(what), int(span)): int(count)
        for what, span, count in session.execute(text(statement), dict(parameters))
        if span is not None
    }


def _transaction_changes(
    session: Session, journal: str, undo_kind: str, bounds: Sequence[int]
) -> dict[tuple[str, int], int]:
    """Commits and move steps per span, all and the Undos' (index-only on the event-type index;
    the Undos through the journal's partial Undo index)."""

    span, parameters = _bucket("sequence", bounds)
    types = "('COMMITTED', 'RECOVERED_COMMITTED', 'TARGET_PROMOTED')"
    # "+sequence": the sequence terms filter the event-type index's entries; they must not make
    # SQLite read the rows by their primary key (each row is a page of payload).
    shape = (
        "SELECT CASE WHEN event_type = 'TARGET_PROMOTED' THEN 'promoted' ELSE 'committed' END, "  # nosec B608 # fixed tables, kinds and types
        f"{span}, COUNT(*) FROM {journal} WHERE event_type IN {types} AND +sequence >= :bound0"
    )
    everything = _counted(session, f"{shape} GROUP BY 1, 2", parameters)
    undone = _counted(
        session,
        f"{shape} AND +sequence IN (SELECT sequence FROM {journal} WHERE transaction_kind = "  # nosec B608 # fixed tables and kinds
        f"'{undo_kind}') GROUP BY 1, 2",
        parameters,
    )
    counts: dict[tuple[str, int], int] = {}
    for (what, index), count in everything.items():
        counts[(f"{what}_all", index)] = count
    for (what, index), count in undone.items():
        counts[(f"{what}_undo", index)] = count
    return counts


def _rename_changes(session: Session, bounds: Sequence[int]) -> dict[tuple[str, int], int]:
    span, parameters = _bucket("event.sequence", bounds)
    return _counted(
        session,
        "SELECT CASE WHEN event.transaction_kind = 'filename_apply' THEN 'renames' ELSE 'undos' "  # nosec B608 # fixed SQL
        f"END, {span}, COUNT(*) FROM filename_rename_events event WHERE event.sequence >= "
        ":bound0 AND ((event.transaction_kind = 'filename_apply' AND event.event_type = "
        "'MEMBER_COMMITTED') OR (event.transaction_kind = 'filename_undo' AND event.event_type = "
        "'MEMBER_RESTORED')) AND EXISTS (SELECT 1 FROM filename_rename_events done WHERE "
        "done.operation_id = event.operation_id AND done.event_type = 'COMMITTED') "
        "GROUP BY 1, 2",
        parameters,
    )


def _recovery_changes(session: Session, bounds: Sequence[int]) -> dict[tuple[str, int], int]:
    span, parameters = _bucket("sequence", bounds)
    return _counted(
        session,
        "SELECT CASE WHEN transaction_kind = 'duplicate_restore' THEN 'restores' ELSE "  # nosec B608 # fixed SQL
        f"'removals' END, {span}, COUNT(*) FROM duplicate_recovery_events WHERE transaction_kind "
        "IN ('duplicate_remove', 'library_delete', 'duplicate_restore') AND event_type = "
        "'COMPLETED' AND +sequence >= :bound0 GROUP BY 1, 2",
        parameters,
    )


def change_counts(session: Session, *, starts: Sequence[datetime | None]) -> list[dict[str, int]]:
    """The changes applied in each span by kind (``tags``, ``moves``, ``covers``, ``renames``,
    ``undos``, ``removals``, ``restores``): span ``i`` runs from ``starts[i]`` to ``starts[i + 1]``
    and the last to now; a start of ``None`` is the first event ever. ``starts`` ascend."""

    stamps = [_FAR_PAST if start is None else _stamp(start) for start in starts]
    spans: list[dict[str, int]] = [{} for _start in starts]
    if not stamps:
        return spans

    def add(index: int, kind: str, count: int) -> None:
        if count:
            spans[index][kind] = spans[index].get(kind, 0) + count

    for journal, undo_kind in _TRANSACTION_JOURNALS:
        if not _table_exists(session, journal):
            continue
        counts = _transaction_changes(
            session, journal, undo_kind, _boundaries(session, journal, stamps)
        )
        applied = "tags" if journal == "file_transaction_events" else "covers"
        for index in range(len(stamps)):
            undone = counts.get(("committed_undo", index), 0)
            add(index, applied, counts.get(("committed_all", index), 0) - undone)
            add(index, "undos", undone)
            if applied == "tags":
                add(
                    index,
                    "moves",
                    counts.get(("promoted_all", index), 0)
                    - counts.get(("promoted_undo", index), 0),
                )
    for journal in _SMALL_JOURNALS:
        if not _table_exists(session, journal):
            continue
        bounds = _boundaries(session, journal, stamps)
        found = (
            _rename_changes(session, bounds)
            if journal == "filename_rename_events"
            else _recovery_changes(session, bounds)
        )
        for (kind, index), count in found.items():
            add(index, kind, count)
    return spans


def _month_keys(now: datetime, months: int) -> list[str]:
    local = now.astimezone()
    year, month = local.year, local.month
    keys: list[str] = []
    for _index in range(months):
        keys.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return list(reversed(keys))


def _month_start(key: str) -> datetime:
    year, month = (int(part) for part in key.split("-"))
    return datetime(year, month, 1).astimezone()


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def changes_per_week(
    session: Session, *, now: datetime, weeks: int
) -> list[tuple[date, dict[str, int]]]:
    """The changes applied in each of the last ``weeks`` local weeks (Monday first), oldest
    first: ``(monday, {kind: n})``."""

    today = now.astimezone().date()
    first = week_start(today) - timedelta(weeks=weeks - 1)
    mondays = [first + timedelta(weeks=index) for index in range(weeks)]
    starts = [datetime.combine(monday, datetime.min.time()).astimezone() for monday in mondays]
    return list(zip(mondays, change_counts(session, starts=starts), strict=True))


def changes_per_month(
    session: Session, *, now: datetime, months: int
) -> list[tuple[str, dict[str, int]]]:
    """The changes applied in each of the last ``months`` local months, oldest first:
    ``("YYYY-MM", {kind: n})``."""

    keys = _month_keys(now, months)
    starts = [_month_start(key) for key in keys]
    return list(zip(keys, change_counts(session, starts=starts), strict=True))


def change_total(kinds: Mapping[str, int]) -> int:
    """Changes in one bucket: every write, rename, cover, removal, restore and Undo once (a moved
    file's Apply is one change; ``moves`` is a part of ``tags``)."""

    return sum(count for kind, count in kinds.items() if kind != "moves")


_CHANGE_SERIES: Final[tuple[MetricSeries, ...]] = (
    MetricSeries("tags", "Tag writes", history_drill("file", "File transactions")),
    MetricSeries("renames", "Renames", history_drill("filename", "Filename transactions")),
    MetricSeries("covers", "Covers", history_drill("artwork", "Artwork transactions")),
    MetricSeries(
        "other",
        "Removals, restores and Undos",
        history_drill("operations", "Operations"),
        other=True,
    ),
)


def _months_of_changes(ctx: _Context) -> list[tuple[str, dict[str, int]]]:
    result: list[tuple[str, dict[str, int]]] = ctx.cached(
        "changes_by_month",
        lambda: changes_per_month(ctx.session, now=ctx.now, months=CHANGE_MONTHS),
    )
    return result


def _changes_by_month(ctx: _Context, spec: MetricSpec) -> MetricResult:
    rows = []
    for key, counts in _months_of_changes(ctx):
        other = sum(counts.get(kind, 0) for kind in ("removals", "restores", "undos"))
        rows.append(
            MetricRow(
                key,
                month_label(key),
                (
                    float(counts.get("tags", 0)),
                    float(counts.get("renames", 0)),
                    float(counts.get("covers", 0)),
                    float(other),
                ),
            )
        )
    return MetricResult(
        metric=spec.metric,
        title=spec.title,
        form=spec.form,
        unit=spec.unit,
        source=spec.source,
        filtered=False,
        series=_CHANGE_SERIES,
        rows=tuple(rows),
        subtitle=f"The last {CHANGE_MONTHS} months, from the transaction journals.",
        drill_label="See Activity",
        drill=history_drill("file", "File transactions"),
    )


def _changes_by_week(ctx: _Context, spec: MetricSpec) -> MetricResult:
    weeks = changes_per_week(ctx.session, now=ctx.now, weeks=CHANGE_WEEKS)
    history = history_drill("file", "File transactions")
    rows = [
        MetricRow(
            monday.isoformat(),
            day_label(monday.isoformat()).rsplit(" ", 1)[0],
            (float(change_total(kinds)),),
            drill=history,
            detail=f"Week of {day_label(monday.isoformat())}",
        )
        for monday, kinds in weeks
    ]
    return _single(
        ctx,
        spec,
        rows,
        subtitle=f"The last {CHANGE_WEEKS} weeks, Monday to Sunday.",
        drill_label="See Activity",
        series_label="Changes",
        drill=history,
    )


def _moves_by_month(ctx: _Context, spec: MetricSpec) -> MetricResult:
    history = history_drill("file", "File transactions")
    rows = [
        MetricRow(
            key,
            month_label(key),
            (float(counts.get("moves", 0) + counts.get("renames", 0)),),
            drill=history,
        )
        for key, counts in _months_of_changes(ctx)
    ]
    return _single(
        ctx,
        spec,
        rows,
        subtitle="Applies that moved or renamed a file, and file renames.",
        drill_label="See Activity",
        series_label="Files",
        drill=history,
    )


def _change_kpis(ctx: _Context, spec: MetricSpec) -> MetricResult:
    everything, recent = change_counts(ctx.session, starts=(None, ctx.now - timedelta(days=30)))
    # The second span is the last 30 days; everything is both spans.
    for kind, count in recent.items():
        everything[kind] = everything.get(kind, 0) + count
    applied = sum(everything.get(kind, 0) for kind in ("tags", "renames", "covers"))
    undos = everything.get("undos", 0)
    removed = everything.get("removals", 0)
    reclaimed = 0.0
    if ctx.table_exists("duplicate_recovery_events"):
        reclaimed = float(
            ctx.session.execute(
                text(
                    "SELECT COALESCE(SUM(CAST(json_extract(payload_document, "
                    "'$.details.size_bytes') AS INTEGER)), 0) FROM duplicate_recovery_events "
                    "WHERE event_type = 'COMPLETED' AND transaction_kind IN "
                    "('duplicate_remove', 'library_delete')"
                )
            ).scalar_one()
            or 0
        )
    rows = (
        MetricRow(
            "last_30_days",
            "Changes in the last 30 days",
            (float(change_total(recent)),),
            history_drill("file", "File transactions"),
            unit="changes",
        ),
        MetricRow(
            "undo_rate",
            "Undone",
            (round(undos / applied * 100, 2) if applied else None,),
            history_drill("file", "File transactions"),
            unit="percent",
            detail=f"{undos:,} Undos of {applied:,} writes, renames and covers.",
        ),
        MetricRow(
            "recycled",
            "Files moved to the Recycle Bin",
            (float(removed),),
            history_drill("operations", "Operations"),
            unit="files",
        ),
        MetricRow(
            "reclaimed",
            "Space freed",
            (reclaimed,),
            history_drill("operations", "Operations"),
            unit="bytes",
            detail="From the removals that recorded the file's size.",
        ),
    )
    return _single(
        ctx,
        spec,
        rows,
        drill_label="See Activity",
        drill=history_drill("file", "File transactions"),
    )


def _removals_by_month(ctx: _Context, spec: MetricSpec) -> MetricResult:
    operations = history_drill("operations", "Operations")
    rows = [
        MetricRow(key, month_label(key), (float(counts.get("removals", 0)),), drill=operations)
        for key, counts in _months_of_changes(ctx)
    ]
    return _single(
        ctx,
        spec,
        rows,
        subtitle="Duplicate copies and Library removals.",
        drill_label="See Activity",
        series_label="Files",
        drill=operations,
    )


# ---- Plex ---------------------------------------------------------------------------------------
_PLEX_SYNC_SERIES: Final[tuple[MetricSeries, ...]] = (
    MetricSeries("completed", "Completed", history_drill("operations", "Operations")),
    MetricSeries("failed", "Failed", history_drill("operations", "Operations")),
    MetricSeries("cancelled", "Cancelled", history_drill("operations", "Operations")),
)


def _plex_syncs(ctx: _Context, spec: MetricSpec) -> MetricResult:
    keys = _month_keys(ctx.now, CHANGE_MONTHS)
    counts: dict[tuple[int, str], int] = {}
    if ctx.table_exists("workflow_activity_events"):
        bounds = _boundaries(
            ctx.session,
            "workflow_activity_events",
            [_stamp(_month_start(key)) for key in keys],
        )
        span, parameters = _bucket("sequence", bounds)
        for index, event_type, count in ctx.session.execute(
            text(
                f"SELECT {span}, event_type, COUNT(*) FROM workflow_activity_events WHERE "  # nosec B608 # fixed SQL, bound values
                "operation_kind = 'plex_sync' AND sequence >= :bound0 AND event_type IN "
                "('COMPLETED', 'FAILED', 'CANCELLED') GROUP BY 1, 2"
            ),
            parameters,
        ):
            if index is not None:
                counts[(int(index), str(event_type))] = int(count)
    rows = [
        MetricRow(
            key,
            month_label(key),
            tuple(
                float(counts.get((position, kind.upper()), 0))
                for kind in ("completed", "failed", "cancelled")
            ),
        )
        for position, key in enumerate(keys)
    ]
    return MetricResult(
        metric=spec.metric,
        title=spec.title,
        form=spec.form,
        unit=spec.unit,
        source=spec.source,
        filtered=False,
        series=_PLEX_SYNC_SERIES,
        rows=tuple(rows),
        subtitle=f"The last {CHANGE_MONTHS} months of Plex syncs BeatNeat started.",
        drill_label="See Activity",
        drill=history_drill("operations", "Operations"),
    )


# (label, journal, entry column, the event types of a repair that went through)
_PLEX_REPAIRS: Final[tuple[tuple[str, str, str, tuple[str, ...]], ...]] = (
    (
        "Album merges",
        "plex_album_merge_events",
        "operation_id",
        ("MERGED", "VERIFIED", "UNVERIFIED"),
    ),
    ("Artist repairs", "plex_artist_repair_events", "operation_id", ("VERIFIED", "UNVERIFIED")),
    ("Albums regrouped", "plex_regroup_events", "regroup_id", ("MERGED", "UNVERIFIED")),
    ("Posters repaired", "plex_poster_repair_events", "repair_id", ("REPAIRED", "UNVERIFIED")),
    ("Agent matches fixed", "plex_agent_match_events", "fix_id", ("FIXED", "UNVERIFIED")),
    (
        "Various Artists tracks split",
        "plex_various_artists_split_events",
        "repair_id",
        ("REPAIRED", "UNVERIFIED"),
    ),
    (
        "Playlist entries carried",
        "plex_playlist_carry_events",
        "carry_id",
        ("CARRIED", "RETARGETED"),
    ),
    ("Playlist entries repaired", "plex_playlist_repair_events", "edit_id", ("EDITED",)),
    (
        "Ratings and plays carried",
        "duplicate_user_data_events",
        "carry_id",
        ("CARRIED", "PARTIAL"),
    ),
    # 0.8.x (unreleased): renamed files' Plex ratings, plays and tags given to their new items.
    (
        "Renamed files' ratings and plays carried",
        "rename_user_data_events",
        "carry_id",
        ("CARRIED", "PARTIAL"),
    ),
)


def _plex_repairs(ctx: _Context, spec: MetricSpec) -> MetricResult:
    rows = []
    for label, journal, entry, types in _PLEX_REPAIRS:
        if not ctx.table_exists(journal):
            continue
        quoted = ", ".join(f"'{value}'" for value in types)
        count = ctx.session.execute(
            text(
                f"SELECT COUNT(DISTINCT {entry}) FROM {journal} WHERE event_type IN ({quoted})"  # nosec B608 # fixed journals, columns and types
            )
        ).scalar_one()
        rows.append(MetricRow(journal, label, (float(count or 0),)))
    rows.sort(key=lambda row: -(row.values[0] or 0))
    return _single(
        ctx,
        spec,
        rows,
        subtitle="Repairs BeatNeat made in Plex.",
        drill_label="",
        series_label="Repairs",
        drill=None,
        note=(
            "BeatNeat's windows have no list of these repairs yet. A program that "
            "uses the automation interface can read them."
        ),
    )


# ---- the full-decode verification (0.8.37 part RP) ----------------------------------------------
DECODE_CHECK_LABELS: Final[dict[str, str]] = {
    "verified": "Verified",
    "decoded_not_fully_checked": "Decoded, not fully checked",
    "attention": "Worth a look",
    "damaged": "Damaged",
    "undecodable": "Can't be decoded",
}


def _decode_check(ctx: _Context, spec: MetricSpec) -> MetricResult:
    """The checked files by their latest full-decode verdict (``db/decode_verify_repository``:
    the stored results only, so the tab's one read of the Library's tracks stays one)."""

    rows: list[MetricRow] = []
    if ctx.table_exists("decode_verifications"):
        from beatneat.db.decode_verify_repository import counts_in

        counts = counts_in(ctx.session)
        rows = [
            MetricRow(key, label, (float(counts.get(key) or 0),))
            for key, label in DECODE_CHECK_LABELS.items()
            if counts.get(key)
        ]
    return _single(
        ctx,
        spec,
        rows,
        subtitle="Each file's latest result of a decode from its first frame to its last.",
        drill_label="",
        series_label="Files",
        drill=None,
        note=(
            "A file changed since is counted by its last result until it is checked "
            "again. Tools > Full decode check says how many are not verified yet and "
            "lists the damaged files, each with Replace from backup."
        ),
    )


def _audio_origin(ctx: _Context, spec: MetricSpec) -> MetricResult:
    from beatneat.domain.lossy_origin import ORIGIN_LABELS

    counts = {str(row[0]): _number(row, 0) for row in ctx.part("origin_verdict")}
    total = sum(counts.values())
    rows = [
        MetricRow(verdict, label, (float(counts[verdict]),))
        for verdict, label in ORIGIN_LABELS.items()
        if counts.get(verdict)
    ]
    return _single(
        ctx,
        spec,
        rows,
        subtitle=(
            f"Genuine lossless share {counts.get('genuine_lossless', 0) / total:.1%} "
            f"of {int(total):,} measured files."
            if total
            else "No current measurements."
        ),
        drill_label="",
        series_label="Files",
        drill=None,
        note="The Audio origin audit reports measured cutoffs, confidence and evidence.",
    )


# ---- providers --------------------------------------------------------------------------------
# One compact index read counts jobs by provider and outcome. The cache's provider counts
# give the total, so freshness needs only the expired part of the expiry index. Neither reads
# lookup keys, request summaries, cache keys or responses. Requests and errors share one
# scan of the recent attempts, bucketed by each month's UTC start.
_OUTCOME_LABELS: Final[dict[str, str]] = {
    "found": "Found",
    "no_match": "No match",
    "failed": "Failed",
    "open": "Waiting or superseded",
}
_FAILED_STATUSES: Final = ("failed_retryable", "failed_terminal", "blocked")
_PROVIDER_CLASS: Final = (
    "CASE WHEN status = 'succeeded' THEN 'found' WHEN status = 'no_match' THEN 'no_match' "
    "WHEN status IN ('failed_retryable', 'failed_terminal', 'blocked') THEN 'failed' "
    "ELSE 'open' END"
)


def outcome_of(status: str) -> str:
    """A lookup's or request's status as its outcome (``found``, ``no_match``, ``failed``,
    ``open``)."""

    if status == "succeeded":
        return "found"
    if status == "no_match":
        return "no_match"
    return "failed" if status in _FAILED_STATUSES else "open"


def _lookup_counts(ctx: _Context) -> tuple[dict[str, float], dict[str, float]]:
    """Both marginals of the same lookup population, shared only within this read."""

    def read() -> tuple[dict[str, float], dict[str, float]]:
        providers: dict[str, float] = {}
        outcomes = {key: 0.0 for key in _OUTCOME_LABELS}
        if ctx.table_exists("provider_lookup_jobs"):
            for provider, status, count in ctx.session.execute(
                text(
                    "SELECT provider, status, COUNT(*) FROM provider_lookup_jobs "
                    "GROUP BY provider, status"
                )
            ):
                name = str(provider)
                providers[name] = providers.get(name, 0.0) + count
                outcomes[outcome_of(str(status))] += count
        return providers, outcomes

    counts: tuple[dict[str, float], dict[str, float]] = ctx.cached("lookup_counts", read)
    return counts


def _provider_rows(counts: dict[str, float]) -> list[MetricRow]:
    return [
        MetricRow(name, provider_label(name), (count,))
        for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]


def _provider_lookups(ctx: _Context, spec: MetricSpec) -> MetricResult:
    rows = _provider_rows(_lookup_counts(ctx)[0])
    return _single(
        ctx,
        spec,
        rows,
        total=sum(row.values[0] or 0 for row in rows),
        subtitle="Each lookup is one question to a provider; Lookup outcomes shows how they ended.",
        drill_label="",
        series_label="Lookups",
        drill=None,
    )


def _provider_outcomes(ctx: _Context, spec: MetricSpec) -> MetricResult:
    counts = _lookup_counts(ctx)[1]
    failures = pipeline_drill("failures", "Tracks with failures")
    rows = [
        MetricRow(
            key,
            label,
            (counts[key],),
            drill=failures if key == "failed" else None,
            other=key == "open",
        )
        for key, label in _OUTCOME_LABELS.items()
        if counts[key]
    ]
    return _single(
        ctx,
        spec,
        rows,
        total=sum(counts.values()),
        subtitle="Every lookup's latest outcome.",
        drill_label="Tracks with failures",
        series_label="Lookups",
        drill=failures,
    )


def _attempts(ctx: _Context) -> dict[str, Any]:
    """One read of the provider requests of the last REQUEST_MONTHS months (this month and the
    ones before): per month and outcome, and the failed ones by HTTP status.

    The requests are appended in time order, so each month's first request is found by a binary
    search over the rowid and the window's requests are counted by rowid span, reading only their
    status and HTTP status (production: 712,067 requests; their error text sits before
    created_at, so reading created_at for each request read the error text too).
    """

    def read() -> dict[str, Any]:
        keys = _month_keys(ctx.now, REQUEST_MONTHS)
        months: dict[tuple[str, str], int] = {}
        errors: dict[int | None, int] = {}
        if not ctx.table_exists("provider_lookup_attempts"):
            return {"keys": keys, "months": months, "errors": errors}
        bounds = _boundaries(
            ctx.session,
            "provider_lookup_attempts",
            [_stamp(_month_start(key)) for key in keys],
            key="rowid",
            time="created_at",
        )
        span, parameters = _bucket("rowid", bounds)
        failed = ", ".join(f"'{status}'" for status in _FAILED_STATUSES)
        last = ctx.session.execute(text("SELECT MAX(rowid) FROM provider_lookup_attempts")).scalar()
        statement = (
            f"SELECT {span} AS month, {_PROVIDER_CLASS} AS outcome, "  # nosec B608 # fixed SQL, bound values
            f"status IN ({failed}) AS failed_with, CASE WHEN status IN ({failed}) THEN "
            "http_status END AS http, COUNT(*) FROM provider_lookup_attempts "
            "WHERE rowid >= :span_low AND rowid < :span_high GROUP BY 1, 2, 3, 4"
        )
        low = int(bounds[0])
        high = int(last) + 1 if last is not None else low
        for month, outcome, failed_with, http_status, count in _spans_read(
            ctx, statement, parameters, low, high
        ):
            if month is None:
                continue
            key = (keys[int(month)], str(outcome))
            months[key] = months.get(key, 0) + int(count)
            if failed_with:
                status = None if http_status is None else int(http_status)
                errors[status] = errors.get(status, 0) + int(count)
        return {"keys": keys, "months": months, "errors": errors}

    result: dict[str, Any] = ctx.cached("provider_attempts", read)
    return result


# 0.8.36 (part RB, U-11): a scan of at least this many rows of an append-only table is cut into
# spans of rowids, each read on a connection of its own on a thread (SQLite runs a statement
# without the interpreter lock, so the spans run side by side), at most ``SPAN_READERS`` at once.
# The provider requests' read (the Providers tab's largest) took 1.3-2.5 s on one core at 300,000
# tracks and 1.6-1.7 s on a production copy; four spans took 0.9-1.0 s and 0.8-1.1 s (eight took
# no less time and twice the processor time).
SPAN_ROWS: Final = 200_000
SPAN_READERS: Final = 4


def _span_bounds(low: int, high: int, readers: int) -> list[tuple[int, int]]:
    """``[low, high)`` cut into at most ``readers`` spans, in order."""

    count = max(1, min(readers, (high - low) // max(1, SPAN_ROWS // 2)))
    step = -(-(high - low) // count)
    return [(start, min(high, start + step)) for start in range(low, high, step)]


def _spans_read(
    ctx: _Context, statement: str, parameters: Mapping[str, Any], low: int, high: int
) -> list[Any]:
    """The rows of ``statement`` (bounded by ``:span_low`` and ``:span_high``) over the rowids
    ``[low, high)``: on ``ctx.session``, or for a long span in spans read side by side (each in
    a read transaction of its own; the rowids past ``high`` are never read, so rows added
    meanwhile are left out as by one read)."""

    if ctx.factory is None or high - low < SPAN_ROWS:
        return list(
            ctx.session.execute(text(statement), {**parameters, "span_low": low, "span_high": high})
        )
    factory = ctx.factory

    def read(span: tuple[int, int]) -> list[Any]:
        with factory() as session, _mapped(session):
            _begin_read(session)
            rows = list(
                session.execute(
                    text(statement), {**parameters, "span_low": span[0], "span_high": span[1]}
                )
            )
            return rows

    spans = _span_bounds(low, high, SPAN_READERS)
    with ThreadPoolExecutor(max_workers=len(spans), thread_name_prefix="analytics-span") as pool:
        return [row for rows in pool.map(read, spans) for row in rows]


_REQUEST_SERIES: Final[tuple[MetricSeries, ...]] = (
    MetricSeries("found", "Found"),
    MetricSeries("no_match", "No match"),
    MetricSeries("failed", "Failed", pipeline_drill("failures", "Tracks with failures")),
)


def _provider_requests(ctx: _Context, spec: MetricSpec) -> MetricResult:
    attempts = _attempts(ctx)
    months: dict[tuple[str, str], int] = attempts["months"]
    rows = [
        MetricRow(
            key,
            month_label(key),
            tuple(float(months.get((key, item.key), 0)) for item in _REQUEST_SERIES),
        )
        for key in attempts["keys"]
    ]
    return MetricResult(
        metric=spec.metric,
        title=spec.title,
        form=spec.form,
        unit=spec.unit,
        source=spec.source,
        filtered=False,
        series=_REQUEST_SERIES,
        rows=tuple(rows),
        subtitle=f"Requests sent to providers this month and the {REQUEST_MONTHS - 1} before, "
        "by outcome.",
        drill_label="Tracks with failures",
        drill=pipeline_drill("failures", "Tracks with failures"),
    )


def _provider_errors(ctx: _Context, spec: MetricSpec) -> MetricResult:
    errors: dict[int | None, int] = _attempts(ctx)["errors"]
    failures = pipeline_drill("failures", "Tracks with failures")
    ranked = sorted(errors.items(), key=lambda item: (-item[1], item[0] is None, item[0] or 0))
    rows = [
        MetricRow(
            "none" if status is None else str(status),
            "No response" if status is None else f"HTTP {status}",
            (float(count),),
            drill=failures,
            other=status is None,
        )
        for status, count in ranked
    ]
    return _single(
        ctx,
        spec,
        rows,
        subtitle=f"Failed provider requests in the last {REQUEST_MONTHS} months, by the answer "
        "they got.",
        drill_label="Tracks with failures",
        series_label="Requests",
        drill=failures,
    )


def _cache_counts(ctx: _Context) -> dict[str, float]:
    def read() -> dict[str, float]:
        if not ctx.table_exists("provider_cache_entries"):
            return {}
        return {
            str(name): float(count)
            for name, count in ctx.session.execute(
                text("SELECT provider, COUNT(*) FROM provider_cache_entries GROUP BY provider")
            )
        }

    counts: dict[str, float] = ctx.cached("cache_counts", read)
    return counts


def _provider_cache(ctx: _Context, spec: MetricSpec) -> MetricResult:
    rows = _provider_rows(_cache_counts(ctx))
    return _single(
        ctx,
        spec,
        rows,
        total=sum(row.values[0] or 0 for row in rows),
        subtitle="Provider answers kept on this PC, so a lookup is not asked twice.",
        drill_label="",
        series_label="Answers",
        drill=None,
    )


def _provider_cache_freshness(ctx: _Context, spec: MetricSpec) -> MetricResult:
    params = {"now": ctx.now.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")}
    total = expired = 0.0
    if "provider_cache" in ctx.metric_ids:
        total = sum(_cache_counts(ctx).values())
        if total:
            expired = float(
                ctx.session.execute(
                    text("SELECT COUNT(*) FROM provider_cache_entries WHERE expires_at <= :now"),
                    params,
                ).scalar_one()
            )
    elif ctx.table_exists("provider_cache_entries"):
        # A standalone freshness request needs only the expiry index, even if all have expired.
        row = ctx.session.execute(
            text(
                "SELECT COUNT(*), COALESCE(SUM(expires_at <= :now), 0) FROM provider_cache_entries"
            ),
            params,
        ).one()
        total, expired = float(row[0]), float(row[1])
    # Missing expiry dates are included in the total and never match the range.
    fresh = total - expired
    rows = [
        MetricRow(
            key,
            label,
            (value,),
            other=key == "expired",
            detail="Answers without an expiry date count as fresh." if key == "fresh" else "",
        )
        for key, label, value in (("fresh", "Fresh", fresh), ("expired", "Expired", expired))
        if value
    ]
    return _single(
        ctx,
        spec,
        rows,
        total=fresh + expired,
        subtitle="An expired answer is asked again the next time it is needed.",
        drill_label="",
        series_label="Answers",
        drill=None,
    )


# ---- the catalogue ----------------------------------------------------------------------------
# The parts of the one read of the Library's tracks each Library figure uses (0.8.8).
_METRIC_PARTS: Final[dict[str, tuple[str, ...]]] = {
    "library_kpis": ("totals", "album_count", "artist_count"),
    "tracks_by_format": ("format",),
    "bytes_by_format": ("format",),
    "tracks_by_bitrate": ("bitrate_band",),
    "tracks_by_sample_rate": ("sample_rate",),
    "lossless_share": ("format",),
    "tracks_by_channels": ("channels",),
    "tracks_by_length": ("length_band",),
    "length_kpis": ("lengths",),
    "longest_tracks": ("longest",),
    "tracks_by_decade": ("year_key",),
    "tracks_by_year": ("year_key",),
    "albums_by_decade": ("decade_albums",),
    "tracks_by_genre": ("genre", "totals"),
    "albums_by_genre": ("album_genre", "genre"),
    "genre_kpis": ("genre", "album_genre", "totals"),
    "artists_by_debut_decade": ("artist_debut",),
    "artists_by_decade": ("decade_artists", "artist_count"),
    "top_artists": ("top_artists", "totals"),
    "album_completeness": ("completeness",),
    "compilations": ("compilation",),
    "identification": ("identification",),
    "fingerprints": ("fingerprint",),
    "recording_confidence": ("confidence",),
    "covers": ("cover",),
    "cover_sizes": ("cover_size",),
    "missing_fields": ("missing", "cover"),
    "audio_check": ("integrity",),
    "audio_origin": ("origin_verdict",),
    "duplicate_kpis": ("duplicates",),
    "storage_by_folder": ("folders", "totals"),
    "first_scanned_by_month": ("first_scanned_month",),
}


def _spec(
    metric: str,
    title: str,
    form: ChartForm,
    unit: Unit,
    source: Source,
    description: str,
    compute: Callable[[_Context, MetricSpec], MetricResult],
) -> tuple[str, MetricSpec]:
    parts = _METRIC_PARTS.get(metric, ())
    return metric, MetricSpec(metric, title, form, unit, source, description, compute, parts)


def _order(labels: Mapping[str, str]) -> tuple[str, ...]:
    return tuple(labels)


METRICS: Final[dict[str, MetricSpec]] = dict(
    (
        _spec(
            "library_kpis",
            "Library at a glance",
            "stats",
            "tracks",
            "library",
            "Tracks, albums, artists, size, playing time and average length.",
            _kpis,
        ),
        _spec(
            "tracks_by_format",
            "Files by format",
            "bars",
            "tracks",
            "library",
            "Tracks by file format (the file name's extension).",
            _keyed("format", format_label),
        ),
        _spec(
            "bytes_by_format",
            "Space by format",
            "bars",
            "bytes",
            "library",
            "Disk space by file format.",
            _keyed("format", format_label, measure="bytes"),
        ),
        _spec(
            "tracks_by_bitrate",
            "Bit rates",
            "columns",
            "tracks",
            "library",
            "Tracks by bit-rate band.",
            _keyed(
                "bitrate_band",
                lambda key: BITRATE_LABELS.get(key, key),
                order=_order(BITRATE_LABELS),
            ),
        ),
        _spec(
            "tracks_by_sample_rate",
            "Sample rates",
            "bars",
            "tracks",
            "library",
            "Tracks by sample rate.",
            _keyed("sample_rate", sample_rate_label),
        ),
        _spec(
            "lossless_share",
            "Lossless and lossy",
            "segmented",
            "tracks",
            "library",
            "Tracks in always-lossless formats (FLAC, APE, WavPack, WAV, AIFF) and the rest.",
            _keyed(
                "lossless",
                lambda key: "Lossless formats" if key == "lossless" else "Lossy formats",
                order=("lossless", "lossy"),
            ),
        ),
        _spec(
            "tracks_by_channels",
            "Channels",
            "segmented",
            "tracks",
            "library",
            "Tracks by number of audio channels.",
            _keyed(
                "channels", lambda key: CHANNEL_LABELS.get(key, key), order=_order(CHANNEL_LABELS)
            ),
        ),
        _spec(
            "tracks_by_length",
            "Song lengths",
            "columns",
            "tracks",
            "library",
            "Tracks by length.",
            _keyed(
                "length_band", lambda key: LENGTH_LABELS.get(key, key), order=_order(LENGTH_LABELS)
            ),
        ),
        _spec(
            "length_kpis",
            "Lengths",
            "stats",
            "seconds",
            "library",
            "The longest, shortest, average and median track, and tracks without a length.",
            _length_kpis,
        ),
        _spec(
            "longest_tracks",
            "Longest tracks",
            "bars",
            "seconds",
            "library",
            f"The {LONGEST_TRACKS} longest tracks.",
            _longest_tracks,
        ),
        _spec(
            "tracks_by_decade",
            "Tracks by decade",
            "columns",
            "tracks",
            "library",
            "Tracks by the decade of their release year.",
            _tracks_by_decade,
        ),
        _spec(
            "tracks_by_year",
            "Tracks by release year",
            "area",
            "tracks",
            "library",
            "Tracks by release year, from the earliest to the latest year.",
            _tracks_by_year,
        ),
        _spec(
            "albums_by_decade",
            "Albums by decade",
            "columns",
            "albums",
            "library",
            "Albums with tracks from each decade.",
            _albums_by_decade,
        ),
        _spec(
            "tracks_by_genre",
            "Tracks by genre",
            "bars",
            "tracks",
            "library",
            f"Tracks by genre: the {TOP_GENRES} largest, then the rest.",
            _tracks_by_genre,
        ),
        _spec(
            "albums_by_genre",
            "Albums by genre",
            "bars",
            "albums",
            "library",
            "The share of albums in each genre (an album's most common genre).",
            _albums_by_genre,
        ),
        _spec(
            "genre_kpis",
            "Genres",
            "stats",
            "genres",
            "library",
            "How many genres, and the tracks and albums without one.",
            _genre_kpis,
        ),
        _spec(
            "artists_by_debut_decade",
            "Artists by first decade",
            "columns",
            "artists",
            "library",
            "Artists by the decade of their earliest track.",
            _artists_by_debut,
        ),
        _spec(
            "artists_by_decade",
            "Artists by decade",
            "columns",
            "artists",
            "library",
            "The share of artists with tracks from each decade.",
            _artists_by_decade,
        ),
        _spec(
            "top_artists",
            "Artists with the most tracks",
            "bars",
            "tracks",
            "library",
            f"The {TOP_ARTISTS} artists with the most tracks.",
            _top_artists,
        ),
        _spec(
            "album_completeness",
            "Album completeness",
            "segmented",
            "albums",
            "library",
            "Albums with every track, albums missing tracks, and albums without a track count.",
            _album_completeness,
        ),
        _spec(
            "compilations",
            "Compilations",
            "segmented",
            "albums",
            "library",
            "Single-artist albums and Various Artists compilations.",
            _compilations,
        ),
        _spec(
            "identification",
            "Identification",
            "bars",
            "tracks",
            "library",
            "Tracks by identification state.",
            _keyed(
                "identification",
                lambda key: IDENTIFICATION_LABELS.get(key, key.replace("_", " ").capitalize()),
            ),
        ),
        _spec(
            "fingerprints",
            "Fingerprints",
            "bars",
            "tracks",
            "library",
            "Tracks by fingerprint state.",
            _keyed(
                "fingerprint",
                lambda key: FINGERPRINT_LABELS.get(key, key.replace("_", " ").capitalize()),
            ),
        ),
        _spec(
            "recording_confidence",
            "Recording confidence",
            "bars",
            "tracks",
            "library",
            "Tracks by how confidently research matched their recording.",
            _keyed(
                "confidence",
                lambda key: CONFIDENCE_LABELS.get(key, key.replace("_", " ").capitalize()),
                order=_order(CONFIDENCE_LABELS),
            ),
        ),
        _spec(
            "covers",
            "Covers",
            "segmented",
            "tracks",
            "library",
            "Tracks with an embedded cover, with a chosen cover not yet written, and without.",
            _keyed("cover", lambda key: COVER_LABELS.get(key, key), order=_order(COVER_LABELS)),
        ),
        _spec(
            "cover_sizes",
            "Cover sizes",
            "bars",
            "tracks",
            "library",
            "Tracks with an embedded cover by its shorter side, from the stored cover facts.",
            _cover_sizes,
        ),
        _spec(
            "missing_fields",
            "Missing tags",
            "bars",
            "tracks",
            "library",
            "The share of tracks without each tag, or without any cover.",
            _missing_fields,
        ),
        _spec(
            "audio_check",
            "Audio check",
            "bars",
            "tracks",
            "library",
            "Tracks by audio integrity verdict.",
            _keyed(
                "integrity",
                lambda key: INTEGRITY_LABELS.get(key, key.replace("_", " ").capitalize()),
                order=_order(INTEGRITY_LABELS),
            ),
        ),
        _spec(
            "decode_check",
            "Full decode check",
            "bars",
            "tracks",
            "journals",
            "Checked files by their latest full-decode verdict.",
            _decode_check,
        ),
        _spec(
            "audio_origin",
            "Audio origin",
            "bars",
            "tracks",
            "library",
            "Current Library files by the stored audio origin verdict.",
            _audio_origin,
        ),
        _spec(
            "duplicate_kpis",
            "Duplicates",
            "stats",
            "copies",
            "library",
            "Copies that share one audio fingerprint, and the space the extra copies use.",
            _duplicate_kpis,
        ),
        _spec(
            "storage_by_folder",
            "Storage by folder",
            "bars",
            "bytes",
            "library",
            f"Disk space by the folders directly below each root: the {TOP_FOLDERS} largest.",
            _storage_by_folder,
        ),
        _spec(
            "first_scanned_by_month",
            "Tracks first scanned, by month",
            "columns",
            "tracks",
            "library",
            "When BeatNeat first scanned each track, by month.",
            _first_scanned,
        ),
        _spec(
            "library_size_over_time",
            "Library size over time",
            "line",
            "tracks",
            "snapshots",
            "Tracks in the Library each day, from the statistics snapshots.",
            _library_size_over_time,
        ),
        _spec(
            "health_over_time",
            "Identified and covered over time",
            "line",
            "percent",
            "snapshots",
            "The share of tracks identified and with a cover, each day.",
            _health_over_time,
        ),
        _spec(
            "backlog_over_time",
            "Review backlog over time",
            "line",
            "tracks",
            "snapshots",
            "Tracks waiting for review, approved but not written, and needing attention.",
            _backlog_over_time,
        ),
        _spec(
            "changes_by_month",
            "Changes per month",
            "stacked_columns",
            "changes",
            "journals",
            "Tag writes, renames, covers, and removals, restores and Undos, per month.",
            _changes_by_month,
        ),
        _spec(
            "changes_by_week",
            "Changes per week",
            "columns",
            "changes",
            "journals",
            "Every change applied, per week.",
            _changes_by_week,
        ),
        _spec(
            "moves_by_month",
            "Moves and renames per month",
            "columns",
            "files",
            "journals",
            "Applies that moved or renamed a file, and file renames, per month.",
            _moves_by_month,
        ),
        _spec(
            "change_kpis",
            "Changes",
            "stats",
            "changes",
            "journals",
            "Changes in the last 30 days, the share undone, files recycled and space freed.",
            _change_kpis,
        ),
        _spec(
            "removals_by_month",
            "Files moved to the Recycle Bin per month",
            "columns",
            "files",
            "journals",
            "Duplicate copies and Library removals, per month.",
            _removals_by_month,
        ),
        _spec(
            "plex_syncs_by_month",
            "Plex syncs per month",
            "stacked_columns",
            "syncs",
            "plex",
            "Plex syncs completed, failed and cancelled, per month.",
            _plex_syncs,
        ),
        _spec(
            "plex_repairs",
            "Plex repairs by kind",
            "bars",
            "repairs",
            "plex",
            "Repairs BeatNeat made in Plex, and ratings and plays carried from removed copies.",
            _plex_repairs,
        ),
        _spec(
            "provider_lookups",
            "Lookups by provider",
            "bars",
            "lookups",
            "providers",
            "Provider lookups by provider.",
            _provider_lookups,
        ),
        _spec(
            "provider_outcomes",
            "Lookup outcomes",
            "segmented",
            "lookups",
            "providers",
            "Provider lookups by their latest outcome: found, no match, failed, or waiting.",
            _provider_outcomes,
        ),
        _spec(
            "provider_requests_by_month",
            "Provider requests per month",
            "stacked_columns",
            "requests",
            "providers",
            f"Requests sent to providers per month, by outcome, for the last {REQUEST_MONTHS} "
            "months.",
            _provider_requests,
        ),
        _spec(
            "provider_errors",
            "Provider errors",
            "bars",
            "requests",
            "providers",
            f"Failed provider requests of the last {REQUEST_MONTHS} months by HTTP status.",
            _provider_errors,
        ),
        _spec(
            "provider_cache",
            "Cached answers by provider",
            "bars",
            "entries",
            "providers",
            "Provider answers in the cache, by provider.",
            _provider_cache,
        ),
        _spec(
            "provider_cache_freshness",
            "Cache freshness",
            "segmented",
            "entries",
            "providers",
            "Provider answers in the cache, fresh and expired.",
            _provider_cache_freshness,
        ),
    )
)

TABS: Final[tuple[AnalyticsTab, ...]] = (
    AnalyticsTab(
        "overview",
        "Overview",
        (
            "library_kpis",
            "tracks_by_decade",
            "albums_by_genre",
            "tracks_by_length",
            "tracks_by_format",
            "artists_by_debut_decade",
            "changes_by_month",
        ),
        "The Library at a glance and the charts people ask for most.",
        group="overview",
    ),
    AnalyticsTab(
        "collection",
        "Growth and storage",
        ("library_kpis", "library_size_over_time", "first_scanned_by_month", "storage_by_folder"),
        "How big the Library is, how it grew and where the space goes.",
        group="collection",
    ),
    AnalyticsTab(
        "formats",
        "Formats & quality",
        (
            "tracks_by_format",
            "bytes_by_format",
            "lossless_share",
            "tracks_by_bitrate",
            "tracks_by_sample_rate",
            "tracks_by_channels",
        ),
        "File formats, bit rates, sample rates and the lossless share.",
        group="collection",
    ),
    AnalyticsTab(
        "lengths",
        "Lengths",
        ("length_kpis", "tracks_by_length", "longest_tracks"),
        "How long the tracks are.",
        group="collection",
    ),
    AnalyticsTab(
        "time",
        "Time",
        ("tracks_by_decade", "tracks_by_year", "albums_by_decade"),
        "Release years and decades.",
        group="collection",
    ),
    AnalyticsTab(
        "genres",
        "Genres",
        ("genre_kpis", "albums_by_genre", "tracks_by_genre"),
        "The genres of tracks and albums.",
        group="collection",
    ),
    AnalyticsTab(
        "artists",
        "Artists & albums",
        (
            "artists_by_debut_decade",
            "artists_by_decade",
            "top_artists",
            "album_completeness",
            "compilations",
        ),
        "Artists by decade, the largest artists, complete albums and compilations.",
        group="collection",
    ),
    AnalyticsTab(
        "health",
        "Health",
        (
            "identification",
            "covers",
            "cover_sizes",
            "missing_fields",
            "recording_confidence",
            "fingerprints",
            "audio_check",
            "decode_check",
            "audio_origin",
            "duplicate_kpis",
            "health_over_time",
            "backlog_over_time",
        ),
        "How complete and correct the tags are, and how that changes.",
        group="quality",
    ),
    AnalyticsTab(
        "changes",
        "Changes",
        (
            "change_kpis",
            "changes_by_month",
            "changes_by_week",
            "moves_by_month",
            "removals_by_month",
        ),
        "The changes applied to the Library over time.",
        group="changes_and_services",
    ),
    AnalyticsTab(
        "plex",
        "Plex",
        ("plex_syncs_by_month", "plex_repairs"),
        "Plex syncs and the repairs BeatNeat made in Plex.",
        group="changes_and_services",
    ),
    AnalyticsTab(
        "providers",
        "Providers",
        (
            "provider_lookups",
            "provider_outcomes",
            "provider_requests_by_month",
            "provider_errors",
            "provider_cache",
            "provider_cache_freshness",
        ),
        "Online lookups, their outcomes and the provider cache.",
        group="changes_and_services",
    ),
)
TAB_IDS: Final[tuple[str, ...]] = tuple(tab.tab for tab in TABS)


def tab(tab_id: str) -> AnalyticsTab:
    for item in TABS:
        if item.tab == tab_id:
            return item
    raise ValueError(f"Unknown Analytics tab: {tab_id!r}. Tabs: " + ", ".join(TAB_IDS) + ".")


# What an empty figure says (instead of an empty chart).
EMPTY_NOTES: Final[dict[str, str]] = {
    "changes_by_month": f"No changes were applied in the last {CHANGE_MONTHS} months.",
    "changes_by_week": f"No changes were applied in the last {CHANGE_WEEKS} weeks.",
    "moves_by_month": f"No file was moved or renamed in the last {CHANGE_MONTHS} months.",
    "removals_by_month": (
        f"No file was moved to the Recycle Bin in the last {CHANGE_MONTHS} months."
    ),
    "change_kpis": "No changes have been applied yet.",
    "plex_syncs_by_month": f"No Plex sync in the last {CHANGE_MONTHS} months.",
    "plex_repairs": "No repairs in Plex yet.",
    "decode_check": (
        "No file was checked by a full decode yet. Run Tools > Full decode check to find damage "
        "inside the audio."
    ),
    "provider_lookups": (
        "No provider lookups yet. They run when you identify tracks with online lookups allowed."
    ),
    "provider_outcomes": (
        "No provider lookups yet. They run when you identify tracks with online lookups allowed."
    ),
    "provider_requests_by_month": f"No provider requests in the last {REQUEST_MONTHS} months.",
    "provider_errors": f"No failed provider requests in the last {REQUEST_MONTHS} months.",
    "provider_cache": "The provider cache is empty.",
    "provider_cache_freshness": "The provider cache is empty.",
}


def _empty_note(spec: MetricSpec, filters: AnalyticsFilters) -> str:
    if spec.metric in EMPTY_NOTES:
        return EMPTY_NOTES[spec.metric]
    if spec.filtered and filters.active:
        return "No tracks match the filters. Clear a filter to see more."
    if spec.filtered:
        return "No tracks yet. Add your music folder in Library and scan it."
    return "Nothing to show yet."


def _begin_read(session: Session) -> None:
    with suppress(Exception):
        session.connection().exec_driver_sql("BEGIN")


# Only disposable read worker processes map a local database. A mapped I/O failure must
# never end the desktop or the automation server.


def _local_database(connection: Connection) -> bool:
    return local_database(connection, platform=sys.platform)


@contextmanager
def _mapped(session: Session) -> Iterator[None]:
    """Map a local database for one worker read and restore this exact connection."""

    if not in_worker_process() or isinstance(session.get_bind(), Connection):
        yield
        return
    connection = session.connection()
    previous: int | None = None
    if _local_database(connection):
        with suppress(Exception):
            previous = int(connection.exec_driver_sql("PRAGMA mmap_size").scalar_one())
            connection.exec_driver_sql(f"PRAGMA mmap_size={MMAP_LIMIT_BYTES}")
    try:
        yield
    finally:
        if previous is not None:
            # End the read without returning the connection to the pool. A session rollback
            # would return it, so the next checkout could restore somebody else's mapping.
            restored = False
            with suppress(Exception):
                connection.rollback()
                restored = (
                    connection.exec_driver_sql(f"PRAGMA mmap_size={previous}").scalar_one()
                    == previous
                )
            if not restored:
                with suppress(Exception):
                    connection.invalidate()


def compute_metrics(
    session_factory: sessionmaker[Session],
    metric_ids: Sequence[str],
    filters: AnalyticsFilters | None = None,
    *,
    now: datetime | None = None,
    shared: SharedReads | None = None,
    count_tracks: bool = False,
) -> AnalyticsResult:
    """Compute ``metric_ids`` in one read transaction (read-only; never writes). ``shared``:
    what reads of the same library share until the next write (``SharedReads``)."""

    unknown = [metric for metric in metric_ids if metric not in METRICS]
    if unknown:
        raise ValueError("Unknown Analytics metric: " + ", ".join(unknown))
    if len(metric_ids) > MAX_METRICS:
        raise ValueError(f"Ask for at most {MAX_METRICS} metrics at once.")
    chosen = AnalyticsFilters() if filters is None else filters
    moment = now or datetime.now(UTC)
    started = time.perf_counter()
    results: list[MetricResult] = []
    wanted = tuple(dict.fromkeys(metric_ids))
    parts = {part for metric in wanted for part in METRICS[metric].parts}
    # Count tracks once, in the same filtered read as the figures. A cube already
    # supplies this total. Adding up bars would double-count multi-genre tracks.
    count_part = None
    if count_tracks and chosen.active:
        count_part = (
            "totals" if "totals" in parts or parts.intersection(_CUBE_KEYS) else "track_count"
        )
        parts.add(count_part)
    # Mapping a large file costs about 0.1 s: only the reads that scan a table are mapped.
    scans = bool(parts) or any(METRICS[metric].source == "providers" for metric in wanted)
    with session_factory() as session, _mapped(session) if scans else nullcontext():
        _begin_read(session)
        ctx = _Context(
            session,
            chosen,
            moment,
            parts,
            factory=session_factory,
            shared=shared,
            metric_ids=wanted,
        )
        for metric in wanted:
            spec = METRICS[metric]
            result = spec.compute(ctx, spec)
            if result.empty and not result.note:
                result = replace(result, note=_empty_note(spec, chosen))
            results.append(result)
        tracks = int(_number(ctx.first(count_part), 0)) if count_part else None
    return AnalyticsResult(
        metrics=tuple(results),
        filters=chosen,
        read_at=moment,
        elapsed_milliseconds=max(0, round((time.perf_counter() - started) * 1000)),
        filtered_tracks=tracks,
    )


def compute_tab(
    session_factory: sessionmaker[Session],
    tab_id: str,
    filters: AnalyticsFilters | None = None,
    *,
    now: datetime | None = None,
    shared: SharedReads | None = None,
) -> AnalyticsResult:
    return compute_metrics(
        session_factory, tab(tab_id).metrics, filters, now=now, shared=shared, count_tracks=True
    )


# ---- the filter row's choices -----------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class FilterOptions:
    folders: tuple[tuple[str, int], ...]
    # Each genre once, as its most common spelling; junk genres are left out (they are no genre).
    genres: tuple[tuple[str, int], ...]
    year_range: tuple[int, int] | None
    # The tracks with no genre or a junk one (the "No genre" choice).
    no_genre: int = 0

    def document(self) -> dict[str, Any]:
        return {
            "folders": [{"path": path, "tracks": count} for path, count in self.folders],
            "genres": [{"genre": genre, "tracks": count} for genre, count in self.genres],
            "no_genre": self.no_genre,
            "years": None
            if self.year_range is None
            else {"first": self.year_range[0], "last": self.year_range[1]},
        }


MAX_FOLDER_OPTIONS: Final = 300
MAX_GENRE_OPTIONS: Final = 300


def _below_counts(
    groups: Iterable[tuple[str, str, float, float]], roots: Sequence[tuple[str, str]]
) -> tuple[dict[str, int], dict[str, int]]:
    """The tracks below each root and each folder directly below a root, from ``top_folder``'s
    groups (key, spelling, bytes, tracks), as the Folders filter keeps them (every track below
    the folder).

    0.8.61: a track counts for every root it is below and for the folder directly below each
    of them; before, it counted only for its innermost root, so with nested roots an outer root
    or one of its folders said fewer tracks than choosing it then showed."""

    root_counts = {label: 0 for _key, label in roots}
    folder_counts: dict[str, int] = {}
    for key_text, path, _bytes, count in groups:
        if key_text.startswith(LOOSE_KEY):
            continue
        number = int(count)
        for root_key, root_label in roots:
            if key_text != root_key and not key_text.startswith(root_key + os.sep):
                continue
            root_counts[root_label] = root_counts.get(root_label, 0) + number
            if key_text == root_key:
                continue
            cut = key_text.find(os.sep, len(root_key) + 1)
            folder = key_text if cut < 0 else key_text[:cut]
            label = path[: len(folder)]
            folder_counts[label] = folder_counts.get(label, 0) + number
    return root_counts, folder_counts


def filter_options(
    session_factory: sessionmaker[Session],
    *,
    shared: SharedReads | None = None,
    filters: AnalyticsFilters | None = None,
    choices: FilterOptions | None = None,
) -> FilterOptions:
    """The roots and the folders below them, the genres and the year range (read-only): one scan
    of the Library's tracks (0.8.8; before, every path was read into Python). ``shared``: the
    whole Library's genre split, when a tab read it since the last write (0.8.61)."""

    if filters is not None and filters.active:
        return _filtered_choices(
            session_factory,
            filters.for_library(),
            choices or filter_options(session_factory, shared=shared),
        )
    c = InventoryRecordModel
    with session_factory() as session, _mapped(session):
        _begin_read(session)
        base = library_filter(session)
        junk = junk_genres_in(session)
        roots = _root_keys(base)
        share_key = _genre_share_key(base, junk)
        kept = None if shared is None else shared.genre_rows(share_key)
        year = known_year(c)
        folder = top_folder(c, roots) if roots else null()
        spelling = folder_spelling(folder, c.path) if roots else null()
        source: FromClause = c.__table__
        scope = scope_expressions(base, c)
        genres: list[Select[Any]] = []
        if kept is None:
            # Share one scan with the genre counts. Materialize folder spellings and years
            # for the aggregates, keeping full track paths out of the temporary rows.
            rows = (
                select(
                    c.id.label("id"),
                    genre_list(c).label("genre_list"),
                    genre_several(c).label("genre_several"),
                    year.label("year"),
                    folder.label("folder"),
                    spelling.label("spelling"),
                )
                .where(*scope)
                .cte("analytics_rows")
                .prefix_with("MATERIALIZED")
            )
            source = rows
            scope = []
            year, folder, spelling = rows.c.year, rows.c.folder, rows.c.spelling
            genres = genre_track_counts("genres", rows, junk)

        # The year range comes from the same groups as the folder counts. With the genre
        # counts already available, SQLite can aggregate directly from the inventory.
        groups = (
            select(
                *_arm(
                    "folders",
                    key=folder,
                    label=spelling,
                    values=(literal(0), func.count(), func.min(year), func.max(year)),
                )
            )
            .select_from(source)
            .where(*scope)
        )
        if roots:
            groups = groups.group_by(folder, spelling)
        statement = union_all(*genres, groups) if genres else groups
        found: dict[str, list[_Row]] = {"genres": [], "folders": []}
        for row in session.execute(statement):
            found[str(row[0])].append(tuple(row[1:]))
    if kept is not None:
        found["genres"] = kept
    elif shared is not None:
        shared.keep_genre_rows(share_key, found["genres"])
    named, none, _junk = fold_genre_counts(found["genres"], junk)
    no_genre = int(none)
    folded = [(genre, int(tracks)) for genre, tracks in named]
    folded.sort(key=lambda item: (-item[1], item[0]))
    genre_options = tuple(folded[:MAX_GENRE_OPTIONS])
    root_counts, folder_counts = _below_counts(_folder_groups(found["folders"]), roots)
    others = sorted(folder_counts.items(), key=lambda item: item[0].casefold())[:MAX_FOLDER_OPTIONS]
    # The roots in the Library's order (the scope's), then the folders below them.
    root_labels = [str(root.path).rstrip("\\/") for root in base.scope_roots]
    folders = tuple((label, root_counts.get(label, 0)) for label in root_labels) + tuple(others)
    first = min((int(row[5]) for row in found["folders"] if row[5] is not None), default=None)
    last = max((int(row[6]) for row in found["folders"] if row[6] is not None), default=None)
    year_range = None if first is None or last is None else (first, last)
    return FilterOptions(
        folders=folders, genres=genre_options, year_range=year_range, no_genre=no_genre
    )


def _filtered_choices(
    factory: sessionmaker[Session],
    filters: AnalyticsFilters,
    choices: FilterOptions,
) -> FilterOptions:
    """Count each menu within the other choices. Keep zeroes and the original spellings."""
    folders, genres, no_genre = choices.folders, choices.genres, choices.no_genre
    c = InventoryRecordModel
    with factory() as session, _mapped(session):
        _begin_read(session)
        base = library_filter(session)
        junk = junk_genres_in(session)
        scope = scope_expressions(base, c)
        roots = _root_keys(base)
        if roots and (filters.genres or filters.has_range):
            folder = top_folder(c, roots)
            spelling = folder_spelling(folder, c.path)
            counts = (
                select(folder, spelling, func.count())
                .where(*scope, *filters_expressions(c, replace(filters, folders=()), junk))
                .group_by(folder, spelling)
            )
            root_counts, below = _below_counts(
                _folder_groups(
                    (key, label, None, 0, count) for key, label, count in session.execute(counts)
                ),
                roots,
            )
            by_path = {
                os.path.normcase(path): count for path, count in {**below, **root_counts}.items()
            }
            folders = tuple((path, by_path.get(os.path.normcase(path), 0)) for path, _ in folders)
        if filters.folders or filters.has_range:
            rows = (
                select(
                    c.id.label("id"),
                    genre_list(c).label("genre_list"),
                    genre_several(c).label("genre_several"),
                )
                .where(*scope, *filters_expressions(c, replace(filters, genres=()), junk))
                .cte("menu_tracks")
                .prefix_with("MATERIALIZED")
            )
            statement = union_all(*genre_track_counts("genres", rows, junk))
            named, none, _ = fold_genre_counts(
                [tuple(row[1:]) for row in session.execute(statement)], junk
            )
            by_key = {spelling_key(name): int(count) for name, count in named}
            genres = tuple((name, by_key.get(spelling_key(name), 0)) for name, _ in genres)
            no_genre = int(none)
    return replace(choices, folders=folders, genres=genres, no_genre=no_genre)


def catalog_document() -> dict[str, Any]:
    """Every tab and metric, and the figures left out with the reason (``analytics.catalog``)."""

    return {
        "tabs": [
            {
                "tab": item.tab,
                "group": item.group,
                "title": item.title,
                "description": item.description,
                "metrics": list(item.metrics),
            }
            for item in TABS
        ],
        "metrics": [spec.document() for spec in METRICS.values()],
        "left_out": [{"figure": figure, "reason": reason} for figure, reason in LEFT_OUT],
    }


# ---- Home's library health ---------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class HealthShare:
    """One meter: a count of the tracks, its share and the change since the week before."""

    key: str
    label: str
    count: int
    tracks: int
    # Percentage points since the baseline snapshot (None without one).
    change_points: float | None = None

    @property
    def percent(self) -> float | None:
        return None if not self.tracks else self.count / self.tracks * 100


@dataclass(frozen=True, slots=True)
class HomeHealth:
    """Home's library health (``read_home_health``)."""

    snapshot_at: datetime | None
    tracks: int
    shares: tuple[HealthShare, ...]
    # (format key, tracks), the two largest then "other".
    formats: tuple[tuple[str, int], ...]
    # (Monday, changes) for each of the last HOME_WEEKS weeks, oldest first.
    weekly_changes: tuple[tuple[date, int], ...]
    # The baseline's time and whether it is a full trend period before the latest.
    baseline_at: datetime | None = None
    baseline_complete: bool = False
    lossless_share: HealthShare | None = None
    baseline_tracks: int | None = None
    recent_changes: int | None = None
    trend_days: int = HOME_TREND_DAYS

    @property
    def has_snapshot(self) -> bool:
        return self.snapshot_at is not None


def read_home_health(
    session_factory: sessionmaker[Session],
    *,
    now: datetime | None = None,
    weeks: int = HOME_WEEKS,
    trend_days: int = HOME_TREND_DAYS,
) -> HomeHealth:
    """The latest snapshot's shares and formats, their change since the snapshot ``trend_days``
    before it, and the changes per week from the journals (read-only)."""

    moment = now or datetime.now(UTC)
    local = moment.astimezone()
    cutoff = local - timedelta(days=trend_days)
    first = week_start(local.date()) - timedelta(weeks=weeks - 1)
    mondays = tuple(first + timedelta(weeks=index) for index in range(weeks))
    starts = sorted(
        {cutoff, *(datetime.combine(day, datetime.min.time()).astimezone() for day in mondays)}
    )
    with session_factory() as session:
        _begin_read(session)
        repository = LibraryStatisticsRepository(session)
        latest = repository.latest(payload=True)
        baseline = None
        if latest is not None:
            baseline = repository.latest_at_or_before(
                latest.taken_at - timedelta(days=trend_days), payload=True
            )
            if baseline is None:
                oldest = repository.oldest(payload=True)
                baseline = None if oldest is None or oldest.id == latest.id else oldest
        changes = change_counts(session, starts=starts)
        session.rollback()
    week_counts = dict.fromkeys(mondays, 0)
    recent = 0
    for start, counts in zip(starts, changes, strict=True):
        total = change_total(counts)
        monday = week_start(start.astimezone().date())
        if monday in week_counts:
            week_counts[monday] += total
        if start >= cutoff:
            recent += total
    weekly_changes = tuple(week_counts.items())
    if latest is None:
        return HomeHealth(
            None, 0, (), (), weekly_changes, recent_changes=recent, trend_days=trend_days
        )
    metrics = (latest.payload or {}).get("metrics") or {}
    then = ((baseline.payload or {}).get("metrics") or {}) if baseline is not None else None
    tracks = int(latest.track_count)

    def value(document: Mapping[str, Any] | None, *path: str) -> int | None:
        current: Any = document
        for part in path:
            if not isinstance(current, Mapping):
                return None
            current = current.get(part)
        return int(current) if isinstance(current, int | float) else None

    def share(key: str, label: str, path: tuple[str, str]) -> HealthShare:
        count = value(metrics, *path) or 0
        change: float | None = None
        if baseline is not None and then is not None and baseline.track_count:
            before = value(then, *path)
            if before is not None and tracks:
                change = round(count / tracks * 100 - before / baseline.track_count * 100, 1)
        return HealthShare(key, label, count, tracks, change)

    shares = tuple(
        share(key, label, path)
        for key, label, path in (
            ("identified", "Identified", ("identification", "identified")),
            ("with_cover", "With a cover", ("covers", "with_cover")),
            ("fingerprinted", "Fingerprinted", ("identification", "fingerprinted")),
        )
    )
    counts = (metrics.get("formats") or {}).get("counts") or {}
    ranked = sorted(
        ((str(name), int(count)) for name, count in counts.items() if isinstance(count, int)),
        key=lambda item: (-item[1], item[0]),
    )
    formats = tuple(ranked[:2])
    rest = sum(count for _name, count in ranked[2:])
    if rest:
        formats += (("other", rest),)

    def lossless(document: Mapping[str, Any]) -> int:
        values = (document.get("formats") or {}).get("counts") or {}
        return sum(
            int(count)
            for name, count in values.items()
            if name in LOSSLESS_FORMATS and isinstance(count, int)
        )

    lossless_count = lossless(metrics)
    lossless_delta = (
        None
        if not then or baseline is None or not baseline.track_count or not tracks
        else round((lossless_count / tracks - lossless(then) / baseline.track_count) * 100, 1)
    )
    return HomeHealth(
        snapshot_at=latest.taken_at,
        tracks=tracks,
        shares=shares,
        formats=formats,
        weekly_changes=weekly_changes,
        baseline_tracks=None if baseline is None else int(baseline.track_count),
        recent_changes=recent,
        trend_days=trend_days,
        lossless_share=HealthShare(
            "lossless", "Lossless formats", lossless_count, tracks, lossless_delta
        ),
        baseline_at=None if baseline is None else baseline.taken_at,
        baseline_complete=baseline is not None
        and baseline.taken_at <= latest.taken_at - timedelta(days=trend_days),
    )


__all__ = [
    "LEFT_OUT",
    "METRICS",
    "TABS",
    "TAB_IDS",
    "AnalyticsResult",
    "AnalyticsTab",
    "FilterOptions",
    "HealthShare",
    "HomeHealth",
    "MetricResult",
    "MetricRow",
    "MetricSeries",
    "MetricSpec",
    "catalog_document",
    "change_counts",
    "change_total",
    "changes_per_month",
    "changes_per_week",
    "compute_metrics",
    "compute_tab",
    "day_label",
    "decade_label",
    "filter_options",
    "format_label",
    "junk_genres_in",
    "month_label",
    "most_common_spelling",
    "outcome_of",
    "percent_text",
    "read_home_health",
    "spelling_groups",
    "spelling_key",
    "tab",
    "week_start",
]
