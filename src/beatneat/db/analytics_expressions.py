"""SQL of the Analytics dimensions, filters and drill-down facets (0.8.6).

Every Analytics figure computed from the Library's tracks groups the inventory by one of these
expressions, and the Library lists a bar's tracks with the same expression compared with the
bar's key (``facet_expression``), so a chart's count and the tracks its drill-down opens agree.
The expressions take a *column namespace*: the inventory model itself, or an alias of it inside a
subquery (the album, artist and completeness facets rank whole albums or artists first).

The keys follow the library statistics snapshots (``application/library_statistics``): an
artist is its name, letter case and spacing aside (``db/folded_text``), an album its album artist
(else artist) and title, a year
the year tag from 1800 to next year, else the date's first or last four digits in that range
(``known_year``, 0.8.61), and a genre its trimmed text compared without regard to ASCII case.
A junk genre (the ``junk_genres`` setting, "BadMusic" by default) is no genre (``genre_of``),
in the charts, the filter row and the drill-downs alike.
Nothing here reads a media file.

0.8.61: a drill-down can hold several facets (a chart's multi-selection): those of one dimension
combine with OR and the dimensions with AND (``analytics_slice_expressions``). Storage by folder's
bars use ``top_folder_facet`` (the chart's own grouping, nested roots apart) and the average and
median lengths ``timed``.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import (
    Integer,
    String,
    and_,
    case,
    cast,
    column,
    distinct,
    exists,
    func,
    literal,
    null,
    or_,
    select,
    table,
)
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import FromClause, Select, Subquery

from beatneat.db.audit_currency_sql import effective_state_expression
from beatneat.db.folded_text import NAME_SEPARATOR, folded_text, name_key, text_key
from beatneat.db.inventory_scope import normalize_path, scope_expressions
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.analytics import (
    DEFAULT_JUNK_GENRES,
    FIRST_YEAR,
    AnalyticsFacet,
    AnalyticsFilters,
    DateBasis,
)
from beatneat.domain.cover_facts import FACTS_VERSION as COVER_FACTS_VERSION
from beatneat.domain.genre_text import BRACKETS, without_brackets
from beatneat.domain.library import InventoryFilter
from beatneat.domain.pipeline import MetadataState
from beatneat.domain.scope import ScanRoot

UNKNOWN: Final = "unknown"
# Formats that are always lossless (an M4A may hold ALAC or AAC, so it is not counted).
LOSSLESS_FORMATS: Final[tuple[str, ...]] = (
    "flac",
    "ape",
    "wav",
    "aif",
    "aiff",
    "aifc",
    "dsf",
    "dff",
)
COMMON_SAMPLE_RATES: Final[tuple[int, ...]] = (
    8_000,
    11_025,
    16_000,
    22_050,
    32_000,
    44_100,
    48_000,
    88_200,
    96_000,
    176_400,
    192_000,
)
VARIOUS_ARTISTS: Final[tuple[str, ...]] = ("various artists", "various", "va")

type Columns = Any
type WhereFor = Callable[[Columns], Sequence[ColumnElement[bool]]]

CANDIDATES: Final = table(
    "identification_candidates",
    column("inventory_record_id"),
    column("status"),
    column("original_release_date"),
)


def last_known_year() -> int:
    """Years after this one are unknown (a future year is a tagging mistake)."""

    return datetime.now(UTC).year + 1


def nonempty(value: Any) -> ColumnElement[Any]:
    """``trim(value)``, NULL when it is empty."""

    return func.nullif(func.trim(value), "")


def _junk(value: ColumnElement[Any], junk_genres: Sequence[str]) -> ColumnElement[bool]:
    """``value`` is a junk genre, also in brackets, with or without spaces inside them
    ("< Unknown >"): ``genre_policy.is_junk_genre`` in SQL."""

    junk = tuple(folded_text(name) for name in junk_genres)
    ends = func.substr(value, 1, 1).op("||")(func.substr(value, -1))
    inside = func.trim(func.substr(value, 2, func.length(value) - 2))
    return or_(
        text_key(value).in_(junk),
        and_(func.length(value) > 2, ends.in_(BRACKETS), text_key(inside).in_(junk)),
    )


def genre_of(c: Columns, junk_genres: Sequence[str] = DEFAULT_JUNK_GENRES) -> ColumnElement[Any]:
    """A track's genre: its trimmed text, NULL when empty or a junk genre (``junk_genres``,
    compared by their text key, as the genres group)."""

    genre = nonempty(c.genre)
    if not junk_genres:
        return genre
    return case((_junk(genre, junk_genres), null()), else_=genre)


def genre_list(c: Columns) -> ColumnElement[Any]:
    """0.8.36 part LM: a track's genres as a JSON array (``inventory_records.genres``); a row
    read before 0.8.36 (NULL) or without genres gives its first genre (``[null]`` for none)."""

    return case((_tag_alone(c), func.json_array(c.genre)), else_=c.genres)


def _tag_alone(c: Columns) -> ColumnElement[bool]:
    """The genre tag is all there is to know: no list was read, or an empty one."""

    return or_(c.genres.is_(None), c.genres == "[]")


def genre_several(c: Columns) -> ColumnElement[Any]:
    """0.8.61: 1 when the track's genres list holds a comma (every track with several genres,
    and a one-genre track with a comma in its name), else 0: the tracks ``genre_track_counts``
    folds per track. A track without a genres list has its genre tag alone (one genre)."""

    return case((func.instr(c.genres, ",") > 0, 1), else_=0)


def has_genre(
    c: Columns, named: Sequence[str], junk_genres: Sequence[str] = DEFAULT_JUNK_GENRES
) -> ColumnElement[bool]:
    """0.8.36 part LM: one of the track's genres is one of ``named`` (by its text key, as the
    genres group; a junk genre never matches): a track matches each of its genres."""

    junk = {folded_text(name) for name in junk_genres}
    # 0.9.12: a value that matches has the key of a wanted name, so only those can be junk.
    wanted = {folded_text(name) for name in named}
    wanted = {key for key in wanted if key not in junk and without_brackets(key) not in junk}
    each = func.json_each(genre_list(c)).table_valued("value").alias("genre_each")
    condition = text_key(func.trim(each.c.value)).in_(sorted(wanted))
    return exists(select(literal(1)).select_from(each).where(condition))


def main_genre(c: Columns, junk_genres: Sequence[str] = DEFAULT_JUNK_GENRES) -> ColumnElement[Any]:
    """0.9.10: a track's first real genre, NULL exactly when :func:`lacks_genre`. Nearly always
    the genre tag itself, which is the first of the list: that is opened for no other track."""

    each = func.json_each(genre_list(c)).table_valued("value", "key").alias("genre_each")
    value = nonempty(each.c.value)
    listed = select(value).select_from(each).where(value.is_not(None))
    if junk_genres:
        listed = listed.where(~_junk(value, junk_genres))
    first = listed.order_by(each.c.key).limit(1).scalar_subquery()
    return func.coalesce(genre_of(c, junk_genres), case((~_tag_alone(c), first)))


def lacks_genre(
    c: Columns, junk_genres: Sequence[str] = DEFAULT_JUNK_GENRES
) -> ColumnElement[bool]:
    """0.8.36 part LM: none of the track's genres is a real one (empty, or a junk genre)."""

    each = func.json_each(genre_list(c)).table_valued("value").alias("genre_each")
    real = func.nullif(func.trim(each.c.value), "")
    condition: ColumnElement[bool] = real.is_not(None)
    if junk_genres:
        condition = and_(condition, ~_junk(real, junk_genres))
    others = exists(select(literal(1)).select_from(each).where(condition))
    return and_(genre_of(c, junk_genres).is_(None), or_(_tag_alone(c), ~others))


