"""Where the "Genres over time" views get their figures (the section's one seam to the data).

:class:`GenresTimeSource` is what the section asks a worker to call: a genre timeline, every
genre's count, the artists to pick from, one artist's albums and songs, and (when the data layer
can) the exact number of tracks a selection opens. ``ui/genres_time_data.py`` adapts the data
layer (``application/genres_over_time.py``) to it; :class:`SyntheticGenresSource` is a
deterministic invented library for tests, screenshots and timings, never shown to a user.

Every call runs on a worker thread and returns frozen figures (``ui/genres_time_models.py``).
"""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final, Protocol

from beatneat.application.genre_history.models import PlayPeriod
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.domain.genre_fingerprints import (
    FINGERPRINT_SPOKES,
    FingerprintPin,
    GenreShape,
)
from beatneat.domain.genre_marks import YearSpan
from beatneat.ui import review_messages as msg
from beatneat.ui.genre_key_wheel import KeyWheelFigure
from beatneat.ui.genres_extras import (
    FactCellView,
    FactGridFigure,
    OwnedPlayedFigure,
    OwnedPlayedRowView,
    PlayedByYearFigure,
    PlayedYearRowView,
)
from beatneat.ui.genres_fingerprints import FingerprintsFigure, FingerprintView
from beatneat.ui.genres_music_search import MusicChoice, MusicChoices
from beatneat.ui.genres_time_models import (
    ArtistChoice,
    BandAlbum,
    BandEvolution,
    BandSong,
    EveryGenre,
    GenreCount,
    GenrePeriod,
    GenreSeries,
    GenreTimeline,
    LooseName,
    NameFamily,
    NamesFigure,
    YearCounts,
    filter_note,
    period_label,
)

type Drill = dict[str, Any]


@dataclass(frozen=True, slots=True)
class TimelineQuery:
    """What one time chart asks for: the filter row, the measure, the date basis, the genre
    level, the granularity (``year`` or ``decade``) and how many genres to name (the rest fold
    into Other, counted by the data layer)."""

    filters: AnalyticsFilters = field(default_factory=AnalyticsFilters)
    measure: str = "tracks"
    basis: str = "release"
    level: str = "families"
    granularity: str = "year"
    top: int = 12
    # One family's genres (``level`` subgenres), for the selection panel's largest styles.
    family: str | None = None
    # 0.8.64: the explorer's year range (by its own basis, the query's ``basis``): only those
    # years' periods and tracks (None: every year).
    years: YearSpan | None = None
    # 0.8.64, Played in and the plays: whose Plex plays ("" everyone, a name one account, None
    # the setting's), as Owned and played chose (every plays figure of the explorer).
    account: str | None = None
    # 0.8.64, Played in: each series' tracks (``distinct_tracks``) count only the tracks played
    # in these periods, each once (the selection panel's largest styles); None: every period.
    key_periods: frozenset[str] | None = None


