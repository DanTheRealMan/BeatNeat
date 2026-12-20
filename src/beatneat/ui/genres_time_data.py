"""The data layer's Genres over time figures, adapted to the views' figures (0.8.62).

:class:`GenreHistorySource` is the section's source in the desktop application: each call runs
on a worker, reads ``application/genre_history/reads.py`` (which shares one read of the
Library's tracks per database generation) and turns the contract's frozen figures into the
views' (``ui/genres_time_models.py``), keeping every mark (``domain/genre_marks.GenreMark``) so
a selection opens exactly its tracks through ``reads.selection``.

Read-only: nothing here writes the database or a file.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Final, cast

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.families import sql_genre_family
from beatneat.application.genre_history.models import (
    REST_KEY,
    ArtistEvolution,
    ArtistFingerprint,
    ArtistFingerprints,
    FactGrid,
    GenreFamily,
    GenreOverview,
    MusicMatches,
    OwnedPlayed,
    PlayPeriod,
    PlaysSourceInfo,
    SeriesLevel,
)
from beatneat.application.genre_history.models import (
    GenreSeries as DataSeries,
)
from beatneat.application.genre_history.mood_map import MoodMapFigure
from beatneat.application.genre_history.played_years import PlayedByYear
from beatneat.application.genre_history.plays import unread_note
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.domain.genre_fingerprints import FingerprintPin
from beatneat.domain.genre_marks import (
    NO_GENRE_FAMILY,
    OTHER_FAMILY,
    GenreMark,
    Grain,
    YearSpan,
    figure_mark,
    released_text,
)
from beatneat.domain.mood_map import MoodAcross, MoodAxis, MoodBox
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.genre_key_wheel import KeyWheelFigure
from beatneat.ui.genres_extras import (
    NEUTRAL_FAMILIES,
    FactCellView,
    FactGridFigure,
    PlayedByYearFigure,
    PlayedYearRowView,
    PlaysControl,
    display_play_period,
)
from beatneat.ui.genres_fingerprints import (
    ARTISTS_SHOWN,
    FingerprintsFigure,
    FingerprintView,
)
from beatneat.ui.genres_music_search import MATCHES_SHOWN, MusicChoice, MusicChoices
from beatneat.ui.genres_release_strip import (
    OwnedPlayedFigure,
    OwnedPlayedRowView,
    ReleaseTotals,
    release_pick,
)
from beatneat.ui.genres_time_charts import Pick
from beatneat.ui.genres_time_models import (
    COLOURED_FAMILIES,
    EN_DASH,
    OTHER_KEY,
    OTHER_TOO_LONG,
    PLACEMENT_OF_SOURCE,
    PLACEMENTS,
    ArtistChoice,
    BandAlbum,
    BandEvolution,
    BandLaneInfo,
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
    counted_text,
    filter_note,
    period_label,
    program_names,
    short_name,
)
from beatneat.ui.genres_time_source import TimelineQuery

type Drill = dict[str, Any]
type Factory = sessionmaker[Session]

ARTIST_SUGGESTIONS: Final = 2000
ARTIST_SEARCH: Final = 40
# The fingerprints read at once: Show more adds them a board at a time.
FINGERPRINTS_READ: Final = 4 * ARTISTS_SHOWN
# The deepest level the swarm names; a genre the tree does not reach is drawn as "deeper".
UNREACHED_DEPTH: Final = 3


def mark_drill(mark: GenreMark | None, label: str, level: str = "tracks") -> Drill | None:
    """The Library drill-down of one mark (a ``genre_mark`` facet)."""

    if mark is None:
        return None
    document = mark.facet().document()
    return {
        "kind": "library",
        "facet": document,
        "facets": [{**document, "label": label}],
        "label": label,
        "level": level,
    }


def _whole_mark(cells: Mapping[str, Any], span: YearSpan | None) -> GenreMark | None:
    """A whole series' mark from one of its cells' marks (0.8.64): the same genre (or family;
    No genre is the family ``none``), rules (Other's), year basis, whose plays and program,
    over every period of the year range. None when no cell has a mark."""

    marks = [cell.mark for cell in cells.values() if isinstance(cell.mark, GenreMark)]
    chosen = next((mark for mark in marks if mark.kind == "cell"), None)
    if chosen is None:
        return None
    return figure_mark(
        chosen,
        kind="family" if chosen.family is not None else "genre",
        grain=None,
        period=None,
        counted="tracks",
        year_from=None if span is None else span.first,
        year_to=None if span is None else span.last,
    )


def track_drill(record_id: int, label: str) -> Drill:
    document = {"dimension": "track", "value": str(record_id)}
    return {"kind": "library", "facet": document, "label": label, "level": "tracks"}


def colour_order(families: Sequence[GenreFamily]) -> tuple[str, ...]:
    """The families in their fixed display order (``GenreFamily.order``), less the neutral ones:
    the colour slots (``ui/genre_palette``)."""

    ordered = sorted(families, key=lambda family: family.order)
    return tuple(f.family_id for f in ordered if f.family_id not in NEUTRAL_FAMILIES)


def _measure_level(measure: str) -> str:
    return measure if measure in {"albums", "artists"} else "tracks"


def _period(key: str, grain: str, span: YearSpan | None = None) -> GenrePeriod:
    order = int(key) if key.isdigit() else 0
    if grain == "decade":
        if span is not None and order:
            # A decade only partly inside the year range names the years it counts.
            words, note = period_label(order, span.first, span.last)
            return GenrePeriod(key, words, order, f"{key}s", note)
        return GenrePeriod(key, f"{key}s", order, f"{key}s")
    return GenrePeriod(key, key, order, f"{order // 10 * 10}s" if order else "")


def span_rules(span: YearSpan | None) -> dict[str, Any]:
    """A whole mark's year range (0.8.64): its basis and years, or nothing for every year."""

    if span is None:
        return {}
    return {"basis": span.basis, "year_from": span.first, "year_to": span.last}


def timeline_from(
    series: DataSeries, genre_families: dict[str, tuple[str, int]] | None = None
) -> GenreTimeline:
    """The views' timeline of one contract series (cells sparse there, dense here)."""

    grain = series.grain
    span = series.span
    periods = tuple(_period(key, grain, span) for key in series.periods)
    index = {key: position for position, key in enumerate(series.periods)}
    cells: dict[str, dict[str, Any]] = {}
    for cell in series.cells:
        if cell.period in index:
            cells.setdefault(cell.key, {})[cell.period] = cell
    level = _measure_level(series.measure)
    family_labels = {family.family_id: family.label for family in series.families}
    programs = {info.source: info.label for info in series.plays_sources}
    rows: list[GenreSeries] = []
    for key in series.keys:
        label = short_name(series.labels.get(key, key))
        own = cells.get(key, {})
        values = [0.0] * len(periods)
        tracks = [0] * len(periods)
        drills: list[Drill | None] = [None] * len(periods)
        marks: list[object | None] = [None] * len(periods)
        by_source: list[tuple[tuple[str, float], ...]] = [()] * len(periods)
        for period_key, cell in own.items():
            position = index[period_key]
            by_source[position] = tuple(
                (programs.get(source, source), float(plays))
                for source, plays in cell.by_source.items()
            )
            values[position] = float(cell.value)
            tracks[position] = int(cell.tracks)
            marks[position] = cell.mark
            drills[position] = mark_drill(cell.mark, f"{label}, {periods[position].label}", level)
        other = key == REST_KEY
        # A whole series' mark keeps to the year range too (its tracks of those years).
        ranged = span_rules(span)
        if series.basis == "played":
            # 0.8.64, Played in: the series' tracks played in its years, whose plays and how
            # the programs combined.
            ranged = {
                **ranged,
                "basis": "played",
                "account": series.plays_account,
                "plays": series.plays_combine or "sum",
            }
        if series.level == "family":
            family, depth = key, 0
            whole: GenreMark | None = _whole_mark(own, span) or GenreMark(
                "family", family=key, counting=series.counting, **ranged
            )
        else:
            family, depth = (genre_families or {}).get(key, (series.family or "", 1))
            # A missing mark cannot be rebuilt with fewer rules. Only an unknown-year
            # series may have no visible cells to take a whole mark from.
            whole = None if other else _whole_mark(own, span)
            if not other and not own:
                whole = figure_mark("genre", genre=key, counting=series.counting, **ranged)
        rows.append(
            GenreSeries(
                OTHER_KEY if other else key,
                label,
                OTHER_KEY if other else family,
                tuple(values),
                tuple(tracks),
                drills=tuple(drills),
                drill=None if other else mark_drill(whole, label, level),
                depth=depth,
                other=other,
                marks=tuple(marks),
                mark=None if other else whole,
                by_source=tuple(by_source),
                distinct_tracks=series.key_tracks.get(key) if series.key_tracks else None,
            )
        )
    totals = tuple(float(series.period_totals.get(key, 0.0)) for key in series.periods)
    note = _play_summary(series) if series.measure == "plays" else series.note
    if series.level == "genre" and any(
        cell.key == REST_KEY and cell.mark is None for cell in series.cells
    ):
        note = f"{note} {OTHER_TOO_LONG}".strip()
    # Under Played in the plays without a date are the figure's note (not tracks of no year).
    if series.unknown_tracks and series.basis != "played":
        note = " ".join(filter(None, (note, msg.GTIME_UNKNOWN_YEAR(n=series.unknown_tracks))))
    return GenreTimeline(
        series.measure,
        series.basis,
        "families" if series.level == "family" else "subgenres",
        periods,
        tuple(rows),
        totals,
        families=colour_order(series.families),
        family_labels=family_labels,
        note=note,
        unknown_tracks=series.unknown_tracks,
        grain=series.grain,
    )


def every_from(overview: GenreOverview, measure: str) -> EveryGenre:
    genres = tuple(
        GenreCount(
            row.genre,
            short_name(row.label),
            row.family,
            UNREACHED_DEPTH if row.depth is None else min(row.depth, UNREACHED_DEPTH),
            float(row.tracks),
            row.tracks,
            mark_drill(row.mark, short_name(row.label)),
            row.mark,
        )
        for row in overview.rows
    )
    note = "" if measure == "tracks" else msg.GTIME_EVERY_COUNTING()
    return EveryGenre(
        "tracks",
        genres,
        families=tuple(total.family for total in overview.families),
        family_labels={total.family: total.label for total in overview.families},
        note=note,
    )


def names_from(overview: GenreOverview, families: Sequence[GenreFamily] = ()) -> NamesFigure:
    """The family map's board: the Library's spellings by how they were placed, each family's
    genres (styles) and spellings (names), and the largest spellings not placed yet."""

    order = [key for key, _label in PLACEMENTS]
    names = [0] * len(order)
    tracks = [0] * len(order)
    loose: list[LooseName] = []
    styles: dict[str, int] = {}
    spellings: dict[str, int] = {}
    labels = {total.family: total.label for total in overview.families}
    for row in overview.rows:
        styles[row.family] = styles.get(row.family, 0) + 1
    for name in overview.names:
        placement = PLACEMENT_OF_SOURCE.get(name.source, "none")
        position = order.index(placement)
        names[position] += 1
        tracks[position] += name.tracks
        for family in set(name.families):
            spellings[family] = spellings.get(family, 0) + 1
        if placement == "none":
            counts_in = labels.get(name.families[0], "Other") if name.families else "Other"
            label = short_name(name.text)
            loose.append(
                LooseName(
                    label,
                    name.tracks,
                    counts_in,
                    name.mark,
                    mark_drill(name.mark, label),
                    name.text,
                )
            )
    loose.sort(key=lambda item: (-item.tracks, item.text.casefold()))
    rows = [
        NameFamily(
            total.family,
            total.label,
            styles.get(total.family, 0),
            spellings.get(total.family, 0),
            total.tracks,
            total.mark,
            mark_drill(total.mark, total.label),
        )
        for total in overview.families
        if total.family != NO_GENRE_FAMILY
    ]
    if families:
        rank = {family.family_id: family.order for family in families}
        rows.sort(key=lambda item: rank.get(item.family, 999))
    coverage = overview.coverage
    note = ""
    if coverage.without_genre:
        note = msg.GTIME_NO_REAL(tracks=counted_text(coverage.without_genre, "tracks"))
    return NamesFigure(
        tuple(names),
        tuple(tracks),
        tuple(rows),
        tuple(loose),
        family_order=colour_order(families) if families else tuple(r.family for r in rows),
        note=note,
    )


def _mix(
    shares: Sequence[Any], labels: Mapping[str, str] | None = None
) -> tuple[tuple[str, str, float], ...]:
    return tuple(
        (share.key, (labels or {}).get(share.key, share.label), float(share.share))
        for share in shares
    )


def fact_from(grid: FactGrid) -> FactGridFigure:
    cells = tuple(
        FactCellView(
            cell.row,
            cell.column,
            cell.tracks,
            _mix(cell.families),
            cell.mark,
            mark_drill(
                cell.mark,
                f"{grid.labels.get(f'row:{cell.row}', cell.row)}, "
                f"{grid.labels.get(f'column:{cell.column}', cell.column)}",
            ),
            retained=cell.retained,
        )
        for cell in grid.cells
    )
    note = ""
    if grid.key_wheel is not None:
        wheel = grid.key_wheel
        note = msg.GTIME_WHEEL_MISSING(
            n=wheel.no_tempo, count=wheel.no_key, total=wheel.unreadable_key
        )
    elif grid.unknown:
        factor = {"mood": msg.GTIME_MOOD_FACT, "key": msg.GTIME_KEY_FACT}.get(grid.rows_by)
        note = msg.GTIME_GRID_MISSING(
            tracks=counted_text(grid.unknown, "tracks"), kind=factor() if factor else grid.rows_by
        )

    # Measured and unconfirmed facts keep separate explanations and counts.
    if grid.measured_tempo or grid.measured_key:
        tempo = (
            msg.GTIME_MEASURED_TEMPO(tracks=counted_text(grid.measured_tempo, "tracks"))
            if grid.measured_tempo
            else ""
        )
        key = (
            msg.GTIME_MEASURED_KEY(tracks=counted_text(grid.measured_key, "tracks"))
            if grid.measured_key
            else ""
        )
        words = (
            msg.GTIME_AND(first=tempo, second=key)
            if grid.measured_tempo and grid.measured_key
            else tempo or key
        )
        note = f"{note} {msg.GTIME_MEASURED(words=words)}".strip()
    if grid.retained_tempo or grid.retained_key:
        tempo = (
            msg.GTIME_RETAINED_TEMPO(tracks=counted_text(grid.retained_tempo, "tracks"))
            if grid.retained_tempo
            else ""
        )
        key = (
            msg.GTIME_RETAINED_KEY(tracks=counted_text(grid.retained_key, "tracks"))
            if grid.retained_key
            else ""
        )
        words = (
            msg.GTIME_AND(first=tempo, second=key)
            if grid.retained_tempo and grid.retained_key
            else tempo or key
        )
        note = f"{note} {msg.GTIME_RETAINED(words=words)}".strip()
    fields = (
        grid.rows_by,
        grid.columns_by,
        grid.rows,
        grid.columns,
        dict(grid.labels),
        cells,
        grid.tracks,
        grid.unknown,
        colour_order(grid.families),
        note,
    )
    if grid.key_wheel is not None:
        return KeyWheelFigure(*fields, wheel=grid.key_wheel)
    return FactGridFigure(*fields)


def _fingerprint_view(item: ArtistFingerprint) -> FingerprintView:
    return FingerprintView(
        item.artist.key,
        item.artist.name,
        item.artist.tracks,
        _mix(item.families),
        tuple((share.label, float(share.share)) for share in item.genres),
        item.artist.mark,
        mark_drill(item.artist.mark, item.artist.name),
        item.spoke_shares,
        item.outside_share,
        item.family_shares,
        item.shape,
        item.kind,
        item.by,
        item.song.title if item.song is not None else "",
        item.song_spokes,
        item.song_families,
    )


def fingerprints_from(found: ArtistFingerprints) -> FingerprintsFigure:
    return FingerprintsFigure(
        tuple(_fingerprint_view(item) for item in found.artists),
        colour_order(found.families),
        found.spokes,
        {family.family_id: family.label for family in found.families},
        found.wheel_families,
        tuple(_fingerprint_view(item) for item in found.pinned),
    )


def music_from(found: MusicMatches) -> MusicChoices:
    """A search's answers with what choosing each pins."""

    def tracks(count: int) -> str:
        return msg.GTIME_N_TRACKS(n=count)

    return MusicChoices(
        tuple(
            MusicChoice(
                FingerprintPin("artist", item.name, item.name), item.name, "", tracks(item.tracks)
            )
            for item in found.artists
        ),
        tuple(
            MusicChoice(
                FingerprintPin("album", item.key, item.title, item.artist),
                item.title,
                item.artist,
                tracks(item.tracks),
            )
            for item in found.albums
        ),
        tuple(
            MusicChoice(
                FingerprintPin("song", str(item.track_id), item.title, item.artist),
                item.title,
                " · ".join(part for part in (item.artist, item.album) if part),
            )
            for item in found.songs
        ),
    )


def _unreadable(sources: Sequence[PlaysSourceInfo]) -> bool:
    """0.8.64 (review T1016g): whether a figure's plays (or their dates) could not be read:
    it is then never drawn as a figure (no zero, no empty year) nor kept."""

    return any(source.unreadable for source in sources)


def _unread_labels(sources: Sequence[PlaysSourceInfo]) -> tuple[str, ...]:
    """0.8.64 (review T1016h): the programs whose plays could not be read (the explorer names
    them, never a fixed program)."""

    return tuple(source.label for source in sources if source.unreadable)


def _release_picks(
    found: OwnedPlayed, rows: Sequence[OwnedPlayedRowView], *, played: bool
) -> dict[tuple[int | None, str], Pick]:
    """Each release year's exact Library opening, prepared on the worker: every owned song, or
    (``played``) the songs played at least once."""

    by_key = {row.key: row for row in rows}
    result: dict[tuple[int | None, str], Pick] = {}
    for item in found.release_years:
        if played and not item.played_tracks:
            continue
        totals = ReleaseTotals(
            item.track_count,
            item.played_tracks,
            item.plays,
            tuple(artist.name for artist in item.most_played),
            item._played_ids,
        )
        released = released_text(item.year, item.year)
        pick = release_pick(by_key[item.key], released, totals, played=played)
        if pick is not None:
            result[item.year, item.key] = pick
    return result


def _style_family(key: str) -> str:
    """The family a style wears the colour of."""

    return key if key in NEUTRAL_FAMILIES else sql_genre_family(key) or OTHER_FAMILY


def _owned_rows(found: OwnedPlayed) -> tuple[OwnedPlayedRowView, ...]:
    labels = {source.source: source.label for source in found.sources}
    return tuple(
        OwnedPlayedRowView(
            row.key,
            short_name(row.label),
            row.key if found.level == "family" else _style_family(row.key),
            float(row.tracks),
            float(row.track_share),
            float(row.plays),
            float(row.play_share),
            tuple(
                (labels.get(source, source), float(plays))
                for source, plays in row.by_source.items()
            ),
            row.track_count,
            row.mark,
            mark_drill(row.mark, short_name(row.label)),
            row.played_tracks,
            row._played_ids,
            row.played_mark,
            row.most_played,
        )
        for row in found.rows
    )


def owned_from(found: OwnedPlayed, families: OwnedPlayed | None = None) -> OwnedPlayedFigure:
    """The view's figure. ``families``: the same songs by family when ``found`` counts styles
    (the slope chart keeps the families)."""

    if _unreadable(found.sources):
        return OwnedPlayedFigure(
            (),
            tuple((s.label, s.plays, s.tracks, s.note) for s in found.sources),
            found.combine,
            colour_order(found.families),
            _play_summary(found) if found.note else _unread_note(found.sources),
            unreadable=True,
            unreadable_sources=_unread_labels(found.sources),
        )
    sources = tuple((s.label, s.plays, s.tracks, s.note) for s in found.sources)
    rows = _owned_rows(found)
    note = _play_summary(found) or plays_note(found.sources, found.combine)
    if found.track_count:
        note += " " + msg.GTIME_SONGS_PLAYED(count=found.played_tracks, total=found.track_count)
    if found.undated_plays:
        note += " " + msg.GTIME_NO_DATES(count=found.undated_plays)
    return OwnedPlayedFigure(
        rows,
        sources,
        found.combine,
        colour_order(found.families),
        note.strip(),
        release_years=found.release_years,
        release_picks=_release_picks(found, rows, played=False),
        played_picks=_release_picks(found, rows, played=True),
        families_rows=() if families is None else _owned_rows(families),
        period_note=found.period_note,
    )


def _play_summary(figure: DataSeries | OwnedPlayed | PlayedByYear) -> str:
    """Render only complete statements made by the play readers.

    Keep the raw note if any part is unfamiliar, including extra diagnostics. Match the
    range and the per-program breakdown against the actual figure, never a translated label.
    """
    original = figure.note
    if not viewing_draft() or not original:
        return original

    remaining = original
    shown: list[str] = []

    def take(source: str, translated: str) -> None:
        nonlocal remaining
        if source and (remaining == source or remaining.startswith(source + " ")):
            shown.append(translated)
            remaining = remaining[len(source) :].removeprefix(" ")

    if not isinstance(figure, DataSeries) and figure.period_note:
        take(figure.period_note, display_play_period(figure.period_note))
    span = figure.span
    if span is not None and span.basis == "played":
        years = str(span.first) if span.first == span.last else f"{span.first}{EN_DASH}{span.last}"
        only = msg.GNOTES_ONLY if isinstance(figure, DataSeries) else msg.GNOTES_RANGE
        take(only.text.format(years=span.text()), only(years=years))
        empty = msg.GNOTES_EMPTY_RANGE
        take(empty.text.format(years=span.text()), empty(years=years))

    sources = figure.plays_sources if isinstance(figure, DataSeries) else figure.sources
    if _unreadable(sources):
        take(unread_note(sources), _unread_note(sources))
    for reason in (msg.GNOTES_NONE, msg.GNOTES_NO_MATCH, msg.GNOTES_NO_YEAR):
        take(reason.text, reason())

    if isinstance(figure, PlayedByYear) and figure.undated:
        labels = {info.source: info.label for info in sources}
        parts = [
            (labels.get(key, key), round(count))
            for key, count in figure.undated_by_source.items()
            if count
        ]
        total = round(figure.undated)
        breakdown = msg.GNOTES_BREAKDOWN
        take(
            breakdown.plural.format(
                n=f"{total:,}", parts=", ".join(f"{label} {n:,}" for label, n in parts)
            ),
            breakdown(
                n=total, parts=", ".join(f"{label} {display_number(n)}" for label, n in parts)
            ),
        )

    # The time series and the recent period give this total only in the English sentence.
    count = re.match(r"[0-9,]{1,25} ", remaining)
    if count and count[0][0].isdigit():
        n = int(count[0].replace(",", ""))
        if isinstance(figure, DataSeries):
            take(msg.GNOTES_UNDRAWN.plural.format(n=f"{n:,}"), msg.GNOTES_UNDRAWN(n=n))
        else:
            take(msg.GTIME_NO_DATES.text.format(count=f"{n:,}"), msg.GTIME_NO_DATES(count=n))
    take(msg.GNOTES_DATES_FAILED.text, msg.GNOTES_DATES_FAILED())
    return original if remaining else " ".join(shown)


def _program_note(source: PlaysSourceInfo) -> str:
    """Account names and replies without a matching template are data."""
    note = source.note.strip()
    if viewing_draft():
        if source.source == "plex":
            for known in (msg.GCARDS_NOT_YET, msg.GNOTES_EVERYONE, msg.GNOTES_UNKNOWN_ACCOUNT):
                if note == known.text:
                    return known()
        for problem in (msg.GNOTES_DAILY, msg.GNOTES_NOT_CONNECTED):
            if note == problem.text.format(program=source.label):
                return problem(program=source.label)
    return note


def _unread_note(sources: Sequence[PlaysSourceInfo]) -> str:
    source = unread_note(sources)
    if not viewing_draft() or not source:
        return source
    return msg.GTIME_UNREAD_PROGRAM(names=program_names(_unread_labels(sources)))


def plays_note(sources: Sequence[PlaysSourceInfo], combine: str) -> str:
    """The plays sources in words: each program's plays and how they combine, then each
    program's own note (0.8.64: whose Plex plays count, or why a program has none)."""

    if not sources:
        return msg.GTIME_NO_PLAYS()
    # 0.8.64 (review T1016h): a program whose plays could not be read has no figure (never
    # "0 plays"); its own sentence says so, and the readable ones keep their plays.
    readable = [source for source in sources if not source.unreadable]
    parts = [
        msg.GTIME_PROGRAM_PLAYS(source=source.label, count=source.plays) for source in readable
    ]
    method = {
        "sum": msg.GTIME_SUM,
        "highest": msg.GTIME_HIGHEST,
        "per_source": msg.GTIME_PER_SOURCE,
    }.get(combine)
    words = (
        msg.GTIME_COMBINED(counts=", ".join(parts), method=method() if method else combine)
        if readable
        else ""
    )
    notes = [_program_note(source) for source in readable if source.note.strip()]
    return " ".join(part for part in [words, *notes] if part)


def played_drill(mark: GenreMark | None, label: str, tracks: Sequence[int]) -> Drill | None:
    """0.8.64: the Library drill-down of a played mark, with the tracks its figure counted
    (``played``: the Library lists exactly those)."""

    drill = mark_drill(mark, label)
    if drill is None or mark is None:
        return None
    return {**drill, "played": {mark.facet().value: list(tracks)}}


def years_from(found: PlayedByYear) -> PlayedByYearFigure:
    """0.8.64: By year played's figure (years newest first). Each year's bar of a family, and
    its No dates bar, opens the tracks it counted."""

    if _unreadable(found.sources):
        return PlayedByYearFigure(
            (),
            (),
            {},
            {},
            0.0,
            colour_order(found.families),
            _play_summary(found) if found.note else _unread_note(found.sources),
            unreadable=True,
            unreadable_sources=_unread_labels(found.sources),
        )
    labels = {row.key: short_name(row.label) for row in found.rows}
    rows = tuple(
        PlayedYearRowView(
            row.key,
            labels[row.key],
            row.key if found.level == "family" else (found.family or ""),
            float(row.track_share),
            row.track_count,
            float(row.undated),
            row.mark,
            mark_drill(row.mark, labels[row.key]),
            row.undated_mark,
            played_drill(
                row.undated_mark, f"{labels[row.key]}, plays without a date", row.undated_ids
            ),
            len(row.undated_ids),
        )
        for row in found.rows
    )
    cell_picks = {
        (cell.year, cell.key): (
            cell.mark,
            played_drill(
                cell.mark, f"{labels.get(cell.key, cell.key)}, played {cell.year}", cell.track_ids
            ),
            len(cell.track_ids),
        )
        for cell in found.cells
        if cell.mark is not None
    }
    note = _play_summary(found)
    if found.sources:
        words = plays_note(found.sources, found.combine)
        note = f"{note} {words}".strip() if note else words
    return PlayedByYearFigure(
        rows,
        tuple(sorted(found.years, reverse=True)),
        {(cell.year, cell.key): float(cell.plays) for cell in found.cells},
        {int(year): float(total) for year, total in found.year_totals.items()},
        float(found.undated),
        colour_order(found.families),
        note,
        cell_picks,
        period_note=found.period_note,
    )


def band_from(evolution: ArtistEvolution) -> BandEvolution:
    """The band view's figure of one artist's evolution (its albums, songs, lanes and marks)."""

    match = evolution.artists[0] if evolution.artists else None
    artist = (
        ArtistChoice(match.key, match.name, match.tracks)
        if match is not None
        else ArtistChoice("", "", 0)
    )
    genre_families: dict[str, str] = {}
    songs: list[BandSong] = []
    albums: list[BandAlbum] = []
    lane_marks: dict[tuple[str, str], object] = {}
    for album in evolution.albums:
        for group in album.groups:
            for track in group.tracks:
                for genre in track.genres:
                    genre_families.setdefault(genre.casefold(), track.family)
                songs.append(
                    BandSong(
                        track.record_id,
                        track.title,
                        album.album_key,
                        track.year or album.year,
                        genre=track.genres[0] if track.genres else "",
                        family=track.family,
                        drill=track_drill(track.record_id, track.title),
                        group=group.value,
                        genres=track.genres,
                    )
                )
        # The selection names the artists, even on an album whose first group has no mark.
        for share in album.genres:
            if evolution.mark is None:
                continue
            mark = figure_mark(
                evolution.mark,
                kind="lane",
                grouping="genre",
                group=share.key,
                album=album.album_key,
            )
            if mark is not None:
                lane_marks[(album.album_key, share.key)] = mark
        albums.append(
            BandAlbum(
                album.album_key,
                album.title,
                album.year,
                album.tracks,
                cover_record_id=album.cover_record_id,
                drill=mark_drill(album.mark, album.title),
                mark=album.mark,
                genre_mix=tuple((s.key, short_name(s.label), s.tracks) for s in album.genres),
            )
        )
    for group in evolution.loose_tracks:
        for track in group.tracks:
            songs.append(
                BandSong(
                    track.record_id,
                    track.title,
                    "",
                    track.year,
                    genre=track.genres[0] if track.genres else "",
                    family=track.family,
                    drill=track_drill(track.record_id, track.title),
                    group=group.value,
                    genres=track.genres,
                )
            )
    return BandEvolution(
        artist,
        tuple(albums),
        tuple(songs),
        families=colour_order(evolution.families),
        family_labels={family.family_id: family.label for family in evolution.families},
        genre_families=genre_families,
        grouping=evolution.grouping,
        lanes=tuple(
            BandLaneInfo(lane.value, short_name(lane.label), lane.mark) for lane in evolution.lanes
        ),
        lane_marks=lane_marks,
        note="" if evolution.albums or evolution.loose_tracks else msg.GTIME_NO_TRACKS(),
    )


class GenreHistorySource:
    """The section's source in the desktop application (see the module). ``factory`` is called
    on the worker for the application's session factory."""

    def __init__(
        self,
        factory: Callable[[], Factory],
        cache_dir: Path | None = None,
        plays_control: PlaysControl | None = None,
        *,
        data_dir: Path | None = None,
    ) -> None:
        self._factory = factory
        # Derived genre figures can be rebuilt. The library's Plex history cannot.
        self._cache_dir = cache_dir
        self._data_dir = data_dir
        # 0.8.64: Owned and played's Read plays from Plex now and its freshness line.
        self.plays_control = plays_control

    def _plays(self, factory: Factory, account: str | None = None) -> tuple[Any, ...]:
        return tuple(reads.default_plays_sources(factory, self._data_dir, account))

    def _read(self, name: str, factory: Factory, *args: Any, **keywords: Any) -> Any:
        """``reads.<name>`` in the genre worker process (its garbage collections never hold
        the window's interpreter lock); a small Library reads here. The shared read is kept in
        the cache folder across starts."""

        store = self._cache_dir / "genre-history" if self._cache_dir is not None else None
        return reads.in_worker(name, factory, *args, store=store, **keywords)

    def _filters(self, filters: AnalyticsFilters) -> AnalyticsFilters | None:
        return filters if filters.active else None

    def timeline(self, query: TimelineQuery) -> GenreTimeline:
        factory = self._factory()
        level: SeriesLevel = "family" if query.level == "families" else "genre"
        grain: Grain = "decade" if query.granularity == "decade" else "year"
        plays = self._plays(factory, query.account) if query.measure == "plays" else None
        # 0.8.64: the largest styles of the selected years count each track played once.
        counted = {} if query.key_periods is None else {"key_periods": query.key_periods}
        series = self._read(
            "read_series",
            factory,
            level=level,
            grain=grain,
            measure=cast(Any, query.measure),
            basis=cast(Any, query.basis),
            family=query.family,
            top=query.top,
            filters=self._filters(query.filters),
            plays_sources=plays,
            # Only the coloured families (and their genres) are named in the views: the data
            # layer folds every other one into Other, whose mark opens exactly them.
            named_families=COLOURED_FAMILIES,
            span=query.years,
            **counted,
        )
        genre_families = None
        if level == "genre":
            overview = self._read("read_overview", factory, filters=self._filters(query.filters))
            genre_families = {
                row.genre: (row.family, max(1, row.depth or 1)) for row in overview.rows
            }
        timeline = timeline_from(series, genre_families)
        if query.measure == "plays" and _unreadable(series.plays_sources):
            # 0.8.64 (review T1016g): plays (or dates) that could not be read draw nothing.
            words = plays_note(series.plays_sources, series.plays_combine)
            return replace(
                timeline,
                series=(),
                note=" ".join(part for part in (_unread_note(series.plays_sources), words) if part),
                unreadable=True,
                unreadable_sources=_unread_labels(series.plays_sources),
            )
        if query.measure == "plays":
            words = plays_note(series.plays_sources, series.plays_combine)
            timeline = replace(
                timeline, note=(timeline.note + " " if timeline.note else "") + words
            )
        return timeline

    def year_counts(
        self, filters: AnalyticsFilters, basis: str, account: str | None = None
    ) -> YearCounts:
        """The tracks per year by ``basis`` (the year range's strip), from the shared read;
        0.8.64, Played in: the tracks played each year, of ``account``'s plays."""

        factory = self._factory()
        options: dict[str, Any] = {}
        if basis == "played":
            options["plays_sources"] = self._plays(factory, account)
        found = self._read(
            "read_years",
            factory,
            basis=cast(Any, basis),
            filters=self._filters(filters),
            **options,
        )
        return YearCounts(
            found.basis,
            found.years,
            found.unknown,
            filter_note(filters.year_from, filters.year_to),
            unreadable=found.unreadable,
            unreadable_sources=tuple(getattr(found, "unreadable_sources", ())),
        )

    def fact_grid(
        self, filters: AnalyticsFilters, rows_by: str, *, years: YearSpan | None = None
    ) -> FactGridFigure:
        grid = self._read(
            "read_fact_grid",
            self._factory(),
            rows_by=cast(Any, rows_by),
            columns_by="tempo",
            filters=self._filters(filters),
            span=years,
        )
        return fact_from(grid)

    def mood_map(
        self,
        filters: AnalyticsFilters,
        axis: MoodAxis,
        *,
        across: MoodAcross = "tempo",
        box: MoodBox | None = None,
        years: YearSpan | None = None,
    ) -> MoodMapFigure:
        return cast(
            MoodMapFigure,
            self._read(
                "read_mood_map",
                self._factory(),
                axis=axis,
                across=across,
                box=box,
                filters=self._filters(filters),
                span=years,
            ),
        )

    def fingerprints(
        self,
        filters: AnalyticsFilters,
        *,
        years: YearSpan | None = None,
        pins: tuple[FingerprintPin, ...] = (),
    ) -> FingerprintsFigure:
        return fingerprints_from(
            self._read(
                "read_fingerprints",
                self._factory(),
                artists=FINGERPRINTS_READ,
                filters=self._filters(filters),
                span=years,
                pins=pins,
            )
        )

    def find_music(
        self, text: str, filters: AnalyticsFilters, *, years: YearSpan | None = None
    ) -> MusicChoices:
        """The artists, albums and songs that answer ``text``."""

        return music_from(
            self._read(
                "find_music",
                self._factory(),
                text,
                limit=MATCHES_SHOWN,
                filters=self._filters(filters),
                span=years,
            )
        )

    def owned_played(
        self,
        filters: AnalyticsFilters,
        level: str,
        account: str | None = None,
        *,
        years: YearSpan | None = None,
        period: PlayPeriod | None = "all_time",
    ) -> OwnedPlayedFigure:
        factory = self._factory()
        options: dict[str, Any] = {
            "filters": self._filters(filters),
            "plays_sources": self._plays(factory, account),
            "span": years,
            "period": period,
        }
        families = self._read("read_owned_played", factory, level="family", **options)
        if level == "families":
            return owned_from(families)
        # The strip and the table follow the styles; the slope chart keeps the families. Plays
        # read again between the two reads would set one against the other: read both again.
        styles = self._read("read_owned_played", factory, level="genre", **options)
        if (families.version, families.sources) != (styles.version, styles.sources):
            families = self._read("read_owned_played", factory, level="family", **options)
        return owned_from(styles, families)

    def played_by_year(
        self,
        filters: AnalyticsFilters,
        level: str,
        account: str | None = None,
        *,
        years: YearSpan | None = None,
        period: PlayPeriod | None = None,
    ) -> PlayedByYearFigure:
        """0.8.64: what you played each year against what you own (``years``: a range of years
        played, or of the tracks' own years)."""

        factory = self._factory()
        found = self._read(
            "read_played_by_year",
            factory,
            level="family" if level == "families" else "genre",
            filters=self._filters(filters),
            plays_sources=self._plays(factory, account),
            span=years,
            period=period,
        )
        return years_from(found)

    def plays_version(self, account: str | None = None) -> tuple[object, ...]:
        """0.8.64: which copies of ``account``'s plays the figures read now (another read moves
        it, even within the same second)."""

        factory = self._factory()
        return reads.plays_identity(factory, self._plays(factory, account))

    def played_in_problem(self, account: str | None = None) -> str:
        """0.8.64: why Played in can't place plays at their years now (no Plex, no read yet,
        or a read without the play history), else ""."""

        return reads.played_in_problem(self._plays(self._factory(), account))

    def every_genre(
        self, filters: AnalyticsFilters, measure: str, *, years: YearSpan | None = None
    ) -> EveryGenre:
        overview = self._read(
            "read_overview", self._factory(), filters=self._filters(filters), span=years
        )
        return every_from(overview, measure)

    def names(self, filters: AnalyticsFilters) -> NamesFigure:
        factory = self._factory()
        chosen = self._filters(filters)
        overview = self._read("read_overview", factory, filters=chosen)
        # The families' fixed order (their colours) comes with any series (read from memory).
        families = self._read("read_series", factory, grain="decade", filters=chosen).families
        return names_from(overview, families)

    def artists(
        self, filters: AnalyticsFilters, *, years: YearSpan | None = None
    ) -> tuple[ArtistChoice, ...]:
        found = self._read(
            "find_artists",
            self._factory(),
            "",
            limit=ARTIST_SUGGESTIONS,
            filters=self._filters(filters),
            span=years,
        )
        return tuple(ArtistChoice(match.key, match.name, match.tracks) for match in found)

    def search_artists(
        self, text: str, filters: AnalyticsFilters, *, years: YearSpan | None = None
    ) -> tuple[ArtistChoice, ...]:
        found = self._read(
            "find_artists",
            self._factory(),
            text,
            limit=ARTIST_SEARCH,
            filters=self._filters(filters),
            span=years,
        )
        return tuple(ArtistChoice(match.key, match.name, match.tracks) for match in found)

    def band(
        self,
        artist: str,
        filters: AnalyticsFilters,
        grouping: str = "genre",
        basis: str = "release",
        *,
        years: YearSpan | None = None,
    ) -> BandEvolution:
        evolution = self._read(
            "read_artist_evolution",
            self._factory(),
            [artist],
            grouping=cast(Any, grouping),
            basis=cast(Any, years.basis if years is not None else basis),
            filters=self._filters(filters),
            span=years,
        )
        return band_from(evolution)

    def selection(
        self,
        marks: Sequence[object],
        filters: AnalyticsFilters,
        label: str,
        level: str,
        drawn: Mapping[str, Sequence[int]] | None = None,
    ) -> tuple[Drill, int] | None:
        chosen = [mark for mark in marks if isinstance(mark, GenreMark)]
        if not chosen:
            return None
        factory = self._factory()
        # 0.8.64: a played mark's tracks are counted again from these plays (remembered in the
        # worker when its figure was just read).
        played = any(mark.needs_plays for mark in chosen)
        found = self._read(
            "selection",
            factory,
            chosen,
            filters=self._filters(filters),
            label=label,
            chart="Genres over time",
            level=level,
            # 0.8.64: the tracks the figure drew for a played mark are kept as they are.
            played=drawn,
            plays_sources=self._plays(factory, None) if played else None,
        )
        return dict(found.drill), found.tracks

    def count_tracks(self, drills: Sequence[Drill]) -> int | None:
        return None


__all__ = [
    "GenreHistorySource",
    "band_from",
    "colour_order",
    "every_from",
    "fact_from",
    "fingerprints_from",
    "mark_drill",
    "music_from",
    "names_from",
    "owned_from",
    "plays_note",
    "span_rules",
    "timeline_from",
    "track_drill",
    "years_from",
]