def artist_key(c: Columns) -> ColumnElement[Any]:
    return name_key(nonempty(c.artist))


def owner_name(c: Columns) -> ColumnElement[Any]:
    """Whose album it is: the album artist, else the artist."""

    return func.coalesce(nonempty(c.album_artist), nonempty(c.artist))


def owner_key(c: Columns) -> ColumnElement[Any]:
    return name_key(owner_name(c))


def album_folder_key(c: Columns) -> ColumnElement[Any]:
    """Directory spelling shared by the indexed album completeness projections."""
    folder = func.substr(c.path, 1, func.length(c.path) - func.length(c.filename))
    return func.lower(folder) if os.name == "nt" else folder


def album_key(c: Columns) -> ColumnElement[Any]:
    """The album artist (else the artist, else nothing), a unit separator and the album title,
    as names compare (``db/folded_text``); NULL without a title. The same albums as the Albums
    view's (``application/album_index``)."""

    return name_key(
        func.coalesce(nonempty(c.album_artist), nonempty(c.artist), literal(""))
        .op("||")(literal(NAME_SEPARATOR))
        .op("||")(nonempty(c.album))
    )


def _date_year(text: ColumnElement[Any]) -> ColumnElement[Any]:
    """Four characters of a date tag as a year, NULL unless they are four digits."""

    four_digits = text.op("GLOB", is_comparison=True)("[0-9][0-9][0-9][0-9]")
    return case((four_digits, cast(text, Integer)), else_=None)


def known_year(c: Columns, last_year: int | None = None) -> ColumnElement[Any]:
    """A track's release year (``domain.analytics.release_year``, the Library's Year column):
    the year tag from ``FIRST_YEAR`` to next year, else the date tag's first four digits
    ("1957-06-01"), else its last four ("8/6/2015", "July 27, 2010"), each in that range.

    0.8.61: before, a year tag out of range (0, a two-digit "57", 1700) hid a good date, and a
    date written month first ("8/6/2015") read as the year 8: both were "Unknown year" while the
    Library could show a year for them."""

    final = last_known_year() if last_year is None else last_year

    def in_range(year: Any) -> ColumnElement[bool]:
        return and_(year >= FIRST_YEAR, year <= final)

    lead = _date_year(func.substr(c.date, 1, 4))
    tail = _date_year(func.substr(c.date, -4))
    return case(
        (in_range(c.year), c.year),
        (in_range(lead), lead),
        (in_range(tail), tail),
        else_=None,
    )


