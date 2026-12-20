"""What an Analytics figure covers and which tracks one of its bars stands for (0.8.6).

``AnalyticsFilters`` is the filter row above the charts (folders, genres, years): it scopes every
figure computed from the Library's tracks. ``AnalyticsFacet`` names one bar or segment of a chart
(a dimension and one of its values, such as the format ``flac`` or the decade ``1980``), and
``AnalyticsSlice`` joins the two: the tracks a chart's drill-down opens in Library. The SQL that
computes a figure and the SQL that lists its tracks come from the same expressions
(``db/analytics_expressions``), so a bar's count and the tracks it opens always agree.

A junk genre (``junk_genres``; "BadMusic" by default) is never a real genre:
Analytics counts its tracks as "No genre" (0.8.21), in the figures and in the tracks a
drill-down opens alike.

0.8.61: a slice can hold several marks of one chart (Ctrl+click, or Cmd+click on a Mac, in a
chart): ``facets``. The Library lists the tracks of any of them: the facets of one dimension
combine with OR (the 1950s or the 1960s), those of different dimensions with AND. ``level``
says what the chart counted (tracks, albums or artists), so the Library can say how many albums
or artists its rows hold, and ``facet_labels`` name each facet for its removable chip.

These are plain values: validating them never reads the database.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Final, Literal

from beatneat.domain.genre_policy import DEFAULT_JUNK_GENRES as _GENRE_POLICY_JUNK

# The facet dimensions a drill-down can name (``db/analytics_expressions.facet_expression``).
FACET_DIMENSIONS: Final[frozenset[str]] = frozenset(
    {
        "format",
        "bitrate_band",
        "length_band",
        "sample_rate",
        "channels",
        "lossless",
        "decade",
        "year",
        "genre",
        "album_genre",
        "artist",
        "artist_debut_decade",
        "album_completeness",
        "compilation",
        "identification",
        "fingerprint",
        "integrity",
        "cover",
        "has_cover",
        # 0.8.37 (part LE): the embedded cover's shorter side, from the stored cover facts.
        "cover_size",
        "missing",
        "confidence",
        "folder",
        # 0.8.61: Storage by folder's own bar: the tracks whose folder directly below their
        # (innermost) Library root is this one (``folder`` is every track below a folder,
        # nested roots included, as the filter row's Folders choose).
        "top_folder",
        # 0.8.61: whether a track has a known length (``yes``/``no``): the tracks an average or
        # a median length is computed from.
        "timed",
        "track",
        "first_scanned_month",
        # Genres over time (unreleased): one mark of its figures, the mark's compact JSON
        # (``domain/genre_marks.GenreMark``; ``db/genre_history_expressions``).
        "genre_mark",
    }
)
# 0.8.61: what a chart counted, so the Library can count the same items among its rows.
SLICE_LEVELS: Final[frozenset[str]] = frozenset({"tracks", "albums", "artists"})
# 0.8.61: the most marks one multi-selection may open (a release-year chart has ~230 points).
MAX_FACETS: Final = 256
# The fields the "missing" facet can name (a track without that tag, or without a cover).
MISSING_FIELDS: Final[tuple[str, ...]] = (
    "title",
    "artist",
    "album",
    "album_artist",
    "year",
    "genre",
    "track_number",
    "cover",
)
# The junk-genre rule: these genres are junk, never a real genre, and Analytics
# counts them as no genre. The ``junk_genres`` setting names them; without it, the genre rules'
# own default (domain/genre_policy.py), so Analytics and the writes can never disagree.
DEFAULT_JUNK_GENRES: Final[tuple[str, ...]] = _GENRE_POLICY_JUNK
NO_GENRE_LABEL: Final = "No genre"
MAX_FILTER_VALUES: Final = 64
MAX_TEXT_LENGTH: Final = 1_024
FIRST_YEAR: Final = 1800
LAST_YEAR: Final = 2100

# A track has one year for each of the first three choices. Its plays can span many years.
type DateBasis = Literal["release", "original", "added", "played"]
TRACK_BASES: Final[tuple[DateBasis, ...]] = ("release", "original", "added")
DATE_BASES: Final[tuple[DateBasis, ...]] = (*TRACK_BASES, "played")


def _texts(values: object, name: str) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise TypeError(f"Analytics {name} must be an immutable tuple of text.")
    if len(values) > MAX_FILTER_VALUES:
        raise ValueError(f"Analytics filters take at most {MAX_FILTER_VALUES} {name}.")
    cleaned: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError(f"Analytics {name} must be text.")
        text = value.strip()
        if "\x00" in text or len(text) > MAX_TEXT_LENGTH:
            raise ValueError(f"An analytics {name[:-1]} is invalid or too long.")
        if name == "folders" and not text:
            raise ValueError("An analytics folder must not be empty.")
        cleaned.append(text)
    return tuple(dict.fromkeys(cleaned))


def _year(value: object, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Analytics {name} must be a whole year.")
    if not FIRST_YEAR <= value <= LAST_YEAR:
        raise ValueError(f"Analytics {name} must be from {FIRST_YEAR} to {LAST_YEAR}.")
    return value


def _four_digits(text: str) -> int | None:
    return int(text) if len(text) == 4 and text.isascii() and text.isdigit() else None


def release_year(year: object, date: object, last_year: int) -> int | None:
    """0.8.61: the release year Analytics counts a track under (``known_year``'s rule, for the
    Library's Year column): the year tag when it is from ``FIRST_YEAR`` to ``last_year``, else
    the date tag's first four digits ("1957-06-01"), else its last four ("8/6/2015", "July 27,
    2010"), each in that range; None when none is."""

    def in_range(value: int | None) -> int | None:
        return value if value is not None and FIRST_YEAR <= value <= last_year else None

    tagged = year if isinstance(year, int) and not isinstance(year, bool) else None
    found = in_range(tagged)
    if found is None and isinstance(date, str) and date:
        found = in_range(_four_digits(date[:4])) or in_range(_four_digits(date[-4:]))
    return found


def junk_genres_of(settings: object) -> tuple[str, ...]:
    """The junk genres ``settings`` names (its ``junk_genres``: a list, or text separated by
    commas or semicolons), else ``DEFAULT_JUNK_GENRES``. An empty list means none."""

    value = getattr(settings, "junk_genres", None)
    if value is None:
        return DEFAULT_JUNK_GENRES
    items = value.replace(";", ",").split(",") if isinstance(value, str) else value
    try:
        names = [str(item).strip() for item in items]
    except TypeError:
        return DEFAULT_JUNK_GENRES
    return tuple(dict.fromkeys(name for name in names if name and "\x00" not in name))


@dataclass(frozen=True, slots=True)
class AnalyticsFilters:
    """The filter row: folders (a track is in when it is below one), genres (compared without
    regard to ASCII case, as the charts group them; ``""`` is "no genre") and a range of
    years. A range leaves out the tracks with no known year for that choice."""

    folders: tuple[str, ...] = ()
    genres: tuple[str, ...] = ()
    year_from: int | None = None
    year_to: int | None = None
    year_by: DateBasis = "release"

    def __post_init__(self) -> None:
        object.__setattr__(self, "folders", _texts(self.folders, "folders"))
        object.__setattr__(self, "genres", _texts(self.genres, "genres"))
        year_from = _year(self.year_from, "year_from")
        year_to = _year(self.year_to, "year_to")
        if self.year_by not in DATE_BASES:
            raise ValueError("Analytics year_by must be release, original, added or played.")
        if year_from is not None and year_to is not None and year_from > year_to:
            raise ValueError("Analytics year_from must not be after year_to.")
        object.__setattr__(self, "year_from", year_from)
        object.__setattr__(self, "year_to", year_to)

    @property
    def active(self) -> bool:
        return bool(self.folders or self.genres or self.has_range)

    @property
    def has_range(self) -> bool:
        return self.year_from is not None or self.year_to is not None

    def without_years(self) -> AnalyticsFilters:
        """The source for a year strip or a chart that takes its own year span."""

        if self.year_by == "release" and not self.has_range:
            return self
        return AnalyticsFilters(folders=self.folders, genres=self.genres)

    def for_library(self) -> AnalyticsFilters:
        """A track chart's filters and cache key. Only plays have a year played."""

        if self.year_by == "played" or not self.has_range:
            return self.without_years()
        return self

    def document(self) -> dict[str, object]:
        return {
            "folders": list(self.folders),
            "genres": list(self.genres),
            "year_from": self.year_from,
            "year_to": self.year_to,
            "year_by": self.year_by,
        }


@dataclass(frozen=True, slots=True)
class AnalyticsFacet:
    """One bar or segment: a dimension (``FACET_DIMENSIONS``) and one of its values."""

    dimension: str
    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.dimension, str) or self.dimension not in FACET_DIMENSIONS:
            raise ValueError(f"Unknown analytics facet dimension: {self.dimension!r}")
        if not isinstance(self.value, str):
            raise ValueError("An analytics facet value must be text.")
        value = self.value.strip()
        if "\x00" in value or len(value) > MAX_TEXT_LENGTH:
            raise ValueError("An analytics facet value is invalid or too long.")
        if self.dimension == "missing" and value not in MISSING_FIELDS:
            raise ValueError(f"Unknown missing field: {value!r}")
        if self.dimension == "track" and not value.isdigit():
            raise ValueError("A track facet names one inventory id.")
        object.__setattr__(self, "value", value)

    def document(self) -> dict[str, str]:
        return {"dimension": self.dimension, "value": self.value}


