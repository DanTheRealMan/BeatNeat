"""Band evolution: how one artist's genres changed, album by album (0.8.62, "Genres over time").

:class:`BandChart` paints one artist from a figure prepared on a worker
(``genres_time_models.band_layout``):

* the **cover strip**: each album's stored main cover (read off the GUI thread by a cover
  provider, cached; a lettered placeholder while it is read or when there is none) and title at
  its release year, albums close in time staggered on up to three rows;
* the **ribbons**: each album's songs as a bar split by genre (the family colours), and a band
  between one album and the next for every genre they share, so a genre that grows, shrinks or
  appears reads at a glance;
* the **lanes**: the songs as dots in lanes by genre, Discogs style, mood, tempo band or key (the
  "Group songs by" choice); the dots wear their genre family's colour in every grouping, so the
  lanes and the colours answer two questions at once;
* a year axis shared with a second artist when two are compared (:class:`BandEvolutionView`
  shows them side by side on one scale).

A click on a cover, a ribbon segment, a lane's name or a song picks those tracks (the section
opens them or selects them, as for the time charts); the tooltip names each with its numbers.
"""

from __future__ import annotations

import html
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any, Final

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QCompleter,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.documentation_rendering import FlowLayout
from beatneat.ui.genres_extras import display_mood, display_tempo_band
from beatneat.ui.genres_time_charts import GenreChart, Pick, TableModel, Target
from beatneat.ui.genres_time_models import (
    CAMELOT,
    LANE_DIMENSIONS,
    OTHER_LABEL,
    UNKNOWN_LANE,
    ArtistChoice,
    BandAlbum,
    BandEvolution,
    BandLane,
    BandLayout,
    BandSong,
    band_layout,
    lane_value,
)
from beatneat.ui.genres_time_style import GEOMETRY, FamilyColours, faded, fill_patterned
from beatneat.ui.search_clear import enable_search_clear

MAX_COVER_ROWS: Final = 3
# Under a cover: its title on up to two lines, then its year (in text lines).
TITLE_LINES: Final = 3.6
MAX_TITLE_WIDTH: Final = 170.0
MIN_TITLE_WIDTH: Final = 40.0
TITLE_SPACING: Final = 112.0
# A very large artist (thousands of songs, hundreds of albums): the covers and ribbons of its
# largest albums, and its songs as one block per lane and year instead of one dot each.
MAX_ALBUMS_SHOWN: Final = 40
MAX_SONG_DOTS: Final = 1500
MIN_COVER: Final = 40.0

_GROUPS: Final = {
    "genre": msg.GTIME_GENRE,
    "family": msg.GTIME_FAMILY,
    "style": msg.GTIME_STYLE,
    "mood": msg.GBOARDS_MOOD,
    "tempo": msg.GTIME_TEMPO,
    "key": msg.GTIME_KEY,
}


def _pitch(name: str) -> str:
    """Localize the mode, keeping the pitch and any accidental intact."""
    pitch, _, mode = name.rpartition(" ")
    if pitch and mode.lower() in {"major", "minor"}:
        return (msg.GMOOD_MAJOR if mode.lower() == "major" else msg.GMOOD_MINOR)(pitch=pitch)
    return name


def _lane_name(band: BandEvolution, dimension: str, lane: BandLane) -> str:
    """Render a grouping without ever turning an artist's own genre into a label."""
    if not viewing_draft():
        return lane.label
    if (
        lane.value == "unknown"
        and lane.label == "Unknown"
        and dimension in {"key", "tempo", "mood"}
    ):
        return msg.ANALYTICS_LABEL_UNKNOWN()
    if lane.value == UNKNOWN_LANE and not any(
        band.songs[i].group == UNKNOWN_LANE or getattr(band.songs[i], dimension, "") == UNKNOWN_LANE
        for i in lane.songs
    ):
        return msg.GBOARDS_UNKNOWN()
    if lane.value == OTHER_LABEL and all(
        lane_value(band.songs[i], dimension, band.grouping) != OTHER_LABEL for i in lane.songs
    ):
        return msg.GTIME_OTHER()
    if dimension == "tempo":
        return display_tempo_band(lane.value, lane.label)
    if dimension == "mood":
        return display_mood(lane.label)
    if dimension == "key":
        if (
            band.grouping != "key"
            and lane.value.isdecimal()
            and 1 <= int(lane.value) <= len(CAMELOT)
        ):
            minor, major = CAMELOT[int(lane.value) - 1]
            return f"{lane.value} · {_pitch(minor)} / {_pitch(major)}"
        return _pitch(lane.label)
    return lane.label


class CoverProvider(QObject):
    """Album covers read off the GUI thread: ``pixmap`` answers from the cache (None while it is
    read or when there is no cover) and ``ready(album key)`` says one arrived. This one has no
    covers (tests, and a window without a cover cache): the placeholders show."""

    ready = Signal(str)

    def pixmap(self, album: BandAlbum) -> QPixmap | None:
        return None


NoCovers = CoverProvider


@dataclass(frozen=True, slots=True)
class BandFigure:
    band: BandEvolution
    layout: BandLayout


def prepare_band(
    band: BandEvolution, dimension: str, years: tuple[int, int] | None = None
) -> BandFigure:
    """The band view's figure for one grouping. Runs on a worker."""

    return BandFigure(band, band_layout(band, dimension, years=years))


def album_pick(band: BandEvolution, album: BandAlbum) -> Pick | None:
    if not album.tracks:
        return None
    label = f"{album.title} ({album.year})" if album.year else album.title
    drill = None if album.drill is None else {**album.drill, "label": label}
    ids = tuple(song.track_id for song in band.songs if song.album_key == album.key)
    return Pick(
        ("album", band.artist.key, album.key),
        label,
        album.tracks,
        drill,
        marks=() if album.mark is None else (album.mark,),
        track_ids=ids,
    )