def _four_digit_year(text: ColumnElement[Any]) -> ColumnElement[Any]:
    four = func.substr(text, 1, 4)
    year = cast(four, Integer)
    return case(
        (
            and_(
                four.op("GLOB", is_comparison=True)("[0-9][0-9][0-9][0-9]"),
                year >= FIRST_YEAR,
                year <= last_known_year(),
            ),
            year,
        ),
        else_=null(),
    )


def applied_original_year(date: Any) -> ColumnElement[Any]:
    """The year of a match's original release date (four digits in range), else NULL."""

    return _four_digit_year(date)


def added_year(c: Columns) -> ColumnElement[Any]:
    """The year a track was added (first found by a scan)."""

    return _four_digit_year(cast(c.discovered_at, String))


def original_year(c: Columns) -> ColumnElement[Any]:
    """The earliest original release year of the track's applied matches, else its release
    year (``known_year``)."""

    # The applied matches grouped once per statement (their status index), then looked up per
    # track through SQLite's automatic index: about five times faster than a lookup per track.
    applied = (
        select(
            CANDIDATES.c.inventory_record_id.label("record"),
            func.min(applied_original_year(CANDIDATES.c.original_release_date)).label("year"),
        )
        .where(CANDIDATES.c.status == "applied")
        .group_by(CANDIDATES.c.inventory_record_id)
        .subquery("applied_years")
    )
    found = select(applied.c.year).where(applied.c.record == c.id).scalar_subquery()
    return func.coalesce(found, known_year(c))


def basis_year(c: Columns, basis: DateBasis) -> ColumnElement[Any]:
    if basis == "played":
        # 0.8.64: the years played are not in the database (``genre_mark_expression``).
        raise ValueError("A track has no one year played in the database.")
    if basis == "added":
        return added_year(c)
    if basis == "original":
        return original_year(c)
    return known_year(c)


def extension(c: Columns) -> ColumnElement[Any]:
    """The file name's extension in lower case (``none`` without one).

    0.8.8: a three- or four-letter extension is read from the name's end first; any other name
    takes the general form (the text after the last dot), which costs more per track.
    """

    name = c.filename
    general = case(
        (func.instr(name, ".") == 0, literal("none")),
        else_=func.lower(
            func.substr(name, func.length(func.rtrim(name, func.replace(name, ".", ""))) + 1)
        ),
    )
    return case(
        (
            and_(func.substr(name, -4, 1) == ".", func.instr(func.substr(name, -3), ".") == 0),
            func.lower(func.substr(name, -3)),
        ),
        (
            and_(func.substr(name, -5, 1) == ".", func.instr(func.substr(name, -4), ".") == 0),
            func.lower(func.substr(name, -4)),
        ),
        else_=general,
    )


def bitrate_band(c: Columns) -> ColumnElement[Any]:
    kbps = c.bitrate / 1000.0
    return case(
        (or_(c.bitrate.is_(None), c.bitrate <= 0), UNKNOWN),
        (kbps < 128, "under_128"),
        (kbps < 192, "128_to_191"),
        (kbps < 256, "192_to_255"),
        (kbps < 320, "256_to_319"),
        (kbps < 500, "320_to_499"),
        else_="500_and_over",
    )


def length_band(c: Columns) -> ColumnElement[Any]:
    seconds = c.duration_seconds
    return case(
        (or_(seconds.is_(None), seconds <= 0), UNKNOWN),
        (seconds < 60, "under_1_min"),
        (seconds < 120, "1_to_2_min"),
        (seconds < 180, "2_to_3_min"),
        (seconds < 240, "3_to_4_min"),
        (seconds < 300, "4_to_5_min"),
        (seconds < 420, "5_to_7_min"),
        (seconds < 600, "7_to_10_min"),
        (seconds < 1200, "10_to_20_min"),
        else_="20_min_and_over",
    )


def sample_rate_band(c: Columns) -> ColumnElement[Any]:
    rate = c.sample_rate
    return case(
        (or_(rate.is_(None), rate <= 0), UNKNOWN),
        (rate.in_(COMMON_SAMPLE_RATES), cast(rate, String)),
        else_="other",
    )


def channels_band(c: Columns) -> ColumnElement[Any]:
    return case(
        (or_(c.channels.is_(None), c.channels <= 0), UNKNOWN),
        (c.channels == 1, "1"),
        (c.channels == 2, "2"),
        else_="more",
    )


def lossless_key(c: Columns) -> ColumnElement[Any]:
    return case((extension(c).in_(LOSSLESS_FORMATS), "lossless"), else_="lossy")