@dataclass(frozen=True, slots=True)
class AnalyticsSlice:
    """The tracks one drill-down opens: the filters, and one facet or several (or none: every
    track the filters keep). ``label`` is how the Library names the slice ("Format: FLAC").
    ``junk_genres`` are the genres the chart counted as no genre (the ``junk_genres`` setting).

    0.8.61: ``facets`` are every mark of a multi-selection; ``facet`` alone is a one-mark slice,
    and after validation ``facet`` is always the first of ``facets``. A track is in when, for
    each dimension the facets name, it matches one of that dimension's facets (``by_dimension``).
    ``facet_labels`` name the facets in order (the Library's removable chips), ``chart`` is the
    chart's title and ``level`` what it counted (``SLICE_LEVELS``).

    0.8.64: ``played`` holds the tracks of each By year played mark (a ``genre_mark`` facet of
    kind ``played``): (the facet's value, its track ids), as the figure (or the application,
    from the plays copies) gave them; the plays live outside the database."""

    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    facet: AnalyticsFacet | None = None
    label: str = ""
    junk_genres: tuple[str, ...] = DEFAULT_JUNK_GENRES
    facets: tuple[AnalyticsFacet, ...] = ()
    facet_labels: tuple[str, ...] = ()
    chart: str = ""
    level: str = "tracks"
    played: tuple[tuple[str, tuple[int, ...]], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.played, tuple) or not all(
            isinstance(item, tuple)
            and len(item) == 2
            and isinstance(item[0], str)
            and isinstance(item[1], tuple)
            and all(isinstance(track, int) and not isinstance(track, bool) for track in item[1])
            for item in self.played
        ):
            raise TypeError("An analytics slice's played tracks are (value, track ids) pairs.")
        if not isinstance(self.filters, AnalyticsFilters):
            raise TypeError("An analytics slice needs AnalyticsFilters.")
        if self.facet is not None and not isinstance(self.facet, AnalyticsFacet):
            raise TypeError("An analytics slice facet must be an AnalyticsFacet.")
        if not isinstance(self.facets, tuple) or not all(
            isinstance(item, AnalyticsFacet) for item in self.facets
        ):
            raise TypeError("An analytics slice's facets must be a tuple of AnalyticsFacet.")
        if not isinstance(self.facet_labels, tuple):
            raise TypeError("An analytics slice's facet labels must be a tuple of text.")
        for text in (self.label, self.chart, *self.facet_labels):
            if not isinstance(text, str) or len(text) > MAX_TEXT_LENGTH:
                raise ValueError("An analytics slice label is invalid or too long.")
        if not isinstance(self.level, str) or self.level not in SLICE_LEVELS:
            raise ValueError("An analytics slice counts tracks, albums or artists.")
        if not isinstance(self.junk_genres, tuple) or not all(
            isinstance(name, str) for name in self.junk_genres
        ):
            raise TypeError("An analytics slice's junk genres must be a tuple of text.")
        # ``facets`` (labelled by ``facet_labels``, else by their values), after ``facet`` when
        # it is not one of them (a one-facet slice: ``facet`` and its label); once each, in order.
        if self.facets:
            names = self.facet_labels + ("",) * len(self.facets)
            given = list(zip(self.facets, names, strict=False))
            if self.facet is not None and self.facet not in self.facets:
                given.insert(0, (self.facet, ""))
        elif self.facet is not None:
            given = [(self.facet, self.facet_labels[0] if self.facet_labels else "")]
        else:
            given = []
        merged: dict[AnalyticsFacet, str] = {}
        for item, name in given:
            merged.setdefault(item, name or item.value)
        if len(merged) > MAX_FACETS:
            raise ValueError(f"An analytics slice opens at most {MAX_FACETS} marks.")
        object.__setattr__(self, "facets", tuple(merged))
        object.__setattr__(self, "facet_labels", tuple(merged.values()))
        object.__setattr__(self, "facet", next(iter(merged), None))
        object.__setattr__(self, "junk_genres", junk_genres_of(self))

    @property
    def active(self) -> bool:
        return bool(self.facets) or self.filters.active

    def played_tracks(self) -> dict[str, tuple[int, ...]]:
        """0.8.64: each played mark's tracks by its facet value (see the class)."""

        return dict(self.played)

    def by_dimension(self) -> dict[str, tuple[AnalyticsFacet, ...]]:
        """The facets grouped by dimension, in order (each group combines with OR)."""

        groups: dict[str, list[AnalyticsFacet]] = {}
        for item in self.facets:
            groups.setdefault(item.dimension, []).append(item)
        return {dimension: tuple(items) for dimension, items in groups.items()}

    def without_facet(self, item: AnalyticsFacet) -> AnalyticsSlice:
        """This slice less one facet (its chip removed)."""

        kept = [
            (facet, name)
            for facet, name in zip(self.facets, self.facet_labels, strict=True)
            if facet != item
        ]
        return replace(
            self,
            facet=None,
            facets=tuple(facet for facet, _name in kept),
            facet_labels=tuple(name for _facet, name in kept),
        )

    def with_filters(self, filters: AnalyticsFilters) -> AnalyticsSlice:
        """This slice with other filter-row filters (a filter's chip removed)."""

        return replace(self, facet=None, filters=filters)

    def document(self) -> dict[str, object]:
        return {
            "filters": self.filters.document(),
            "facet": None if self.facet is None else self.facet.document(),
            "facets": [item.document() for item in self.facets],
            "label": self.label,
            "level": self.level,
        }


