"""Genres over time: one clickable mark and the tracks it stands for (unreleased).

Every figure of the Genres over time section (the families by year or decade, the decade
flows, the genre graph, the taxonomy tree and an artist's albums) gives each of its marks a
``GenreMark``: a plain value naming what the mark counted. The Library opens a mark's tracks
through the Analytics drill-down of 0.8.61 (``domain.analytics.AnalyticsSlice``): a mark is one
facet of the ``genre_mark`` dimension whose value is the mark's compact JSON
(``GenreMark.facet``), and ``db/genre_history_expressions`` turns it into the SQL the Library
lists with. The figures count with the same rules (``application/genre_history``), so the
number on a mark and the tracks Library lists for it agree.

Several marks of one figure (Ctrl+click) are several facets of the same dimension: the Library
lists the tracks of any of them (OR), exactly each mark's union.

A mark carries the choices its figure counted with (the date basis, how a track with several
genres counts, when a genre without a family counts as Other), so the Library's tracks stay the
mark's own even if a setting changes later.

0.8.64: the Genre explorer's year range (``YearSpan``: from one year to another by the
explorer's year basis) zooms every figure; a mark read inside a range carries it
(``year_from``, ``year_to`` and its ``basis``), so its tracks are the range's only.

0.8.64, Played in: the basis ``played`` places each play at the year it was played (Plex's
play history), not a track at one year. A mark by the year played (``needs_plays``) names its
genre part as any mark does and the years played (its period, inside its range); whose plays
(``account``) and how the programs combined (``plays``) come with it. Its tracks are counted
from the plays copies (they are not in the database): the tracks of its genre part with a
dated play in those years.

0.9.1: ``released`` keeps a whole family, a genre or the songs played at least once (a
``played`` mark of the period ``any``) to the original release years it names.

Pure: validating, encoding and decoding never read the database.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any, Final, Literal, cast

from beatneat.domain.analytics import (
    DATE_BASES,
    FIRST_YEAR,
    LAST_YEAR,
    MAX_TEXT_LENGTH,
    TRACK_BASES,
    AnalyticsFacet,
    DateBasis,
)
from beatneat.domain.mood_map import MoodBox

# The facet dimension of every mark (``domain.analytics.FACET_DIMENSIONS``).
GENRE_MARK_DIMENSION: Final = "genre_mark"

type MarkKind = Literal[
    # Every track of a family (any year), or of one genre.
    "family",
    "genre",
    # A family's or a genre's tracks in one year or decade ("unknown" for an unknown year).
    "cell",
    # Every track of one year or decade, any genre.
    "period",
    # The members (artists or album artists) whose main family moved from one decade's family
    # to the next decade's: their tracks of the two decades.
    "flow",
    # Two genres together: on the same track, or on the same album.
    "pair",
    # One album's tracks.
    "album",
    # The tracks of chosen artists (artist or album artist, name variants together).
    "artists",
    # The chosen artists' tracks of one group (a family, genre, style, mood, tempo or key),
    # optionally of one album.
    "lane",
    # Added after 1d090ab07: every track carrying one stored genre spelling ("Rock/Pop").
    "spelling",
    # Added after 2f022ece5: every track of one group (a mood, tempo band, key...), and of a
    # second one (``by``) and a family when set: a cell of the mood and tempo landscape.
    "group",
    "mood_box",
    # Added after 8376335a9: one bar of the decade flows: the members whose main family in the
    # decade was this one and who flow from the decade before or to the next; their tracks of
    # the decade.
    "node",
    # Added after 94e61e6f8 (review finding 4): a series' folded "Other" in one year or
    # decade: the tracks of every family or genre except the named ones (``keys``).
    "rest",
    # 0.8.64: By year played: the tracks of a family (or genre) whose plays counted in one year
    # played, or without a date (``UNKNOWN_PERIOD``). The plays live outside the database, so
    # the Library lists the tracks the figure gave the mark (``AnalyticsSlice.played``).
    "played",
]
type Grain = Literal["year", "decade"]
type Counting = Literal["full", "split"]
type OtherRule = Literal["when_alone", "always"]
type FlowUnit = Literal["artists", "album_artists"]
type PairScope = Literal["track", "album"]
type LaneGrouping = Literal["family", "genre", "style", "mood", "tempo", "key"]
type ArtistMatching = Literal["variants", "exact"]
# 0.8.64: how a played mark's figure combined the plays of several programs.
type PlaysRule = Literal["sum", "highest", "per_source"]
# Added after 1d090ab07: what a cell counted. ``albums`` or ``artists``: each album (or track
# artist) once per period, under its main family or genre there (the most weight among its
# tracks of the period, ties to the family order or the genre's name); the cell's tracks are
# those units' tracks of the period.
type Counted = Literal["tracks", "albums", "artists"]

MARK_KINDS: Final[tuple[MarkKind, ...]] = (
    "family",
    "genre",
    "cell",
    "period",
    "flow",
    "pair",
    "album",
    "artists",
    "lane",
    "spelling",
    "group",
    "mood_box",
    "node",
    "rest",
    "played",
)
PLAYS_RULES: Final[tuple[PlaysRule, ...]] = ("sum", "highest", "per_source")
COUNTEDS: Final[tuple[Counted, ...]] = ("tracks", "albums", "artists")
PLAYED_BASIS: Final = "played"
# The kinds a mark by the year played can be: the series' cells, periods, folded cells and
# whole families or genres.
PLAYED_BASIS_KINDS: Final[frozenset[str]] = frozenset({"cell", "period", "rest", "family", "genre"})
GRAINS: Final[tuple[Grain, ...]] = ("year", "decade")
COUNTINGS: Final[tuple[Counting, ...]] = ("full", "split")
OTHER_RULES: Final[tuple[OtherRule, ...]] = ("when_alone", "always")
FLOW_UNITS: Final[tuple[FlowUnit, ...]] = ("artists", "album_artists")
PAIR_SCOPES: Final[tuple[PairScope, ...]] = ("track", "album")
LANE_GROUPINGS: Final[tuple[LaneGrouping, ...]] = (
    "family",
    "genre",
    "style",
    "mood",
    "tempo",
    "key",
)
ARTIST_MATCHINGS: Final[tuple[ArtistMatching, ...]] = ("variants", "exact")
# A period of an unknown year (no year tag, date or chosen date in range).
UNKNOWN_PERIOD: Final = "unknown"
# 0.9.1: a played mark of no one year: its songs were played at least once, dated or not.
ANY_PERIOD: Final = "any"
# The family of a track without a real genre (none, or only junk genres).
NO_GENRE_FAMILY: Final = "none"
# The family of a genre the family map cannot place.
OTHER_FAMILY: Final = "other"
# The album key of the tracks without an album title (an album key always holds "").
NO_ALBUM_KEY: Final = "none"
MAX_MARK_ARTISTS: Final = 8
# The named keys a folded "Other" leaves out (a series names at most MAX_TOP).
MAX_MARK_KEYS: Final = 100
# The keys of a mark's compact JSON (short: the value is at most MAX_TEXT_LENGTH characters).
_FIELDS: Final[dict[str, str]] = {
    "kind": "k",
    "family": "f",
    "genre": "g",
    "other_genre": "h",
    "grain": "r",
    "period": "p",
    "to_period": "q",
    "to_family": "t",
    "basis": "b",
    "counting": "c",
    "other": "o",
    "unit": "u",
    "scope": "s",
    "album": "a",
    "artists": "n",
    "matching": "m",
    "grouping": "l",
    "group": "v",
    "counted": "x",
    "by": "y",
    "by_value": "z",
    "keys": "e",
    # 0.8.64: the year range the mark was read in (by ``basis``).
    "year_from": "i",
    "year_to": "j",
    "account": "w",
    # 0.8.64: "i" went to year_from (both branches chose it).
    "plays": "d",
    # 0.8.64: one program's plays (a figure of one program); every lower-case letter is taken.
    "plays_source": "S",
    "plays_since": "D",
    "range_basis": "R",
    "released": "Y",
    "within": "W",
}
_KEYS: Final[dict[str, str]] = {short: name for name, short in _FIELDS.items()}
_DEFAULTS: Final[dict[str, object]] = {
    "basis": "release",
    "counting": "full",
    "other": "when_alone",
    "matching": "variants",
    "artists": (),
    "counted": "tracks",
    "keys": (),
    "plays": "sum",
}


class _MarkTooLong(ValueError):
    """The whole name or the finished Library facet exceeds its limit."""


def _text(value: object, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"A genre mark's {name} must be text.")
    text = value.strip()
    if len(text) > MAX_TEXT_LENGTH:
        raise _MarkTooLong(f"A genre mark's {name} is empty, invalid or too long.")
    if not text or "\x00" in text:
        raise ValueError(f"A genre mark's {name} is empty, invalid or too long.")
    return text


def _choice(value: object, name: str, choices: tuple[str, ...]) -> Any:
    if value not in choices:
        raise ValueError(f"A genre mark's {name} must be one of: {', '.join(choices)}.")
    return value


def _year(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"A year range's {name} must be a whole year.")
    if not FIRST_YEAR <= value <= LAST_YEAR:
        raise ValueError(f"A year range's {name} must be from {FIRST_YEAR} to {LAST_YEAR}.")
    return value


@dataclass(frozen=True, slots=True)
class YearSpan:
    """0.8.64: the Genre explorer's year range: the tracks whose year by ``basis`` (the
    original release, the release year or the year added) is from ``first`` to ``last``, both
    included. A track without a year by that basis is never in a range. With ``played`` (Played
    in): the plays played in those years."""

    first: int
    last: int
    basis: DateBasis = "original"

    def __post_init__(self) -> None:
        _year(self.first, "first year")
        _year(self.last, "last year")
        if self.first > self.last:
            raise ValueError("A year range's first year must not be after its last year.")
        _choice(self.basis, "date basis", DATE_BASES)

    def contains(self, year: int | None) -> bool:
        return year is not None and self.first <= year <= self.last

    def decades(self) -> tuple[int, ...]:
        """The decades the range touches (each as its first year), in order."""

        return tuple(range(self.first // 10 * 10, self.last // 10 * 10 + 1, 10))

    def years_of(self, period: str, grain: str) -> tuple[int, int] | None:
        """The years of a period (a year, or a decade written as its first year) inside the
        range, as (first, last); None when none is (or the period is unknown)."""

        if not (period.isascii() and period.isdigit()):
            return None
        start = int(period)
        end = start + 9 if grain == "decade" else start
        first, last = max(start, self.first), min(end, self.last)
        return (first, last) if first <= last else None

    def text(self) -> str:
        """The range in words ("1975 to 1994", or "1984" for one year)."""

        return str(self.first) if self.first == self.last else f"{self.first} to {self.last}"

    def document(self) -> dict[str, object]:
        return {"year_from": self.first, "year_to": self.last, "basis": self.basis}


RELEASED_WORDS: Final = (
    f'A mark\'s release years are two years in order, such as "1965-1975", from {FIRST_YEAR} to '
    f'{LAST_YEAR}, or "{UNKNOWN_PERIOD}", on a family, a genre or the songs played at least once.'
)


def released_text(first: int | None, last: int | None) -> str:
    """The original release years a mark names (None: the songs without one)."""

    return UNKNOWN_PERIOD if first is None or last is None else f"{first:04d}-{last:04d}"


def released_years(value: str) -> tuple[int, int] | None:
    """The first and last year of ``released_text`` (None: the songs without a release year)."""

    if value == UNKNOWN_PERIOD:
        return None
    first, _dash, last = value.partition("-")
    if not all(len(year) == 4 and year.isascii() and year.isdigit() for year in (first, last)):
        raise ValueError(RELEASED_WORDS)
    years = int(first), int(last)
    if not FIRST_YEAR <= years[0] <= years[1] <= LAST_YEAR:
        raise ValueError(RELEASED_WORDS)
    return years


def released_words(released: str) -> str:
    """The release years of a mark in words ("released 1965 to 1975")."""

    years = released_years(released)
    if years is None:
        return "no release year"
    first, last = years
    if first == last:
        return f"released {first}"
    return f"released before {last + 1}" if first == FIRST_YEAR else f"released {first} to {last}"


def _period(value: str | None, grain: str | None) -> None:
    if value is None or value == UNKNOWN_PERIOD:
        return
    if not (value.isascii() and value.isdigit() and len(value) == 4):
        raise ValueError("A genre mark's period is a four-digit year or decade, or unknown.")
    if grain == "decade" and not value.endswith("0"):
        raise ValueError("A decade is written as its first year (1970).")


@dataclass(frozen=True, slots=True)
class GenreMark:
    """One mark of a Genres over time figure: what it counted, as the Library lists it.

    ``kind`` (``MARK_KINDS``) says which fields matter:

    * ``family`` (``family``) and ``genre`` (``genre``, a genre's key): every such track;
    * ``cell``: ``family`` or ``genre`` in ``period`` of ``grain`` (``year`` or ``decade``) by
      ``basis``; ``period`` ``"unknown"`` is the tracks of an unknown year;
    * ``period``: every track of ``period``;
    * ``flow``: the ``unit``'s members (artists, or album artists) whose main family was
      ``family`` in decade ``period`` and ``to_family`` in decade ``to_period``: their tracks
      of the two decades;
    * ``pair``: ``genre`` and ``other_genre`` together (``scope`` ``track``: on one track;
      ``album``: on one album, the album's tracks of either genre);
    * ``album``: the album with key ``album`` (``db.analytics_expressions.album_key``;
      ``NO_ALBUM_KEY`` for the tracks without an album title); with ``artists``, only their
      tracks on it;
    * ``artists``: the tracks of ``artists`` (artist or album artist; ``matching``
      ``variants`` also takes the spellings that differ only in case, punctuation, spacing,
      "&"/"and" or a leading "The");
    * ``node``: one bar of the decade flows: the ``unit``'s members whose main family in decade
      ``period`` was ``family`` and who flow from the decade before or to the next; their
      tracks of that decade;
    * ``group``: every track whose ``grouping`` value is ``group`` (and whose ``by`` value is
      ``by_value`` when set, and of ``family`` when set);
    * ``spelling``: the tracks with the stored genre spelling whose key is ``genre``
      (``genre_text.genre_key`` of the stored value);
    * ``lane``: those artists' tracks whose ``grouping`` value is ``group``, of ``album`` too
      when it is set (``NO_ALBUM_KEY``: their tracks without an album title);
    * ``played`` (0.8.64): By year played's bar of ``family`` (or of ``genre``, a genre of
      ``family`` when set) in the year ``period`` played, or its plays without a date
      (``period`` ``"unknown"``), with whose plays (``account``; None: everyone) and how the
      programs combined (``plays``); its tracks are the ones the figure counted;
    * ``rest``: a series' folded "Other" in ``period``: the tracks with a family (``grouping``
      ``family``) or a genre (``genre``; of ``family`` when set) other than ``keys``, the named
      ones (a track without a genre has the genre ``NO_GENRE_FAMILY``, as it does in a series
      of every genre). With ``counted`` albums or artists: the units whose main family or genre
      there is not named, and their tracks of the period.

    ``counting`` and ``other`` are the figure's rules for a track with several genres and for a
    genre without a family (the settings when the figure was read). ``facet`` is the Library
    drill-down's facet; ``from_facet`` reads one back.

    0.8.64: ``year_from`` and ``year_to`` (both or neither) keep any kind to the tracks whose
    year by ``basis`` is in that range, the Genre explorer's year range the figure was read in;
    a flow's or an album pair's members are worked out from those tracks only. A mark of an
    unknown year never has a range.

    0.9.1: a ``played`` mark of the period ``any`` is the songs of its family or genre played at
    least once, with or without a date. ``released`` keeps it, a ``family`` or a ``genre`` to
    the songs first released in those years (``"1965-1975"``, or ``"unknown"`` for the songs
    without a release year), inside the mark's own year range when it has one.

    0.8.64: ``plays_source`` (only on a mark by the year played): the figure counted that one
    program's plays (``"plex"``), so its tracks are counted again from that program alone.
    """

    kind: MarkKind
    family: str | None = None
    genre: str | None = None
    other_genre: str | None = None
    grain: Grain | None = None
    period: str | None = None
    to_period: str | None = None
    to_family: str | None = None
    basis: DateBasis = "release"
    counting: Counting = "full"
    other: OtherRule = "when_alone"
    unit: FlowUnit | None = None
    scope: PairScope | None = None
    album: str | None = None
    artists: tuple[str, ...] = ()
    matching: ArtistMatching = "variants"
    grouping: LaneGrouping | None = None
    group: str | None = None
    counted: Counted = "tracks"
    by: LaneGrouping | None = None
    by_value: str | None = None
    keys: tuple[str, ...] = ()
    year_from: int | None = None
    year_to: int | None = None
    account: str | None = None
    plays: PlaysRule = "sum"
    plays_source: str | None = None
    # Inclusive local midnight expressed as Unix seconds. Absent on all-time marks.
    plays_since: int | None = None
    # A release-map cell always names the original year, even inside an Added range.
    range_basis: DateBasis | None = None
    # 0.9.1: the original release years it keeps to ("1965-1975"), or the songs without one.
    released: str | None = None
    # 0.9.1: a mood box, dot or style of one family's map: its tracks have that family too.
    within: str | None = None

    def __post_init__(self) -> None:
        _choice(self.kind, "kind", MARK_KINDS)
        _choice(self.basis, "date basis", DATE_BASES)
        _choice(self.counting, "counting", COUNTINGS)
        _choice(self.other, "rule for other genres", OTHER_RULES)
        _choice(self.matching, "artist matching", ARTIST_MATCHINGS)
        _choice(self.counted, "count", COUNTEDS)
        _choice(self.plays, "plays rule", PLAYS_RULES)
        object.__setattr__(self, "account", _text(self.account, "account"))
        source = _text(self.plays_source, "program")
        object.__setattr__(self, "plays_source", None if source is None else source.casefold())
        for name in (
            "family",
            "genre",
            "other_genre",
            "period",
            "to_period",
            "to_family",
            "within",
        ):
            value = _text(getattr(self, name), name)
            object.__setattr__(self, name, None if value is None else value.casefold())
        album = self.album
        if album is not None and (
            not isinstance(album, str) or not album or len(album) > MAX_TEXT_LENGTH
        ):
            raise ValueError("A genre mark's album key is invalid or too long.")
        if self.grain is not None:
            _choice(self.grain, "grain", GRAINS)
        if self.unit is not None:
            _choice(self.unit, "flow unit", FLOW_UNITS)
        if self.scope is not None:
            _choice(self.scope, "pair scope", PAIR_SCOPES)
        if self.grouping is not None:
            _choice(self.grouping, "grouping", LANE_GROUPINGS)
        group = _text(self.group, "group")
        object.__setattr__(self, "group", group)
        if self.by is not None:
            _choice(self.by, "second grouping", LANE_GROUPINGS)
        object.__setattr__(self, "by_value", _text(self.by_value, "second group"))
        if (self.by is None) != (self.by_value is None):
            raise ValueError("A second grouping needs its value.")
        if not isinstance(self.artists, tuple):
            raise TypeError("A genre mark's artists must be a tuple of names.")
        names = tuple(dict.fromkeys(_text(name, "artist") or "" for name in self.artists))
        if len(names) > MAX_MARK_ARTISTS:
            raise ValueError(f"A genre mark names at most {MAX_MARK_ARTISTS} artists.")
        object.__setattr__(self, "artists", names)
        if not isinstance(self.keys, tuple):
            raise TypeError("A genre mark's keys must be a tuple of keys.")
        keys = tuple(dict.fromkeys((_text(key, "key") or "").casefold() for key in self.keys))
        if len(keys) > MAX_MARK_KEYS:
            raise ValueError(f"A genre mark leaves out at most {MAX_MARK_KEYS} keys.")
        object.__setattr__(self, "keys", keys)
        self._check_kind()
        self._check_released()
        self._check_years()

    def _check_years(self) -> None:
        if self.range_basis is not None and (
            self.range_basis not in ("added", "release")
            or self.kind != "cell"
            or self.basis != "original"
            or self.year_from is None
            or self.grain != "year"
            or self.counted != "tracks"
        ):
            raise ValueError("Only an original release year cell can use a different year range.")
        if (self.year_from is None) != (self.year_to is None):
            raise ValueError("A genre mark's year range needs its first and its last year.")
        if self.year_from is None or self.year_to is None:
            return
        YearSpan(self.year_from, self.year_to, self.range_basis or self.basis)
        # A played mark's unknown period is its plays without a date, not a year of its tracks.
        if (
            UNKNOWN_PERIOD in (self.period, self.to_period)
            and self.kind != "played"
            and self.range_basis is None
        ):
            raise ValueError("A genre mark of an unknown year has no year range.")

    def _check_released(self) -> None:
        if self.released is None:
            return
        if not isinstance(self.released, str) or not (
            (self.kind in {"family", "genre"} and self.basis != PLAYED_BASIS)
            or (self.kind == "played" and self.period == ANY_PERIOD)
        ):
            raise ValueError(RELEASED_WORDS)
        released_years(self.released)

    def holds_release_year(self, year: int | None) -> bool:
        """Whether a song first released in ``year`` (None: not known) is one of its songs."""

        if self.released is None:
            return True
        years = released_years(self.released)
        if years is None or year is None:
            return years is None and year is None
        return years[0] <= year <= years[1]

    @property
    def needs_plays(self) -> bool:
        """0.8.64: its tracks are counted from the plays copies (By year played's bars, and
        any mark by the year played)."""

        return self.kind == "played" or self.basis == PLAYED_BASIS

    @property
    def span(self) -> YearSpan | None:
        """The year range the mark was read in (0.8.64), else None."""

        if self.year_from is None or self.year_to is None:
            return None
        return YearSpan(self.year_from, self.year_to, self.range_basis or self.basis)

    def _check_kind(self) -> None:
        kind = self.kind
        needs: dict[str, tuple[str, ...]] = {
            "family": ("family",),
            "genre": ("genre",),
            "cell": ("grain", "period"),
            "period": ("grain", "period"),
            "flow": ("unit", "family", "period", "to_family", "to_period"),
            "pair": ("genre", "other_genre", "scope"),
            "album": ("album",),
            "artists": ("artists",),
            "lane": ("artists", "grouping", "group"),
            "spelling": ("genre",),
            "group": ("grouping", "group"),
            "mood_box": ("group",),
            "node": ("unit", "family", "period"),
            "rest": ("grouping", "grain", "period"),
            "played": ("grain", "period"),
        }
        missing = [name for name in needs[kind] if not getattr(self, name)]
        if missing:
            raise ValueError(f"A {kind} mark needs its {', '.join(missing)}.")
        if kind == "cell" and (self.family is None) == (self.genre is None):
            raise ValueError("A cell mark names a family or a genre (one of them).")
        if kind == "played":
            if self.family is None and self.genre is None:
                raise ValueError("A played mark names a family or a genre.")
            if self.grain != "year":
                raise ValueError("A played mark is of one year played.")
        elif self.basis != PLAYED_BASIS and (self.account is not None or self.plays != "sum"):
            raise ValueError(
                "Only a played mark, or a mark by the year played, names whose plays and how "
                "they combine."
            )
        if self.plays_since is not None and (
            kind != "played"
            or self.period == UNKNOWN_PERIOD
            or type(self.plays_since) is not int
            or not 0 < self.plays_since < 253402300800
        ):
            raise ValueError("Only a dated played mark accepts a start time in Unix seconds.")
        if self.plays_source is not None and self.basis != PLAYED_BASIS:
            raise ValueError("Only a mark by the year played counts one program's plays.")
        if self.basis == PLAYED_BASIS:
            if kind not in PLAYED_BASIS_KINDS:
                raise ValueError(
                    "Only a cell, a period, a folded cell, a family or a genre counts by the "
                    "year played."
                )
            if self.counted != "tracks":
                raise ValueError("A mark by the year played counts tracks.")
        if kind != "played" or self.period != ANY_PERIOD:
            _period(self.period, self.grain if kind not in {"flow", "node"} else "decade")
        if kind == "node" and self.period == UNKNOWN_PERIOD:
            raise ValueError("A flow bar is a known decade.")
        _period(self.to_period, "decade")
        if kind == "flow":
            if UNKNOWN_PERIOD in (self.period, self.to_period):
                raise ValueError("A flow joins two known decades.")
            if self.period is None or self.to_period is None:
                raise ValueError("A genre mark is missing a field its kind needs.")
            if int(self.to_period) - int(self.period) != 10:
                raise ValueError("A flow joins a decade and the next one.")
        if self.counted != "tracks" and kind not in {"cell", "rest"}:
            raise ValueError("Only a cell mark counts albums or artists.")
        if kind == "rest":
            if self.grouping not in {"family", "genre"}:
                raise ValueError("A folded mark folds families or genres.")
            if self.family is not None and self.grouping != "genre":
                raise ValueError("Only a folded mark of genres names their family.")
        elif self.keys:
            from beatneat.domain.playlist_order import CamelotKey

            key = CamelotKey.parse(self.group or "")
            if not (
                kind == "group"
                and self.grouping == "key"
                and self.by == "tempo"
                and key is not None
                and all(CamelotKey.parse(alias) == key for alias in self.keys)
            ):
                raise ValueError(
                    "Only a folded cell or spellings of the same wheel key can carry keys."
                )
        if kind == "mood_box":
            MoodBox.decode(self.group or "")
        elif self.within is not None:
            raise ValueError("Only a mark of the mood map can be within one family.")
        if kind == "pair" and self.genre == self.other_genre:
            raise ValueError("A pair mark joins two different genres.")

    # -- the drill-down facet ------------------------------------------------------------------
    def document(self) -> dict[str, object]:
        """The mark's fields that differ from their defaults, with their long names."""

        found: dict[str, object] = {}
        for name in _FIELDS:
            value = getattr(self, name)
            if value is None or _DEFAULTS.get(name, None) == value:
                continue
            found[name] = list(value) if isinstance(value, tuple) else value
        return found

    def encoded(self) -> str:
        """The compact JSON a ``genre_mark`` facet carries (short keys, defaults left out)."""

        compact = {_FIELDS[name]: value for name, value in self.document().items()}
        text = json.dumps(compact, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        if len(text) > MAX_TEXT_LENGTH:
            raise _MarkTooLong("This mark is too long to open in Library (fewer artists).")
        return text

    def facet(self) -> AnalyticsFacet:
        return AnalyticsFacet(GENRE_MARK_DIMENSION, self.encoded())

    @classmethod
    def from_document(cls, document: object) -> GenreMark:
        """A mark from its ``document`` (long names) or its compact JSON's object."""

        if not isinstance(document, dict):
            raise ValueError("A genre mark is an object.")
        fields: dict[str, object] = {}
        for key, value in document.items():
            name = _KEYS.get(str(key), str(key))
            if name not in _FIELDS:
                raise ValueError(f"Unknown genre mark field: {key!r}")
            fields[name] = tuple(value) if isinstance(value, list) else value
        return cls(**cast(Any, fields))

    @classmethod
    def decoded(cls, value: str) -> GenreMark:
        try:
            document = json.loads(value)
        except ValueError as exc:
            raise ValueError("A genre mark facet holds invalid JSON.") from exc
        return cls.from_document(document)

    @classmethod
    def from_facet(cls, facet: AnalyticsFacet) -> GenreMark:
        if facet.dimension != GENRE_MARK_DIMENSION:
            raise ValueError("Not a genre mark facet.")
        return cls.decoded(facet.value)


def figure_mark(base: MarkKind | GenreMark, **fields: Any) -> GenreMark | None:
    """Build or refine an outgoing mark, keeping the full names or offering no opening.

    A stored genre can exceed the text limit. Even when every name fits, a pair, a list of
    exclusions or a year range can take the finished facet over the limit. Only that size
    failure is optional. Incoming selections still go through the strict GenreMark readers.
    """

    try:
        mark = replace(base, **fields) if isinstance(base, GenreMark) else GenreMark(base, **fields)
        mark.encoded()
    except _MarkTooLong:
        return None
    return mark


__all__ = [
    "ANY_PERIOD",
    "ARTIST_MATCHINGS",
    "COUNTEDS",
    "COUNTINGS",
    "DATE_BASES",
    "FLOW_UNITS",
    "GENRE_MARK_DIMENSION",
    "GRAINS",
    "LANE_GROUPINGS",
    "MARK_KINDS",
    "MAX_MARK_ARTISTS",
    "MAX_MARK_KEYS",
    "NO_ALBUM_KEY",
    "NO_GENRE_FAMILY",
    "OTHER_FAMILY",
    "OTHER_RULES",
    "PAIR_SCOPES",
    "PLAYED_BASIS",
    "PLAYED_BASIS_KINDS",
    "PLAYS_RULES",
    "TRACK_BASES",
    "UNKNOWN_PERIOD",
    "ArtistMatching",
    "Counted",
    "Counting",
    "DateBasis",
    "FlowUnit",
    "GenreMark",
    "Grain",
    "LaneGrouping",
    "MarkKind",
    "OtherRule",
    "PairScope",
    "PlaysRule",
    "YearSpan",
    "figure_mark",
    "released_text",
    "released_words",
    "released_years",
]
