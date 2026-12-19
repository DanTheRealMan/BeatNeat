"""The SQL of the Genres over time marks: the tracks the Library lists for one (unreleased).

A Genres over time figure counts the Library's tracks in Python from one read
(``application/genre_history/cube``); the Library lists a mark's tracks with the SQL here
(``genre_mark_expression``, the ``genre_mark`` facet of ``analytics_expressions``). Both sides
use the same functions for what they compare: a track's genres placed in families
(``mp3_cleaner_genre_keys``, ``mp3_cleaner_genre_family_weights``) and an artist's key
(``mp3_cleaner_artist_key``, ``mp3_cleaner_owner_key``), registered on every connection by
``db/engine``, and the same SQL for the years and the album key, so the count on a mark and the
tracks it opens agree.

Nothing here reads a media file or writes.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any, Final

from sqlalchemy import (
    String,
    and_,
    case,
    cast,
    column,
    exists,
    false,
    func,
    literal,
    null,
    or_,
    select,
    table,
)
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from beatneat.db.analytics_expressions import (
    CANDIDATES,
    added_year,
    album_key,
    applied_original_year,
    artist_key,
    basis_year,
    original_year,
)
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.genre_marks import (
    ANY_PERIOD,
    NO_ALBUM_KEY,
    NO_GENRE_FAMILY,
    UNKNOWN_PERIOD,
    DateBasis,
    GenreMark,
    Grain,
    released_years,
)

type Columns = Any
type WhereFor = Callable[[Columns], Sequence[ColumnElement[bool]]]

UNKNOWN_GROUP: Final = "unknown"
# Tempo bands (beats per minute, from the stored tempo of the playlist audio facts).
TEMPO_BANDS: Final[tuple[tuple[str, str, float | None], ...]] = (
    ("slow", "Slow (under 90 BPM)", 90.0),
    ("moderate", "Moderate (90 to 119 BPM)", 120.0),
    ("fast", "Fast (120 to 149 BPM)", 150.0),
    ("very fast", "Very fast (150 BPM or more)", None),
)
_MOODS: Final = table(
    "track_mood_observations",
    column("track_id"),
    column("size_bytes"),
    column("modified_time_ns"),
    column("mood"),
)
# 0.8.64 (migration 0170): each track's current tempo and key measurement.
_MEASURED: Final = table(
    "track_measurements",
    column("track_id"),
    column("kind"),
    column("size_bytes"),
    column("modified_time_ns"),
    column("outcome"),
    column("bpm"),
    column("initial_key"),
    column("retained_bpm"),
    column("retained_initial_key"),
)


def junk_document(junk: Sequence[str]) -> str:
    """The junk genres as the SQL functions take them (one JSON text)."""

    return json.dumps(list(junk), ensure_ascii=False, separators=(",", ":"))


# ---- years --------------------------------------------------------------------------------------
def period_key(c: Columns, basis: DateBasis, grain: Grain) -> ColumnElement[Any]:
    """A track's period: its year ("1977") or decade ("1970") by ``basis``, else unknown."""

    year = basis_year(c, basis)
    value = year if grain == "year" else year.op("/")(10).op("*")(10)
    return case((year.is_(None), UNKNOWN_PERIOD), else_=cast(value, String))


# ---- genres, artists and groups -----------------------------------------------------------------
def genre_keys(c: Columns, junk: Sequence[str], other: str) -> ColumnElement[Any]:
    return func.mp3_cleaner_genre_keys(c.genres, c.genre, junk_document(junk), other)


def has_key(keys: ColumnElement[Any], prefix: str, value: str) -> ColumnElement[bool]:
    return func.instr(keys, f"|{prefix}:{value}|") > 0


def artist_key_of(value: Any, matching: str) -> ColumnElement[Any]:
    return func.mp3_cleaner_artist_key(value, matching)


def member_key(c: Columns, unit: str) -> ColumnElement[Any]:
    """A flow's member: the track artist, or the album artist (else the artist)."""

    if unit == "album_artists":
        return func.mp3_cleaner_owner_key(c.album_artist, c.artist)
    return artist_key_of(c.artist, "exact")