def drill_facets(drill: Mapping[str, object]) -> tuple[tuple[AnalyticsFacet, ...], tuple[str, ...]]:
    """0.8.61: a Library drill-down's marks and their names: its ``facets`` (a chart's
    multi-selection, each a ``dimension``, ``value`` and ``label``), else its one ``facet``
    named by the drill-down's ``label``."""

    marks = drill.get("facets")
    if isinstance(marks, list) and marks:
        found = [
            (
                AnalyticsFacet(str(mark.get("dimension", "")), str(mark.get("value", ""))),
                str(mark.get("label") or mark.get("value", "")),
            )
            for mark in marks
            if isinstance(mark, dict)
        ]
        return tuple(item for item, _name in found), tuple(name for _item, name in found)
    document = drill.get("facet")
    if isinstance(document, dict):
        facet = AnalyticsFacet(str(document.get("dimension", "")), str(document.get("value", "")))
        return (facet,), (str(drill.get("label") or facet.value),)
    return (), ()


def slice_from_drill(
    drill: Mapping[str, object],
    filters: AnalyticsFilters,
    *,
    label: str = "",
    junk_genres: tuple[str, ...] = DEFAULT_JUNK_GENRES,
) -> AnalyticsSlice:
    """0.8.61: the tracks a chart's Library drill-down opens (one mark or several), with the
    filter row's ``filters``: what the Library lists and what the QC tests count."""

    facets, names = drill_facets(drill)
    level = str(drill.get("level") or "tracks")
    return AnalyticsSlice(
        filters,
        label=label,
        junk_genres=junk_genres,
        facets=facets,
        facet_labels=names,
        chart=str(drill.get("chart", "") or ""),
        level=level if level in SLICE_LEVELS else "tracks",
        played=played_from_drill(drill),
    )