def mark_drill(mark: object | None, label: str, level: str = "tracks") -> dict[str, object] | None:
    """The Library drill-down of one data-layer mark (its ``genre_mark`` facet)."""

    facet = getattr(mark, "facet", None)
    if not callable(facet):
        return None
    document = facet().document()
    return {
        "kind": "library",
        "facet": document,
        "facets": [{**document, "label": label}],
        "label": label,
        "level": level,
    }


def songs_drill(songs: Sequence[BandSong], label: str) -> dict[str, object] | None:
    """The drill-down of several songs: each song's own facet (at most 256, the Library's
    multi-selection bound), else None."""

    facets: list[dict[str, object]] = []
    for song in songs:
        drill = song.drill or {}
        facet = drill.get("facet")
        if isinstance(facet, dict):
            facets.append({**facet, "label": song.title})
    if not facets or len(facets) > 256:
        return None
    return {
        "kind": "library",
        "facet": facets[0],
        "facets": facets,
        "label": label,
        "level": "tracks",
    }


class BandChart(GenreChart):
    """One artist's covers, genre ribbons and song lanes over the years."""

    title = msg.GBOARDS_BAND.text
    # Covers, ribbons, lanes and songs kept as a picture; a hover draws its mark over it.
    cache_idle_picture = True

    def __init__(self, covers: CoverProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._covers: CoverProvider = covers or NoCovers(self)
        self._covers.ready.connect(self._cover_ready)
        self.title = msg.GBOARDS_BAND()
        self._figure: BandFigure | None = None
        self._lane_names: tuple[str, ...] = ()
        self._stack_header = False
        self._plot_left = 0.0
        self._plot_right = 0.0
        self._cover_size = GEOMETRY.cover
        self._cover_rects: list[tuple[int, QRectF]] = []
        self._ribbon_top = 0.0
        self._ribbon_bars: list[tuple[int, list[tuple[int, QRectF]]]] = []
        self._lane_rects: list[QRectF] = []
        self._dot = GEOMETRY.dot * 2
        self._axis_y = 0.0
        self._header = 0.0
        # Target index -> (first song, songs) of a lane-year block (a very large artist).
        self._blocks: dict[int, tuple[int, int]] = {}
        # Each shown album's title width (album index -> pixels).
        self._title_widths: dict[int, float] = {}

    def set_cover_provider(self, covers: CoverProvider) -> None:
        self._covers = covers
        covers.ready.connect(self._cover_ready)
        self._idle = None
        self.update()

    def _cover_ready(self, key: str) -> None:
        figure = self._figure
        if figure is not None and any(album.key == key for album in figure.band.albums):
            self._idle = None  # the picture is drawn again with the cover
            self.update()

    def set_figure(self, figure: BandFigure | None) -> None:
        self._figure = figure
        self._lane_names = (
            tuple(
                _lane_name(figure.band, figure.layout.dimension, lane)
                for lane in figure.layout.lanes
            )
            if figure
            else ()
        )
        self._figure_changed()

    @property
    def figure(self) -> BandFigure | None:
        return self._figure

    def has_figure(self) -> bool:
        return self._figure is not None and not self._figure.band.empty

    def empty_text(self) -> str:
        figure = self._figure
        if figure is None:
            return msg.GBOARDS_CHOOSE()
        return figure.band.note or msg.GBOARDS_FILTERED(artist=figure.band.artist.name)

    # -- geometry ---------------------------------------------------------------------------------
    def _lane_height(self, rows: int) -> float:
        return max(GEOMETRY.lane_min * self._scale(), rows * self._dot + 10)

    def _cover_rows(self) -> int:
        return max(1, len({row for row, _rect in self._cover_rows_of()})) if self._figure else 1

    def _cover_rows_of(self) -> list[tuple[int, QRectF]]:
        return [(rect_row, rect) for rect_row, rect in self._cover_rects]

    def preferred_height(self) -> int:
        figure = self._figure
        line = self._line()
        if figure is None or figure.band.empty:
            return round(line * 4)
        rows = max(1, max((row for row, _rect in self._cover_rects), default=0) + 1)
        covers = rows * (self._cover_size + line * TITLE_LINES)
        lanes = sum(self._lane_height(lane.rows) for lane in figure.layout.lanes)
        return round(
            self._header + covers + GEOMETRY.ribbon_height * self._scale() + 16 + lanes + line * 2
        )

    def x_of(self, year: float) -> float:
        figure = self._figure
        if figure is None:
            return 0.0
        first, last = figure.layout.first_year - 0.5, figure.layout.last_year + 0.5
        return self._plot_left + (year - first) / (last - first) * (
            self._plot_right - self._plot_left
        )

    def _relayout(self) -> None:
        self._targets = []
        self._cover_rects = []
        self._ribbon_bars = []
        self._lane_rects = []
        self._blocks = {}
        figure = self._figure
        if figure is None or figure.band.empty or self.width() <= 0:
            return
        band, layout = figure.band, figure.layout
        metrics = self._metrics()
        line = metrics.height()
        widest_lane = max(
            (metrics.horizontalAdvance(name) for name in self._lane_names), default=60.0
        )
        self._plot_left = min(self.width() * 0.3, widest_lane + 34)
        self._plot_right = self.width() - max(12, metrics.horizontalAdvance("0000") / 2 + 4)
        self._stack_header = (
            QFontMetricsF(self._small_font()).horizontalAdvance(self._totals(band)) + 12
            > self.width() * 0.45
        )
        self._header = line * (2.9 if self._stack_header else 1.8)
        self._dot = max(6.0, GEOMETRY.dot * 2 * self._scale())
        # Covers: the largest size that, staggered on up to three rows, does not overlap.
        albums = [(index, album) for index, album in enumerate(band.albums) if album.year]
        if len(albums) > MAX_ALBUMS_SHOWN:
            largest = sorted(albums, key=lambda pair: -pair[1].tracks)[:MAX_ALBUMS_SHOWN]
            albums = sorted(largest, key=lambda pair: pair[0])
        size = GEOMETRY.cover * self._scale()
        rows: list[int] = []
        xs = [self.x_of(album.year or 0) for _i, album in albums]
        per_year: dict[int, int] = {}
        for _i, album in albums:
            per_year[album.year or 0] = per_year.get(album.year or 0, 0) + 1
        # Albums of one year always stack; otherwise two rows at most while the covers can
        # shrink, a third only at the smallest size.
        # Rows are spaced for the titles (about 110 px each), on up to three rows; when that is
        # too crowded the spacing gives way first, then the covers shrink, and a title without
        # room shows its year only (the hover shows the whole title).
        spacing = TITLE_SPACING * self._scale()
        while True:
            rows = self._stagger(xs, max(size, spacing))
            if max(rows, default=0) < MAX_COVER_ROWS:
                break
            if spacing > size:
                spacing -= 8
                continue
            if size <= MIN_COVER:
                break
            size -= 4
        if max(rows, default=0) >= MAX_COVER_ROWS:
            rows = [min(row, MAX_COVER_ROWS - 1) for row in rows]
        self._cover_size = size
        row_height = size + line * TITLE_LINES
        for (index, album), row in zip(albums, rows, strict=True):
            x = self.x_of(album.year or 0)
            rect = QRectF(x - size / 2, self._header + row * row_height, size, size)
            self._cover_rects.append((row, rect))
            target_rect = rect.adjusted(-2, -2, 2, line * 2.2)
            self._targets.append(
                Target(
                    album_pick(band, album), target_rect, row=0, column=index, centre=rect.center()
                )
            )
        cover_rows = max(rows, default=0) + 1
        self._title_room()
        self._ribbon_top = self._header + cover_rows * row_height + 8
        ribbon_height = GEOMETRY.ribbon_height * self._scale()
        bar = GEOMETRY.ribbon_bar * self._scale()
        for (index, album), mix in zip(albums, (layout.mixes[i] for i, _a in albums), strict=True):
            total = sum(mix.counts) or 1
            x = self.x_of(album.year or 0)
            y = self._ribbon_top
            segments: list[tuple[int, QRectF]] = []
            for lane_index, count in enumerate(mix.counts):
                if not count:
                    continue
                height = ribbon_height * count / total
                rect = QRectF(x - bar / 2, y, bar, height)
                segments.append((lane_index, rect))
                mix_lane = layout.mix_lanes[lane_index]
                songs = [
                    band.songs[i]
                    for i in layout.album_songs.get(album.key, ())
                    if band.songs[i].has_genre(mix_lane.value)
                ]
                label = f"{mix_lane.label} on {album.title}"
                mark = band.lane_marks.get((album.key, mix_lane.value))
                pick = (
                    None
                    if mix_lane.other
                    else Pick(
                        ("albumgenre", band.artist.key, album.key, mix_lane.value),
                        label,
                        count,
                        mark_drill(mark, label) or songs_drill(songs, label),
                        marks=() if mark is None else (mark,),
                        track_ids=tuple(song.track_id for song in songs),
                        display_label=msg.GBOARDS_ON(genre=mix_lane.label, album=album.title)
                        if viewing_draft()
                        else "",
                    )
                )
                self._targets.append(
                    Target(
                        pick,
                        rect.adjusted(-4, 0, 4, 0),
                        row=1,
                        column=index * 100 + lane_index,
                        centre=rect.center(),
                    )
                )
                y += height
            self._ribbon_bars.append((index, segments))
        top = self._ribbon_top + ribbon_height + 16
        for lane_index, lane in enumerate(layout.lanes):
            height = self._lane_height(lane.rows)
            lane_rect = QRectF(0, top, self.width(), height)
            self._lane_rects.append(lane_rect)
            lane_songs = [band.songs[i] for i in lane.songs]
            label = f"{lane.label} · {band.artist.name}"
            info = next((item for item in band.lanes if item.value == lane.value), None)
            lane_mark = None if info is None or band.grouping != layout.dimension else info.mark
            lane_pick = (
                None
                if not lane_songs
                else Pick(
                    ("lane", band.artist.key, layout.dimension, lane.value),
                    label,
                    len(lane_songs),
                    mark_drill(lane_mark, label) or songs_drill(lane_songs, label),
                    marks=() if lane_mark is None else (lane_mark,),
                    track_ids=tuple(song.track_id for song in lane_songs),
                    display_label=f"{self._lane_names[lane_index]} · {band.artist.name}"
                    if viewing_draft()
                    else "",
                )
            )
            self._targets.append(
                Target(
                    lane_pick,
                    QRectF(0, top, self._plot_left - 8, height),
                    row=2 + lane_index,
                    column=-1,
                    centre=QPointF(self._plot_left / 2, top + height / 2),
                )
            )
            middle = top + height / 2
            if len(band.songs) > MAX_SONG_DOTS:
                self._lane_blocks(band, layout, lane, lane_index, top, height)
                top += height
                continue
            for song_index, (dx, dy) in zip(lane.songs, lane.offsets, strict=True):
                song = band.songs[song_index]
                x = self.x_of(song.year or layout.first_year) + dx * self._dot
                y = middle + dy * self._dot
                reach = max(self._dot / 2, 5.0)
                rect = QRectF(x - reach, y - reach, reach * 2, reach * 2)
                pick = Pick(
                    ("song", str(song.track_id)),
                    song.title,
                    1,
                    None if song.drill is None else {**song.drill, "label": song.title},
                    track_ids=(song.track_id,),
                )
                self._targets.append(
                    Target(pick, rect, row=2 + lane_index, column=song_index, centre=QPointF(x, y))
                )
            top += height
        self._axis_y = top + 4

    def _lane_blocks(
        self,
        band: BandEvolution,
        layout: BandLayout,
        lane: Any,
        lane_index: int,
        top: float,
        height: float,
    ) -> None:
        """One block per year in a lane (a very large artist): its size the year's songs."""

        years: dict[int, list[int]] = {}
        for index in lane.songs:
            years.setdefault(band.songs[index].year or layout.first_year, []).append(index)
        most = max((len(found) for found in years.values()), default=1)
        for year, found in sorted(years.items()):
            side = max(4.0, min(height - 6, 4 + (height - 10) * (len(found) / most) ** 0.5))
            x = self.x_of(year)
            rect = QRectF(x - side / 2, top + (height - side) / 2, side, side)
            label = f"{lane.label}, {year}"
            pick = Pick(
                ("laneyear", band.artist.key, layout.dimension, lane.value, str(year)),
                label,
                len(found),
                songs_drill([band.songs[i] for i in found], label),
                track_ids=tuple(band.songs[i].track_id for i in found),
                display_label=f"{self._lane_names[lane_index]}, {year}" if viewing_draft() else "",
            )
            self._blocks[len(self._targets)] = (found[0], len(found))
            self._targets.append(
                Target(
                    pick,
                    rect.adjusted(-2, -2, 2, 2),
                    row=2 + lane_index,
                    column=-2,
                    centre=rect.center(),
                )
            )

    @staticmethod
    def _title_lines(title: str, width: float, metrics: QFontMetricsF) -> list[str]:
        """The title in up to two lines of ``width``, broken at words, the second elided."""

        words = title.split()
        first = ""
        while words and metrics.horizontalAdvance((first + " " + words[0]).strip()) <= width:
            first = (first + " " + words.pop(0)).strip()
        if not first:
            return [metrics.elidedText(title, Qt.TextElideMode.ElideRight, width)]
        if not words:
            return [first]
        return [first, metrics.elidedText(" ".join(words), Qt.TextElideMode.ElideRight, width)]

    def _title_room(self) -> None:
        """Each cover's title width: as wide as its neighbours in the same row allow (up to
        ``MAX_TITLE_WIDTH``); a crowded row shows only a year that fits. Hover shows both."""

        self._title_widths = {}
        rows: dict[int, list[tuple[float, int]]] = {}
        for (row, rect), target in zip(self._cover_rects, self._targets, strict=False):
            rows.setdefault(row, []).append((rect.center().x(), target.column))
        cap = MAX_TITLE_WIDTH * self._scale()
        for items in rows.values():
            items.sort()
            for position, (x, column) in enumerate(items):
                left = x - items[position - 1][0] if position else cap * 2
                right = items[position + 1][0] - x if position + 1 < len(items) else cap * 2
                self._title_widths[column] = max(
                    0.0, min(cap, min(left, right) - 8, 2 * x, 2 * (self.width() - x))
                )

    @staticmethod
    def _stagger(xs: Sequence[float], size: float) -> list[int]:
        rows: list[int] = []
        ends: list[float] = []
        for x in xs:
            for row, end in enumerate(ends):
                if x - size / 2 >= end + 6:
                    ends[row] = x + size / 2
                    rows.append(row)
                    break
            else:
                ends.append(x + size / 2)
                rows.append(len(ends) - 1)
        return rows

    # -- painting ---------------------------------------------------------------------------------
    def _song_colour(self, song: BandSong, colours: FamilyColours) -> QColor:
        figure = self._figure
        family = song.family
        if not family and figure is not None:
            family = figure.band.genre_families.get(song.genre.casefold(), "")
        return colours.family(family) if family else colours.other()

    def _mix_colour(self, lane_index: int, colours: FamilyColours) -> QColor:
        figure = self._figure
        if figure is None:
            return colours.other()
        lane = figure.layout.mix_lanes[lane_index]
        if lane.other or not lane.family:
            return colours.other()
        # A second genre of one family takes the family's tint.
        same = [
            i
            for i, item in enumerate(figure.layout.mix_lanes[:lane_index])
            if item.family == lane.family
        ]
        return colours.tinted(lane.family, len(same) % 2 == 1)

    def _mix_pattern(self, lane_index: int, colours: FamilyColours) -> str:
        figure = self._figure
        if figure is None:
            return colours.pattern("")
        lane = figure.layout.mix_lanes[lane_index]
        return colours.pattern("" if lane.other else lane.family)

    def legend_patterns(self) -> dict[str, str]:
        figure = self._figure
        if figure is None:
            return {}
        colours = self.colours(figure.band.families)
        return {
            lane.label: self._mix_pattern(index, colours)
            for index, lane in enumerate(figure.layout.mix_lanes)
        }

    @staticmethod
    def _totals(band: BandEvolution) -> str:
        years = [album.year for album in band.albums if album.year]
        span = f" · {min(years)}-{max(years)}" if years else ""
        albums = msg.GTIME_N_ALBUMS(n=len(band.albums))
        return f"{albums} · {msg.GBOARDS_SONGS(n=len(band.songs))}{span}"

    def _caption_tooltip(self, position: QPointF) -> str:
        if self._figure and position.y() < self._header:
            band = self._figure.band
            return f"{band.artist.name} · {self._totals(band)}"
        return ""

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self._figure
        if figure is None:
            return
        band, layout = figure.band, figure.layout
        colours = self.colours(band.families)
        metrics = self._metrics()
        line = metrics.height()
        surface = QColor(tokens["surface"])
        # Header: the artist, its albums, songs and years.
        title_font = QFont(self.font())
        title_font.setWeight(QFont.Weight.DemiBold)
        title_font.setPointSizeF(self.font().pointSizeF() * 1.25)
        painter.setFont(title_font)
        painter.setPen(QColor(tokens["text"]))
        width = float(self.width()) - 4
        title = QRectF(0, 0, width if self._stack_header else width * 0.55, line * 1.8)
        painter.drawText(
            title,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            QFontMetricsF(title_font).elidedText(
                band.artist.name, Qt.TextElideMode.ElideRight, title.width() - 2
            ),
        )
        painter.setFont(self._small_font())
        painter.setPen(QColor(tokens["muted"]))
        box = (
            QRectF(0, title.bottom(), width, line)
            if self._stack_header
            else QRectF(title.right() + 4, 0, width - title.right() - 4, self._header)
        )
        align = Qt.AlignmentFlag.AlignLeft if self._stack_header else Qt.AlignmentFlag.AlignRight
        painter.drawText(
            box,
            int(align | Qt.AlignmentFlag.AlignVCenter),
            QFontMetricsF(painter.font()).elidedText(
                self._totals(band), Qt.TextElideMode.ElideRight, box.width() - 2
            ),
        )
        painter.setFont(self.font())
        # Year gridlines through the whole figure.
        self._paint_years(painter, tokens, layout)
        # Covers and titles.
        small = self._small_font()
        for (row, rect), target in zip(self._cover_rects, self._targets, strict=False):
            album = band.albums[target.column]
            self._paint_cover(painter, tokens, album, rect)
            if self._targets.index(target) == self._hover:
                painter.setPen(QPen(QColor(tokens["line_strong"]), 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 7, 7)
            painter.setFont(small)
            small_metrics = QFontMetricsF(small)
            width = self._title_widths.get(target.column, rect.width())
            lines = (
                self._title_lines(album.title, width, small_metrics)
                if width >= MIN_TITLE_WIDTH
                else []
            )
            top = rect.bottom() + 3
            title_left = rect.center().x() - width / 2
            painter.setPen(QColor(tokens["text2"]))
            for text in lines:
                painter.drawText(
                    QRectF(title_left, top, width, small_metrics.height()),
                    int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop),
                    text,
                )
                top += small_metrics.height()
            painter.setPen(QColor(tokens["muted"]))
            year = str(album.year or "")
            # A fragment of a year is misleading. The album tooltip always has the date.
            if small_metrics.horizontalAdvance(year) <= width:
                painter.drawText(
                    QRectF(title_left, top, width, small_metrics.height()),
                    int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop),
                    year,
                )
            painter.setFont(self.font())
            if self._is_selected(target):
                self._paint_selected(painter, tokens, rect)
            # A leader from a staggered cover down to its ribbon.
            if row:
                painter.setPen(QPen(QColor(tokens["line"]), 1))
                painter.drawLine(
                    QPointF(rect.center().x(), rect.bottom() + line * 2.2),
                    QPointF(rect.center().x(), self._ribbon_top - 2),
                )
        # Ribbons between consecutive albums, then the bars.
        bars = self._ribbon_bars
        for (_left_index, left), (_right_index, right) in pairwise(bars):
            right_by_lane = dict(right)
            for lane_index, a in left:
                b = right_by_lane.get(lane_index)
                if b is None:
                    continue
                path = QPainterPath(QPointF(a.right(), a.top()))
                middle = (a.right() + b.left()) / 2
                path.cubicTo(
                    QPointF(middle, a.top()), QPointF(middle, b.top()), QPointF(b.left(), b.top())
                )
                path.lineTo(QPointF(b.left(), b.bottom()))
                path.cubicTo(
                    QPointF(middle, b.bottom()),
                    QPointF(middle, a.bottom()),
                    QPointF(a.right(), a.bottom()),
                )
                path.closeSubpath()
                painter.fillPath(path, faded(self._mix_colour(lane_index, colours), 0.38))
        for _index, segments in bars:
            for lane_index, rect in segments:
                segment = QPainterPath()
                segment.addRect(rect)
                fill_patterned(
                    painter,
                    segment,
                    self._mix_colour(lane_index, colours),
                    self._mix_pattern(lane_index, colours),
                    colours.theme,
                    self._scale(),
                )
                painter.setPen(QPen(surface, 1))
                painter.drawLine(rect.topLeft(), rect.topRight())
        for target in self._targets:
            if target.row == 1 and self._is_selected(target):
                self._paint_selected(painter, tokens, target.rect.adjusted(3, 0, -3, 0))
        if self._hover is not None and self._targets[self._hover].row == 1:
            painter.setPen(QPen(QColor(tokens["text"]), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self._targets[self._hover].rect.adjusted(3, 0, -3, 0))
        # Lanes.
        for lane_index, (lane, rect) in enumerate(zip(layout.lanes, self._lane_rects, strict=True)):
            if lane_index % 2 == 0:
                painter.fillRect(
                    QRectF(
                        self._plot_left - 4,
                        rect.top(),
                        self._plot_right - self._plot_left + 8,
                        rect.height(),
                    ),
                    faded(QColor(tokens["raised"]), 0.55),
                )
            if lane.family:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(colours.family(lane.family))
                painter.drawRoundedRect(QRectF(4, rect.center().y() - 5, 10, 10), 2, 2)
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(
                QRectF(20, rect.top(), self._plot_left - 28, rect.height()),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                metrics.elidedText(
                    self._lane_names[lane_index], Qt.TextElideMode.ElideRight, self._plot_left - 28
                ),
            )
        radius = self._dot / 2 - 0.75
        for index, target in enumerate(self._targets):
            block = self._blocks.get(index)
            if block is not None:
                song = band.songs[block[0]]
                path = QPainterPath()
                path.addRoundedRect(target.rect.adjusted(2, 2, -2, -2), 2, 2)
                colour = self._song_colour(song, colours)
                painter.fillPath(path, colour.lighter(125) if index == self._hover else colour)
                if self._is_selected(target):
                    self._paint_selected(painter, tokens, target.rect)
                continue
            if target.row < 2 or target.column < 0:
                if target.row >= 2 and (index == self._hover or self._is_selected(target)):
                    lane_rect = self._lane_rects[target.row - 2]
                    painter.setPen(QPen(QColor(tokens["text"]), 1.5))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRect(lane_rect.adjusted(1, 1, -1, -1))
                continue
            song = band.songs[target.column]
            colour = self._song_colour(song, colours)
            painter.setPen(QPen(surface, 1))
            painter.setBrush(colour.lighter(125) if index == self._hover else colour)
            painter.drawEllipse(target.centre, radius, radius)
            if self._is_selected(target):
                self._paint_selected_dot(painter, tokens, target.centre)
        # The axis.
        painter.setPen(QPen(QColor(tokens["line_strong"]), GEOMETRY.hairline))
        painter.drawLine(
            QPointF(self._plot_left, self._axis_y), QPointF(self._plot_right, self._axis_y)
        )

    def _paint_hover(self, painter: QPainter, tokens: dict[str, str]) -> None:
        """The hovered mark over the idle picture: a cover's ring, an album bar's outline, a
        lane's frame, or a song (or lane-year block) a little lighter."""

        figure = self._figure
        index = self._hover
        if figure is None or index is None or not 0 <= index < len(self._targets):
            return
        target = self._targets[index]
        if index < len(self._cover_rects):
            rect = self._cover_rects[index][1]
            painter.setPen(QPen(QColor(tokens["line_strong"]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 7, 7)
            return
        if target.row == 1:
            painter.setPen(QPen(QColor(tokens["text"]), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(target.rect.adjusted(3, 0, -3, 0))
            return
        colours = self.colours(figure.band.families)
        block = self._blocks.get(index)
        if block is not None:
            path = QPainterPath()
            path.addRoundedRect(target.rect.adjusted(2, 2, -2, -2), 2, 2)
            colour = self._song_colour(figure.band.songs[block[0]], colours)
            painter.fillPath(path, colour.lighter(125))
            return
        if target.row >= 2 and target.column < 0:
            lane_rect = self._lane_rects[target.row - 2]
            painter.setPen(QPen(QColor(tokens["text"]), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(lane_rect.adjusted(1, 1, -1, -1))
            return
        if target.row >= 2:
            colour = self._song_colour(figure.band.songs[target.column], colours)
            radius = self._dot / 2 - 0.75
            painter.setPen(QPen(QColor(tokens["surface"]), 1))
            painter.setBrush(colour.lighter(125))
            painter.drawEllipse(target.centre, radius, radius)

    def _paint_years(self, painter: QPainter, tokens: dict[str, str], layout: BandLayout) -> None:
        span = layout.last_year - layout.first_year
        step = 1 if span <= 12 else 2 if span <= 24 else 5 if span <= 60 else 10
        painter.setFont(self._small_font())
        small = QFontMetricsF(painter.font())
        year = layout.first_year - layout.first_year % step
        bottom = self._axis_y
        right = 0.0
        while year <= layout.last_year:
            if year >= layout.first_year:
                x = self.x_of(year)
                painter.setPen(QPen(QColor(tokens["line"]), GEOMETRY.hairline))
                painter.drawLine(QPointF(x, self._ribbon_top), QPointF(x, bottom))
                painter.setPen(QColor(tokens["muted"]))
                text = str(year)
                width = small.horizontalAdvance(text)
                label = QRectF(x - width / 2 - 2, bottom + 4, width + 4, small.height())
                if label.left() >= right and label.right() <= self.width():
                    painter.drawText(label, int(Qt.AlignmentFlag.AlignCenter), text)
                    right = label.right() + 4
            year += step
        painter.setFont(self.font())

    def _paint_cover(
        self, painter: QPainter, tokens: dict[str, str], album: BandAlbum, rect: QRectF
    ) -> None:
        radius = GEOMETRY.cover_radius
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        pixmap = self._covers.pixmap(album) if album.cover_record_id is not None else None
        painter.save()
        painter.setClipPath(clip)
        if pixmap is not None and not pixmap.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            source = QRectF(pixmap.rect())
            side = min(source.width(), source.height())
            square = QRectF(
                source.center().x() - side / 2, source.center().y() - side / 2, side, side
            )
            painter.drawPixmap(rect, pixmap, square)
        else:
            painter.fillRect(rect, QColor(tokens["raised2"]))
            initials = "".join(word[0] for word in album.title.split()[:2] if word).upper() or "?"
            font = QFont(self.font())
            font.setWeight(QFont.Weight.DemiBold)
            font.setPointSizeF(max(8.0, rect.height() * 0.26))
            painter.setFont(font)
            painter.setPen(QColor(tokens["muted"]))
            painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), initials)
            painter.setFont(self.font())
        painter.restore()
        painter.setPen(QPen(QColor(tokens["line"]), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(clip)

    def _focus_rect(self, target: Target) -> QRectF:
        if target.row >= 2 and target.column >= 0:
            return QRectF(target.centre.x() - 7, target.centre.y() - 7, 14, 14)
        return target.rect

    # -- words ------------------------------------------------------------------------------------
    def tooltip_html(self, index: int) -> str:
        figure = self._figure
        if figure is None or not 0 <= index < len(self._targets):
            return ""
        band, layout = figure.band, figure.layout
        target = self._targets[index]
        lines: list[str] = []
        if target.row == 0:
            album = band.albums[target.column]
            lines.append(f"<b>{html.escape(album.title)}</b>")
            album_year = str(album.year or msg.GBOARDS_UNDATED())
            lines.append(html.escape(f"{album_year} · {msg.GTIME_N_TRACKS(n=album.tracks)}"))
            mix = layout.mixes[target.column]
            parts = sorted(
                ((count, layout.mix_lanes[i].label) for i, count in enumerate(mix.counts) if count),
                reverse=True,
            )
            lines.extend(
                html.escape(f"{display_number(count)} {label}") for count, label in parts[:5]
            )
        elif target.row == 1:
            album_index, lane_index = divmod(target.column, 100)
            album = band.albums[album_index]
            mix_lane = layout.mix_lanes[lane_index]
            count = layout.mixes[album_index].counts[lane_index]
            total = sum(layout.mixes[album_index].counts) or 1
            portion = msg.GBOARDS_PORTION(
                count=count, songs=msg.GBOARDS_SONGS(n=total), share=str(round(count / total * 100))
            )
            lines.append(f"<b>{html.escape(portion)}</b>")
            label = msg.GBOARDS_ON(genre=mix_lane.label, album=album.title)
            lines.append(html.escape(f"{label} ({album.year})"))
            later = self._next_count(album_index, lane_index)
            if later is not None:
                lines.append(html.escape(later))
        elif target.column < 0:
            lane = layout.lanes[target.row - 2]
            years = [year for i in lane.songs if (year := band.songs[i].year) is not None]
            lines.append(f"<b>{msg.GBOARDS_SONGS(n=len(lane.songs))}</b>")
            lines.append(html.escape(self._lane_names[target.row - 2]))
            if years:
                lines.append(
                    html.escape(msg.GBOARDS_RANGE(first=str(min(years)), last=str(max(years))))
                )
        else:
            song = band.songs[target.column]
            home = next((item for item in band.albums if item.key == song.album_key), None)
            lines.append(f"<b>{html.escape(song.title)}</b>")
            if home is not None:
                lines.append(html.escape(f"{home.title} ({home.year})"))
            details = [
                (msg.GTIME_GENRE(), song.genre),
                (msg.GTIME_STYLE(), song.style),
                (msg.GBOARDS_MOOD(), display_mood(song.mood)),
                (
                    msg.GTIME_TEMPO(),
                    f"{display_number(song.bpm, decimals=0)} BPM" if song.bpm else "",
                ),
                (msg.GTIME_KEY(), _pitch(song.key) if viewing_draft() else song.key),
            ]
            lines.extend(html.escape(f"{name}: {value}") for name, value in details if value)
        if target.pick is not None and target.pick.key in self._selected:
            lines.append(html.escape(msg.GTIME_SELECTED(count=len(self._selected))))
        lines.extend(html.escape(text) for text in self._actions_text(target.pick))
        return "<br>".join(lines)

    def _next_count(self, album_index: int, lane_index: int) -> str | None:
        figure = self._figure
        if figure is None:
            return None
        ordered = [index for index, _segments in self._ribbon_bars]
        if album_index not in ordered:
            return None
        position = ordered.index(album_index)
        if position + 1 >= len(ordered):
            return None
        following = ordered[position + 1]
        count = figure.layout.mixes[following].counts[lane_index]
        album = figure.band.albums[following]
        return msg.GBOARDS_NEXT(album=album.title, songs=msg.GBOARDS_SONGS(n=count))

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        figure = self._figure
        if figure is None or len(figure.layout.mix_lanes) < 2:
            return []
        colours = self.colours(figure.band.families)
        return [
            (lane.label, self._mix_colour(index, colours), False)
            for index, lane in enumerate(figure.layout.mix_lanes)
        ]

    def describe(self) -> str:
        figure = self._figure
        if figure is None or figure.band.empty:
            return self.empty_text()
        band, layout = figure.band, figure.layout
        albums = msg.GTIME_N_ALBUMS(n=len(band.albums))
        parts = [f"{band.artist.name}: {albums}, {msg.GBOARDS_SONGS(n=len(band.songs))}."]
        for album, mix in list(zip(band.albums, layout.mixes, strict=True))[:12]:
            if not any(mix.counts):
                continue
            main = max(range(len(mix.counts)), key=lambda i: mix.counts[i])
            parts.append(
                msg.GBOARDS_MOSTLY(
                    album=album.title,
                    year=str(album.year or msg.GBOARDS_UNDATED()),
                    genre=layout.mix_lanes[main].label,
                )
            )
        return " ".join(parts)

    def table_model(self) -> TableModel:
        """Albums down, the ribbons' genres across (songs per genre), each album's tracks."""

        figure = self._figure
        if figure is None:
            return TableModel((), (), ())
        band, layout = figure.band, figure.layout
        headings = ("Album", "Year", *(lane.label for lane in layout.mix_lanes), "Tracks")
        rows: list[tuple[tuple[str, float | str], ...]] = []
        picks: list[tuple[Pick | None, ...]] = []
        for album, mix in zip(band.albums, layout.mixes, strict=True):
            pick = album_pick(band, album)
            rows.append(
                (
                    (album.title, album.title.casefold()),
                    (str(album.year or ""), float(album.year or 0)),
                    *((display_number(count), float(count)) for count in mix.counts),
                    (display_number(album.tracks), float(album.tracks)),
                )
            )
            picks.append((pick, pick, *(None for _count in mix.counts), pick))
        return TableModel(headings, tuple(rows), tuple(picks))


class BandEvolutionView(QWidget):
    """The band view: artist search boxes (one, or two side by side), the grouping, and one
    :class:`BandChart` per artist on one year scale."""

    # (slot 0 or 1, artist key): read this artist's figure.
    artist_wanted = Signal(int, str)
    grouping_changed = Signal(str)
    # Text typed in a search box (after a pause): suggest the artists whose name contains it.
    search_wanted = Signal(str)

    def __init__(self, covers: CoverProvider | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genresBandView")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._artists: dict[str, ArtistChoice] = {}
        self.search = self._search_box(msg.GBOARDS_SEARCH(), "genresBandArtist")
        self.compare = self._search_box(msg.GBOARDS_COMPARE(), "genresBandCompare")
        self.clear_compare = QPushButton(msg.GBOARDS_ONE())
        self.clear_compare.setObjectName("genresBandShowOne")
        self.clear_compare.setProperty("kind", "quiet")
        self.clear_compare.setToolTip(msg.GBOARDS_FIRST())
        self.clear_compare.clicked.connect(self._show_one)
        self.clear_compare.hide()
        label = QLabel(msg.GBOARDS_GROUP())
        label.setObjectName("genresTimeControlLabel")
        self.grouping = QComboBox()
        self.grouping.setObjectName("genresBandGrouping")
        self.grouping.setAccessibleName(msg.GBOARDS_GROUP())
        for value, _source in LANE_DIMENSIONS:
            self.grouping.addItem(_GROUPS[value](), value)
        self.grouping.currentIndexChanged.connect(
            lambda _index: self.grouping_changed.emit(str(self.grouping.currentData()))
        )
        if viewing_draft():
            # Allow a second row without separating the group label from its choices.
            group = QWidget()
            pair = QHBoxLayout(group)
            pair.setContentsMargins(0, 0, 0, 0)
            pair.addWidget(label)
            pair.addWidget(self.grouping)
            flow = FlowLayout(fit_width=True, center_rows=True)
            for widget in (self.search, self.compare, self.clear_compare, group):
                flow.addWidget(widget)
            layout.addLayout(flow)
        else:
            controls = QHBoxLayout()
            controls.setSpacing(8)
            controls.addWidget(self.search, 2)
            controls.addWidget(self.compare, 2)
            controls.addWidget(self.clear_compare)
            controls.addWidget(label)
            controls.addWidget(self.grouping)
            layout.addLayout(controls)
        charts = QHBoxLayout()
        charts.setSpacing(int(GEOMETRY.panel_gap))
        self.charts = (BandChart(covers), BandChart(covers))
        self.charts[1].title = msg.GBOARDS_SECOND()
        for chart in self.charts:
            chart.setAccessibleName(chart.title)
            charts.addWidget(chart, 1, Qt.AlignmentFlag.AlignTop)
        self.charts[1].hide()
        layout.addLayout(charts)
        self.search.returnPressed.connect(lambda: self._choose(0, self.search.text()))
        self.compare.returnPressed.connect(lambda: self._choose(1, self.compare.text()))
        self._typed = ""
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(lambda: self.search_wanted.emit(self._typed))
        for box in (self.search, self.compare):
            box.textEdited.connect(self._edited)

    def _edited(self, text: str) -> None:
        if len(text.strip()) >= 2 and not self.suggestions(text):
            self._typed = text.strip()
            self._search_timer.start()

    def _search_box(self, placeholder: str, name: str) -> QLineEdit:
        box = QLineEdit()
        box.setObjectName(name)
        box.setPlaceholderText(placeholder)
        box.setToolTip(placeholder)
        box.setAccessibleName(placeholder)
        enable_search_clear(box)
        completer = QCompleter([], box)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setMaxVisibleItems(12)
        box.setCompleter(completer)
        slot = 0 if name == "genresBandArtist" else 1
        completer.activated.connect(lambda text, slot=slot: self._choose(slot, str(text)))
        return box

    def set_artists(self, artists: Sequence[ArtistChoice]) -> None:
        """The artists to suggest (largest first)."""

        self._artists = {artist.name.casefold(): artist for artist in artists}
        names = [artist.name for artist in artists]
        for box in (self.search, self.compare):
            completer = box.completer()
            if completer is not None:
                model = completer.model()
                setter: Callable[[list[str]], None] | None = getattr(model, "setStringList", None)
                if setter is not None:
                    setter(names)

    def add_artists(self, artists: Sequence[ArtistChoice]) -> None:
        """A search's artists join the suggestions (and show at once in the open box)."""

        added = [artist for artist in artists if artist.name.casefold() not in self._artists]
        if not added:
            return
        merged = [*self._artists.values(), *added]
        self.set_artists(merged)
        for box in (self.search, self.compare):
            completer = box.completer()
            if box.hasFocus() and completer is not None:
                completer.setCompletionPrefix(box.text())
                completer.complete()

    def suggestions(self, text: str) -> list[str]:
        needle = text.casefold().strip()
        return [artist.name for key, artist in self._artists.items() if needle and needle in key][
            :12
        ]

    def artist_for(self, text: str) -> ArtistChoice | None:
        needle = text.casefold().strip()
        if not needle:
            return None
        exact = self._artists.get(needle)
        if exact is not None:
            return exact
        return next((artist for key, artist in self._artists.items() if needle in key), None)

    def _choose(self, slot: int, text: str) -> None:
        artist = self.artist_for(text)
        if artist is None:
            return
        box = self.search if slot == 0 else self.compare
        if box.text() != artist.name:
            box.setText(artist.name)
        if slot == 1:
            self.charts[1].show()
            self.clear_compare.show()
        self.artist_wanted.emit(slot, artist.key)

    def choose(self, slot: int, name: str) -> None:
        """Pick an artist by name (the tour, tests)."""

        self._choose(slot, name)

    def _show_one(self) -> None:
        self.compare.clear()
        self.charts[1].set_figure(None)
        self.charts[1].hide()
        self.clear_compare.hide()
        self.artist_wanted.emit(1, "")

    def comparing(self) -> bool:
        return not self.charts[1].isHidden()

    def grouping_value(self) -> str:
        return str(self.grouping.currentData())

    def sizeHint(self) -> QSize:
        return QSize(900, 600)


__all__ = [
    "BandChart",
    "BandEvolutionView",
    "BandFigure",
    "CoverProvider",
    "NoCovers",
    "album_pick",
    "mark_drill",
    "prepare_band",
    "songs_drill",
]
