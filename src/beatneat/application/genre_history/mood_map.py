"""Count measured mood/tempo density and exact box selections on the Genre worker."""

from __future__ import annotations

import hashlib
import math
from array import array
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Final, Literal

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
from beatneat.domain.genre_marks import GenreMark, YearSpan, figure_mark
from beatneat.domain.mood_map import COLUMNS as COLUMNS
from beatneat.domain.mood_map import ENERGY_TWICE, MoodAcross, MoodAxis, MoodBox, map_extent
from beatneat.domain.mood_map import ROWS as ROWS

# The most common styles of each family listed for a box.
STYLES_LISTED: Final = 5


@dataclass(frozen=True, slots=True)
class MoodDensityCell:
    column: int
    row: int
    tracks: int


@dataclass(frozen=True, slots=True)
class MoodFamilyCentre:
    """Where the tracks of a family, or of one ``genre`` of it, centre: ``value`` up the map and
    ``bpm`` across it, or ``energy`` on the energy map."""

    family: str
    label: str
    bpm: float | None
    value: float
    tracks: int
    # None: a genre's name too long for the Library to open (it still counts).
    mark: GenreMark | None
    energy: float | None = None
    genre: str | None = None

    @property
    def across(self) -> float:
        found = self.bpm if self.energy is None else self.energy
        return math.nan if found is None else found


@dataclass(frozen=True, slots=True)
class MoodMapSelection:
    box: MoodBox
    mark: GenreMark
    tracks: int
    artists: int
    middle_years: tuple[int, int] | None
    families: tuple[tuple[str, str, float], ...]
    moods: tuple[tuple[str, int], ...]
    # How many tracks of each of ``families`` the box holds, in the same order. A track of two
    # families counts for both.
    family_tracks: tuple[int, ...] = ()
    # The box's most common styles (family, name, tracks), at most five of each family.
    styles: tuple[tuple[str, str, int], ...] = ()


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
    across: MoodAcross = "tempo"
    # The centre of the one style asked for (None: none asked for, or none of its tracks here).
    style: MoodFamilyCentre | None = None
    # Every style's centre, most tracks first, for the desktop's own choice of one.
    _styles: tuple[MoodFamilyCentre, ...] = ()
    # What an empty map's tracks lack (``_lacking``).
    _lacks: Literal["", "mood", "tempo", "tempo, not energy", "a reading"] = ""

    @property
    def note(self) -> str:
        if not self.tracks:
            return _EMPTY_NOTES[self._lacks or "mood"]
        tracks = "track" if self.tracks == 1 else "tracks"
        readings = (
            "a mood reading and a tempo"
            if self.across == "tempo"
            else "an energy and a brightness reading"
        )
        return (
            f"{self.tracks:,} {tracks} with {readings}, {self.tracks / self.total:.0%} of "
            f"{self.total:,}. The dots mark where each family's tracks centre."
        )


_EMPTY_NOTES: Final = {
    "mood": "Measure the mood in Tools > Mood to see the map.",
    "tempo": "These tracks have a mood reading but no tempo. Choose Energy to see them, or measure "
    "their tempo in Tools > BPM and key.",
    "tempo, not energy": "These tracks have a mood reading but no tempo. Measure it in "
    "Tools > BPM and key to see the map.",
    "a reading": "No track here has both an energy and a brightness reading. Choose Tempo.",
}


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
            if dark is None and intense is None:
                continue
            pos = positions[record]
            if bpm is not None and 0 < bpm <= 999:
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


def _mark(
    cube: GenreCube,
    box: MoodBox,
    within: str | None,
    family: str | None = None,
) -> GenreMark:
    """The tracks in ``box`` of the map of one family (``within``), those of a second family or
    of one genre when refined by ``_style_mark``."""

    span = cube.span
    return GenreMark(
        "mood_box",
        group=box.encoded(),
        family=family,
        within=within,
        counting=cube.rules.counting,
        other=cube.rules.other,
        basis=span.basis if span else cube.rules.basis,
        year_from=span.first if span else None,
        year_to=span.last if span else None,
    )