def decade_key(c: Columns) -> ColumnElement[Any]:
    year = known_year(c)
    return case((year.is_(None), UNKNOWN), else_=cast(year.op("/")(10).op("*")(10), String))


def year_key(c: Columns) -> ColumnElement[Any]:
    year = known_year(c)
    return case((year.is_(None), UNKNOWN), else_=cast(year, String))


def reviewed_cover(c: Columns) -> ColumnElement[bool]:
    """An active reviewer's cover decision that is not "keep the current cover" (the snapshots'
    rule)."""

    decisions = table(
        "reviewer_decisions",
        column("id"),
        column("inventory_record_id"),
        column("kind"),
        column("document"),
    )
    events = table("reviewer_decision_events", column("decision_id"), column("event"))
    return exists().where(
        decisions.c.inventory_record_id == c.id,
        decisions.c.kind == "cover",
        func.coalesce(func.json_extract(decisions.c.document, "$.cover.keep_current"), 0) != 1,
        ~exists().where(
            events.c.decision_id == decisions.c.id,
            events.c.event.in_(("stale", "superseded", "revoked")),
        ),
    )


def tags_read(c: Columns) -> ColumnElement[bool]:
    """0.9.10: a scan could read the file's tags. Of the others nobody knows what they lack."""

    read: ColumnElement[bool] = c.metadata_state == MetadataState.READ.value
    return read


def cover_key(c: Columns) -> ColumnElement[Any]:
    return case(
        (c.artwork_count > 0, "embedded"),
        (reviewed_cover(c), "reviewed"),
        # 0.9.10: nobody could look, so nothing says that it has none.
        (~tags_read(c), "unreadable"),
        else_="none",
    )


# 0.8.37 (part LE): the bands of an embedded cover's shorter side (pixels), smallest first; the
# 300 px preference of the cover rulings is the first boundary.
COVER_SIZE_BANDS: Final[tuple[tuple[str, int | None], ...]] = (
    ("under_300", 300),
    ("300_to_499", 500),
    ("500_to_999", 1000),
    ("1000_to_1499", 1500),
    ("1500_and_over", None),
)


def cover_size_key(c: Columns) -> ColumnElement[Any]:
    """The band of a track's embedded cover by its shorter side, from its *current* cover facts
    (``db/cover_facts_repository``: the row read from the file as it is now, of the reader's
    version): a band of ``COVER_SIZE_BANDS``; ``unreadable`` (the picture or the tag could not be
    read); ``no_cover`` (the facts say the file has no picture, or none was read and the file
    embeds none); ``not_read`` (the file embeds a picture whose facts are not read yet, or
    changed since). One indexed lookup per track (the facts' key is the record's id)."""

    facts, current, key = cover_size_facts(c)
    value = select(key).select_from(facts).where(current).scalar_subquery()
    return func.coalesce(value, case((c.artwork_count > 0, "not_read"), else_="no_cover"))


def cover_size_facts(c: Columns) -> tuple[FromClause, ColumnElement[bool], ColumnElement[Any]]:
    """The unique current facts row and its band, shared by the aggregate and drill-down."""

    facts = table(
        "cover_facts",
        column("inventory_record_id"),
        column("size_bytes"),
        column("modified_time_ns"),
        column("facts_version"),
        column("stale_at"),
        column("status"),
        column("width"),
        column("height"),
    )
    short = func.min(facts.c.width, facts.c.height)
    band = case(
        *((short < limit, literal(key)) for key, limit in COVER_SIZE_BANDS if limit is not None),
        else_=literal(COVER_SIZE_BANDS[-1][0]),
    )
    key = case(
        (and_(facts.c.status == "picture", facts.c.width.is_not(None)), band),
        (facts.c.status == "no_picture", literal("no_cover")),
        else_=literal("unreadable"),
    )
    current = and_(
        facts.c.inventory_record_id == c.id,
        facts.c.size_bytes == c.size_bytes,
        facts.c.modified_time_ns == c.modified_time_ns,
        facts.c.facts_version == COVER_FACTS_VERSION,
        facts.c.stale_at.is_(None),
    )
    return facts, current, key


def compilation_key(c: Columns) -> ColumnElement[Any]:
    return case(
        (album_key(c).is_(None), "no_album"),
        (func.lower(nonempty(c.album_artist)).in_(VARIOUS_ARTISTS), "various_artists"),
        else_="single_artist",
    )


def _state(name: str) -> Callable[[Columns], ColumnElement[Any]]:
    return lambda c: func.coalesce(nonempty(getattr(c, name)), UNKNOWN)