def artists_match(c: Columns, keys: Sequence[str], matching: str) -> ColumnElement[bool]:
    """The track's artist or album artist is one of ``keys`` (``artist_match_key``)."""

    wanted = tuple(keys)
    if not wanted:
        return false()
    return or_(
        artist_key_of(c.artist, matching).in_(wanted),
        artist_key_of(c.album_artist, matching).in_(wanted),
    )


def mood_value(c: Columns) -> ColumnElement[Any]:
    """The track's mood: its current audio measurement, else its first mood tag, else
    unknown (lower case)."""

    measured = (
        select(func.nullif(func.trim(_MOODS.c.mood), ""))
        .where(
            _MOODS.c.track_id == c.id,
            _MOODS.c.size_bytes == c.size_bytes,
            _MOODS.c.modified_time_ns == c.modified_time_ns,
        )
        .scalar_subquery()
    )
    tagged = case(
        (
            func.json_valid(c.playlist_moods) == 1,
            func.nullif(func.trim(func.json_extract(c.playlist_moods, "$[0]")), ""),
        ),
        else_=null(),
    )
    return func.lower(func.coalesce(measured, tagged, literal(UNKNOWN_GROUP)))


def _measured(c: Columns, name: str, *, retained_only: bool = False) -> ColumnElement[Any]:
    """0.8.64: the track's current measured tempo (``bpm``) or opening key (``initial_key``,
    in the form a key tag takes: "F#m"), from the measurements the overnight and batch
    measurements keep (``db/track_measurements``), else NULL."""

    earlier = _MEASURED.c["retained_" + name]
    return (
        select(earlier if retained_only else func.coalesce(_MEASURED.c[name], earlier))
        .where(
            _MEASURED.c.track_id == c.id,
            _MEASURED.c.kind == "tempo_key",
            _MEASURED.c.outcome.in_(("measured", "insufficient_signal", "decode_failed")),
            _MEASURED.c.size_bytes == c.size_bytes,
            _MEASURED.c.modified_time_ns == c.modified_time_ns,
        )
        .scalar_subquery()
    )


def tempo_bpm(c: Columns) -> ColumnElement[Any]:
    """The track's tempo: its BPM tag, else (0.8.64) its current measured tempo, else NULL."""

    tagged = c.playlist_bpm
    return case((tagged > 0, tagged), else_=_measured(c, "bpm"))


def tempo_value(c: Columns) -> ColumnElement[Any]:
    bpm = tempo_bpm(c)
    whens: list[tuple[ColumnElement[bool], str]] = [(or_(bpm.is_(None), bpm <= 0), UNKNOWN_GROUP)]
    for key, _label, below in TEMPO_BANDS:
        if below is not None:
            whens.append((bpm < below, key))
    return case(*whens, else_=TEMPO_BANDS[-1][0])


def tempo_band(bpm: float | None) -> str:
    """``tempo_value`` of a tempo already read (``tempo_bpm``)."""

    if bpm is None or bpm <= 0:
        return UNKNOWN_GROUP
    return next(key for key, _label, below in TEMPO_BANDS if below is None or bpm < below)


def musical_key(c: Columns) -> ColumnElement[Any]:
    """The track's key as the playlist facts compare it (lower case): its key tag, else
    (0.8.64) its current measured opening key, else NULL."""

    return func.lower(
        func.coalesce(
            func.nullif(func.trim(c.playlist_musical_key), ""),
            func.nullif(func.trim(_measured(c, "initial_key")), ""),
        )
    )


def key_value(c: Columns) -> ColumnElement[Any]:
    return func.coalesce(musical_key(c), UNKNOWN_GROUP)


def measured_facts(c: Columns) -> ColumnElement[Any]:
    """0.8.64: which of the track's tempo (``t``) and key (``k``) come from a measurement
    because it has no such tag. Uppercase marks a retained, unconfirmed estimate."""

    tempo = case(
        (
            and_(or_(c.playlist_bpm.is_(None), c.playlist_bpm <= 0), _measured(c, "bpm") > 0),
            case((_measured(c, "bpm", retained_only=True).is_not(None), "T"), else_="t"),
        ),
        else_=literal(""),
    )
    key = case(
        (
            and_(
                func.coalesce(func.trim(c.playlist_musical_key), "") == "",
                func.coalesce(func.trim(_measured(c, "initial_key")), "") != "",
            ),
            case((_measured(c, "initial_key", retained_only=True).is_not(None), "K"), else_="k"),
        ),
        else_=literal(""),
    )
    return tempo.op("||")(key)