class GenresTimeSource(Protocol):
    """Every figure of a view the year range zooms takes ``years`` (0.8.64; the section passes
    it only when a range is chosen, so a source without it still shows every year).

    0.8.64, Played in (the basis ``played``): ``timeline`` counts plays at the years they were
    played, ``year_counts`` takes whose plays (``account``, passed only for ``played``), and an
    optional ``played_in_problem(account)`` says why Played in can't count now ("" when it can;
    a source without it has no dates, so Played in stays off). Every plays timeline (Played in,
    or Count = Plays) carries whose plays Owned and played chose (``TimelineQuery.account``).
    An optional ``plays_version(account)`` names the copies of the plays the figures read: when
    it moves (a newer read, even within the same second), the plays figures are read again."""

    def timeline(self, query: TimelineQuery) -> GenreTimeline: ...

    def year_counts(self, filters: AnalyticsFilters, basis: str) -> YearCounts:
        """The tracks per year by ``basis`` (the year range's strip; 0.8.64)."""
        ...

    def every_genre(
        self, filters: AnalyticsFilters, measure: str, *, years: YearSpan | None = None
    ) -> EveryGenre: ...

    def names(self, filters: AnalyticsFilters) -> NamesFigure:
        """How the Library's genre names become families (the family map's board)."""
        ...

    def artists(
        self, filters: AnalyticsFilters, *, years: YearSpan | None = None
    ) -> tuple[ArtistChoice, ...]:
        """The artists to suggest first (most tracks first)."""
        ...

    def fact_grid(
        self, filters: AnalyticsFilters, rows_by: str, *, years: YearSpan | None = None
    ) -> FactGridFigure:
        """Tracks by mood (or key) and tempo band."""
        ...

    def fingerprints(
        self,
        filters: AnalyticsFilters,
        *,
        years: YearSpan | None = None,
        pins: tuple[FingerprintPin, ...] = (),
    ) -> FingerprintsFigure:
        """The largest artists' family and genre mixes, and those of ``pins``."""
        ...

    def find_music(
        self, text: str, filters: AnalyticsFilters, *, years: YearSpan | None = None
    ) -> MusicChoices:
        """The artists, albums and songs that answer ``text``."""
        ...

    def owned_played(
        self,
        filters: AnalyticsFilters,
        level: str,
        account: str | None = None,
        *,
        years: YearSpan | None = None,
        period: PlayPeriod | None = None,
    ) -> OwnedPlayedFigure:
        """Each family's (or genre's) share of the tracks and of the plays (0.8.64: whose
        Plex plays: None for the setting's, "" for everyone, else one account's name)."""
        ...

    def played_by_year(
        self,
        filters: AnalyticsFilters,
        level: str,
        account: str | None = None,
        *,
        years: YearSpan | None = None,
        period: PlayPeriod | None = None,
    ) -> PlayedByYearFigure:
        """0.8.64: each year's plays against what the Library owns (``years``: a range of years
        played, or of the tracks' own years; passed only with a range)."""
        ...

    def search_artists(
        self, text: str, filters: AnalyticsFilters, *, years: YearSpan | None = None
    ) -> tuple[ArtistChoice, ...]:
        """The artists whose name contains ``text`` (most tracks first)."""
        ...

    def band(
        self,
        artist: str,
        filters: AnalyticsFilters,
        grouping: str = "genre",
        basis: str = "release",
        *,
        years: YearSpan | None = None,
    ) -> BandEvolution: ...

    def selection(
        self,
        marks: Sequence[object],
        filters: AnalyticsFilters,
        label: str,
        level: str,
        drawn: dict[str, Sequence[int]] | None = None,
    ) -> tuple[Drill, int] | None:
        """The Library drill-down of several marks and the exact tracks it lists (None: this
        source has no marks). ``drawn`` (0.8.64): the tracks a figure drew for its played
        marks, by facet value, kept as they are (a newer read is not asked)."""
        ...

    def count_tracks(self, drills: Sequence[Drill]) -> int | None:
        """The tracks any of ``drills`` opens, counted once each; None when not known."""
        ...


# ---- the synthetic library ---------------------------------------------------------------------
_FAMILIES: Final[tuple[tuple[str, str, tuple[tuple[str, int, int, float], ...]], ...]] = (
    # The ten families in their fixed order, then one family past them (it wears Other's
    # grey). (key, label, subgenres as (label, peak year, spread in years, weight))
    (
        "rock",
        "Rock",
        (
            ("Classic Rock", 1972, 9, 1.0),
            ("Hard Rock", 1984, 8, 0.6),
            ("Alternative Rock", 1995, 7, 0.9),
            ("Punk Rock", 1979, 5, 0.35),
            ("Grunge", 1993, 3, 0.3),
            ("Indie Rock", 2007, 7, 0.55),
            ("Progressive Rock", 1974, 5, 0.3),
        ),
    ),
    (
        "metal",
        "Metal",
        (
            ("Heavy Metal", 1986, 7, 0.5),
            ("Thrash Metal", 1988, 4, 0.2),
            ("Nu Metal", 2001, 3, 0.15),
        ),
    ),
    (
        "pop",
        "Pop",
        (
            ("Pop Rock", 1986, 10, 0.8),
            ("Synth-pop", 1984, 5, 0.45),
            ("Dance-pop", 2001, 8, 0.55),
            ("Teen Pop", 1999, 4, 0.25),
            ("Traditional Pop", 1956, 6, 0.35),
        ),
    ),
    (
        "electronic",
        "Electronic",
        (
            ("House", 1996, 8, 0.3),
            ("Techno", 1995, 7, 0.2),
            ("Trance", 2001, 5, 0.2),
            ("Drum and Bass", 1998, 5, 0.12),
        ),
    ),
    (
        "hiphop",
        "Hip hop",
        (
            ("Boom Bap", 1993, 5, 0.35),
            ("Gangsta Rap", 1996, 5, 0.3),
            ("Trap", 2016, 4, 0.3),
        ),
    ),
    (
        "soul",
        "Soul & R&B",
        (
            ("Soul", 1968, 6, 0.6),
            ("Funk", 1975, 5, 0.4),
            ("Contemporary R&B", 1997, 8, 0.5),
            ("Doo-wop", 1957, 4, 0.2),
        ),
    ),
    (
        "jazz",
        "Jazz & blues",
        (
            ("Swing", 1950, 6, 0.3),
            ("Bebop", 1955, 5, 0.2),
            ("Cool Jazz", 1958, 5, 0.15),
            ("Smooth Jazz", 1990, 8, 0.15),
            ("Chicago Blues", 1958, 6, 0.12),
            ("Delta Blues", 1952, 4, 0.06),
        ),
    ),
    (
        "folk",
        "Folk & country",
        (
            ("Country Pop", 1998, 9, 0.6),
            ("Outlaw Country", 1976, 6, 0.3),
            ("Bluegrass", 1962, 12, 0.2),
            ("Honky Tonk", 1953, 6, 0.25),
            ("Folk Rock", 1968, 6, 0.25),
            ("Singer-songwriter", 1973, 10, 0.2),
        ),
    ),
    ("classical", "Classical", (("Baroque", 1985, 25, 0.12), ("Romantic", 1990, 25, 0.1))),
    (
        "latin",
        "Latin & world",
        (
            ("Salsa", 1978, 7, 0.05),
            ("Reggaeton", 2010, 5, 0.05),
            ("Roots Reggae", 1977, 5, 0.08),
            ("Dancehall", 1992, 6, 0.06),
        ),
    ),
    ("soundtrack", "Soundtrack", (("Film Score", 1990, 15, 0.15),)),
)
FIRST_YEAR: Final = 1950
LAST_YEAR: Final = 2025
# 0.8.64, Played in: the first year of the invented plays.
PLAYED_FROM: Final = 2018