# Dimensions whose key is one text value per track (never NULL): a chart groups by the key and a
# facet compares it with the bar's key.
KEY_EXPRESSIONS: Final[dict[str, Callable[[Columns], ColumnElement[Any]]]] = {
    "format": extension,
    "bitrate_band": bitrate_band,
    "length_band": length_band,
    "sample_rate": sample_rate_band,
    "channels": channels_band,
    "lossless": lossless_key,
    "decade": decade_key,
    "year": year_key,
    "identification": _state("identification_state"),
    "fingerprint": _state("fingerprint_state"),
    # 0.8.63: the effective verdict: outdated when today's audit does not stand behind
    # the saved one (domain/audit_currency).
    "integrity": lambda c: func.coalesce(nonempty(effective_state_expression(c)), UNKNOWN),
    "confidence": lambda c: func.coalesce(nonempty(c.recording_confidence_band), "none"),
    "cover": cover_key,
    # Any cover, embedded or chosen (Home's "With a cover"): ``yes`` or ``no``; ``unknown`` when
    # the tags could not be read (0.9.11: Home does not count those, its list held them).
    "has_cover": lambda c: case(
        (cover_key(c) == "none", "no"), (cover_key(c) == "unreadable", UNKNOWN), else_="yes"
    ),
    # 0.8.37 (part LE): the embedded cover's shorter side, from the stored cover facts.
    "cover_size": cover_size_key,
    # 0.8.61: a known length (the tracks an average or a median length covers): yes or no.
    "timed": lambda c: case((c.duration_seconds > 0, "yes"), else_="no"),
    "compilation": compilation_key,
    "first_scanned_month": lambda c: func.coalesce(
        func.strftime("%Y-%m", c.discovered_at), UNKNOWN
    ),
}


def missing_expression(
    c: Columns, field: str, junk_genres: Sequence[str] = DEFAULT_JUNK_GENRES
) -> ColumnElement[bool]:
    """The track lacks ``field`` (a tag, or any cover; a junk genre is no genre), as a scan that
    could read its tags says."""

    if field == "cover":
        return cover_key(c) == "none"
    return and_(tags_read(c), _lacks(c, field, junk_genres))


def _lacks(c: Columns, field: str, junk_genres: Sequence[str]) -> ColumnElement[bool]:
    if field == "genre":
        # 0.8.36 part LM: no real genre among the track's genres.
        return lacks_genre(c, junk_genres)
    if field in {"title", "artist", "album", "album_artist"}:
        return nonempty(getattr(c, field)).is_(None)
    if field == "year":
        return known_year(c).is_(None)
    if field == "track_number":
        return or_(c.track_number.is_(None), c.track_number <= 0)
    raise ValueError(f"Unknown missing field: {field!r}")


def folder_prefix(folder: str) -> str:
    return normalize_path(Path(folder)).rstrip("\\/") + os.sep


def filters_expressions(
    c: Columns, filters: AnalyticsFilters, junk_genres: Sequence[str] = DEFAULT_JUNK_GENRES
) -> list[ColumnElement[bool]]:
    """The filter row over ``c``: below one of the folders, one of the genres (``""``: no genre or
    a junk one), inside the years."""

    expressions: list[ColumnElement[bool]] = []
    if filters.folders:
        expressions.append(
            or_(
                *(
                    c.normalized_path.startswith(folder_prefix(folder), autoescape=True)
                    for folder in filters.folders
                )
            )
        )
    if filters.genres:
        named = tuple(genre for genre in filters.genres if genre)
        choices: list[ColumnElement[bool]] = []
        # 0.8.36 part LM: a track matches each of its genres.
        if named:
            choices.append(has_genre(c, named, junk_genres))
        if "" in filters.genres:
            choices.append(lacks_genre(c, junk_genres))
        expressions.append(or_(*choices))
    if filters.has_range:
        # Each comparison already excludes NULL. BETWEEN evaluates the year once, including
        # the applied-match lookup for original releases.
        year = basis_year(c, filters.year_by)
        if filters.year_from is not None and filters.year_to is not None:
            expressions.append(year.between(filters.year_from, filters.year_to))
        elif filters.year_from is not None:
            expressions.append(year >= filters.year_from)
        elif filters.year_to is not None:
            expressions.append(year <= filters.year_to)
    return expressions


# ---- whole albums and artists (subqueries over the same scope and filters) --------------------
# Each ranking has two forms: over a column namespace (the inventory or an alias of it, with the
# scope and filters as ``where``: the Library's drill-down) and over precomputed key columns
# (``*_of``: the columns of Analytics' one read of the filtered tracks, 0.8.8). Both group the same
# keys the same way, so a chart's bar and the tracks it opens agree.
def disc_key(c: Columns) -> ColumnElement[Any]:
    """The disc a track is on (1 without a disc number)."""

    return func.coalesce(case((c.disc_number > 0, c.disc_number), else_=None), 1)


def album_genre_rows_of(
    key: ColumnElement[Any], genre: ColumnElement[Any], where: Sequence[ColumnElement[bool]] = ()
) -> Select[Any]:
    """One row per album and genre (compared by its text key) from an album key and a trimmed
    genre (NULL when empty): ``album_key``, ``genre``, ``tracks``."""

    # 0.9.12: first by the exact spelling, so that the key is made per album and not per track.
    spelled = (
        select(key.label("album_key"), genre.label("genre"), func.count().label("tracks"))
        .where(*where, key.is_not(None))
        .group_by(key, genre)
        .subquery("album_spellings")
    )
    s = spelled.c
    return select(
        s.album_key, func.min(s.genre).label("genre"), func.sum(s.tracks).label("tracks")
    ).group_by(s.album_key, text_key(s.genre))