def group_match(
    c: Columns, grouping: str, group: str, junk: Sequence[str], other: str
) -> ColumnElement[bool]:
    """The track's ``grouping`` value is ``group`` (``unknown``: it has none)."""

    value = group.casefold()
    keys = genre_keys(c, junk, other)
    if grouping == "family":
        return has_key(keys, "f", value)
    if grouping == "genre":
        if value == UNKNOWN_GROUP:
            return func.instr(keys, "|g:") == 0
        return has_key(keys, "g", value)
    if grouping == "style":
        if value == UNKNOWN_GROUP:
            return func.instr(keys, "|s:") == 0
        return has_key(keys, "s", value)
    if grouping == "mood":
        return mood_value(c) == value
    if grouping == "tempo":
        return tempo_value(c) == value
    if grouping == "key":
        return key_value(c) == value
    raise ValueError(f"Unknown grouping: {grouping!r}")


# ---- marks --------------------------------------------------------------------------------------
def flow_members(
    mark: GenreMark,
    where_for: WhereFor,
    junk: Sequence[str],
    families: Sequence[str],
) -> Any:
    """The members of a flow: main family ``mark.family`` in decade ``mark.period`` and
    ``mark.to_family`` in the next (the most weight among their tracks, ties to the family
    order), over the figure's scope and filters."""

    if mark.unit is None or mark.period is None:
        raise ValueError("A genre mark is missing a field its kind needs.")
    neighbours = (str(int(mark.period) - 10), str(int(mark.period) + 10))
    decades: tuple[str | None, ...] = (
        (mark.period, mark.to_period)
        if mark.kind == "flow"
        else (neighbours[0], mark.period, neighbours[1])
    )
    alias = aliased(InventoryRecordModel)
    member = member_key(alias, mark.unit)
    decade = period_key(alias, mark.basis, "decade")
    weights = func.json_each(
        func.mp3_cleaner_genre_family_weights(
            alias.genres, alias.genre, junk_document(junk), mark.other, mark.counting
        )
    ).table_valued("key", "value", name="weights")
    rows = (
        select(
            member.label("m"),
            decade.label("d"),
            weights.c.key.label("f"),
            func.sum(weights.c.value).label("w"),
        )
        .select_from(alias)
        .join(weights, literal(True))
        .where(*where_for(alias), member.is_not(None), decade.in_(decades))
        .group_by(member, decade, weights.c.key)
        .subquery("flow_weights")
    )
    order = case(*((rows.c.f == name, index) for index, name in enumerate(families)), else_=999)
    ranked = select(
        rows.c.m,
        rows.c.d,
        rows.c.f,
        func.row_number()
        .over(partition_by=(rows.c.m, rows.c.d), order_by=(rows.c.w.desc(), order))
        .label("rank"),
    ).subquery("flow_ranked")
    first = ranked.alias("flow_from")
    second = ranked.alias("flow_to")
    if mark.kind == "node":
        return (
            select(first.c.m)
            .where(first.c.rank == 1, first.c.d == mark.period, first.c.f == mark.family)
            .where(
                exists()
                .where(
                    second.c.m == first.c.m,
                    second.c.rank == 1,
                    second.c.d.in_(neighbours),
                )
                .correlate(first)
            )
        )
    return (
        select(first.c.m)
        .join(second, second.c.m == first.c.m)
        .where(
            first.c.rank == 1,
            second.c.rank == 1,
            first.c.d == mark.period,
            first.c.f == mark.family,
            second.c.d == mark.to_period,
            second.c.f == mark.to_family,
        )
    )


def unit_of(c: Columns, counted: str) -> ColumnElement[Any]:
    """What an album or artist cell counts once: the album key, or the Library's artist key
    (the keys of the Library's own "N albums" and "N artists")."""

    return album_key(c) if counted == "albums" else artist_key(c)