_ARTISTS: Final[tuple[tuple[str, int, tuple[tuple[str, str], ...]], ...]] = (
    # (invented artist, debut year, its eras as (genre, style))
    (
        "Marrow & Pine",
        1971,
        (
            ("Folk Rock", "Acoustic"),
            ("Folk Rock", "Country Rock"),
            ("Classic Rock", "Arena Rock"),
            ("Pop Rock", "Soft Rock"),
            ("Synth-pop", "New Wave"),
            ("Pop Rock", "Adult Contemporary"),
        ),
    ),
    (
        "The Glass Orchards",
        1989,
        (
            ("Alternative Rock", "Shoegaze"),
            ("Grunge", "Post-Grunge"),
            ("Alternative Rock", "Britpop"),
            ("Indie Rock", "Dream Pop"),
            ("House", "Deep House"),
        ),
    ),
    (
        "Juniper Static",
        1997,
        (
            ("Contemporary R&B", "Neo Soul"),
            ("Boom Bap", "Conscious"),
            ("Dance-pop", "Electropop"),
            ("Trap", "Cloud Rap"),
        ),
    ),
    (
        "Velvet Signal",
        1979,
        (
            ("Punk Rock", "Post-Punk"),
            ("Synth-pop", "New Wave"),
            ("Techno", "Industrial"),
            ("Alternative Rock", "Darkwave"),
        ),
    ),
    (
        "Northbound Echo",
        2003,
        (("Indie Rock", "Indie Folk"), ("Indie Rock", "Chamber Pop"), ("Folk Rock", "Americana")),
    ),
)
_MOODS: Final = ("Calm", "Happy", "Energetic", "Sad", "Tense", "Dreamy")
_KEYS: Final = (
    "C major",
    "A minor",
    "G major",
    "E minor",
    "D major",
    "B minor",
    "F major",
    "D minor",
    "A major",
    "F# minor",
    "E major",
    "C# minor",
    "Bb major",
    "G minor",
)
_ALBUM_WORDS: Final = (
    "Lanterns",
    "Low Tide",
    "Paper Sky",
    "Northern Lights",
    "Static Hymns",
    "The Long Field",
    "Afterglow",
    "Copper Rain",
    "Night Ferry",
    "Glasshouse",
    "Second Summer",
    "Quiet Engines",
    "Saltwater",
    "Open Roads",
)


def _library_drill(dimension: str, value: str, label: str) -> Drill:
    return {
        "kind": "library",
        "facet": {"dimension": dimension, "value": value},
        "label": label,
        "level": "tracks",
    }