def album_main_genre_from(per_album: Any) -> Subquery:
    """Each album's most common genre (a genre before none; then the name) from the rows of
    ``album_genre_rows_of`` (a subquery or CTE): ``album_key``, ``genre`` (the snapshots' rule)."""

    ranked = select(
        per_album.c.album_key,
        per_album.c.genre,
        func.row_number()
        .over(
            partition_by=per_album.c.album_key,
            order_by=(
                case((per_album.c.genre.is_(None), 1), else_=0),
                per_album.c.tracks.desc(),
                per_album.c.genre,
            ),
        )
        .label("rank"),
    ).subquery("ranked")
    return (
        select(ranked.c.album_key, ranked.c.genre)
        .where(ranked.c.rank == 1)
        .subquery("album_main_genre")
    )


def album_main_genre_of(
    key: ColumnElement[Any], genre: ColumnElement[Any], where: Sequence[ColumnElement[bool]] = ()
) -> Subquery:
    """Each album's most common genre from an album key and a trimmed genre."""

    return album_main_genre_from(album_genre_rows_of(key, genre, where).subquery("per_album"))


def album_main_genre(
    a: Columns,
    where: Sequence[ColumnElement[bool]],
    junk_genres: Sequence[str] = DEFAULT_JUNK_GENRES,
) -> Subquery:
    """``album_main_genre_of`` over the inventory (or an alias of it) under ``where``."""

    return album_main_genre_of(album_key(a), genre_of(a, junk_genres), where)


def artist_debut_of(
    key: ColumnElement[Any], year: ColumnElement[Any], where: Sequence[ColumnElement[bool]] = ()
) -> Subquery:
    """Each artist's first decade (the decade of their earliest known year) from an artist key
    and a known year: ``artist_key``, ``decade``."""

    return (
        select(
            key.label("artist_key"),
            func.min(year).op("/")(10).op("*")(10).label("decade"),
        )
        .where(*where, key.is_not(None), year.is_not(None))
        .group_by(key)
        .subquery("artist_debut")
    )


def artist_debut(a: Columns, where: Sequence[ColumnElement[bool]]) -> Subquery:
    """``artist_debut_of`` over the inventory (or an alias of it) under ``where``."""

    return artist_debut_of(artist_key(a), known_year(a), where)


def album_completeness_of(
    key: ColumnElement[Any],
    disc: ColumnElement[Any],
    track_number: ColumnElement[Any],
    track_total: ColumnElement[Any],
    where: Sequence[ColumnElement[bool]] = (),
) -> Subquery:
    """Each album's completeness: ``complete`` (every disc present has each track number from
    1 to its track total), ``missing_tracks`` (a disc lacks one) or ``no_track_total``."""

    total = func.max(case((track_total > 0, track_total), else_=None))
    present = func.count(
        distinct(
            case(
                (and_(track_number > 0, track_number <= track_total), track_number),
                else_=None,
            )
        )
    )
    # 0 complete, 1 no track total, 2 missing tracks: an album takes its worst disc.
    per_disc = (
        select(
            key.label("album_key"),
            case((total.is_(None), 1), (present >= total, 0), else_=2).label("rank"),
        )
        .where(*where, key.is_not(None))
        .group_by(key, disc)
        .subquery("per_disc")
    )
    worst = func.max(per_disc.c.rank)
    return (
        select(
            per_disc.c.album_key,
            case(
                (worst == 2, "missing_tracks"), (worst == 1, "no_track_total"), else_="complete"
            ).label("state"),
        )
        .group_by(per_disc.c.album_key)
        .subquery("album_completeness")
    )


def album_completeness(a: Columns, where: Sequence[ColumnElement[bool]]) -> Subquery:
    """``album_completeness_of`` over the inventory (or an alias of it) under ``where``."""

    return album_completeness_of(album_key(a), disc_key(a), a.track_number, a.track_total, where)


# ---- the folders below the roots ----------------------------------------------------------------
# A track outside every root (a file added on its own) gets a key no folder can have (an absolute
# path never starts with "*").
LOOSE_KEY: Final = "*file:"


def root_keys(roots: Sequence[ScanRoot]) -> list[tuple[str, str]]:
    """The Library's roots as ``(normalized key without a trailing separator, label)``, longest
    key first (a track under nested roots belongs to the innermost): ``top_folder``'s roots."""

    keys = [
        (normalize_path(root.path).rstrip("\\/"), str(root.path).rstrip("\\/")) for root in roots
    ]
    keys.sort(key=lambda item: -len(item[0]))
    return keys