def main_units(
    mark: GenreMark,
    where_for: WhereFor,
    junk: Sequence[str],
    families: Sequence[str],
) -> Any:
    """The albums (or artists) whose main family (or genre) in the mark's period is the
    mark's: the most weight among their tracks of the period (a track without a genre has
    none), ties to the family order (or the genre's name); without any weight, No genre."""

    if mark.grain is None or mark.period is None:
        raise ValueError("A genre mark is missing a field its kind needs.")
    alias = aliased(InventoryRecordModel)
    unit = unit_of(alias, mark.counted)
    if mark.kind == "rest":
        level = "family" if mark.grouping == "family" else "genre"
        wanted = None
    else:
        level = "family" if mark.family is not None else "genre"
        wanted = mark.family if mark.family is not None else mark.genre
    weights = func.json_each(
        func.mp3_cleaner_genre_weights(
            alias.genres, alias.genre, junk_document(junk), mark.other, mark.counting, level
        )
    ).table_valued("key", "value", name="weights")
    rows = (
        select(unit.label("m"), weights.c.key.label("f"), func.sum(weights.c.value).label("w"))
        .select_from(alias)
        .join(weights, literal(True))
        .where(
            *where_for(alias),
            unit.is_not(None),
            period_key(alias, mark.basis, mark.grain) == mark.period,
        )
        .group_by(unit, weights.c.key)
        .subquery("unit_weights")
    )
    real = case((rows.c.f == NO_GENRE_FAMILY, 1), else_=0)
    ordering: list[Any] = [real, rows.c.w.desc()]
    if level == "family":
        ordering.append(
            case(*((rows.c.f == name, index) for index, name in enumerate(families)), else_=999)
        )
    ordering.append(rows.c.f)
    ranked = select(
        rows.c.m,
        rows.c.f,
        func.row_number().over(partition_by=rows.c.m, order_by=ordering).label("rank"),
    ).subquery("unit_ranked")
    if mark.kind != "rest":
        return select(ranked.c.m).where(ranked.c.rank == 1, ranked.c.f == wanted)
    # A folded "Other": the units whose main family or genre is not a named one (of the
    # series' family, when it is one family's genres: never No genre then).
    folded: list[ColumnElement[bool]] = [ranked.c.rank == 1, ranked.c.f.not_in(mark.keys)]
    if mark.family is not None:
        folded += [
            ranked.c.f != NO_GENRE_FAMILY,
            func.mp3_cleaner_genre_family(ranked.c.f) == mark.family,
        ]
    return select(ranked.c.m).where(*folded)


def rest_tracks(mark: GenreMark, c: Columns, junk: Sequence[str]) -> ColumnElement[bool]:
    """A track of a series' folded "Other" (``rest`` mark, counting tracks): it counts under a
    family or genre that is not one of the named ``keys`` (``mp3_cleaner_genre_rest``)."""

    named = json.dumps(list(mark.keys), ensure_ascii=False, separators=(",", ":"))
    return (
        func.mp3_cleaner_genre_rest(
            c.genres,
            c.genre,
            junk_document(junk),
            mark.other,
            mark.grouping or "genre",
            mark.family or "",
            named,
        )
        == 1
    )


def _pair_albums(mark: GenreMark, where_for: WhereFor, junk: Sequence[str]) -> Any:
    alias = aliased(InventoryRecordModel)
    keys = genre_keys(alias, junk, mark.other)
    key = album_key(alias)
    if mark.genre is None or mark.other_genre is None:
        raise ValueError("A genre mark is missing a field its kind needs.")
    return (
        select(key)
        .where(*where_for(alias), key.is_not(None))
        .group_by(key)
        .having(
            and_(
                func.max(has_key(keys, "g", mark.genre)) == 1,
                func.max(has_key(keys, "g", mark.other_genre)) == 1,
            )
        )
    )


def _album_is(c: Columns, key: str | None) -> ColumnElement[bool]:
    album = album_key(c)
    if key is None or key == NO_ALBUM_KEY:
        return album.is_(None)
    return album == key


def in_years(c: Columns, mark: GenreMark) -> list[ColumnElement[bool]]:
    """0.8.64: the track's year by the mark's basis is inside the mark's year range (none when
    the mark has no range)."""

    if mark.year_from is None or mark.year_to is None:
        return []
    year = basis_year(c, mark.range_basis or mark.basis)
    return [year.is_not(None), year >= mark.year_from, year <= mark.year_to]