def _points(
    cube: GenreCube,
    rows: MoodColumns,
    axis: MoodAxis,
    family: str | None,
    across: MoodAcross = "tempo",
) -> Iterator[tuple[int, float, float, str | None]]:
    """Each track on the map: its place in ``cube``, its tempo (or energy), its mood reading
    and its mood word. A track without both readings is on no map."""

    values = rows.brightness if axis == "brightness" else rows.intensity
    speeds = rows.tempo if across == "tempo" else rows.intensity
    positions = range(len(cube)) if cube.root is cube else cube._positions
    for index, position in enumerate(paced(positions)):
        x, value = speeds[position], values[position]
        # (An absent reading is NaN, outside every range.)
        if (
            -1e100 <= x <= 1e100
            and -1e100 <= value <= 1e100
            and (family is None or family in cube.genres[index].family_ids)
        ):
            yield index, x, value, rows.mood[position]


def _styles(cube: GenreCube) -> dict[str, tuple[str, str]]:
    """Each style's family and name, by its genre key. A genre named as its family (songs
    tagged only Rock) is no style of its own."""

    def count() -> dict[str, tuple[str, str]]:
        from beatneat.application.genre_history.figures import _genre_tracks, labels_of

        words, places = labels_of(cube), _genre_tracks(cube)[1]
        families = {family.label.casefold() for family in cube.family_map.families}
        named = ((key, place.family, words.label(key)) for key, place in places.items())
        return {
            key: (family, label) for key, family, label in named if label.casefold() not in families
        }

    found: dict[str, tuple[str, str]] = cube.remembered(("mood_styles",), count)
    return found


def _style_mark(cube: GenreCube, box: MoodBox, within: str | None, genre: str) -> GenreMark | None:
    """A style's mark, or None when its name is too long for one. A name is never shortened:
    that could open another genre's tracks."""

    return figure_mark(_mark(cube, box, within), genre=genre)


def _lacking(
    cube: GenreCube, rows: MoodColumns, axis: MoodAxis, family: str | None, across: MoodAcross
) -> Literal["mood", "tempo", "tempo, not energy", "a reading"]:
    """Why a map holds no track: the mood isn't measured, or only the tempo (or the other of
    Energy's two readings) is missing."""

    def read(values: array[float]) -> bool:
        positions = range(len(cube)) if cube.root is cube else cube._positions
        return any(
            -1e100 <= values[position] <= 1e100
            and (family is None or family in cube.genres[index].family_ids)
            for index, position in enumerate(paced(positions))
        )

    if across == "energy":
        return "a reading" if read(rows.brightness) or read(rows.intensity) else "mood"
    if next(_points(cube, rows, "brightness", family, "energy"), None) is not None:
        return "tempo"
    return (
        "tempo, not energy"
        if read(rows.brightness if axis == "brightness" else rows.intensity)
        else "mood"
    )


class _Centres:
    """The weighted centres of the tracks' families, or of their styles."""

    def __init__(self) -> None:
        self._across: dict[str, float] = defaultdict(float)
        self._up: dict[str, float] = defaultdict(float)
        self._weights: Counter[str] = Counter()
        self.counts: Counter[str] = Counter()

    def add(self, weights: tuple[tuple[str, int], ...], x: float, value: float) -> None:
        for key, weight in weights:
            self._across[key] += x * weight
            self._up[key] += value * weight
            self._weights[key] += weight
            self.counts[key] += 1

    def found(self) -> Iterator[tuple[str, float, float]]:
        for key, weight in self._weights.items():
            if weight > 0:
                yield key, self._across[key] / weight, self._up[key] / weight