class SyntheticGenresSource:
    """An invented library of ``scale`` tracks (genre curves over 1950-2025, five invented artists),
    deterministic for a seed; drills name genres and years with the existing facets."""

    def __init__(self, scale: int = 150_000, *, seed: int = 62) -> None:
        self.scale = scale
        self.seed = seed
        self.calls: list[str] = []
        # 0.8.64: why Played in can't count ("" when it can; tests set a reason).
        self.played_problem = ""
        self._yearly = self._build_yearly()

    def _build_yearly(self) -> dict[tuple[str, str], list[float]]:
        rng = random.Random(self.seed)  # nosec B311 (invented test figures, not security)
        years = range(FIRST_YEAR, LAST_YEAR + 1)
        raw: dict[tuple[str, str], list[float]] = {}
        for family, _label, subgenres in _FAMILIES:
            for name, peak, spread, weight in subgenres:
                row = []
                for year in years:
                    curve = math.exp(-(((year - peak) / spread) ** 2) / 2)
                    tail = 0.08 * math.exp(-max(0, year - peak) / (spread * 4))
                    noise = 0.85 + rng.random() * 0.3
                    row.append(weight * (curve + tail) * noise)
                raw[(family, name)] = row
        total = sum(sum(row) for row in raw.values()) or 1.0
        factor = self.scale / total
        return {key: [value * factor for value in row] for key, row in raw.items()}

    # -- timelines ------------------------------------------------------------------------------
    def timeline(self, query: TimelineQuery) -> GenreTimeline:
        self.calls.append(f"timeline:{query.level}:{query.granularity}:{query.measure}")
        filters = query.filters
        years = list(range(FIRST_YEAR, LAST_YEAR + 1))
        if filters.year_from is not None or filters.year_to is not None:
            low = filters.year_from or FIRST_YEAR
            high = filters.year_to or LAST_YEAR
            years = [year for year in years if low <= year <= high]
        if query.basis == "played":
            # Played in: the invented plays are of 2018 to 2025.
            years = [year for year in years if year >= PLAYED_FROM]
        span = query.years if query.basis != "added" else None
        if span is not None:
            years = [year for year in years if span.first <= year <= span.last]
        chosen = {genre.casefold() for genre in filters.genres}
        divisor = {"albums": 11.0, "artists": 38.0}.get(query.measure, 1.0)
        if query.basis == "added":
            periods, columns = self._added_periods(query.granularity)
        elif query.granularity == "decade":
            decades = sorted({year // 10 * 10 for year in years})
            periods = [GenrePeriod(str(d), f"{d}s", d, f"{d}s") for d in decades]
            if span is not None:
                periods = [
                    replace(period, label=words, note=note)
                    for period in periods
                    for words, note in (period_label(period.order, span.first, span.last),)
                ]
            columns = [[years.index(y) for y in years if y // 10 * 10 == d] for d in decades]
        else:
            periods = [GenrePeriod(str(y), str(y), y, f"{y // 10 * 10}s") for y in years]
            columns = [[index] for index in range(len(years))]
        first_index = years[0] - FIRST_YEAR if years else 0
        series: list[GenreSeries] = []
        for family, family_label, subgenres in _FAMILIES:
            if query.family is not None and family != query.family:
                continue
            if (
                chosen
                and family_label.casefold() not in chosen
                and not any(name.casefold() in chosen for name, *_rest in subgenres)
            ):
                continue
            members = [
                (name, self._yearly[(family, name)])
                for name, *_rest in subgenres
                if not chosen or name.casefold() in chosen or family_label.casefold() in chosen
            ]
            if query.level == "families":
                rows = [
                    (
                        family,
                        family_label,
                        0,
                        [sum(c) for c in zip(*(m[1] for m in members), strict=True)],
                    )
                ]
            else:
                rows = [(name.casefold(), name, 1, row) for name, row in members]
            for key, label, depth, row in rows:
                values: list[float] = []
                tracks: list[int] = []
                drills: list[Drill | None] = []
                for period, indexes in zip(periods, columns, strict=True):
                    if query.basis == "added":
                        amount = sum(row) * len(indexes) / max(1, sum(len(c) for c in columns))
                        amount *= 0.6 + 0.8 * ((period.order + len(key)) % 7) / 7
                    else:
                        amount = sum(
                            row[first_index + i] for i in indexes if first_index + i < len(row)
                        )
                    count = round(amount)
                    tracks.append(count)
                    values.append(float(round(amount / divisor)) if divisor != 1 else float(count))
                    drills.append(
                        {
                            **_library_drill("genre", label, f"{label}, {period.label}"),
                            "facets": [
                                {"dimension": "genre", "value": label, "label": label},
                                {
                                    "dimension": "year"
                                    if query.granularity == "year"
                                    else "decade",
                                    "value": period.key,
                                    "label": period.label,
                                },
                            ],
                        }
                    )
                series.append(
                    GenreSeries(
                        key,
                        label,
                        family,
                        tuple(values),
                        tuple(tracks),
                        drills=tuple(drills),
                        drill=_library_drill("genre", label, label),
                        depth=depth,
                    )
                )
        totals = tuple(sum(item.values[j] for item in series) for j in range(len(periods)))
        return GenreTimeline(
            query.measure,
            query.basis,
            query.level,
            tuple(periods),
            tuple(series),
            totals,
            families=tuple(family for family, _label, _subs in _FAMILIES),
            family_labels={family: label for family, label, _subs in _FAMILIES},
            grain="decade" if query.granularity == "decade" else "year",
        )

    def played_in_problem(self, account: str | None = None) -> str:
        self.calls.append("played_in" if account is None else f"played_in:{account}")
        return self.played_problem

    def year_counts(
        self, filters: AnalyticsFilters, basis: str, account: str | None = None
    ) -> YearCounts:
        self.calls.append(f"years:{basis}" if account is None else f"years:{basis}:{account}")
        if basis == "played":
            return YearCounts(
                basis,
                tuple(
                    (year, round(self.scale * (0.02 + 0.01 * (year - PLAYED_FROM))))
                    for year in range(PLAYED_FROM, LAST_YEAR + 1)
                ),
            )
        if basis == "added":
            return YearCounts(
                basis, ((2025, round(self.scale * 0.3)), (2026, round(self.scale * 0.7)))
            )
        low = filters.year_from or FIRST_YEAR
        high = filters.year_to or LAST_YEAR
        years = tuple(
            (year, round(sum(row[year - FIRST_YEAR] for row in self._yearly.values())))
            for year in range(max(low, FIRST_YEAR), min(high, LAST_YEAR) + 1)
        )
        unknown = 0 if filters.year_from or filters.year_to else round(self.scale * 0.03)
        note = ""
        if filters.year_from is not None or filters.year_to is not None:
            note = filter_note(filters.year_from, filters.year_to)
        return YearCounts(basis, years, unknown, note)

    def _share(self, filters: AnalyticsFilters, years: YearSpan | None) -> float:
        """The part of the invented library inside ``years`` (the other boards scale by it)."""

        if years is None:
            return 1.0
        counts = self.year_counts(filters, years.basis)
        whole = sum(tracks for _year, tracks in counts.years) or 1
        return counts.tracks_in(years.first, years.last) / whole

    def _added_periods(self, granularity: str) -> tuple[list[GenrePeriod], list[list[int]]]:
        months = [(2025, month) for month in range(9, 13)] + [
            (2026, month) for month in range(1, 12)
        ]
        if granularity == "decade":
            return (
                [
                    GenrePeriod("2025", "2025", 2025, "2025"),
                    GenrePeriod("2026", "2026", 2026, "2026"),
                ],
                [[0, 1, 2, 3], list(range(4, 15))],
            )
        periods = [
            GenrePeriod(f"{y}-{m:02d}", f"{y}-{m:02d}", y * 100 + m, str(y)) for y, m in months
        ]
        return periods, [[index] for index in range(len(periods))]

    def every_genre(
        self, filters: AnalyticsFilters, measure: str, *, years: YearSpan | None = None
    ) -> EveryGenre:
        self.calls.append(f"every:{measure}")
        rng = random.Random(self.seed + 1)  # nosec B311 (invented test figures, not security)
        divisor = {"albums": 11.0, "artists": 38.0}.get(measure, 1.0)
        divisor /= max(0.001, self._share(filters, years))
        genres: list[GenreCount] = []
        for family, family_label, subgenres in _FAMILIES:
            family_total = 0.0
            for name, *_rest in subgenres:
                total = sum(self._yearly[(family, name)])
                family_total += total
                genres.append(
                    GenreCount(
                        name.casefold(),
                        name,
                        family,
                        1,
                        float(round(total / divisor)),
                        round(total),
                        _library_drill("genre", name, name),
                    )
                )
                # Invented deeper styles, many of them small (the long tail of a real library).
                for index in range(rng.randint(2, 9)):
                    size = total * rng.random() ** 3 * 0.2
                    if size < 1:
                        continue
                    label = f"{name} style {index + 1}"
                    genres.append(
                        GenreCount(
                            label.casefold(),
                            label,
                            family,
                            2 + (index % 2),
                            float(max(1, round(size / divisor))),
                            max(1, round(size)),
                            _library_drill("genre", label, label),
                        )
                    )
            genres.append(
                GenreCount(
                    family,
                    family_label,
                    family,
                    0,
                    float(round(family_total / divisor)),
                    round(family_total),
                    _library_drill("genre", family_label, family_label),
                )
            )
        return EveryGenre(
            measure,
            tuple(genres),
            families=tuple(family for family, _label, _subs in _FAMILIES),
            family_labels={family: label for family, label, _subs in _FAMILIES},
        )

    def names(self, filters: AnalyticsFilters) -> NamesFigure:
        self.calls.append("names")
        every = self.every_genre(filters, "tracks")
        families: list[NameFamily] = []
        for family, label, _subgenres in _FAMILIES:
            members = [item for item in every.genres if item.family == family and item.depth]
            tracks = sum(item.tracks for item in members)
            families.append(
                NameFamily(
                    family,
                    label,
                    len(members),
                    len(members) * 3 + 2,
                    tracks,
                    drill=_library_drill("genre", label, label),
                )
            )
        total = sum(item.tracks for item in families)
        loose = (
            ("Alt. Rock", 41),
            ("Rock/Pop", 38),
            ("80's", 33),
            ("Soundtrack/Score", 22),
            ("Industrial Metal", 19),
            ("Christmas", 18),
            ("Misc Instrumental", 12),
            ("Chill", 9),
        )
        names = sum(item.names for item in families)
        return NamesFigure(
            (round(names * 0.4), round(names * 0.08), round(names * 0.16), round(names * 0.36)),
            (round(total * 0.83), round(total * 0.06), round(total * 0.08), round(total * 0.03)),
            tuple(families),
            tuple(
                LooseName(text, tracks, "Other", drill=_library_drill("genre", text, text))
                for text, tracks in loose
            ),
            family_order=tuple(family for family, _label, _subs in _FAMILIES),
        )

    def fact_grid(
        self, filters: AnalyticsFilters, rows_by: str, *, years: YearSpan | None = None
    ) -> FactGridFigure:
        self.calls.append(f"facts:{rows_by}")
        share = self._share(filters, years)
        rng = random.Random(f"{self.seed}:{rows_by}")  # nosec B311 (invented test figures, not security)
        if rows_by == "key":
            return self._key_wheel(share, rng)
        tempos = ("Under 80 BPM", "80-99 BPM", "100-119 BPM", "120-139 BPM", "140 BPM and over")
        rows = _MOODS
        labels: dict[str, str] = {}
        families = [family for family, _label, _subs in _FAMILIES]
        names = {family: label for family, label, _subs in _FAMILIES}
        cells = []
        for row in rows:
            for column, tempo in enumerate(tempos):
                tracks = int(
                    self.scale * share / 60 * rng.random() * (1.4 if column in {1, 2} else 0.7)
                )
                picked = rng.sample(families[:10], 3)
                shares = (0.55, 0.3, 0.15)
                cells.append(
                    FactCellView(
                        row,
                        tempo,
                        tracks,
                        tuple(
                            (f, names[f], share) for f, share in zip(picked, shares, strict=True)
                        ),
                        drill=_library_drill("genre", row, f"{row}, {tempo}"),
                    )
                )
        return FactGridFigure(
            rows_by,
            "tempo",
            rows,
            tempos,
            labels,
            tuple(cells),
            sum(cell.tracks for cell in cells),
            unknown=int(self.scale * 0.04),
            families=tuple(families),
        )

    def _key_wheel(self, share: float, rng: random.Random) -> KeyWheelFigure:
        from beatneat.application.genre_history.key_wheel import build_key_wheel
        from beatneat.application.genre_history.models import FactCell, MixShare
        from beatneat.db.genre_history_expressions import TEMPO_BANDS
        from beatneat.domain.genre_marks import GenreMark

        families = tuple(family for family, _label, _subs in _FAMILIES)
        labels = {family: label for family, label, _subs in _FAMILIES}
        cells = []
        for index, key in enumerate(f"{number}{side}" for number in range(1, 13) for side in "AB"):
            for band, _label, _upper in TEMPO_BANDS:
                count = int(self.scale * share * rng.uniform(0.1, 1.0) / 80)
                if count <= 0:
                    continue
                family = families[index % 10]
                mix = MixShare(family, labels[family], float(count), 1.0, count)
                mark = GenreMark(
                    "group", grouping="key", group=key.lower(), by="tempo", by_value=band
                )
                cells.append(FactCell(key, band, count, (mix,), mark))
        excluded = int(self.scale * share * 0.04)
        total = sum(cell.tracks for cell in cells) + excluded
        # Each key's tempos, invented to add up to its bands.
        bands = {"slow": range(6), "moderate": range(6, 12), "fast": range(12, 18)}
        tempos: dict[str, Counter[int]] = {}
        for cell in cells:
            fields = bands.get(cell.column, range(18, 28))
            spread = Counter(rng.choices(fields, k=cell.tracks))
            tempos[cell.row] = tempos.get(cell.row, Counter()) + spread
        wheel = build_key_wheel(cells, total, tempos)
        return KeyWheelFigure(
            "key", "tempo", (), (), {}, (), total, excluded, families, wheel=wheel
        )

    def find_music(
        self, text: str, filters: AnalyticsFilters, *, years: YearSpan | None = None
    ) -> MusicChoices:
        self.calls.append(f"music:{text}")
        wanted = text.casefold()
        artists = [
            artist
            for artist in self.fingerprints(filters, years=years).artists
            if wanted in artist.name.casefold()
        ]
        self.calls.pop()
        return MusicChoices(
            tuple(
                MusicChoice(
                    FingerprintPin("artist", artist.name, artist.name),
                    artist.name,
                    "",
                    msg.GTIME_TOOLTIP_TRACKS(count=artist.tracks),
                )
                for artist in artists
            )
        )

    def fingerprints(
        self,
        filters: AnalyticsFilters,
        *,
        years: YearSpan | None = None,
        pins: tuple[FingerprintPin, ...] = (),
    ) -> FingerprintsFigure:
        self.calls.append("fingerprints")
        share = self._share(filters, years)
        rng = random.Random(self.seed + 7)  # nosec B311 (invented test figures, not security)
        families = [family for family, _label, _subs in _FAMILIES]
        names = {family: label for family, label, _subs in _FAMILIES}
        invented = (
            "Marrow & Pine",
            "The Glass Orchards",
            "Juniper Static",
            "Velvet Signal",
            "Northbound Echo",
            "Copper Lanterns",
            "Saltwater Choir",
            "The Quiet Engines",
            "Paper Sky Club",
            "Low Tide Radio",
            "Second Summer",
            "Night Ferry",
        )
        wheel = tuple(dict.fromkeys(spoke.family for spoke in FINGERPRINT_SPOKES))
        artists = []
        for index, name in enumerate(invented):
            chosen = rng.sample(wheel, 3)
            weights = sorted((rng.random() for _ in chosen), reverse=True)
            total = sum(weights)
            mix = {f: w / total for f, w in zip(chosen, weights, strict=True)}
            shares = tuple(
                rng.uniform(0.04, 0.5) if spoke.family in mix else 0.0
                for spoke in FINGERPRINT_SPOKES
            )
            styles = {
                spoke.key: share / sum(shares)
                for spoke, share in zip(FINGERPRINT_SPOKES, shares, strict=True)
                if share
            }
            artists.append(
                FingerprintView(
                    name.casefold(),
                    name,
                    round((400 - index * 23) * share),
                    tuple((family, names[family], amount) for family, amount in mix.items()),
                    (("Indie Rock", 0.4), ("Dream Pop", 0.2)),
                    drill=_library_drill("artist", name, name),
                    spoke_shares=shares,
                    family_shares=tuple(min(1.0, mix.get(family, 0.0) * 1.2) for family in wheel),
                    shape=GenreShape(mix, styles, 1.0),
                )
            )
        found = {artist.name: artist for artist in artists}
        return FingerprintsFigure(
            tuple(artists),
            tuple(families),
            family_labels=names,
            wheel_families=wheel,
            pinned=tuple(found[pin.name] for pin in pins if pin.name in found),
        )

    def owned_played(
        self,
        filters: AnalyticsFilters,
        level: str,
        account: str | None = None,
        *,
        years: YearSpan | None = None,
        period: PlayPeriod | None = None,
    ) -> OwnedPlayedFigure:
        self.calls.append("owned" if account is None else f"owned:{account}")
        rng = random.Random(self.seed + 3)  # nosec B311 (invented test figures, not security)
        timeline = self.timeline(
            TimelineQuery(
                filters=filters,
                basis=years.basis if years is not None else "release",
                years=years,
            )
        )
        total = sum(item.total for item in timeline.series) or 1.0
        plays = [item.total * (0.4 + rng.random() * 1.4) for item in timeline.series]
        all_plays = sum(plays) or 1.0
        rows = tuple(
            OwnedPlayedRowView(
                item.key,
                item.label,
                item.family,
                item.total,
                item.total / total,
                played,
                played / all_plays,
                (("Plex", played * 0.8), ("JRiver", played * 0.2)),
                item.total_tracks,
                drill=item.drill,
            )
            for item, played in zip(timeline.series, plays, strict=True)
        )
        return OwnedPlayedFigure(
            rows,
            (("Plex", int(all_plays * 0.8), 9000, ""), ("JRiver", int(all_plays * 0.2), 2100, "")),
            "sum",
            timeline.families,
            msg.GTIME_SAMPLE_SOURCES(),
        )

    def played_by_year(
        self,
        filters: AnalyticsFilters,
        level: str,
        account: str | None = None,
        *,
        years: YearSpan | None = None,
        period: PlayPeriod | None = None,
    ) -> PlayedByYearFigure:
        asked = len(self.calls)
        owned = self.owned_played(filters, level)
        del self.calls[asked:]
        called = "years" if account is None else f"years:{account}"
        if years is not None:
            called += f":{years.basis}:{years.first}-{years.last}"
        self.calls.append(called)
        rng = random.Random(self.seed + 4)  # nosec B311 (invented test figures, not security)
        clipped = years is not None and years.basis == "played"
        first, last = PLAYED_FROM, LAST_YEAR
        if years is not None and clipped:
            first, last = max(first, years.first), min(last, years.last)
        years_shown = tuple(range(last, first - 1, -1))
        cells: dict[tuple[int, str], float] = {}
        for year in years_shown:
            for row in owned.rows:
                cells[(year, row.key)] = round(row.plays * (0.05 + rng.random() * 0.1))
        totals = {
            year: sum(value for (when, _key), value in cells.items() if when == year)
            for year in years_shown
        }
        rows = tuple(
            PlayedYearRowView(
                row.key,
                row.label,
                row.family,
                row.track_share,
                row.track_count,
                0 if clipped else round(row.plays * 0.1),
                drill=row.drill,
                undated_drill=None if clipped else row.drill,
                undated_count=0 if clipped else max(1, round(row.track_count * 0.1)),
            )
            for row in owned.rows
        )
        # Each year's part of a family opens some of its tracks (invented counts).
        picks = {
            (year, row.key): (None, row.drill, max(1, round(row.track_count * 0.05)))
            for year in years_shown
            for row in owned.rows
            if cells[(year, row.key)]
        }
        return PlayedByYearFigure(
            rows,
            years_shown,
            cells,
            totals,
            float(sum(row.undated for row in rows)),
            owned.families,
            "" if clipped else msg.GTIME_SAMPLE_DATES(),
            picks,
        )

    # -- the band view -----------------------------------------------------------------------------
    def artists(
        self, filters: AnalyticsFilters, *, years: YearSpan | None = None
    ) -> tuple[ArtistChoice, ...]:
        self.calls.append("artists")
        return tuple(
            ArtistChoice(name.casefold(), name, 40 + 23 * index)
            for index, (name, _debut, _eras) in enumerate(_ARTISTS)
        )

    def search_artists(
        self, text: str, filters: AnalyticsFilters, *, years: YearSpan | None = None
    ) -> tuple[ArtistChoice, ...]:
        needle = text.casefold()
        found = self.artists(filters, years=years)
        return tuple(item for item in found if needle in item.name.casefold())

    def band(
        self,
        artist: str,
        filters: AnalyticsFilters,
        grouping: str = "genre",
        basis: str = "release",
        *,
        years: YearSpan | None = None,
    ) -> BandEvolution:
        self.calls.append(f"band:{artist}:{grouping}")
        found = next((item for item in _ARTISTS if item[0].casefold() == artist.casefold()), None)
        if found is None:
            return BandEvolution(ArtistChoice(artist, artist), (), (), note=msg.GTIME_NO_ARTIST())
        name, debut, eras = found
        rng = random.Random(f"{self.seed}:{name}")  # nosec B311 (invented test figures, not security)
        genre_family = {
            sub.casefold(): family
            for family, _label, subgenres in _FAMILIES
            for sub, *_rest in subgenres
        }
        albums: list[BandAlbum] = []
        songs: list[BandSong] = []
        year = debut
        track_id = 10_000 + sum(ord(c) for c in name) * 100
        count = len(eras) * 2
        for index in range(count):
            era = eras[min(len(eras) - 1, index * len(eras) // count)]
            title = _ALBUM_WORDS[(index + len(name)) % len(_ALBUM_WORDS)]
            key = f"{name.casefold()}\x1e{title.casefold()}\x1e{year}"
            size = rng.randint(8, 13)
            song_ids = []
            for number in range(size):
                genre, style = era
                if rng.random() < 0.22:
                    # A song from the next or the last era (the drift between albums).
                    genre, style = eras[
                        min(len(eras) - 1, max(0, index * len(eras) // count + rng.choice((-1, 1))))
                    ]
                track_id += 1
                song_ids.append(track_id)
                songs.append(
                    BandSong(
                        track_id,
                        f"{title} {number + 1}",
                        key,
                        year,
                        genre=genre,
                        family=genre_family.get(genre.casefold(), ""),
                        style=style,
                        mood=rng.choice(_MOODS),
                        bpm=None if rng.random() < 0.08 else round(rng.gauss(112, 22)),
                        key="" if rng.random() < 0.1 else rng.choice(_KEYS),
                        drill=_library_drill("track", str(track_id), f"{title} {number + 1}"),
                    )
                )
            albums.append(
                BandAlbum(
                    key,
                    title,
                    year,
                    size,
                    cover_record_id=None if index % 5 == 4 else song_ids[0],
                    drill={
                        "kind": "library",
                        "facet": {"dimension": "track", "value": str(song_ids[0])},
                        "facets": [
                            {"dimension": "track", "value": str(song), "label": title}
                            for song in song_ids
                        ],
                        "label": title,
                        "level": "tracks",
                    },
                )
            )
            year += rng.choice((1, 2, 2, 3, 4)) if index % 4 != 3 else 0
        if years is not None:
            albums = [album for album in albums if years.contains(album.year)]
            songs = [song for song in songs if years.contains(song.year)]
        return BandEvolution(
            ArtistChoice(name.casefold(), name, len(songs)),
            tuple(albums),
            tuple(songs),
            families=tuple(family for family, _label, _subs in _FAMILIES),
            family_labels={family: label for family, label, _subs in _FAMILIES},
            genre_families=genre_family,
        )

    def selection(
        self,
        marks: Sequence[object],
        filters: AnalyticsFilters,
        label: str,
        level: str,
        drawn: dict[str, Sequence[int]] | None = None,
    ) -> tuple[Drill, int] | None:
        return None

    def count_tracks(self, drills: Sequence[Drill]) -> int | None:
        return None


__all__ = ["GenresTimeSource", "SyntheticGenresSource", "TimelineQuery"]