def _mood_box_match(mark: GenreMark, c: Columns) -> ColumnElement[bool]:
    from beatneat.db.models import TrackMoodObservationModel
    from beatneat.domain.mood_map import MoodBox

    box = MoodBox.decode(mark.group or "")
    mood = TrackMoodObservationModel
    axis = mood.valence_raw if box.axis == "brightness" else mood.energy_raw
    wanted = [
        mood.track_id == c.id,
        mood.size_bytes == c.size_bytes,
        mood.modified_time_ns == c.modified_time_ns,
        axis.between(box.mood_min, box.mood_max),
    ]
    if box.across == "energy":
        # The energy map holds every song with both readings, also one without a tempo.
        wanted.append(mood.energy_raw.between(*box.across_limits))
        return exists(select(literal(1)).where(*wanted))
    bpm = tempo_bpm(c)
    measured = exists(select(literal(1)).where(*wanted))
    return and_(bpm > 0, bpm.between(box.bpm_min, box.bpm_max), measured)


def genre_mark_expression(
    mark: GenreMark,
    c: Columns,
    where_for: WhereFor,
    junk: Sequence[str],
    families: Sequence[str] = (),
    *,
    tracks: Sequence[int] | None = None,
) -> ColumnElement[bool]:
    """The tracks of one mark over ``c`` (``where_for(alias)``: the scope and filters a flow or
    an album pair is computed over, as the figure was). ``tracks`` (0.8.64): a played mark's
    tracks, as its figure counted them (its plays live outside the database).

    0.8.64: a mark read inside the Genre explorer's year range keeps to the tracks of that range,
    and works out its flows, main families and album pairs over them too (as the figure did).

    0.8.64, Played in: a mark by the year played is its genre part and ``tracks``, the tracks
    with a dated play in its years (``played_years.tracks_played``; its range is in them)."""

    kind = mark.kind
    if mark.basis == "played" and kind != "played":
        return _played_basis(mark, c, junk, tracks)
    if mark.released is not None and kind != "played":
        # (A played mark's tracks were counted inside its release years.)
        years = released_years(mark.released)
        year = basis_year(c, "original")
        return and_(
            genre_mark_expression(
                replace(mark, released=None), c, where_for, junk, families, tracks=tracks
            ),
            year.is_(None) if years is None else year.between(*years),
        )
    if mark.year_from is not None and mark.year_to is not None:
        inner = replace(mark, year_from=None, year_to=None, range_basis=None)

        def ranged(alias: Columns) -> Sequence[ColumnElement[bool]]:
            return [*where_for(alias), *in_years(alias, mark)]

        return and_(
            genre_mark_expression(inner, c, ranged, junk, families, tracks=tracks),
            *in_years(c, mark),
        )
    if kind == "played":
        if tracks is None:
            where = "" if mark.period == ANY_PERIOD else " with Played in"
            raise ValueError(
                f"Open Owned & played{where} again to list the tracks the figure counted."
            )
        rows = func.json_each(json.dumps(list(tracks))).table_valued("value")
        played: ColumnElement[bool] = c.id.in_(select(rows.c.value))
        return played
    keys = genre_keys(c, junk, mark.other)
    if kind == "family":
        if mark.family is None:
            raise ValueError("A genre mark is missing a field its kind needs.")
        return has_key(keys, "f", mark.family)
    if kind == "genre":
        if mark.genre is None:
            raise ValueError("A genre mark is missing a field its kind needs.")
        return has_key(keys, "g", mark.genre)
    if kind in {"cell", "period"}:
        if mark.grain is None or mark.period is None:
            raise ValueError("A genre mark is missing a field its kind needs.")
        when = period_key(c, mark.basis, mark.grain) == mark.period
        if kind == "period":
            return when
        if mark.counted != "tracks":
            return and_(
                unit_of(c, mark.counted).in_(main_units(mark, where_for, junk, families)), when
            )
        if mark.family is not None:
            return and_(has_key(keys, "f", mark.family), when)
        if mark.genre is None:
            raise ValueError("A genre mark is missing a field its kind needs.")
        return and_(has_key(keys, "g", mark.genre), when)
    if kind == "rest":
        if mark.grain is None or mark.period is None:
            raise ValueError("A genre mark is missing a field its kind needs.")
        when = period_key(c, mark.basis, mark.grain) == mark.period
        if mark.counted != "tracks":
            return and_(
                unit_of(c, mark.counted).in_(main_units(mark, where_for, junk, families)), when
            )
        return and_(rest_tracks(mark, c, junk), when)
    if kind == "spelling":
        if mark.genre is None:
            raise ValueError("A genre mark is missing a field its kind needs.")
        return has_key(keys, "t", mark.genre)
    if kind == "group":
        if mark.grouping is None or mark.group is None:
            raise ValueError("A genre mark is missing a field its kind needs.")
        found = (
            key_value(c).in_((mark.group, *mark.keys))
            if mark.keys
            else group_match(c, mark.grouping, mark.group, junk, mark.other)
        )
        if mark.by is not None and mark.by_value is not None:
            found = and_(found, group_match(c, mark.by, mark.by_value, junk, mark.other))
        if mark.family is not None:
            found = and_(found, has_key(keys, "f", mark.family))
        return found
    if kind == "mood_box":
        found = _mood_box_match(mark, c)
        if mark.genre is not None:
            found = and_(found, has_key(keys, "g", mark.genre))
        # A dot of one family's map holds only the tracks with both families.
        for family in dict.fromkeys((mark.family, mark.within)):
            if family is not None:
                found = and_(found, has_key(keys, "f", family))
        return found
    if kind == "pair":
        if mark.genre is None or mark.other_genre is None:
            raise ValueError("A genre mark is missing a field its kind needs.")
        both = and_(has_key(keys, "g", mark.genre), has_key(keys, "g", mark.other_genre))
        if mark.scope == "track":
            return both
        either = or_(has_key(keys, "g", mark.genre), has_key(keys, "g", mark.other_genre))
        return and_(album_key(c).in_(_pair_albums(mark, where_for, junk)), either)
    if kind == "album" and not mark.artists:
        return _album_is(c, mark.album)
    if kind in {"flow", "node"}:
        if mark.unit is None:
            raise ValueError("A genre mark is missing a field its kind needs.")
        members = flow_members(mark, where_for, junk, families)
        decade = period_key(c, mark.basis, "decade")
        decades = (mark.period, mark.to_period) if kind == "flow" else (mark.period,)
        return and_(member_key(c, mark.unit).in_(members), decade.in_(decades))
    from beatneat.application.genre_history.families import artist_match_key

    names = [artist_match_key(name, mark.matching) for name in mark.artists]
    matched = artists_match(c, [name for name in names if name is not None], mark.matching)
    if kind == "artists":
        return matched
    if kind == "album":
        return and_(matched, _album_is(c, mark.album))
    if kind == "lane":
        if mark.grouping is None or mark.group is None:
            raise ValueError("A genre mark is missing a field its kind needs.")
        found = and_(matched, group_match(c, mark.grouping, mark.group, junk, mark.other))
        if mark.album is not None:
            found = and_(found, _album_is(c, mark.album))
        return found
    raise ValueError(f"Unknown genre mark kind: {kind!r}")


