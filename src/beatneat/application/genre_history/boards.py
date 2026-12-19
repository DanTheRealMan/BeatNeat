"""Genres over time: the second set of boards, counted from the same read (``cube``).

* ``owned_played``: What you own and what you play: each family's (or genre's) share of the
  tracks beside its share of the plays, per source and combined.
* ``fact_grid``: the Mood and tempo landscape (mood by tempo band) and the Key and tempo wheel
  (key by tempo band), each cell with its family mix.
* ``fingerprints``: the genre fingerprints of the artists with the most tracks.
* ``lifecycles``: each genre's (or family's) years, from first to peak to last.
* ``comparison``: two artists side by side over the years both span.

Every mark's count is its tracks, as the Library lists them (``db/genre_history_expressions``).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from beatneat.application.genre_history import figures
from beatneat.application.genre_history.cube import GenreCube, paced
from beatneat.application.genre_history.families import SCALE, artist_match_key
from beatneat.application.genre_history.key_wheel import build_key_wheel, tempo_field
from beatneat.application.genre_history.models import (
    ArtistComparison,
    ArtistEvolution,
    ArtistFingerprint,
    ArtistFingerprints,
    ArtistMatch,
    FactCell,
    FactGrid,
    GenreLifecycle,
    GenreLifecycles,
    MixShare,
    OwnedPlayed,
    OwnedPlayedRow,
    OwnedReleaseYear,
    PlayedArtist,
    SeriesLevel,
    SongMatch,
)
from beatneat.application.genre_history.plays import PlaysSource, combine_plays, unread_note
from beatneat.db.analytics_expressions import VARIOUS_ARTISTS
from beatneat.db.genre_history_expressions import TEMPO_BANDS, UNKNOWN_GROUP
from beatneat.domain.genre_fingerprints import (
    SPOKES_PER_FAMILY,
    WHEEL_FAMILIES,
    FingerprintPin,
    FingerprintSpoke,
    likeness_note,
    spoke_key,
    wheel_name,
)
from beatneat.domain.genre_marks import (
    ANY_PERIOD,
    NO_GENRE_FAMILY,
    OTHER_FAMILY,
    ArtistMatching,
    DateBasis,
    GenreMark,
    LaneGrouping,
    YearSpan,
    figure_mark,
)
from beatneat.domain.musical_tag_values import MOODS

MAX_LINES: Final = 60
MAX_ARTISTS: Final = 100
FACT_GROUPINGS: Final = ("mood", "tempo", "key")


def _rules(cube: GenreCube) -> dict[str, Any]:
    # The figure's rules and (0.8.64) the year range it was counted in.
    return figures.mark_rules(cube)


def _weights(cube: GenreCube, index: int, level: SeriesLevel, family: str | None) -> Any:
    found = cube.genres[index]
    if level == "family":
        return found.families
    if not found.places:
        return ((NO_GENRE_FAMILY, SCALE),) if family is None else ()
    if family is None:
        return found.genres
    return tuple(
        weight
        for weight, place in zip(found.genres, found.places, strict=True)
        if place.family == family
    )


def _key_mark(cube: GenreCube, level: SeriesLevel, key: str) -> GenreMark | None:
    if level == "family" or key == NO_GENRE_FAMILY:
        return GenreMark("family", family=key, **_rules(cube))
    return figure_mark("genre", genre=key, **_rules(cube))


def _label(cube: GenreCube, level: SeriesLevel, key: str) -> str:
    if level == "family" or key == NO_GENRE_FAMILY:
        return cube.family_map.label(key)
    return figures.labels_of(cube).label(key)


# ---- what you own and what you play -------------------------------------------------------
@dataclass(slots=True)
class _ReleaseCounts:
    owned: int = 0
    played: int = 0
    plays: int = 0
    tracks: int = 0
    played_ids: list[int] = field(default_factory=list)
    # Each played artist's plays (times ``SCALE``) by artist key.
    artists: dict[str, int] = field(default_factory=dict)


# How many of the most played artists a result names.
MOST_PLAYED: Final = 3


def ranked_artists(artists: Iterable[PlayedArtist]) -> tuple[PlayedArtist, ...]:
    """The artists with their plays added up, the most played first."""

    totals: dict[str, float] = {}
    for artist in artists:
        totals[artist.name] = totals.get(artist.name, 0.0) + artist.plays
    return tuple(
        PlayedArtist(name, plays)
        for name, plays in sorted(totals.items(), key=lambda item: (-item[1], item[0]))
    )


def _combined(cube: GenreCube, sources: dict[str, list[int]]) -> list[int]:
    if len(sources) == 1:
        return next(iter(sources.values()))
    return combine_plays(list(sources.values()), cube.rules.plays) or [0] * len(cube)


def owned_played(
    cube: GenreCube,
    *,
    from_memory: bool = False,
    level: SeriesLevel = "family",
    family: str | None = None,
    plays_sources: Sequence[PlaysSource] = (),
    played_span: YearSpan | None = None,
    release_details: bool = False,
) -> OwnedPlayed:
    """Each family's (or genre's) share of the tracks you own and of the plays. 0.8.64:
    ``played_span`` (a range of years played) keeps the plays of those years
    (``played_years.played_index``; only Plex has dates), every track you own still counted."""

    from beatneat.application.genre_history import played_years

    undated = None
    if played_span is not None or release_details:
        counted = played_years.played_index(cube, plays_sources)
        infos = played_years.ranged_sources(counted, played_span)
        if not counted.failed:
            undated = sum(row.undated for row in counted.tracks.values())
        if played_span is not None:
            plays = [0] * len(cube)
            for position in counted.tracks:
                plays[position] = sum(counted.years_in(position, played_span).values())
            source_plays = {counted.dated_source: plays} if counted.dated_source is not None else {}
        else:
            source_plays = dict(counted.source_values)
            plays = _combined(cube, source_plays)
    else:
        source_plays, infos = cube.plays(plays_sources)
        plays = _combined(cube, source_plays)
    owned: dict[str, float] = defaultdict(float)
    played: dict[str, float] = defaultdict(float)
    by_source: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    counts: Counter[str] = Counter()
    played_ids: dict[str, list[int]] = defaultdict(list)
    track_count = played_count = 0
    by_year: dict[tuple[int | None, str], _ReleaseCounts] = defaultdict(_ReleaseCounts)
    years = cube.years("original") if release_details else ()
    one_source = next(iter(source_plays)) if len(source_plays) == 1 else None
    names: dict[str, str] = {}
    # Accumulate each weighted track once. Fold the fields into family totals afterwards,
    # keeping the integer split weights until the figures are ready.
    for index in paced(range(len(cube))):
        weights = (
            cube.genres[index].families
            if level == "family"
            else _weights(cube, index, level, family)
        )
        if not weights:
            continue
        year = years[index] if release_details else None
        track_count += 1
        count = plays[index]
        artist = ""
        if count:
            played_count += 1
            artist = cube.artist_key[index] or ""
            if artist:
                names.setdefault(artist, cube.artist[index] or "")
        for key, weight in weights:
            totals = by_year[year, key]
            totals.owned += weight
            totals.tracks += 1
            if count:
                totals.played_ids.append(cube.ids[index])
                totals.played += weight
                totals.plays += count * weight
                if artist:
                    totals.artists[artist] = totals.artists.get(artist, 0) + count * weight
                if one_source is None:
                    for source, values in source_plays.items():
                        if values[index]:
                            by_source[key][source] += values[index] * weight / SCALE
    played_artists: dict[str, list[PlayedArtist]] = defaultdict(list)
    field_artists: dict[tuple[int | None, str], tuple[PlayedArtist, ...]] = {}
    for (_year, key), totals in by_year.items():
        found_artists = ranked_artists(
            PlayedArtist(names[artist], plays / SCALE) for artist, plays in totals.artists.items()
        )
        field_artists[_year, key] = found_artists
        played_artists[key].extend(found_artists)
        owned[key] += totals.owned / SCALE
        counts[key] += totals.tracks
        played[key] += totals.plays / SCALE
        played_ids[key].extend(totals.played_ids)
        if one_source is not None and totals.plays:
            by_source[key][one_source] += totals.plays / SCALE
    tracks_total = sum(owned.values())
    plays_total = sum(played.values())
    order = cube.family_map.order
    keys = sorted(
        owned,
        key=lambda key: (order.get(key, 999), key) if level == "family" else (-owned[key], key),
    )
    account = played_years.account_of(plays_sources)
    since = played_years.since_of(plays_sources)
    rows = tuple(
        OwnedPlayedRow(
            key=key,
            label=_label(cube, level, key),
            tracks=owned[key],
            track_share=owned[key] / tracks_total if tracks_total else 0.0,
            plays=played[key],
            play_share=played[key] / plays_total if plays_total else 0.0,
            by_source=dict(by_source.get(key, {})),
            track_count=counts[key],
            mark=_key_mark(cube, level, key),
            played_tracks=len(played_ids[key]),
            _played_ids=tuple(played_ids[key]),
            # A range of years played names its plays by those years (``played`` marks).
            played_mark=played_years.played_mark(
                cube, level, family, key, ANY_PERIOD, account, since
            )
            if played_ids[key] and played_span is None
            else None,
            most_played=ranked_artists(played_artists[key])[:MOST_PLAYED],
        )
        for key in keys
    )
    # 0.8.64 (reviews T1016f, T1016g): plays (or their dates) that could not be read are said
    # so (as that source's line does), never that no plays have been read or have a date.
    unread = unread_note(infos)
    note = unread or (
        ""
        if plays_total
        else "No plays have been read from Plex, JRiver or Kodi for this Library yet."
    )
    if played_span is not None:
        words = played_years.range_note(played_span)
        if unread:
            words += f" {unread}"
        elif not plays_total:
            words += f" No plays have a date in {played_span.text()}."
        note = words
    return OwnedPlayed(
        level=level,
        family=family,
        rows=rows,
        tracks=tracks_total,
        plays=plays_total,
        sources=infos,
        combine=cube.rules.plays,
        families=cube.family_map.families,
        version=figures.version_of(cube, from_memory),
        note=note,
        filters=cube.filters,
        span=played_span if played_span is not None else cube.span,
        undated_plays=undated if release_details else None,
        track_count=track_count,
        played_tracks=played_count,
        release_years=tuple(
            OwnedReleaseYear(
                year,
                key,
                values.owned / SCALE,
                values.played / SCALE,
                values.plays / SCALE,
                values.tracks,
                len(values.played_ids),
                tuple(values.played_ids),
                field_artists[year, key][:MOST_PLAYED],
                field_artists[year, key],
            )
            for (year, key), values in sorted(
                by_year.items() if release_details else (),
                key=lambda item: (item[0][0] is None, item[0][0] or 0, item[0][1]),
            )
        ),
    )


# ---- mood, tempo and key ------------------------------------------------------------------
def fact_label(grouping: str, value: str) -> str:
    if value == UNKNOWN_GROUP:
        return "Unknown"
    if grouping == "tempo":
        return figures.tempo_label(value)
    if grouping == "key":
        return value.upper() if len(value) <= 3 else figures.smart_title(value)
    return value[:1].upper() + value[1:]


def _fact_order(grouping: str, values: set[str]) -> tuple[str, ...]:
    if grouping == "tempo":
        known = [key for key, _label, _below in TEMPO_BANDS if key in values]
    elif grouping == "mood":
        known = [mood.casefold() for mood in MOODS if mood.casefold() in values]
        known += sorted(values - set(known) - {UNKNOWN_GROUP})
    else:
        known = sorted(values - {UNKNOWN_GROUP})
    return (*known, UNKNOWN_GROUP) if UNKNOWN_GROUP in values else tuple(known)


def fact_grid(
    cube: GenreCube,
    *,
    from_memory: bool = False,
    rows_by: LaneGrouping = "mood",
    columns_by: LaneGrouping = "tempo",
    family: str | None = None,
) -> FactGrid:
    if rows_by not in FACT_GROUPINGS or columns_by not in FACT_GROUPINGS or rows_by == columns_by:
        raise ValueError("A grid crosses two of mood, tempo and key.")
    facts = cube.facts()
    rows_of, columns_of = facts[rows_by], facts[columns_by]
    measured = facts.get("measured") or [""] * len(cube)
    shown = {rows_by, columns_by}
    measured_tempo = measured_key = 0
    retained_tempo = retained_key = 0
    retained: Counter[tuple[str, str]] = Counter()
    tracks: Counter[tuple[str, str]] = Counter()
    mixes: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    mix_tracks: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    unknown = 0
    total = 0
    wheel = (rows_by, columns_by) == ("key", "tempo")
    speeds = facts.get("bpm") or [None] * len(cube)
    tempos: dict[str, Counter[int]] = defaultdict(Counter)
    for index in paced(range(len(cube))):
        found = cube.genres[index]
        if family is not None and family not in found.family_ids:
            continue
        cell = (rows_of[index], columns_of[index])
        total += 1
        source = measured[index]
        measured_tempo += int("tempo" in shown and "t" in source)
        measured_key += int("key" in shown and "k" in source)
        old_tempo = "tempo" in shown and "T" in source
        old_key = "key" in shown and "K" in source
        retained_tempo += int(old_tempo)
        retained_key += int(old_key)
        if old_tempo or old_key:
            retained[cell] += 1
        if cell == (UNKNOWN_GROUP, UNKNOWN_GROUP):
            unknown += 1
        tracks[cell] += 1
        if wheel and (speed := speeds[index]) is not None:
            tempos[cell[0]][tempo_field(speed)] += 1
        for key, weight in found.families:
            mixes[cell][key] += weight / SCALE
            mix_tracks[cell][key] += 1
    rows = _fact_order(rows_by, {row for row, _column in tracks})
    columns = _fact_order(columns_by, {column for _row, column in tracks})
    labels = {
        **{f"row:{row}": fact_label(rows_by, row) for row in rows},
        **{f"column:{column}": fact_label(columns_by, column) for column in columns},
        **{item.family_id: item.label for item in cube.family_map.families},
    }
    cells = tuple(
        FactCell(
            row,
            column,
            tracks[(row, column)],
            _mix(mixes[(row, column)], mix_tracks[(row, column)], labels),
            GenreMark(
                "group",
                grouping=rows_by,
                group=row,
                by=columns_by,
                by_value=column,
                family=family,
                **_rules(cube),
            ),
            retained=retained[(row, column)],
        )
        for row in rows
        for column in columns
        if tracks[(row, column)]
    )
    return FactGrid(
        rows_by=rows_by,
        columns_by=columns_by,
        rows=rows,
        columns=columns,
        labels=labels,
        cells=cells,
        tracks=total,
        unknown=unknown,
        family=family,
        families=cube.family_map.families,
        version=figures.version_of(cube, from_memory),
        filters=cube.filters,
        span=cube.span,
        measured_tempo=measured_tempo,
        measured_key=measured_key,
        key_wheel=build_key_wheel(cells, total, tempos) if wheel else None,
        retained_tempo=retained_tempo,
        retained_key=retained_key,
    )


def _mix(
    weights: Mapping[str, float], tracks: Mapping[str, int], labels: Mapping[str, str]
) -> tuple[MixShare, ...]:
    whole = sum(weights.values())
    return tuple(
        MixShare(key, labels.get(key, key), amount, amount / whole if whole else 0.0, tracks[key])
        for key, amount in sorted(weights.items(), key=lambda item: (-item[1], item[0]))
    )


# ---- fingerprints -------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class _Wheel:
    """The library's wheel: its spokes, where each style stands on it (by ``spoke_key``), the
    families' own names without a spoke, and each style's most common spelling."""

    spokes: tuple[FingerprintSpoke, ...]
    families: tuple[str, ...]
    places: Mapping[str, int]
    plain: frozenset[str]
    names: Mapping[str, str]


def _library_wheel(cube: GenreCube) -> _Wheel:
    """Ranked by distinct songs in the full library, before artist, filter or year choices."""

    labels = figures.labels_of(cube)
    variants: dict[str, Counter[str]] = defaultdict(Counter)
    family: dict[str, str] = {}
    counts: Counter[str] = Counter()
    # A stored genre list is shared by many tracks. Group identical lists before
    # normalising their spellings, and count two spellings on the same song only once.
    combinations: Counter[tuple[tuple[str, int], ...]] = Counter()
    for item in paced(cube.genres):
        combinations[item.genres] += 1
    for group, n in combinations.items():
        seen = set()
        for key, _ in group:
            style = spoke_key(key)
            if not style:
                continue
            variants[style][key] += n
            if key not in family:
                family[key] = cube.family_map.place(key).family
            if style not in seen:
                seen.add(style)
                counts[style] += n
    names: dict[str, str] = {}
    styles: dict[str, list[str]] = defaultdict(list)
    for style in sorted(counts, key=lambda k: (-counts[k], k)):
        best = min(
            variants[style], key=lambda k: (family[k] == OTHER_FAMILY, -variants[style][k], k)
        )
        names[style] = best
        if family[best] not in {NO_GENRE_FAMILY, OTHER_FAMILY}:
            styles[family[best]].append(style)
    order = cube.family_map.order
    others = sorted(
        (key for key in styles if key not in WHEEL_FAMILIES),
        key=lambda key: (-sum(counts[style] for style in styles[key]), order.get(key, 999)),
    )
    chosen: list[str] = [key for key in WHEEL_FAMILIES if key in styles]
    chosen += others[: len(WHEEL_FAMILIES) - len(chosen)]
    spokes: list[FingerprintSpoke] = []
    plain: set[str] = set()
    for key in chosen:
        own = spoke_key(wheel_name(cube.family_map.label(key)))
        taken = [style for style in styles[key] if style != own][:SPOKES_PER_FAMILY]
        if own in styles[key]:
            if len(taken) < SPOKES_PER_FAMILY:
                taken.append(own)
            else:
                plain.add(own)
        found = [FingerprintSpoke(names[s], labels.label(names[s]), key) for s in taken]
        spokes.extend(sorted(found, key=lambda item: item.label.casefold()))
    # The other families have no place on the wheel, but their own names are no styles either.
    plain.update(spoke_key(wheel_name(cube.family_map.label(key))) for key in others)
    places = {spoke_key(item.key): i for i, item in enumerate(spokes)}
    return _Wheel(tuple(spokes), tuple(chosen), places, frozenset(plain - places.keys()), names)


def _fingerprint(
    cube: GenreCube,
    wheel: _Wheel,
    match: ArtistMatch,
    indexes: Sequence[int],
    genres: int,
) -> ArtistFingerprint:
    labels = figures.labels_of(cube)
    family_labels = {item.family_id: item.label for item in cube.family_map.families}
    family_weights: dict[str, float] = defaultdict(float)
    family_tracks: Counter[str] = Counter()
    genre_weights: dict[str, float] = defaultdict(float)
    genre_tracks: Counter[str] = Counter()
    styles: dict[str, float] = defaultdict(float)
    spoke_tracks = [0] * len(wheel.spokes)
    on_wheel = frozenset(wheel.families)
    outside = 0
    for index in indexes:
        item = cube.genres[index]
        for key, weight in item.families:
            family_weights[key] += weight / SCALE
            family_tracks[key] += 1
        if on_wheel.isdisjoint(item.family_ids):
            outside += 1
        seen: set[int] = set()
        for (key, weight), place in zip(item.genres, item.places, strict=True):
            genre_weights[key] += weight / SCALE
            genre_tracks[key] += 1
            style = spoke_key(key)
            spoke = wheel.places.get(style)
            if spoke is not None and spoke not in seen:
                spoke_tracks[spoke] += 1
                seen.add(spoke)
            if place.family != OTHER_FAMILY and style not in wheel.plain:
                styles[wheel.names.get(style, key)] += weight / SCALE
    known = sum(
        weight
        for key, weight in family_weights.items()
        if key not in {NO_GENRE_FAMILY, OTHER_FAMILY}
    )
    count = max(1, len(indexes))
    return ArtistFingerprint(
        match,
        _mix(family_weights, family_tracks, family_labels),
        _mix(genre_weights, genre_tracks, {key: labels.label(key) for key in genre_weights})[
            : max(1, genres)
        ],
        tuple(tracks / count for tracks in spoke_tracks),
        outside_share=outside / count,
        family_shares=tuple(family_tracks[key] / count for key in wheel.families),
        styles=tuple(
            (key, weight / known)
            for key, weight in sorted(styles.items(), key=lambda item: (-item[1], item[0]))
        )
        if known
        else (),
    )


def _no_match(cube: GenreCube, name: str, matching: ArtistMatching) -> ArtistMatch:
    """An artist without a song in the years and filters chosen."""

    # A mark names an artist. The one of a song nobody is named for lists nothing either way.
    shown = name.strip() or "Unknown artist"
    mark = GenreMark("artists", artists=(shown,), matching=matching, **_rules(cube))
    return ArtistMatch(artist_match_key(name, matching) or "", name, (), 0, 0, 0, 0, mark)


def _pinned(
    cube: GenreCube, wheel: _Wheel, pin: FingerprintPin, genres: int, matching: ArtistMatching
) -> ArtistFingerprint:
    """A fingerprint asked for by name. Nothing found gives one without songs, so a pinned card
    keeps its place while the years or filters change."""

    if pin.kind == "album":
        indexes = figures.albums_of(cube).get(pin.key, ())
        title = next((cube.album_title[i] for i in indexes if cube.album_title[i]), None)
        mark = GenreMark("album", album=pin.key, **_rules(cube))
        match = ArtistMatch(pin.key, title or pin.name, (), len(indexes), 1, 0, 0, mark)
        by = next((cube.owner[i] for i in indexes if cube.owner[i]), None)
        found = _fingerprint(cube, wheel, match, indexes, genres)
        return replace(found, kind="album", by=by or pin.by)
    name, position = pin.key, None
    if pin.kind == "song":
        position = figures.positions_of(cube).get(int(pin.key)) if pin.key.isdecimal() else None
        name = pin.by
        if position is not None:
            name = cube.artist[position] or cube.album_artist[position] or pin.by
    tracks = figures.tracks_of_artists(cube, [name], matching) if name else []
    known = figures.match_of(cube, name, matching) if tracks else None
    found = _fingerprint(cube, wheel, known or _no_match(cube, name, matching), tracks, genres)
    if pin.kind != "song":
        return found
    if position is None:
        return replace(found, song=SongMatch(0, pin.name, name, ""))
    item = cube.genres[position]
    spokes = {
        spoke for key, _ in item.genres if (spoke := wheel.places.get(spoke_key(key))) is not None
    }
    labels = figures.labels_of(cube)
    return replace(
        found,
        song=SongMatch(
            int(pin.key),
            pin.name,
            name,
            cube.album_title[position] or "",
            tuple(labels.label(key) for key, _ in item.genres),
        ),
        song_spokes=tuple(sorted(spokes)),
        song_families=tuple(key for key in wheel.families if key in item.family_ids),
    )


def _wheel_of(cube: GenreCube, library: GenreCube | None) -> _Wheel:
    full = library if library is not None else cube.root
    found: _Wheel = full.remembered(("fingerprint wheel",), lambda: _library_wheel(full))
    return found


def pinned_fingerprints(
    cube: GenreCube,
    pins: Sequence[FingerprintPin],
    *,
    genres: int = 8,
    matching: ArtistMatching = "variants",
    library: GenreCube | None = None,
) -> tuple[ArtistFingerprint, ...]:
    """The fingerprints asked for by name, in their order."""

    wheel = _wheel_of(cube, library)
    return tuple(_pinned(cube, wheel, pin, genres, matching) for pin in pins)


def fingerprints(
    cube: GenreCube,
    *,
    from_memory: bool = False,
    artists: int = 24,
    genres: int = 8,
    matching: ArtistMatching = "variants",
    library: GenreCube | None = None,
) -> ArtistFingerprints:
    wheel = _wheel_of(cube, library)
    top = [
        match
        for match in figures.find_artists(cube, "", limit=MAX_ARTISTS * 2, matching=matching)
        if match.key not in VARIOUS_ARTISTS and (match.name or "").casefold() not in VARIOUS_ARTISTS
    ][: max(1, min(artists, MAX_ARTISTS))]
    return ArtistFingerprints(
        tuple(
            _fingerprint(
                cube,
                wheel,
                match,
                figures.tracks_of_artists(cube, [match.name], matching),
                genres,
            )
            for match in top
        ),
        cube.family_map.families,
        figures.version_of(cube, from_memory),
        cube.filters,
        cube.span,
        spokes=wheel.spokes,
        likeness_explanation=likeness_note(len(wheel.spokes)),
        wheel_families=wheel.families,
    )


# ---- lifecycles ---------------------------------------------------------------------------
def lifecycles(
    cube: GenreCube,
    *,
    from_memory: bool = False,
    level: SeriesLevel = "genre",
    basis: DateBasis = "original",
    family: str | None = None,
    top: int = 24,
) -> GenreLifecycles:
    if cube.span is not None and cube.span.basis != basis:
        raise ValueError("A figure's year and its year range's year must be the same.")
    years = cube.years(basis)
    values: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    counts: Counter[str] = Counter()
    unknown = 0
    for index in paced(range(len(cube))):
        weights = _weights(cube, index, level, family)
        if not weights:
            continue
        year = years[index]
        if year is None:
            unknown += 1
        for key, weight in weights:
            counts[key] += 1
            if year is not None:
                values[key][year] += weight / SCALE
    totals = {key: sum(per_year.values()) for key, per_year in values.items()}
    ranked = sorted(totals, key=lambda key: (-totals[key], key))[: max(1, min(top, MAX_LINES))]
    span = sorted({year for key in ranked for year in values[key]})
    every = tuple(range(span[0], span[-1] + 1)) if span else ()
    places = figures._genre_tracks(cube)[1]
    lines = []
    for key in ranked:
        per_year = values[key]
        known = sorted(per_year)
        peak = min(per_year, key=lambda year: (-per_year[year], year)) if per_year else None
        lines.append(
            GenreLifecycle(
                key=key,
                label=_label(cube, level, key),
                family=key
                if level == "family"
                else places[key].family
                if key in places
                else NO_GENRE_FAMILY,
                first=known[0] if known else None,
                peak=peak,
                last=known[-1] if known else None,
                total=totals[key],
                tracks=counts[key],
                values=tuple(per_year.get(year, 0.0) for year in every),
                mark=_key_mark(cube, level, key),
            )
        )
    return GenreLifecycles(
        level=level,
        basis=basis,
        years=every,
        lines=tuple(lines),
        unknown_tracks=unknown,
        families=cube.family_map.families,
        version=figures.version_of(cube, from_memory),
        filters=cube.filters,
        span=cube.span,
    )


# ---- two artists --------------------------------------------------------------------------
def comparison(left: ArtistEvolution, right: ArtistEvolution) -> ArtistComparison:
    years = [
        album.year
        for evolution in (left, right)
        for album in evolution.albums
        if album.year is not None
    ]
    return ArtistComparison(left, right, min(years, default=None), max(years, default=None))


__all__ = [
    "FACT_GROUPINGS",
    "comparison",
    "fact_grid",
    "fact_label",
    "fingerprints",
    "lifecycles",
    "owned_played",
]
