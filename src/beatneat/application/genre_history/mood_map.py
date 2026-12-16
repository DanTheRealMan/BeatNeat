"""Count measured mood/tempo density and exact box selections on the Genre worker."""

from __future__ import annotations

import hashlib
import math
from array import array
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, replace

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from beatneat.application.genre_history.cube import (
    _MEASURED_VERSION,
    CUBES,
    CubeRules,
    Factory,
    GenreCube,
    MoodColumns,
    _batches,
    _scope,
    check_snapshot,
    consistent,
    paced,
    read_cube,
)
from beatneat.application.genre_history.families import SCALE
from beatneat.application.genre_history.models import GenreDataVersion, GenreFamily
from beatneat.application.library_analytics import _begin_read, _mapped
from beatneat.db.genre_history_expressions import tempo_bpm
from beatneat.db.models import InventoryRecordModel, TrackMoodObservationModel
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.domain.genre_marks import GenreMark, YearSpan
from beatneat.domain.mood_map import COLUMNS as COLUMNS
from beatneat.domain.mood_map import ROWS as ROWS
from beatneat.domain.mood_map import MoodAxis, MoodBox


@dataclass(frozen=True, slots=True)
class MoodDensityCell:
    column: int
    row: int
    tracks: int


@dataclass(frozen=True, slots=True)
class MoodFamilyCentre:
    family: str
    label: str
    bpm: float
    value: float
    tracks: int
    mark: GenreMark


@dataclass(frozen=True, slots=True)
class MoodMapSelection:
    box: MoodBox
    mark: GenreMark
    tracks: int
    artists: int
    middle_years: tuple[int, int] | None
    families: tuple[tuple[str, str, float], ...]
    moods: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class MoodMapFigure:
    axis: MoodAxis
    extent: MoodBox
    cells: tuple[MoodDensityCell, ...]
    centres: tuple[MoodFamilyCentre, ...]
    tracks: int
    total: int
    version: GenreDataVersion
    filters: AnalyticsFilters
    span: YearSpan | None
    # Keep the entire family order for the desktop, including families without a dot.
    _families: tuple[GenreFamily, ...]
    selection: MoodMapSelection | None = None

    @property
    def note(self) -> str:
        if not self.tracks:
            return "Measure the mood in Tools > Mood to see the map."
        return (
            f"{self.tracks:,} of {self.total:,} tracks have tempo and a numeric mood reading. "
            "The dots are family centres."
        )


def _rows(session: Session, cube: GenreCube) -> MoodColumns:
    i, m = InventoryRecordModel, TrackMoodObservationModel
    statement = (
        select(i.id, tempo_bpm(i), m.valence_raw, m.energy_raw, m.mood)
        .select_from(m)
        .join(
            i,
            and_(
                i.id == m.track_id,
                i.size_bytes == m.size_bytes,
                i.modified_time_ns == m.modified_time_ns,
            ),
        )
        .where(*_scope(session, cube.filters, cube.rules.junk))
    )
    count = len(cube)
    tempo = array("d", [math.nan]) * count
    brightness = array("d", [math.nan]) * count
    intensity = array("d", [math.nan]) * count
    mood: list[str | None] = [None] * count
    positions = {record: index for index, record in enumerate(paced(cube.ids))}
    labels: dict[str, str] = {}
    for batch in paced(_batches(session, statement), every=1):
        for record, bpm, dark, intense, label in batch:
            if bpm is None or not 0 < bpm <= 999 or (dark is None and intense is None):
                continue
            pos = positions[record]
            tempo[pos] = bpm
            if dark is not None:
                brightness[pos] = dark
            if intense is not None:
                intensity[pos] = intense
            if label:
                mood[pos] = labels.setdefault(label, label)
    return MoodColumns(tempo, brightness, intensity, mood)


def _row_version(session: Session) -> tuple[bytes, int | None]:
    # Reuse the fingerprint only on the very same connection, while neither it nor any
    # other connection has written. A different pooled connection checks the rows again.
    connection = session.connection()
    external = connection.exec_driver_sql("PRAGMA data_version").scalar_one()
    local = getattr(connection.connection.driver_connection, "total_changes", None)
    state = (external, local)
    saved = connection.info.get("genre_mood_version")
    if local is not None and saved is not None and saved[0] == state:
        return saved[1], saved[2]
    # A bounded batch of fixed-width review IDs also detects opposing changes to two songs.
    digest = hashlib.sha256()
    # Limit the SQLite aggregate as well as the bytes in Python. A full table of IDs
    # would otherwise be materialised by SQLite before the driver could stream a row.
    start = -(2**63)
    while start < 2**63:
        last, chunk = connection.exec_driver_sql(
            "SELECT MAX(track_id), CAST(GROUP_CONCAT(review_id, '') AS BLOB) FROM "
            "(SELECT track_id, review_id FROM track_mood_observations "
            "WHERE track_id >= ? ORDER BY track_id LIMIT 1024)",
            (start,),
        ).one()
        if last is None:
            break
        digest.update(chunk)
        start = last + 1
    measured = connection.exec_driver_sql(_MEASURED_VERSION).scalar_one_or_none()
    version = digest.digest()
    connection.info["genre_mood_version"] = (state, version, measured)
    return version, measured