def newer_drill(drill: Mapping[str, object], seen: dict[str, int]) -> bool:
    """0.8.64: whether a chart's drill-down is newer than the last one opened from that chart
    (its ``sequence``; ``seen`` keeps the last per ``chart``), so a slow opening never lands
    after a newer one. A drill-down without a sequence always opens."""

    sequence = drill.get("sequence")
    if isinstance(sequence, bool) or not isinstance(sequence, int):
        return True
    chart = str(drill.get("chart", "") or "")
    if sequence <= seen.get(chart, 0):
        return False
    seen[chart] = sequence
    return True


def played_from_drill(drill: Mapping[str, object]) -> tuple[tuple[str, tuple[int, ...]], ...]:
    """0.8.64: a drill-down's played marks' tracks (``played``: facet value -> track ids)."""

    document = drill.get("played")
    if not isinstance(document, Mapping):
        return ()
    found: list[tuple[str, tuple[int, ...]]] = []
    for value, tracks in document.items():
        if not isinstance(value, str) or not isinstance(tracks, (list, tuple)):
            continue
        found.append(
            (
                value,
                tuple(
                    int(track)
                    for track in tracks
                    if isinstance(track, int) and not isinstance(track, bool)
                ),
            )
        )
    return tuple(found)


def filters_from_document(document: object) -> AnalyticsFilters:
    """``AnalyticsFilters`` from an interface document (``{"folders": [...], ...}``)."""

    if document is None:
        return AnalyticsFilters()
    if not isinstance(document, dict):
        raise ValueError(
            "filters must be an object with folders, genres, year_from, year_to, year_by."
        )
    unknown = set(document) - {"folders", "genres", "year_from", "year_to", "year_by"}
    if unknown:
        raise ValueError("Unknown analytics filter: " + ", ".join(sorted(unknown)))
    folders = document.get("folders") or []
    genres = document.get("genres") or []
    if not isinstance(folders, list) or not isinstance(genres, list):
        raise ValueError("filters.folders and filters.genres must be lists of text.")
    if document.get("year_by") == "played":
        raise ValueError(
            "Library filters count tracks by release, original or added year. "
            "For the year played, use basis played with analytics.genres.series "
            "or analytics.genres.owned_played."
        )
    if document.get("year_by", "release") not in TRACK_BASES:
        raise ValueError("Library filters.year_by must be release, original or added.")
    return AnalyticsFilters(
        folders=tuple(folders),
        genres=tuple(genres),
        year_from=document.get("year_from"),
        year_to=document.get("year_to"),
        year_by=document.get("year_by", "release"),
    )