def _figure(
    cube: GenreCube,
    points: Iterator[tuple[int, float, float, str | None]],
    axis: MoodAxis,
    remembered: bool,
    across: MoodAcross,
    within: str | None,
    measurements: object,
) -> MoodMapFigure:
    from beatneat.application.genre_history.figures import version_of, with_measured

    extent = map_extent(axis, across)
    all_cells = extent.cells((0, 0), (COLUMNS - 1, ROWS - 1))
    density: Counter[tuple[int, int]] = Counter()
    families, genres = _Centres(), _Centres()
    labels = {family.family_id: family.label for family in cube.family_map.families}
    columns, levels = extent.divisions()
    for index, x, value, _mood in points:
        density[(bisect_right(columns, x), bisect_right(levels, value))] += 1
        families.add(cube.genres[index].families, x, value)
        genres.add(cube.genres[index].genres, x, value)

    def centre(
        family: str, label: str, x: float, value: float, tracks: int, genre: str | None = None
    ) -> MoodFamilyCentre:
        mark = (
            _mark(cube, all_cells, within, family)
            if genre is None
            else _style_mark(cube, all_cells, within, genre)
        )
        if across == "tempo":
            return MoodFamilyCentre(family, label, x, value, tracks, mark, genre=genre)
        return MoodFamilyCentre(family, label, None, value, tracks, mark, x, genre)

    centres = tuple(
        centre(family, labels.get(family, family), x, value, families.counts[family])
        for family, x, value in families.found()
    )
    named = _styles(cube)
    styles = sorted(
        (
            centre(*named[key], x, value, genres.counts[key], key)
            for key, x, value in genres.found()
            if key in named
        ),
        key=lambda item: (-item.tracks, item.label.casefold()),
    )
    cells = tuple(MoodDensityCell(x, y, n) for (x, y), n in sorted(density.items()))
    return MoodMapFigure(
        axis,
        extent,
        cells,
        centres,
        sum(density.values()),
        len(cube),
        with_measured(version_of(cube, remembered), measurements),
        cube.filters,
        cube.span,
        cube.family_map.families,
        across=across,
        _styles=tuple(styles),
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
    held: Counter[str] = Counter()
    genres_held: Counter[str] = Counter()
    basis = cube.span.basis if cube.span is not None else cube.rules.basis
    years_of = cube.years(basis)
    for index, x, value, mood in _points(cube, rows, box.axis, family, box.across):
        if not box.contains(x, value):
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
            held[member] += 1
        for genre, _weight in genres.genres:
            genres_held[genre] += 1
    labels = {item.family_id: item.label for item in cube.family_map.families}
    ranked = split.most_common()
    named = _styles(cube)
    styles: list[tuple[str, str, int]] = []
    listed: Counter[str] = Counter()
    for genre, amount in genres_held.most_common():
        if genre in named and listed[named[genre][0]] < STYLES_LISTED:
            listed[named[genre][0]] += 1
            styles.append((*named[genre], amount))
    return MoodMapSelection(
        box,
        _mark(cube, box, family),
        tracks,
        len(artists),
        _middle_years(years),
        tuple((key, labels.get(key, key), weight / (tracks * SCALE)) for key, weight in ranked),
        tuple(moods.most_common(6)),
        tuple(held[key] for key, _weight in ranked),
        tuple(styles),
    )


@consistent
def read_mood_map(
    factory: Factory,
    *,
    axis: MoodAxis = "brightness",
    across: MoodAcross = "tempo",
    box: MoodBox | None = None,
    family: str | None = None,
    style: str | None = None,
    filters: AnalyticsFilters | None = None,
    rules: CubeRules | None = None,
    span: YearSpan | None = None,
) -> MoodMapFigure:
    """The density map of ``axis`` by ``across``, with the counts of ``box`` and the centre of
    ``style`` (a genre's name) when asked for."""

    if across == "energy" and axis != "brightness":
        raise ValueError(ENERGY_TWICE)
    if axis not in ("brightness", "intensity") or across not in ("tempo", "energy"):
        raise ValueError("Choose brightness or intensity, by tempo or energy.")
    if box is not None and (box.axis, box.across) != (axis, across):
        raise ValueError("The range must use the map's own axes.")
    if span is not None and span.basis == "played":
        raise ValueError("Mood and tempo counts tracks by release or added year.")
    from beatneat.application.genre_history.figures import family_key

    root, remembered = read_cube(factory, filters=filters, rules=rules)
    cube = root.within(span)
    family = family_key(cube, family)
    with factory() as session, _mapped(session):
        _begin_read(session)
        check_snapshot(session, root)
        version = _row_version(session)
        rows = CUBES.mood_columns(root.mood_key, version, lambda: _rows(session, root))
    key = ("mood_map", axis, across, family, version)
    found: MoodMapFigure = cube.remembered(
        key,
        lambda: _figure(
            cube,
            _points(cube, rows, axis, family, across),
            axis,
            remembered,
            across,
            family,
            version,
        ),
    )
    if not found.tracks:
        found = replace(found, _lacks=_lacking(cube, rows, axis, family, across))
    if style is not None:
        wanted = " ".join(style.split()).casefold()
        found = replace(
            found,
            style=next((s for s in found._styles if wanted in (s.genre, s.label.casefold())), None),
        )
    if box is not None:
        found = replace(found, selection=_selection(cube, rows, box, family))
    return found