def _mark(cube: GenreCube, box: MoodBox, family: str | None) -> GenreMark:
    span = cube.span
    return GenreMark(
        "mood_box",
        group=box.encoded(),
        family=family,
        counting=cube.rules.counting,
        other=cube.rules.other,
        basis=span.basis if span else cube.rules.basis,
        year_from=span.first if span else None,
        year_to=span.last if span else None,
    )


def _points(
    cube: GenreCube, rows: MoodColumns, axis: MoodAxis, family: str | None
) -> Iterator[tuple[int, float, float, str | None]]:
    values = rows.brightness if axis == "brightness" else rows.intensity
    positions = range(len(cube)) if cube.root is cube else cube._positions
    for index, position in enumerate(paced(positions)):
        value = values[position]
        if -1e100 <= value <= 1e100 and (family is None or family in cube.genres[index].family_ids):
            yield index, rows.tempo[position], value, rows.mood[position]


def _figure(
    cube: GenreCube,
    points: Iterator[tuple[int, float, float, str | None]],
    axis: MoodAxis,
    remembered: bool,
) -> MoodMapFigure:
    from beatneat.application.genre_history.figures import version_of

    extent = MoodBox(axis, 40, 220, -1, 1)
    all_cells = extent.cells((0, 0), (COLUMNS - 1, ROWS - 1))
    density: Counter[tuple[int, int]] = Counter()
    sum_bpm: dict[str, float] = defaultdict(float)
    sum_value: dict[str, float] = defaultdict(float)
    weights: Counter[str] = Counter()
    counts: Counter[str] = Counter()
    labels = {family.family_id: family.label for family in cube.family_map.families}
    columns, levels = extent.divisions()
    for index, bpm, value, _mood in points:
        x = bisect_right(columns, bpm)
        y = bisect_right(levels, value)
        density[(x, y)] += 1
        for family, weight in cube.genres[index].families:
            sum_bpm[family] += bpm * weight
            sum_value[family] += value * weight
            weights[family] += weight
            counts[family] += 1
    centres = tuple(
        MoodFamilyCentre(
            family,
            labels.get(family, family),
            sum_bpm[family] / weight,
            sum_value[family] / weight,
            counts[family],
            _mark(cube, all_cells, family),
        )
        for family, weight in weights.items()
        if weight > 0
    )
    cells = tuple(MoodDensityCell(x, y, n) for (x, y), n in sorted(density.items()))
    return MoodMapFigure(
        axis,
        extent,
        cells,
        centres,
        sum(density.values()),
        len(cube),
        version_of(cube, remembered),
        cube.filters,
        cube.span,
        cube.family_map.families,
    )


def _middle_years(years: Counter[int]) -> tuple[int, int] | None:
    size = sum(years.values())
    if not size:
        return None
    first, last = (size - 1) // 4, (size - 1) * 3 // 4
    lower = 0
    count = 0
    for year, amount in sorted(years.items()):
        count += amount
        if not lower and count > first:
            lower = year
        if count > last:
            return lower, year
    return None


def _selection(
    cube: GenreCube,
    rows: MoodColumns,
    box: MoodBox,
    family: str | None,
) -> MoodMapSelection:
    tracks = 0
    artists: set[str] = set()
    years: Counter[int] = Counter()
    moods: Counter[str] = Counter()
    split: Counter[str] = Counter()
    basis = cube.span.basis if cube.span is not None else cube.rules.basis
    years_of = cube.years(basis)
    for index, bpm, value, mood in _points(cube, rows, box.axis, family):
        if not box.contains(bpm, value):
            continue
        genres = cube.genres[index]
        tracks += 1
        if name := cube.library_artist[index]:
            artists.add(name)
        if (year := years_of[index]) is not None:
            years[year] += 1
        if mood:
            moods[mood] += 1
        for member, weight in genres.families:
            split[member] += weight
    labels = {item.family_id: item.label for item in cube.family_map.families}
    return MoodMapSelection(
        box,
        _mark(cube, box, family),
        tracks,
        len(artists),
        _middle_years(years),
        tuple(
            (key, labels.get(key, key), weight / (tracks * SCALE))
            for key, weight in split.most_common()
        ),
        tuple(moods.most_common(6)),
    )


@consistent
def read_mood_map(
    factory: Factory,
    *,
    axis: MoodAxis = "brightness",
    box: MoodBox | None = None,
    family: str | None = None,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    span: YearSpan | None = None,
) -> MoodMapFigure:
    if axis not in ("brightness", "intensity") or (box is not None and box.axis != axis):
        raise ValueError("The range must use the map's mood axis.")
    if span is not None and span.basis == "played":
        raise ValueError("Mood and tempo counts tracks by release or added year.")
    root, remembered = read_cube(factory, filters=filters, rules=rules)
    cube = root.within(span)
    with factory() as session, _mapped(session):
        _begin_read(session)
        check_snapshot(session, root)
        version = _row_version(session)
        rows = CUBES.mood_columns(root.mood_key, version, lambda: _rows(session, root))
    key = ("mood_map", axis, family, version)
    found: MoodMapFigure = cube.remembered(
        key, lambda: _figure(cube, _points(cube, rows, axis, family), axis, remembered)
    )
    if box is not None:
        found = replace(found, selection=_selection(cube, rows, box, family))
    return found