def _played_basis(
    mark: GenreMark, c: Columns, junk: Sequence[str], tracks: Sequence[int] | None
) -> ColumnElement[bool]:
    """A mark by the year played: its genre part, of the tracks played in its years."""

    if tracks is None:
        raise ValueError(
            "Open the figure again to list these tracks: a mark by the year played lists the "
            "tracks counted from the plays."
        )
    rows = func.json_each(json.dumps(list(tracks))).table_valued("value")
    played: ColumnElement[bool] = c.id.in_(select(rows.c.value))
    keys = genre_keys(c, junk, mark.other)
    kind = mark.kind
    if kind == "period":
        return played
    if kind == "rest":
        return and_(rest_tracks(mark, c, junk), played)
    if kind in {"family", "cell"} and mark.family is not None:
        return and_(has_key(keys, "f", mark.family), played)
    if kind in {"genre", "cell"} and mark.genre is not None:
        return and_(has_key(keys, "g", mark.genre), played)
    raise ValueError("A genre mark is missing a field its kind needs.")


__all__ = [
    "CANDIDATES",
    "TEMPO_BANDS",
    "UNKNOWN_GROUP",
    "added_year",
    "applied_original_year",
    "artist_key_of",
    "artists_match",
    "basis_year",
    "flow_members",
    "genre_keys",
    "genre_mark_expression",
    "group_match",
    "has_key",
    "in_years",
    "junk_document",
    "key_value",
    "main_units",
    "member_key",
    "mood_value",
    "original_year",
    "period_key",
    "rest_tracks",
    "tempo_band",
    "tempo_bpm",
    "tempo_value",
    "unit_of",
]