def loose_folder_key(normalized: str) -> str:
    """0.8.61: Storage by folder's key of the folder holding a file outside every root (its
    normalized parent folder after ``LOOSE_KEY``)."""

    return LOOSE_KEY + normalized.rsplit(os.sep, 1)[0]


def top_folder_facet(
    c: Columns, value: str, roots: Sequence[tuple[str, str]]
) -> ColumnElement[bool]:
    """0.8.61: the tracks of one Storage by folder bar: those whose ``top_folder`` key is
    ``value`` (a folder directly below a root, or a root itself for the files directly in it),
    or, for ``loose_folder_key``'s keys, the files outside every root directly in that folder.
    Before, the bar opened every track below the folder (``folder``), which with nested roots
    also listed the tracks the inner roots' own bars counted."""

    key = top_folder(c, roots)
    if not value.startswith(LOOSE_KEY):
        same: ColumnElement[bool] = key == value
        return same
    parent = value[len(LOOSE_KEY) :] + os.sep
    rest = func.substr(c.normalized_path, len(parent) + 1)
    return and_(
        key.startswith(LOOSE_KEY, autoescape=True),
        c.normalized_path.startswith(parent, autoescape=True),
        func.instr(rest, os.sep) == 0,
    )


def top_folder(c: Columns, roots: Sequence[tuple[str, str]]) -> ColumnElement[Any]:
    """The key of the folder directly below the root a track is under.

    ``roots`` are ``(normalized key without a trailing separator, label)``, longest first (a
    track under nested roots belongs to the innermost). The key is the folder's normalized path
    (what ``folder_prefix`` makes of the folder, so a "folder" drill-down lists exactly its
    tracks); a track directly in a root has the root's key itself, and a track outside every root
    ``LOOSE_KEY`` plus its normalized path. One ``instr`` per track (0.8.8): the folder's label is
    the same span of the group's stored paths, read once per folder (``folder_label``).
    """

    keys: list[tuple[ColumnElement[bool], ColumnElement[Any]]] = []
    for root_key, _root_label in roots:
        prefix = root_key + os.sep
        start = len(prefix)
        below = func.substr(c.normalized_path, 1, start) == prefix
        cut = func.instr(func.substr(c.normalized_path, start + 1), os.sep)
        # No separator after the root (cut 0): the root's own key.
        keys.append((below, func.substr(c.normalized_path, 1, cut + (start - 1))))
    loose_key = literal(LOOSE_KEY).op("||")(c.normalized_path)
    return case(*keys, else_=loose_key) if keys else loose_key


def folder_label(key: str, path: str, roots: Sequence[tuple[str, str]]) -> tuple[str, str]:
    """What a ``top_folder`` key names, from one stored path in its group: ``("folder", label)``,
    ``("direct", root label)`` or ``("loose", path)``."""

    if key.startswith(LOOSE_KEY):
        return "loose", path
    for root_key, root_label in roots:
        if key == root_key:
            return "direct", root_label
    # The normalized path keeps the stored path's length (the drill-down relies on it too).
    return "folder", path[: len(key)]


# Bits of ``missing_tags`` (the tags of MISSING_FIELDS; "cover" is the cover key's "none").
MISSING_TAGS: Final[tuple[str, ...]] = (
    "title",
    "artist",
    "album",
    "album_artist",
    "year",
    "genre",
    "track_number",
)


def missing_tags(
    c: Columns, junk_genres: Sequence[str] = DEFAULT_JUNK_GENRES
) -> ColumnElement[Any]:
    """One bit per tag of ``MISSING_TAGS`` the track lacks (bit ``i`` is ``1 << i``)."""

    bits: ColumnElement[Any] = literal(0)
    for index, name in enumerate(MISSING_TAGS):
        bits = bits.op("+")(case((_lacks(c, name, junk_genres), 1 << index), else_=0))
    return case((tags_read(c), bits), else_=0)