def facet_from_document(document: object) -> AnalyticsFacet | None:
    if document is None:
        return None
    if not isinstance(document, dict) or set(document) - {"dimension", "value"}:
        raise ValueError("facet must be an object with dimension and value.")
    return AnalyticsFacet(str(document.get("dimension", "")), str(document.get("value", "")))


def facets_from_document(document: object) -> tuple[AnalyticsFacet, ...]:
    """0.8.61: several facets (a list of ``{"dimension", "value"}``; none for an empty list or
    None): the tracks of any of them (OR within a dimension, AND across dimensions)."""

    if document is None:
        return ()
    if not isinstance(document, list) or len(document) > MAX_FACETS:
        raise ValueError(f"facets must be a list of at most {MAX_FACETS} facets.")
    found = (facet_from_document(item) for item in document)
    return tuple(dict.fromkeys(item for item in found if item is not None))


__all__ = [
    "DATE_BASES",
    "DEFAULT_JUNK_GENRES",
    "FACET_DIMENSIONS",
    "FIRST_YEAR",
    "LAST_YEAR",
    "MAX_FACETS",
    "MISSING_FIELDS",
    "NO_GENRE_LABEL",
    "SLICE_LEVELS",
    "TRACK_BASES",
    "AnalyticsFacet",
    "AnalyticsFilters",
    "AnalyticsSlice",
    "DateBasis",
    "drill_facets",
    "facet_from_document",
    "facets_from_document",
    "filters_from_document",
    "junk_genres_of",
    "newer_drill",
    "played_from_drill",
    "release_year",
    "slice_from_drill",
]