# ---- facets -------------------------------------------------------------------------------------
def facet_expression(
    facet: AnalyticsFacet,
    c: Columns,
    where_for: WhereFor,
    junk_genres: Sequence[str] = DEFAULT_JUNK_GENRES,
    *,
    roots: Sequence[tuple[str, str]] = (),
    played: Mapping[str, Sequence[int]] | None = None,
) -> ColumnElement[bool]:
    """The tracks of one bar: ``facet`` over ``c``. ``where_for(alias)`` gives the scope and
    filters the album, artist and completeness rankings are computed over; ``junk_genres`` are
    the genres the chart counted as no genre; ``roots`` the Library's roots (``root_keys``) a
    Storage by folder bar is below; ``played`` (0.8.64) each played mark's tracks by its value
    (``AnalyticsSlice.played``)."""

    dimension, value = facet.dimension, facet.value
    key_expression = KEY_EXPRESSIONS.get(dimension)
    if key_expression is not None:
        return key_expression(c) == value
    if dimension == "top_folder":
        return top_folder_facet(c, value, roots)
    if dimension == "genre":
        # 0.8.36 part LM: a track matches each of its genres.
        if value == "":
            return lacks_genre(c, junk_genres)
        return has_genre(c, (value,), junk_genres)
    if dimension == "artist":
        key = artist_key(c)
        return key.is_(None) if value == "" else key == value
    if dimension == "folder":
        below: ColumnElement[bool] = c.normalized_path.startswith(
            folder_prefix(value), autoescape=True
        )
        return below
    if dimension == "track":
        same: ColumnElement[bool] = c.id == int(value)
        return same
    if dimension == "missing":
        return missing_expression(c, value, junk_genres)
    if dimension == "genre_mark":
        # Genres over time (unreleased): one mark of its figures (db/genre_history_expressions).
        from beatneat.application.genre_history.families import bundled_family_map
        from beatneat.db.genre_history_expressions import genre_mark_expression
        from beatneat.domain.genre_marks import GenreMark

        families = [item.family_id for item in bundled_family_map().families]
        mark = GenreMark.decoded(value)
        tracks = None
        if played is not None:
            # 0.8.64: the counted tracks are kept by the mark's own compact JSON; an equal
            # spelling (other spacing or key order) is the same mark.
            tracks = played.get(value)
            if tracks is None:
                tracks = played.get(mark.encoded())
        return genre_mark_expression(mark, c, where_for, junk_genres, families, tracks=tracks)
    alias = aliased(InventoryRecordModel)
    where = where_for(alias)
    if dimension == "album_genre":
        ranked = album_main_genre(alias, where, junk_genres)
        match = (
            ranked.c.genre.is_(None)
            if value == ""
            else text_key(ranked.c.genre) == folded_text(value)
        )
        return album_key(c).in_(select(ranked.c.album_key).where(match))
    if dimension == "artist_debut_decade":
        debut = artist_debut(alias, where)
        decade = int(value) if value.lstrip("-").isdigit() else None
        return artist_key(c).in_(select(debut.c.artist_key).where(debut.c.decade == decade))
    if dimension == "album_completeness":
        complete = album_completeness(alias, where)
        return album_key(c).in_(select(complete.c.album_key).where(complete.c.state == value))
    raise ValueError(f"Unknown analytics facet dimension: {dimension!r}")


def analytics_slice_expressions(inventory_filter: InventoryFilter) -> list[ColumnElement[bool]]:
    """The Library's drill-down: the slice's filters and facet, with the album and artist
    rankings computed over the same roots, availability and filters as the chart."""

    analytics = inventory_filter.analytics
    if analytics is None:
        return []
    base = InventoryFilter(
        scope_roots=inventory_filter.scope_roots,
        scope_files=inventory_filter.scope_files,
        scope_required=inventory_filter.scope_required,
        include_unavailable=inventory_filter.include_unavailable,
    )
    junk = analytics.junk_genres
    expressions = filters_expressions(InventoryRecordModel, analytics.filters, junk)
    roots = root_keys(inventory_filter.scope_roots)

    def where_for(alias: Columns) -> list[ColumnElement[bool]]:
        return [
            *scope_expressions(base, alias),
            *filters_expressions(alias, analytics.filters, junk),
        ]

    # 0.8.61: the facets of one dimension combine with OR, the dimensions with AND.
    played = analytics.played_tracks()
    for dimension, facets in analytics.by_dimension().items():
        key_expression = KEY_EXPRESSIONS.get(dimension)
        if key_expression is not None and len(facets) > 1:
            # One key per track compared with the marks' keys (the 1950s or the 1960s).
            expressions.append(key_expression(InventoryRecordModel).in_([f.value for f in facets]))
            continue
        matches = [
            facet_expression(
                item, InventoryRecordModel, where_for, junk, roots=roots, played=played
            )
            for item in facets
        ]
        expressions.append(matches[0] if len(matches) == 1 else or_(*matches))
    return expressions


__all__ = [
    "CANDIDATES",
    "COMMON_SAMPLE_RATES",
    "KEY_EXPRESSIONS",
    "LOOSE_KEY",
    "LOSSLESS_FORMATS",
    "MISSING_TAGS",
    "UNKNOWN",
    "VARIOUS_ARTISTS",
    "added_year",
    "album_completeness",
    "album_completeness_of",
    "album_genre_rows_of",
    "album_key",
    "album_main_genre",
    "album_main_genre_from",
    "album_main_genre_of",
    "analytics_slice_expressions",
    "applied_original_year",
    "artist_debut",
    "artist_debut_of",
    "artist_key",
    "basis_year",
    "disc_key",
    "extension",
    "facet_expression",
    "filters_expressions",
    "folder_label",
    "folder_prefix",
    "genre_list",
    "genre_of",
    "genre_several",
    "has_genre",
    "known_year",
    "lacks_genre",
    "loose_folder_key",
    "missing_expression",
    "missing_tags",
    "nonempty",
    "original_year",
    "owner_key",
    "root_keys",
    "top_folder",
    "top_folder_facet",
]
