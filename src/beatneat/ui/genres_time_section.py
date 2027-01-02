"""The Genre explorer of Analytics (0.8.62): one large view at a time and a selection panel.

The design canvas's shell B (``ui-audit/genres-design``): a tab of the Analytics workspace next to
Genres (``AnalyticsSection``), built the first time it is opened, under the Analytics filter row.

* **The view bar**: the groups (Over time, Family tree, Artists; the relationship views add
  Flow, Network and their own charts through ``register_view``), then the shared choices: Count
  (tracks, albums, artists or plays), Year (original release by default, release year or date
  added) and Families or Styles; under them the year range (0.8.64, ``ui/genres_years``):
  ``Years [start] - [end]``, an overview strip of the tracks per year and All years. The view
  shows only the choices it can use. A temporarily disabled choice explains why.
* **The view**, one at a time: its title, its charts (Over time: Streams, Grid, Lines, Families,
  Every name; Family tree: Names), the chart's own switch (Counts or Share; Same scale or Each
  row) and **Table**; each chart is built the first time it is shown.
* **The selection panel**: what is selected, its tracks and share, the largest styles of a
  selected family, Clear and **Show N tracks** (bottom right, always in the same place), which
  opens exactly the selected tracks in Library through the charts' drill-down.

Selecting works one way everywhere: hover shows figures; a click selects; Ctrl+click adds; Esc
clears; a double-click or Enter opens a mark's tracks at once. The selection stays when the view
changes and is highlighted there too (a decade picked in Grid shows as its years in Streams).

The year range zooms every view that counts by year: the time charts' axes cover only its years
(a drag across a chart zooms to the years dragged over; Esc, or a double-click on empty space,
goes back one step), and the other views count only its tracks. Changing it keeps the selected
years still inside it and drops the rest of the selection.

**Played in** (0.8.64), the Year choice's last item, places each play at the year it was played
(Plex's play history): the views that can (``GenreViewSpec.uses_played``: the time charts and
Owned and played) count plays then, the range keeping years played, whose plays as Owned and
played chose. It is greyed, with the reason, on the other views (they count by the earlier Year
choice, every year, while it is chosen) and while the plays have no dates (the source's
``played_in_problem``: no Plex, no read yet, or a read without the play history).

Nothing here reads the database on the GUI thread: each figure is read and laid out on a worker
(``TaskRunner``), cached until a write or a filter changes it, and the view keeps its previous
render dimmed while it reloads. ``timings`` records each view's read, apply and first paint (the
50 ms GUI step budget).
"""

from __future__ import annotations

import csv
import html
import itertools
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final, cast

from PySide6.QtCore import (
    QAbstractTableModel,
    QEvent,
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFontMetricsF,
    QHideEvent,
    QIcon,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabBar,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.genre_history.mood_map import MoodMapFigure
from beatneat.application.genre_history.plays import PlaysUnreadable, unreadable_key
from beatneat.db.plex_plays import PlexPlaysUnreadable
from beatneat.domain.analytics import MAX_FACETS, AnalyticsFilters
from beatneat.domain.genre_fingerprints import FingerprintPin
from beatneat.domain.genre_marks import GenreMark, YearSpan, figure_mark
from beatneat.domain.mood_map import MoodAcross, MoodAxis, MoodBox
from beatneat.messages import (
    current_catalog,
    display_number,
    load_catalog,
    using_catalog,
    viewing_draft,
)
from beatneat.ui import review_messages as msg
from beatneat.ui.charts import LoadingVeil
from beatneat.ui.documentation_rendering import FlowLayout
from beatneat.ui.genre_key_wheel import KeyWheelChart
from beatneat.ui.genres_band_evolution import (
    BandEvolutionView,
    BandFigure,
    CoverProvider,
    prepare_band,
)
from beatneat.ui.genres_choices import SharedChoice
from beatneat.ui.genres_extras import (
    IDLE_POLL_MS,
    FactGridFigure,
    OwnedPlayedView,
    PlayedByYearFigure,
)
from beatneat.ui.genres_fingerprints import (
    PINNED_ALBUM,
    FingerprintsChart,
    FingerprintsView,
)
from beatneat.ui.genres_mood_map import family_picks, map_note, selection_pick
from beatneat.ui.genres_mood_view import MoodTempoView
from beatneat.ui.genres_music_search import MusicChoices
from beatneat.ui.genres_names_board import NamesBoard
from beatneat.ui.genres_release_strip import RELEASE_KINDS, OwnedPlayedFigure
from beatneat.ui.genres_segmented import Segmented
from beatneat.ui.genres_time_charts import (
    GRID_ROWS,
    LIFECYCLE_MAX,
    SELECT_MODIFIER,
    DecadeGrid,
    FamilyMultiples,
    GenreChart,
    GenreSwarm,
    LifecycleChart,
    LifecycleFigure,
    Pick,
    StreamChart,
    TableModel,
    prepare_grid,
    prepare_lifecycle,
    prepare_multiples,
    prepare_stream,
    prepare_swarm,
    whole_pictures,
)
from beatneat.ui.genres_time_models import (
    BASES,
    LEVELS,
    MEASURES,
    SUBGENRE_SERIES,
    ArtistChoice,
    GenreSeries,
    GenreTimeline,
    YearCounts,
    program_names,
)
from beatneat.ui.genres_time_source import GenresTimeSource, TimelineQuery
from beatneat.ui.genres_time_style import (
    FamilyColours,
    fill_patterned,
    swatch_icon,
    theme_of,
    tokens_of,
)
from beatneat.ui.genres_years import YearRangeBar
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.page_parts import show_part
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.style_bars import StyleBars
from beatneat.ui.table_widgets import (
    PersistentTableBehavior,
    fit_table_contents,
    remember_table_layout,
    table_column_ids,
)
from beatneat.ui.widget_paint import widget_painter

type Drill = dict[str, Any]

SECTION_TAB: Final = "genre_explorer"
SECTION_TITLE: Final = "Genre explorer"
SECTION_DESCRIPTION: Final = msg.ANALYTICS_EXPLORER_DESCRIPTION.text
# The GUI thread's budget for one step (the application's rule): apply and first paint.
GUI_STEP_BUDGET: Final = 0.050
# The view groups, in the design's order; a group shows once it has a view.
GROUPS: Final[tuple[tuple[str, str], ...]] = (
    ("time", "Over time"),
    ("flow", "Flow"),
    ("tree", "Family tree"),
    ("network", "Network"),
    ("artists", "Artists"),
    ("mood", "Mood & tempo"),
    ("played", "Owned & played"),
)
# The charts of a group in the design's order (others after them, as registered).
VIEW_ORDER: Final = (
    "stream",
    "decades",
    "lifecycle",
    "families",
    "every",
    "sankey",
    "wheel",
    "tree",
    "names",
    "network",
    "band",
    "fingerprints",
    "moodtempo",
    "keywheel",
    "played",
)
EXTRA_VIEWS: Final = frozenset({"fingerprints", "moodtempo", "keywheel", "played"})
SELECTION_PANEL_WIDTH: Final = 258
TOP_STYLES: Final = 5
# The figures kept for views and choices seen (a year range makes many; the oldest go first).
FIGURE_CACHE: Final = 32
_GROUP_NAMES: Final = {
    "time": msg.GTIME_OVER,
    "flow": msg.GTIME_FLOW,
    "tree": msg.GTIME_TREE,
    "network": msg.GTIME_NETWORK,
    "artists": msg.GTIME_ARTISTS,
    "mood": msg.GTIME_MOOD_GROUP,
    "played": msg.GTIME_PLAYED_GROUP,
}
_CHOICE_NAMES: Final = {
    "measure": msg.GTIME_COUNT,
    "basis": msg.GTIME_YEAR,
    "level": msg.GTIME_CHOICE_LEVEL,
    "years": msg.GTIME_CHOICE_RANGE,
    "played": msg.GTIME_PLAYED,
}
CHOICE_NAMES: Final = {key: label.text for key, label in _CHOICE_NAMES.items()}
_OPTIONS: Final = {
    "tracks": msg.GTIME_TRACKS,
    "albums": msg.GTIME_ALBUMS,
    "artists": msg.GTIME_ARTISTS,
    "plays": msg.GTIME_PLAYS,
    "original": msg.GTIME_ORIGINAL,
    "release": msg.GTIME_RELEASE,
    "added": msg.GTIME_ADDED,
    "played": msg.GTIME_PLAYED,
    "families": msg.GTIME_FAMILIES,
    "subgenres": msg.GTIME_STYLES,
}


def _group_title(group: str, fallback: str) -> str:
    label = _GROUP_NAMES.get(group)
    return label() if label else fallback


def _options(items: Sequence[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
    return tuple((key, _OPTIONS[key]()) for key, _ in items)


# ---- the shared selection -----------------------------------------------------------------------
class GenreSelection(QObject):
    """The marks picked across the section's views, in the order picked."""

    changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._picks: dict[tuple[str, ...], Pick] = {}

    def picks(self) -> list[Pick]:
        return list(self._picks.values())

    def keys(self) -> frozenset[tuple[str, ...]]:
        return frozenset(self._picks)

    def identity(self) -> frozenset[tuple[object, ...]]:
        """0.8.64: the selected marks themselves (each key with its marks, which carry the
        year range and the Year choice): the same key drawn again for another range or Year is
        another selection, so a count or a drill-down of the old one is never reused."""

        return frozenset(
            (key, repr(pick.marks), pick.track_ids, pick.tracks)
            for key, pick in self._picks.items()
        )

    def __len__(self) -> int:
        return len(self._picks)

    def __contains__(self, pick: object) -> bool:
        return isinstance(pick, Pick) and pick.key in self._picks

    def toggle(self, pick: Pick) -> None:
        if pick.key in self._picks:
            del self._picks[pick.key]
        else:
            self._picks[pick.key] = pick
        self.changed.emit()

    def select_only(self, pick: Pick) -> None:
        self._picks = {pick.key: pick}
        self.changed.emit()

    def set_picks(self, picks: Sequence[Pick]) -> None:
        # 0.8.64: the same keys and marks with other tracks (a redrawn figure's, after a library
        # write) are another selection too: the picks are replaced.
        chosen = {pick.key: pick for pick in picks}
        same = list(chosen) == list(self._picks) and all(
            repr(pick.marks) == repr(self._picks[key].marks) and pick == self._picks[key]
            for key, pick in chosen.items()
        )
        if not same:
            self._picks = chosen
            self.changed.emit()

    def clear(self) -> None:
        if self._picks:
            self._picks = {}
            self.changed.emit()

    def track_count(self) -> int:
        """The tracks the selection opens: each mark's, a mark inside another selected one (a
        genre's year beside the whole genre) counted once."""

        picks = self.picks()
        genres = {pick.key[1] for pick in picks if pick.kind == "genre"}
        albums = {pick.key[2] for pick in picks if pick.kind == "album"}
        songs_in = {pick.key[1] for pick in picks if pick.kind == "song"}
        total = 0
        for pick in picks:
            if pick.kind == "cell" and pick.key[1] in genres:
                continue
            if pick.kind == "albumgenre" and pick.key[2] in albums:
                continue
            if pick.kind == "song" and pick.key[1] not in songs_in:
                continue
            total += pick.tracks
        return total

    def labels(self) -> list[str]:
        return [pick.label for pick in self._picks.values()]


def combine_drills(drills: Sequence[Drill], label: str) -> Drill | None:
    """One Library drill-down for several marks: every mark's facets (a mark's own ``facets``,
    else its ``facet``), each once, at most ``MAX_FACETS``; None when there are none or too
    many."""

    facets: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    level = "tracks"
    for drill in drills:
        if drill.get("kind") != "library":
            continue
        level = str(drill.get("level") or level)
        found = drill.get("facets")
        items = found if isinstance(found, list) and found else [drill.get("facet")]
        for item in items:
            if not isinstance(item, dict):
                continue
            key = (str(item.get("dimension", "")), str(item.get("value", "")))
            if key in seen:
                continue
            seen.add(key)
            facets.append({**item, "label": str(item.get("label") or drill.get("label") or "")})
    if not facets or len(facets) > MAX_FACETS:
        return None
    if len(drills) == 1:
        return {**drills[0], "label": label}
    return {
        "kind": "library",
        "facet": facets[0],
        "facets": facets,
        "label": label,
        "level": level,
    }


# ---- the legend ---------------------------------------------------------------------------------
class GenreLegend(QWidget):
    """Swatches and names (text in ``text2``): a rectangle for areas, a line for lines."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genresLegend")
        self._entries: list[tuple[str, QColor, bool]] = []
        self._patterns: dict[str, str] = {}
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_entries(
        self,
        entries: Sequence[tuple[str, QColor, bool]],
        patterns: dict[str, str] | None = None,
    ) -> None:
        self._patterns = dict(patterns or {})
        self._entries = list(entries)
        self.setVisible(len(self._entries) >= 2)
        self.setAccessibleName(
            msg.GTIME_LEGEND(labels=", ".join(label for label, _c, _l in self._entries))
        )
        self.setToolTip("<br>".join(html.escape(label) for label, _, _ in self._entries))
        self.setFixedHeight(self.heightForWidth(max(200, self.width())))
        self.update()

    def entries(self) -> list[tuple[str, QColor, bool]]:
        return list(self._entries)

    def _rows(self, width: float) -> list[list[tuple[str, QColor, bool, float]]]:
        metrics = QFontMetricsF(self.font())
        rows: list[list[tuple[str, QColor, bool, float]]] = [[]]
        x = 0.0
        for label, colour, line in self._entries:
            item = min(width, 18 + metrics.horizontalAdvance(label) + 16)
            if rows[-1] and x + item > width:
                rows.append([])
                x = 0.0
            rows[-1].append((label, colour, line, item))
            x += item
        return rows

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return round(len(self._rows(width)) * (QFontMetricsF(self.font()).height() + 6))

    def sizeHint(self) -> QSize:
        return QSize(300, self.heightForWidth(max(200, self.width())))

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        height = self.heightForWidth(self.width())
        if height != self.height():
            QTimer.singleShot(0, lambda: self.setFixedHeight(self.heightForWidth(self.width())))

    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = tokens_of(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            metrics = QFontMetricsF(self.font())
            line_height = metrics.height() + 6
            for row_index, row in enumerate(self._rows(self.width())):
                x = 0.0
                y = row_index * line_height
                middle = y + line_height / 2
                for label, colour, line, width in row:
                    if line:
                        style = (
                            Qt.PenStyle.DashLine
                            if self._patterns.get(label) == "dashed"
                            else Qt.PenStyle.SolidLine
                        )
                        painter.setPen(QPen(colour, 2, style, Qt.PenCapStyle.RoundCap))
                        painter.drawLine(QPointF(x + 1, middle), QPointF(x + 13, middle))
                    else:
                        path = QPainterPath()
                        path.addRoundedRect(QRectF(x + 1, middle - 6, 13, 12), 2, 2)
                        fill_patterned(
                            painter,
                            path,
                            colour,
                            self._patterns.get(label, ""),
                            theme_of(self),
                        )
                    painter.setPen(QColor(tokens["text2"]))
                    painter.drawText(
                        QRectF(x + 18, y, width - 18, line_height),
                        int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                        metrics.elidedText(
                            label, Qt.TextElideMode.ElideRight, max(0.0, width - 18)
                        ),
                    )
                    x += width


# ---- the table view -----------------------------------------------------------------------------
_PICK_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 7
_NO_INDEX: Final = QModelIndex()


# How many rows a table's column widths are measured from (the first ones): a table of
# thousands of figures is never read whole in one turn of the GUI thread.
TABLE_SIZE_ROWS: Final = 64
TABLE_SHOWN_ROWS: Final = 16


_HEADINGS: Final = {
    name.text: name
    for name in (
        msg.GTIME_PERIOD,
        msg.GTIME_ALL_GENRES,
        msg.GTIME_RANK,
        msg.GTIME_GENRE,
        msg.GTIME_FAMILY,
        msg.GTIME_LEVEL,
        msg.GTIME_ARTIST,
        msg.GTIME_ALBUM,
        msg.GTIME_GENRES,
        msg.GTIME_SPOKES,
        msg.GTIME_OTHER_NONE,
        msg.GTIME_LIKENESS,
        msg.GTIME_NAME,
        msg.GTIME_WHAT,
        msg.GTIME_NAMES_HEADING,
        msg.GTIME_STYLE,
        msg.GTIME_TRACK_SHARE,
        msg.GTIME_PLAY_SHARE,
        msg.GTIME_MINUS,
        msg.GTIME_PLAYED_ONCE,
        msg.GTIME_RELEASE_HEADING,
        msg.GTIME_WEIGHTED_OWNED,
        msg.GTIME_WEIGHTED_PLAYED,
        msg.GTIME_PLAY_PERIOD,
        msg.GTIME_BPM,
        msg.GTIME_KEY,
        msg.GTIME_WHEEL_NUMBER,
        msg.GTIME_SLOW_BAND,
        msg.GTIME_MODERATE_BAND,
        msg.GTIME_FAST_BAND,
        msg.GTIME_VERY_FAST_BAND,
        msg.GTIME_BRIGHTNESS_HEADING,
        msg.GTIME_INTENSITY_HEADING,
        msg.GTIME_YEAR,
        msg.GTIME_TRACKS,
        msg.GTIME_ALBUMS,
        msg.GTIME_ARTISTS,
        msg.GTIME_PLAYS,
        msg.GTIME_FAMILIES,
        msg.GTIME_STYLES,
        msg.GTIME_ENERGY,
    )
}


def _heading(view: str, model: TableModel, index: int) -> str:
    """Translate schema columns only. Artist lanes, genre names and play sources are data."""
    headings = model.headings
    source = headings[index]
    if not viewing_draft():
        return source
    last = len(headings) - 1
    if view in {"stream", "decades", "lifecycle", "families"}:
        structural = index in (0, last)
    elif view == "band":
        structural = index in (0, 1, last)
    elif view == "played":
        # The year table follows Year and Plays with a column per genre. Other
        # tables have seven fixed columns followed by sources. The optional
        # period is a text cell, unlike those numeric counts and shares.
        fixed = 2 if headings[:2] == ("Year", "Plays") else 7
        structural = index < fixed or (
            index == last
            and source == msg.GTIME_PLAY_PERIOD.text
            and bool(model.rows)
            and isinstance(model.rows[0][index][1], str)
        )
    else:
        structural = view in {"every", "fingerprints", "names", "moodtempo", "keywheel"}
    label = _HEADINGS.get(source) if structural else None
    return label() if label else source


class GenreTableModel(QAbstractTableModel):
    """A chart's figures (``TableModel``) for a table view: the view asks only for the cells it
    shows, so publishing thousands of figures costs one reset, not an item per cell. It sorts
    its own rows (a header click), by each cell's sort key."""

    def __init__(self, parent: QObject | None = None, *, view: str = "") -> None:
        super().__init__(parent)
        self._view = view
        self._model = TableModel((), (), ())
        self._order: list[int] = []
        self._icons: dict[str, QIcon] = {}
        self._cells_of: dict[tuple[str, ...], list[tuple[int, int]]] | None = None
        # How many cells the view has read (the tests count them).
        self.reads = 0

    def publish(self, model: TableModel, icons: dict[str, QIcon]) -> None:
        self.beginResetModel()
        self._model = model
        self._icons = icons
        self._order = list(range(len(model.rows)))
        self._cells_of = None
        self.endResetModel()

    def update_likeness(self, model: TableModel) -> None:
        """Keep the current index, selection anchor and user sort during an artist selection."""
        shown = self._model
        if not shown.rows or shown.headings != model.headings or "Likeness" not in shown.headings:
            return
        column = shown.headings.index("Likeness")
        values = {
            pick.key: row[column]
            for row, picks in zip(model.rows, model.picks, strict=True)
            if (pick := picks[0]) is not None
        }
        rows = tuple(
            (*row[:column], values.get(picks[0].key, row[column]), *row[column + 1 :])
            if picks[0]
            else row
            for row, picks in zip(shown.rows, shown.picks, strict=True)
        )
        self._model = replace(shown, rows=rows)
        self.dataChanged.emit(self.index(0, column), self.index(len(rows) - 1, column))

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = _NO_INDEX) -> int:
        return 0 if parent.isValid() else len(self._order)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = _NO_INDEX) -> int:
        return 0 if parent.isValid() else len(self._model.headings)

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = 0) -> Any:
        if not index.isValid():
            return None
        self.reads += 1
        row, column = self._order[index.row()], index.column()
        text, key = self._model.rows[row][column]
        if role == Qt.ItemDataRole.DisplayRole:
            return text
        if role == Qt.ItemDataRole.TextAlignmentRole and column and isinstance(key, float):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.DecorationRole and column == 0:
            return self._icons.get(text)
        pick = self._model.picks[row][column]
        if role == Qt.ItemDataRole.ToolTipRole and pick is not None:
            return msg.GTIME_CELL_TIP(label=pick.display_label or pick.label, count=pick.tracks)
        if role == _PICK_ROLE:
            return pick
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = 0) -> Any:
        if orientation != Qt.Orientation.Horizontal or not 0 <= section < len(self._model.headings):
            return None
        heading = self._model.headings[section]
        if role == Qt.ItemDataRole.DisplayRole:
            return _heading(self._view, self._model, section)
        if role == Qt.ItemDataRole.DecorationRole:
            return self._icons.get(heading)
        return None

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        if not 0 <= column < len(self._model.headings):
            return
        rows = self._model.rows

        def key(row: int) -> tuple[int, float, str]:
            value = rows[row][column][1]
            if isinstance(value, int | float):
                return (0, float(value), "")
            return (1, 0.0, str(value).casefold())

        self.layoutAboutToBeChanged.emit()
        self._order.sort(key=key, reverse=order == Qt.SortOrder.DescendingOrder)
        self.layoutChanged.emit()

    def pick_at(self, row: int, column: int) -> Pick | None:
        if not (0 <= row < len(self._order) and 0 <= column < len(self._model.headings)):
            return None
        return self._model.picks[self._order[row]][column]

    def text_at(self, row: int, column: int) -> str:
        return self._model.rows[self._order[row]][column][0]

    def cells_of(self, keys: frozenset[tuple[str, ...]]) -> list[tuple[int, int]]:
        """The (shown row, column) of every cell whose pick is one of ``keys``."""

        if not keys:
            return []
        if self._cells_of is None:
            found: dict[tuple[str, ...], list[tuple[int, int]]] = {}
            for row, picks in enumerate(self._model.picks):
                for column, pick in enumerate(picks):
                    if pick is not None:
                        found.setdefault(pick.key, []).append((row, column))
            self._cells_of = found
        shown = {source: position for position, source in enumerate(self._order)}
        return [(shown[row], column) for key in keys for row, column in self._cells_of.get(key, ())]


class GenreTable(QTableView):
    """A chart's figures as a table (every header sorts, every column resizes). Selecting cells
    selects their marks; Enter or a double-click opens the current cell's tracks. A model and
    view: only the cells on screen are read (review finding 7)."""

    picks_selected = Signal(object)  # list[Pick]
    pick_opened = Signal(object)  # Pick

    def __init__(self, parent: QWidget | None = None, *, list_id: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("genresTimeTable")
        self._list_id = list_id
        self._list_layout: PersistentTableBehavior | None = None
        self._layout_headers: tuple[str, ...] = ()
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.verticalHeader().setVisible(False)
        header = self.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setStretchLastSection(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setResizeContentsPrecision(TABLE_SIZE_ROWS)
        self._data = GenreTableModel(self, view=list_id.removeprefix("genre-time-"))
        self.setModel(self._data)
        self._quiet = False
        self._selected: frozenset[tuple[str, ...]] = frozenset()
        self.selectionModel().selectionChanged.connect(lambda *_args: self._selection_changed())
        self._data.layoutChanged.connect(lambda *_args: self.show_selected(self._selected))
        self.doubleClicked.connect(lambda index: self._open(index.row(), index.column()))

    # -- what the section and the tests ask -----------------------------------------------------
    def rowCount(self) -> int:
        return self._data.rowCount()

    def columnCount(self) -> int:
        return self._data.columnCount()

    def heading(self, column: int) -> str:
        return str(self._data.headerData(column, Qt.Orientation.Horizontal) or "")

    def update_likeness(self, model: TableModel) -> None:
        self._data.update_likeness(model)

    def cell_text(self, row: int, column: int) -> str:
        return self._data.text_at(row, column)

    def data_reads(self) -> int:
        return self._data.reads

    def selected_picks(self) -> list[Pick]:
        picks: list[Pick] = []
        for index in self.selectionModel().selectedIndexes():
            pick = self._data.pick_at(index.row(), index.column())
            if pick is not None and pick not in picks:
                picks.append(pick)
        return picks

    def select_cells(self, cells: Sequence[tuple[int, int]]) -> None:
        """Select ``cells`` (shown row, column), as Ctrl+clicks would."""

        selection = self.selectionModel()
        chosen = QItemSelection()
        for row, column in cells:
            index = self._data.index(row, column)
            chosen.select(index, index)
        selection.select(chosen, QItemSelectionModel.SelectionFlag.ClearAndSelect)

    def set_model(
        self,
        model: TableModel,
        selected: frozenset[tuple[str, ...]] = frozenset(),
        swatches: dict[str, tuple[QColor, str]] | None = None,
    ) -> None:
        """Show ``model``; a heading or first-column name in ``swatches`` (words: colour and
        pattern) wears its swatch, as in the chart and its legend."""

        icons = {
            name: swatch_icon(colour, pattern, theme_of(self))
            for name, (colour, pattern) in (swatches or {}).items()
        }
        self._quiet = True
        try:
            if self._list_layout is not None and self._layout_headers != model.headings:
                self._list_layout.release()
                self._list_layout = None
            self._layout_headers = model.headings
            self.setSortingEnabled(False)
            self._data.publish(model, icons)
            header = self.horizontalHeader()
            if self._list_layout is None:
                for logical in range(header.count()):
                    header.moveSection(header.visualIndex(logical), logical)
                header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
            self.setSortingEnabled(True)
            # Size from the first rows only (TABLE_SIZE_ROWS).
            fit_table_contents(self)
            if self._list_layout is None and self._list_id and model.headings:
                # Layout keys predate the draft catalogs. Preserve their source labels
                # and the table helper's disambiguation of repeated names.
                with using_catalog(load_catalog("en")):
                    column_ids = table_column_ids(self._data)
                self._list_layout = remember_table_layout(
                    self,
                    getattr(self.window(), "_session_factory", None),
                    self._list_id,
                    column_ids=column_ids,
                )
            rows = min(len(model.rows), TABLE_SHOWN_ROWS)
            height = self.horizontalHeader().sizeHint().height() + 6
            height += rows * self.verticalHeader().defaultSectionSize() if rows else 24
            self.setFixedHeight(height)
        finally:
            self._quiet = False
        self.show_selected(selected)

    def show_selected(self, selected: frozenset[tuple[str, ...]]) -> None:
        self._selected = selected
        selection = self.selectionModel()
        chosen = QItemSelection()
        for row, column in self._data.cells_of(selected):
            index = self._data.index(row, column)
            chosen.select(index, index)
        self._quiet = True
        try:
            selection.select(chosen, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        finally:
            self._quiet = False

    def _selection_changed(self) -> None:
        if self._quiet:
            return
        picks = self.selected_picks()
        # One selected cell is the table's cursor, not a selection (its Enter opens it).
        self.picks_selected.emit(picks if len(picks) > 1 else [])

    def _open(self, row: int, column: int) -> None:
        pick = self._data.pick_at(row, column)
        if isinstance(pick, Pick):
            self.pick_opened.emit(pick)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        current = self.currentIndex()
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and current.isValid():
            self._open(current.row(), current.column())
            event.accept()
            return
        super().keyPressEvent(event)


# ---- one view ----------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class GenreViewSpec:
    """A view of the explorer: its id, its chart name, its words, its group (``GROUPS``), which
    shared choices it follows, its own switch (``modes``: value and words, the first the
    default) and how to build its widget (``build(section)``: a :class:`GenreChart`, or a widget
    with ``chart``).

    A view from another part (the relationship views) may be any widget: ``load(widget,
    filters)`` is called when it is shown and when the filters change (with ``load_years``:
    ``load(widget, filters, basis=..., years=...)``, the Year choice and the year range too), and
    a widget with ``selection_changed(selection | None)`` and ``activated(selection)`` signals
    joins the shared selection (a selection with ``key``, ``label``, ``count``, ``marks`` and
    ``level``).

    0.8.64: ``uses_years`` says whether the year range zooms the view; ``why_not`` gives, per
    shared choice the view does not follow (``measure``, ``basis``, ``level``, ``years``,
    ``played``), the sentence its disabled control shows; ``fills`` lets the view take the
    panel's whole height (a view that draws to its own size, such as the relationship views).
    ``across`` is a second switch before the view's own: what runs across the chart.
    ``uses_played`` (0.8.64): the view can place plays at the year they were played (the Year
    choice's Played in); a view that can't counts by the earlier Year choice, every year, while
    Played in is chosen, and says why."""

    view: str
    title: str
    description: str
    build: Callable[[GenresTimeSection], QWidget]
    group: str = "time"
    uses_level: bool = True
    uses_basis: bool = True
    uses_measure: bool = True
    modes: tuple[tuple[str, str], ...] = ()
    load: Callable[..., None] | None = None
    uses_years: bool = True
    why_not: tuple[tuple[str, str], ...] = ()
    fills: bool = False
    load_years: bool = False
    uses_played: bool = False
    across: tuple[tuple[str, str], ...] = ()
    export_title: str = ""

    def reason(self, choice: str) -> str:
        """Why this view does not follow ``choice`` (a sentence for its disabled control)."""

        found = dict(self.why_not).get(choice)
        if found:
            return found
        label = _CHOICE_NAMES.get(choice)
        return msg.GTIME_UNAFFECTED(view=self.title, choice=label() if label else choice)

    def follows(self, choice: str) -> bool:
        return {
            "measure": self.uses_measure,
            "basis": self.uses_basis,
            "level": self.uses_level,
            "years": self.uses_years,
            "played": self.uses_played,
        }.get(choice, True)


class ViewCard(QWidget):
    """A view's body: the chart (or its table), a note on the figure and the legend."""

    def __init__(self, spec: GenreViewSpec, body: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genresTimeCardBody")
        self.setProperty("view", spec.view)
        self.setAccessibleName(spec.title)
        self.spec = spec
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.body = QWidget()
        self.body.setObjectName("genresTimeCardBody")
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        body_layout.addWidget(body)
        self.content = body
        self._table: GenreTable | None = None
        layout.addWidget(self.body, 1)
        self.figure_note = QLabel("")
        self.figure_note.setObjectName("genresTimeCardNote")
        self.figure_note.setWordWrap(True)
        self.figure_note.hide()
        layout.insertWidget(0 if spec.view in {"played", "moodtempo"} else 1, self.figure_note)
        self.legend = GenreLegend()
        self.legend.hide()
        layout.addWidget(self.legend)
        self._veil: LoadingVeil | None = None
        self._reading: QLabel | None = None
        self._focus: QWidget | None = None

    def set_figure_note(self, note: str) -> None:
        self.figure_note.setText(note)
        self.figure_note.setVisible(bool(note))

    @property
    def table(self) -> GenreTable:
        if self._table is None:
            table = GenreTable(list_id=f"genre-time-{self.spec.view}")
            table.hide()
            layout = self.body.layout()
            if layout is not None:
                layout.addWidget(table)
            self._table = table
        return self._table

    def _own_table(self) -> Any:
        """A body with a table of its own (the relationship views): Table shows that one."""

        content = self.content
        return content if callable(getattr(content, "show_own_table", None)) else None

    def showing_table(self) -> bool:
        own = self._own_table()
        if own is not None:
            return bool(own.showing_own_table())
        return self._table is not None and not self._table.isHidden()

    def show_table(self, shown: bool) -> None:
        own = self._own_table()
        if own is not None:
            own.show_own_table(shown)
            return
        if isinstance(self.content, (OwnedPlayedView, FingerprintsView, MoodTempoView)):
            self.content.show_table(shown)
        else:
            self.content.setVisible(not shown)
        if shown or self._table is not None:
            self.table.setVisible(shown)

    def set_loading(self, loading: bool) -> None:
        """Veil the figure while it is read again. 0.8.64 (review T1016c): its chart and table
        are disabled meanwhile, as the relationship panel's are, so a click or Enter can't
        open a mark of the figure being replaced (the veil lets the mouse through); the focus
        comes back when the new figure shows.

        0.8.64 (review T1016d): while the figure is disabled its focus waits on the card itself
        (out of the Tab order), and comes back only if it is still there: a user who moved on
        meanwhile keeps their place."""

        if loading and self._veil is None:
            self._veil = LoadingVeil(self.body, "surface")
            if self.spec.view == "stream":
                # The initial blank chart has no result yet. Its empty-state text
                # would incorrectly suggest that the library has no genres.
                label = self._reading = QLabel(msg.GTIME_READING(), self._veil)
                label.setObjectName("genresTimeReading")
                label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                layout = QVBoxLayout(self._veil)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.addWidget(label)
        if self._reading is not None:
            show_part(
                self._reading,
                loading and isinstance(self.content, StreamChart) and not self.content.has_figure(),
            )
        if self._veil is not None:
            self._veil.cover(loading)
        if self._own_table() is not None:
            return  # a relationship view guards its own controls while it loads
        if loading:
            self._disable()
        elif not self.body.isEnabled():
            self.body.setEnabled(True)
            focus, self._focus = self._focus, None
            if (
                focus is not None
                and QApplication.focusWidget() is self
                and focus.isVisible()
                and focus.isEnabled()
            ):
                focus.setFocus(Qt.FocusReason.OtherFocusReason)

    def set_unavailable(self) -> None:
        """0.8.64 (review T1016d): the figure could not be read again: no veil (the failure and
        Try again show above), but the figure drawn for other choices stays disabled, so it
        can't open its marks against the controls shown now."""

        if self._veil is not None:
            self._veil.cover(False)
        if self._own_table() is None:
            self._disable()

    def _disable(self) -> None:
        if not self.body.isEnabled():
            return
        focused = QApplication.focusWidget()
        self._focus = focused if focused is not None and self.body.isAncestorOf(focused) else None
        if self._focus is not None:
            # The card holds the focus while the figure is disabled (Qt would pass it on to
            # the next control in the Tab order).
            self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.body.setEnabled(False)


def chart_of(widget: QWidget) -> GenreChart | None:
    if isinstance(widget, GenreChart):
        return widget
    found = getattr(widget, "chart", None)
    return found if isinstance(found, GenreChart) else None


def charts_of(widget: QWidget) -> tuple[GenreChart, ...]:
    """Every chart a view draws now, its main one (``chart_of``) first."""

    several = getattr(widget, "charts", None)
    if several is not None:
        return tuple(several)
    chart = chart_of(widget)
    return () if chart is None else (chart,)


class LifecycleView(QWidget):
    """The lifecycle lines and their picker: families or subgenres to draw, searchable."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.chart = LifecycleChart()
        layout.addWidget(self.chart, 1, Qt.AlignmentFlag.AlignTop)
        side = QVBoxLayout()
        side.setSpacing(6)
        self.search = QLineEdit()
        self.search.setObjectName("genresLifecycleSearch")
        self.search.setPlaceholderText(msg.GTIME_SEARCH())
        self.search.setAccessibleName(msg.GTIME_DRAW())
        enable_search_clear(self.search)
        self.search.textChanged.connect(self._filter)
        side.addWidget(self.search)
        self.picker = QListWidget()
        self.picker.setObjectName("genresLifecyclePicker")
        self.picker.setAccessibleName(msg.GTIME_PICKER())
        self.picker.setFixedWidth(round(210 * max(0.8, self.fontMetrics().height() / 16)))
        self.picker.itemChanged.connect(self._picked)
        side.addWidget(self.picker, 1)
        self.largest = QPushButton(msg.GTIME_LARGEST())
        self.largest.setObjectName("genresLifecycleLargest")
        self.largest.setProperty("kind", "quiet")
        self.largest.clicked.connect(self._largest)
        side.addWidget(self.largest)
        layout.addLayout(side)
        self._filling = False

    def set_figure(self, figure: LifecycleFigure | None) -> None:
        chosen = self.chart.chosen()
        self.chart.set_figure(figure, chosen)
        # The picker's rows in the next turn: the chart shows first.
        QTimer.singleShot(0, self._fill)

    def _fill(self) -> None:
        figure = self.chart.figure
        self._filling = True
        try:
            self.picker.clear()
            if figure is None:
                return
            chosen = set(self.chart.chosen())
            ranked = sorted(figure.timeline.series, key=lambda item: item.total, reverse=True)
            for item in ranked:
                entry = QListWidgetItem(f"{item.label}  ({display_number(item.total_tracks)})")
                entry.setData(
                    Qt.ItemDataRole.UserRole + 1,
                    f"{item.label}  ({item.total_tracks:,})",
                )
                entry.setData(Qt.ItemDataRole.UserRole, item.key)
                entry.setFlags(entry.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                entry.setCheckState(
                    Qt.CheckState.Checked if item.key in chosen else Qt.CheckState.Unchecked
                )
                self.picker.addItem(entry)
            self._filter(self.search.text())
        finally:
            self._filling = False

    def _picked(self, _item: QListWidgetItem) -> None:
        if self._filling:
            return
        keys = [
            str(self.picker.item(row).data(Qt.ItemDataRole.UserRole))
            for row in range(self.picker.count())
            if self.picker.item(row).checkState() == Qt.CheckState.Checked
        ]
        self.chart.set_chosen(keys)
        self.chart.updateGeometry()
        self.chosen_changed()

    def chosen_changed(self) -> None:
        legend = self._legend
        if legend is not None:
            legend.set_entries(self.chart.legend_entries())

    _legend: GenreLegend | None = None

    def set_legend(self, legend: GenreLegend) -> None:
        self._legend = legend

    def choose(self, keys: Sequence[str]) -> None:
        self._filling = True
        try:
            wanted = set(keys)
            for row in range(self.picker.count()):
                item = self.picker.item(row)
                item.setCheckState(
                    Qt.CheckState.Checked
                    if item.data(Qt.ItemDataRole.UserRole) in wanted
                    else Qt.CheckState.Unchecked
                )
        finally:
            self._filling = False
        self.chart.set_chosen(list(keys))
        self.chosen_changed()

    def _largest(self) -> None:
        figure = self.chart.figure
        if figure is not None:
            self.choose(figure.default_keys)

    def _filter(self, text: str) -> None:
        needle = text.casefold().strip()
        for row in range(self.picker.count()):
            item = self.picker.item(row)
            item.setHidden(
                bool(needle)
                and needle not in str(item.data(Qt.ItemDataRole.UserRole + 1)).casefold()
            )


class SwarmView(QWidget):
    """The every-genre swarm (it asks for a new packing when its width changes)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.chart = GenreSwarm()
        layout.addWidget(self.chart)


class ViewStack(QWidget):
    """The views, one shown at a time; only the shown one takes height (a ``QStackedWidget`` is
    as tall as its tallest page, which stretched a short view's card)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genresTimeViews")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._pages: list[QWidget] = []
        self._current: QWidget | None = None

    def addWidget(self, page: QWidget) -> None:
        page.setParent(self)
        page.setVisible(self._current is None)
        if self._current is None:
            self._current = page
        self._pages.append(page)
        self._layout.addWidget(page)

    def replace(self, index: int, page: QWidget) -> None:
        old = self._pages[index]
        page.setParent(self)
        page.setVisible(old is self._current)
        self._layout.replaceWidget(old, page)
        self._pages[index] = page
        if old is self._current:
            self._current = page
        old.hide()
        old.deleteLater()

    def count(self) -> int:
        return len(self._pages)

    def widget(self, index: int) -> QWidget | None:
        return self._pages[index] if 0 <= index < len(self._pages) else None

    def currentWidget(self) -> QWidget | None:
        return self._current

    def setCurrentWidget(self, page: QWidget) -> None:
        if page is self._current:
            page.show()
            return
        for other in self._pages:
            if other is not page:
                other.hide()
        page.show()
        self._current = page


# ---- the controls and the selection panel --------------------------------------------------------
class SelectionPanel(QFrame):
    """What is selected, how many tracks, the largest styles, Clear and Show N tracks."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genresTimeSelectionPanel")
        self.setAccessibleName(msg.GTIME_SELECTION())
        self.setFixedWidth(SELECTION_PANEL_WIDTH)
        self._styles: list[tuple[str, int, QColor]] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(5)
        title = QLabel(msg.GTIME_SELECTION())
        title.setObjectName("genresTimeCardTitle")
        layout.addWidget(title)
        self.summary = QLabel("")
        self.summary.setObjectName("genresSelectionSummary")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.detail = QLabel("")
        self.detail.setObjectName("genresTimeCardNote")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.styles_caption = QLabel(msg.GTIME_TOP_STYLES())
        self.styles_caption.setObjectName("genresTimeControlLabel")
        self.styles_caption.hide()
        layout.addWidget(self.styles_caption)
        self.styles = StyleBars()
        self.styles.hide()
        layout.addWidget(self.styles)
        self.hint = QLabel(msg.GTIME_HINT(modifier=SELECT_MODIFIER))
        self.hint.setObjectName("genresTimeHint")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        layout.addStretch(1)
        buttons = QHBoxLayout() if not viewing_draft() else QVBoxLayout()
        buttons.setSpacing(8)
        self.clear_button = QPushButton(msg.GTIME_CLEAR())
        self.clear_button.setObjectName("genresTimeClearButton")
        self.clear_button.setProperty("kind", "quiet")
        self.clear_button.setEnabled(False)
        buttons.addWidget(self.clear_button)
        buttons.addStretch(1)
        self.show_button = QPushButton(msg.GTIME_SHOW_TRACKS())
        self.show_button.setObjectName("genresTimeShowButton")
        self.show_button.setProperty("kind", "primary")
        self.show_button.setEnabled(False)
        self.show_button.setToolTip(msg.GTIME_OPEN())
        buttons.addWidget(self.show_button)
        layout.addLayout(buttons)

    def show_styles(self, rows: Sequence[tuple[str, int, QColor]]) -> None:
        self._styles = list(rows)
        self._fit_styles()
        self.styles_caption.setVisible(bool(rows))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit_styles()

    def _fit_styles(self) -> None:
        # Leave room for the actions below the list, including stacked translated buttons.
        limit = 3 if self.height() < 360 else TOP_STYLES
        rows = self._styles[:limit]
        if self.styles.rows() != rows:
            self.styles.set_rows(rows)


# ---- the section --------------------------------------------------------------------------------
@dataclass(slots=True)
class ViewTimes:
    """One view's last figure: seconds read and laid out on the worker, applied and first painted
    on the GUI thread, and the worst GUI step seen."""

    read: float = 0.0
    applied: float = 0.0
    painted: float = 0.0
    relayout: float = 0.0
    worst_step: float = 0.0
    steps: list[float] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _Read:
    view: str
    state: tuple[object, ...]
    figure: object
    seconds: float
    # The library's generation it was read in (a read from before a write is dropped).
    generation: int = 0


@dataclass(frozen=True, slots=True)
class _Artists:
    # The suggestions (``text`` empty) or one search's answer, the filter row and year range it
    # was read for and the generation it began under (an answer for older ones, or read before
    # a library write, is dropped).
    text: str
    artists: tuple[ArtistChoice, ...]
    scope: tuple[object, ...] = ()
    generation: int = 0


@dataclass(frozen=True, slots=True)
class BandFigures:
    """The band view's figures, one per artist shown (None: no artist in that place)."""

    figures: tuple[BandFigure | None, ...]


@dataclass(frozen=True, slots=True)
class SelectionPlan:
    """How the selection opens (``kind``: none, counting, marks, tracks, drills, too_many or
    apart), its drill-down (None: it cannot open yet, or at all) and its tracks."""

    kind: str
    drill: Drill | None
    tracks: int
    label: str = ""


@dataclass(frozen=True, slots=True)
class _Counted:
    keys: frozenset[tuple[object, ...]]
    wanted_count: bool
    found: tuple[Drill, int] | None
    styles: tuple[tuple[str, int, str], ...]
    # 0.8.64: the generation the count began under, and whether it counted plays.
    generation: int = 0
    plays: bool = False
    # 0.8.64 (review T1016g): why it couldn't be counted ("": it was).
    problem: str = ""


BASIS_TIP: Final = msg.GTIME_BASIS_TIP.text
PLAYED_TIP: Final = msg.GTIME_PLAYED_TIP.text
PLAYED_VIEW_ALIASES: Final = frozenset({"years", "played_by_year", "played-by-year"})
PLAYED_MEASURE: Final = msg.GTIME_PLAYED_MEASURE.text
PLAYED_CHECKING: Final = msg.GTIME_CHECKING.text
PLAYED_NO_SOURCE: Final = msg.GTIME_UNDATED.text
PLAYED_UNREADABLE: Final = msg.GTIME_UNKNOWN.text
# 0.8.64 (review T1016g): Plex's plays behind a mark couldn't be read (never an empty list or
# count).
PLAYS_UNREAD: Final = "Plex's plays could not be read just now"


def _counts_plays(state: object) -> bool:
    """Whether a view's state counts plays (Played in, or Count is Plays)."""

    parts = state if isinstance(state, tuple) else (state,)
    return any(
        isinstance(part, TimelineQuery) and (part.basis == "played" or part.measure == "plays")
        for part in parts
    )


def figure_note(figure: object) -> str:
    """A figure's own note (tracks of an unknown year, a measure with no data yet)."""

    timeline = getattr(figure, "timeline", None)
    if isinstance(timeline, GenreTimeline):
        return timeline.display_note
    if isinstance(figure, MoodMapFigure):
        return map_note(figure)
    if isinstance(figure, FactGridFigure):
        return figure.note
    if isinstance(figure, (OwnedPlayedFigure, PlayedByYearFigure)):
        # 0.8.64: whose plays count, each program's plays and the plays without a date.
        return figure.note
    every = getattr(figure, "every", None)
    return str(getattr(every, "note", "") or "")


def figure_unreadable(figure: object) -> bool:
    """0.8.64 (review T1016g): whether a figure's plays (or their dates) could not be read: it
    draws nothing but its note, is never kept, and is read again at every later check of the
    plays until it can be."""

    if bool(getattr(figure, "unreadable", False)):
        return True
    timeline = getattr(figure, "timeline", None)
    return isinstance(timeline, GenreTimeline) and timeline.unreadable


def figure_failed(figure: object) -> tuple[str, ...] | None:
    """0.8.64 (review T1016h): the programs whose plays a figure couldn't read (empty when
    not known), or None when it read them (or counts none)."""

    for part in (figure, getattr(figure, "timeline", None)):
        if part is not None and bool(getattr(part, "unreadable", False)):
            return tuple(getattr(part, "unreadable_sources", ()) or ())
    return None


def default_views() -> list[GenreViewSpec]:
    return [
        GenreViewSpec(
            "stream",
            msg.GTIME_STREAMS(),
            msg.GTIME_STREAMS_NOTE(),
            lambda section: StreamChart("wiggle"),
            modes=(("counts", msg.GTIME_COUNTS()), ("share", msg.GTIME_SHARE())),
            uses_played=True,
            export_title=msg.GTIME_STREAMS.text,
        ),
        GenreViewSpec(
            "decades",
            msg.GTIME_GRID(),
            msg.GTIME_GRID_NOTE(),
            lambda section: DecadeGrid(),
            modes=(("same", msg.GTIME_SAME()), ("row", msg.GTIME_ROW())),
            uses_played=True,
            export_title=msg.GTIME_GRID.text,
        ),
        GenreViewSpec(
            "lifecycle",
            msg.GTIME_LINES(),
            msg.GTIME_LINES_NOTE(),
            lambda section: LifecycleView(),
            uses_played=True,
            export_title=msg.GTIME_LINES.text,
        ),
        GenreViewSpec(
            "families",
            msg.GTIME_FAMILIES(),
            msg.GTIME_FAMILIES_NOTE(),
            lambda section: FamilyMultiples(),
            uses_level=False,
            uses_played=True,
            why_not=(
                (
                    "level",
                    msg.GTIME_FAMILIES_LEVEL(),
                ),
            ),
            export_title=msg.GTIME_FAMILIES.text,
        ),
        GenreViewSpec(
            "every",
            msg.GTIME_EVERY(),
            msg.GTIME_EVERY_NOTE(),
            lambda section: SwarmView(),
            uses_level=False,
            uses_basis=False,
            uses_measure=False,
            why_not=(
                (
                    "measure",
                    msg.GTIME_EVERY_COUNT(),
                ),
                (
                    "level",
                    msg.GTIME_EVERY_LEVEL(),
                ),
                (
                    "played",
                    msg.GTIME_EVERY_PLAYED(),
                ),
            ),
            export_title=msg.GTIME_EVERY.text,
        ),
        GenreViewSpec(
            "names",
            msg.GTIME_NAMES(),
            msg.GTIME_NAMES_NOTE(),
            lambda section: NamesBoard(),
            group="tree",
            uses_level=False,
            uses_basis=False,
            uses_measure=False,
            uses_years=False,
            why_not=(
                (
                    "measure",
                    msg.GTIME_NAMES_COUNT(),
                ),
                ("basis", msg.GTIME_NAMES_BASIS()),
                (
                    "level",
                    msg.GTIME_NAMES_LEVEL(),
                ),
                (
                    "years",
                    msg.GTIME_NAMES_YEARS(),
                ),
            ),
            export_title=msg.GTIME_NAMES.text,
        ),
        GenreViewSpec(
            "fingerprints",
            msg.GTIME_FINGERPRINTS(),
            msg.GTIME_FINGERPRINTS_NOTE(),
            lambda section: FingerprintsView(),
            group="artists",
            uses_level=False,
            uses_basis=False,
            uses_measure=False,
            why_not=(
                (
                    "measure",
                    msg.GTIME_FINGERPRINTS_COUNT(),
                ),
                (
                    "level",
                    msg.GTIME_FINGERPRINTS_LEVEL(),
                ),
                (
                    "played",
                    msg.GTIME_FINGERPRINTS_PLAYED(),
                ),
            ),
            export_title=msg.GTIME_FINGERPRINTS.text,
        ),
        GenreViewSpec(
            "moodtempo",
            msg.GTIME_MOOD(),
            msg.GTIME_MOOD_NOTE(),
            lambda section: section._new_mood_map(),
            group="mood",
            uses_level=False,
            uses_basis=False,
            uses_measure=False,
            modes=(
                ("brightness", msg.GTIME_BRIGHTNESS()),
                ("intensity", msg.GTIME_INTENSITY()),
                ("grid", msg.GTIME_GRID()),
            ),
            across=(("tempo", msg.GTIME_TEMPO()), ("energy", msg.GTIME_ENERGY())),
            why_not=(
                ("measure", msg.GTIME_MOOD_COUNT()),
                (
                    "level",
                    msg.GTIME_MOOD_LEVEL(),
                ),
                (
                    "played",
                    msg.GTIME_MOOD_PLAYED(),
                ),
            ),
            export_title=msg.GTIME_MOOD.text,
        ),
        GenreViewSpec(
            "keywheel",
            msg.GTIME_WHEEL(),
            msg.GTIME_WHEEL_NOTE(),
            lambda section: KeyWheelChart(),
            group="mood",
            modes=(
                ("names", msg.GTIME_WHEEL_NAMES()),
                ("numbers", msg.GTIME_WHEEL_NUMBERS()),
            ),
            uses_level=False,
            uses_basis=False,
            uses_measure=False,
            why_not=(
                ("measure", msg.GTIME_WHEEL_COUNT()),
                (
                    "level",
                    msg.GTIME_WHEEL_LEVEL(),
                ),
                (
                    "played",
                    msg.GTIME_WHEEL_PLAYED(),
                ),
            ),
            export_title=msg.GTIME_WHEEL.text,
        ),
        GenreViewSpec(
            "played",
            msg.GTIME_OWNED(),
            msg.GTIME_OWNED_NOTE(),
            played_view,
            group="played",
            uses_basis=False,
            uses_measure=False,
            uses_played=True,
            why_not=(
                (
                    "measure",
                    msg.GTIME_OWNED_COUNT(),
                ),
            ),
            export_title=msg.GTIME_OWNED.text,
        ),
        GenreViewSpec(
            "band",
            msg.GTIME_BAND(),
            msg.GTIME_BAND_NOTE(),
            lambda section: BandEvolutionView(section.covers),
            group="artists",
            uses_level=False,
            uses_measure=False,
            why_not=(
                ("measure", msg.GTIME_BAND_COUNT()),
                (
                    "level",
                    msg.GTIME_BAND_LEVEL(),
                ),
                (
                    "played",
                    msg.GTIME_BAND_PLAYED(),
                ),
            ),
            export_title=msg.GTIME_BAND.text,
        ),
    ]


def _decade_years(decade: int, chosen: tuple[int, int] | None) -> tuple[int, int] | None:
    """The years of ``decade`` inside ``chosen`` (all ten for every year; None: none)."""

    if chosen is None:
        return decade, decade + 9
    low, high = max(decade, chosen[0]), min(decade + 9, chosen[1])
    return (low, high) if low <= high else None


def played_view(section: GenresTimeSection) -> QWidget:
    """0.8.64: Owned and played with its own controls (whose plays, Read plays from Plex
    now, when they were read); a new read or another account reads the figure again."""

    view = OwnedPlayedView(
        getattr(section.source, "plays_control", None),
        background=section._background,
        # 0.8.64 (review T1016h): the section's one status poll, kept running while hidden
        # whenever a failure waits to be read again.
        poll=section._status_poll,
        keep_polling=section.keeps_polling,
        request_status=section.check_plays,
    )
    view.changed.connect(section.check_plays)
    view.period_box.set_value(section._play_period, quiet=True)
    view.set_release_mode(section._release_mode)
    view.period_changed.connect(section._period_changed)
    view.release_changed.connect(section._release_changed)
    view.table_changed.connect(section._refresh_table)
    view.strip.field_focused.connect(section._show_release_field)
    return view


def _played_account(section: GenresTimeSection) -> str | None:
    """Whose plays every plays figure of the explorer counts: Owned and played's choice (None
    until one is chosen there: the ``genres_over_time_plays_account`` setting's)."""

    card = section._cards.get("played")
    body = None if card is None else card.content
    return body.account() if isinstance(body, OwnedPlayedView) else None


def _shows_plays(pick: Pick) -> bool:
    # The list of owned tracks stays the same, but its selected detail includes a play count.
    return _needs_plays(pick) or pick.kind == "owned" or pick.kind in RELEASE_KINDS


def _needs_plays(pick: Pick) -> bool:
    """Whether a pick's tracks are counted from the plays (a mark by the year played, or one
    of By year played's bars)."""

    return any(bool(getattr(mark, "needs_plays", False)) for mark in pick.marks)


@dataclass(frozen=True, slots=True)
class _PlaysState:
    """Why Played in can't count now ("" when it can), which copies of the plays the
    figures read (None: not known) and for whose plays. 0.8.64 (review T1016f):
    ``unreadable``, Plex's plays cache couldn't be read just now (``PlexPlaysUnreadable``)."""

    problem: str
    copies: tuple[object, ...] | None
    account: str | None
    unreadable: bool = False
    status: Mapping[str, Any] | None = None
    published: tuple[object, ...] | None = None  # as the status names it (None: not asked)


@dataclass(frozen=True, slots=True)
class _Opened:
    """A pick opened by its marks: the data layer's drill-down (None: no marks after all, so
    ``fallback``, the pick's own), the opening's sequence and the generation it began under."""

    found: tuple[Drill, int] | None
    fallback: Drill | None
    sequence: int
    generation: int
    # 0.8.64 (review T1016g): why its tracks couldn't be counted ("": they were), whether it
    # was the plays that couldn't be read, and the view and pick it was opened from (its
    # failure stays with that view, and Try again opens that pick again).
    error: str = ""
    plays: bool = False
    view: str = ""
    pick: Pick | None = None
    # 0.8.64 (review T1016h): False for the poll's check whether a failed opening can be
    # opened now (it never opens Library itself).
    navigate: bool = True


@dataclass(frozen=True, slots=True)
class _Music:
    """A search's answers, with the filters and years they were found for."""

    text: str
    found: MusicChoices
    scope: tuple[object, ...]
    generation: int


@dataclass(frozen=True, slots=True)
class _Failure:
    """0.8.64 (review T1016g): what the error banner reports. ``read`` is what failed (a
    view's figure, the band view's "artists" or "search", "open" a Library opening) and
    ``view`` the view it belongs to (its banner shows only there). ``retry`` is what Try again
    does (None: read the view again, as Refresh does). A failure kept while another view is
    shown is dropped once one of ``inputs`` changed after ``generation`` (it no longer stands
    for what that view shows). ``plays``: it was the plays that couldn't be read. Review
    T1016h: ``recheck`` is what the status poll does meanwhile (an opening: whether it can be
    opened now, without opening Library)."""

    message: str
    read: str
    view: str
    retry: Callable[[], None] | None = None
    generation: int = 0
    inputs: tuple[str, ...] = ()
    plays: bool = False
    recheck: Callable[[], None] | None = None


# 0.8.64: every Library opening of the explorer takes the next number (across sections, so a
# section made later never reuses one): Library ignores an opening older than the last.
_OPENINGS: Final = itertools.count(1)
# How many fingerprints stay pinned (the latest ones).
MAX_PINNED: Final = 12
# What is drawn depends on (the section's generation records when each last changed).
_INPUTS: Final = (
    "library",
    "plays",
    "year",
    "range",
    "view",
    "mode",
    "filters",
    "controls",
)


def _shown_by(read: str) -> str:
    """The view a read on the section's worker draws for (the band view reads its artists and
    a search of them apart from its figure)."""

    return "band" if read in {"artists", "search"} else read


def _mark_scope(mark: object) -> object:
    """What a mark stands for, apart from what a rebinding updates: its year range, whose
    plays (another account's mark of the same cell is the same cell) and, for a folded
    "Other", which keys the redrawn figure names (it is still that period's Other)."""

    if not isinstance(mark, GenreMark):
        return mark
    updated = {"year_from", "year_to", "account", "plays_since"}
    if mark.kind == "rest":
        updated.add("keys")
    return tuple(
        sorted(
            (name, repr(value)) for name, value in mark.document().items() if name not in updated
        )
    )


def _pick_identity(pick: Pick) -> tuple[object, ...]:
    """A pick's whole identity for rebinding: its key and each mark's kind and scope (a
    style and its family share a key, never a mark)."""

    return (pick.key, tuple(_mark_scope(mark) for mark in pick.marks))


def _style_tracks(item: GenreSeries, chosen: Sequence[int]) -> int:
    """A style's tracks in the selected periods (``chosen``): each once under Played in (the
    data layer counted them over those periods), else the periods' tracks added up (a track
    has one year then)."""

    if item.distinct_tracks is not None:
        return int(item.distinct_tracks)
    return int(sum(item.tracks[j] for j in chosen))


def _built(work: Callable[[], object]) -> object:
    """``work()`` on a worker thread: no full garbage collection of the whole window's heap
    while it builds (the figure, its unpickling from the genre worker process and the layout);
    such a collection holds the interpreter lock and stops the window (the desktop's rule for
    large builds, ``gui_thread_priority.long_lived_build``)."""

    with long_lived_build():
        return work()


class GenresTimeSection(QWidget):
    """The Genre explorer (see the module)."""

    drill_requested = Signal(object)
    status_changed = Signal(str)

    def __init__(
        self,
        source: GenresTimeSource,
        *,
        background: Callable[[], bool] = lambda: True,
        covers: CoverProvider | None = None,
        save_path: Callable[[str, str], Path | None] | None = None,
        views: Sequence[GenreViewSpec] | None = None,
        basis: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """Open at the saved Year choice, including the former year-played choice."""

        super().__init__(parent)
        self.setObjectName("genresTimeSection")
        self.setAccessibleName(msg.ANALYTICS_EXPLORER_TAB())
        self.source = source
        self.covers = covers
        self._background = background
        self._save_path = save_path or self._ask_save_path
        self._filters = AnalyticsFilters()
        self._specs: dict[str, GenreViewSpec] = {}
        self._cards: dict[str, ViewCard] = {}
        self._modes: dict[str, str] = {}
        self._play_period = "all_time"
        self._release_mode = "played"
        self._fingerprint_sort = "tracks"
        # The cards pinned from the search, the latest first; whether the first of them is to be
        # selected once it is read; and the search's latest text.
        self._fingerprint_pins: tuple[FingerprintPin, ...] = ()
        self._select_pin = False
        self._music_wanted = ""
        self._music_asked = ""  # the text being searched for
        self._music_runner = TaskRunner(self)
        self._music_runner.succeeded.connect(self._music_found)
        self._music_runner.failed.connect(self._music_failed)
        self._group_views: dict[str, str] = {}
        self._visited_groups: set[str] = set()
        # Called when a write made every figure stale (another part's views forget theirs).
        self.stale_hooks: list[Callable[[], None]] = []
        self._current_view = ""
        self._cache: dict[tuple[str, tuple[object, ...]], object] = {}
        self._wanted: dict[str, tuple[tuple[object, ...], Callable[[], object]]] = {}
        # The read on the worker now (view, state, generation): asking for it again waits for
        # it while nothing it depends on changed since it began.
        self._in_flight: tuple[str, object, int] | None = None
        # 0.8.64 (review T1016d): the state and generation each card's figure was drawn for
        # (a figure drawn for other choices can't act on the controls shown now).
        self._drawn: dict[str, tuple[object, int]] = {}
        # 0.8.64 (review T1016e): what the error banner reports (None: hidden), so a later
        # answer of the same read ends it; and the band view's latest search, the only one
        # whose answer counts. Review T1016g: a failed search or opening is kept with its view
        # while another view is shown (it comes back, with its Try again, with that view).
        self._failure: _Failure | None = None
        self._kept: dict[str, _Failure] = {}
        self._search_wanted: tuple[object, ...] | None = None
        # 0.8.64 (review T1016h): the play reads that failed, by what read them ("check" the
        # plays' publication, "years" the strip's years played, "view:<view>" a figure), each
        # with the programs it couldn't read. While any failed, Owned & played's charts and
        # the Played in range are hidden behind one line naming them; each is read again at
        # every poll until it can be. Review T1016g: why the selection couldn't be counted.
        self._plays_failures: dict[str, tuple[str, ...]] = {}
        self._count_problem = ""
        # The latest opening by marks (its failure, if the worker itself fails, is this one's).
        self._opening: _Opened | None = None
        self._artists: tuple[ArtistChoice, ...] | None = None
        self._band_keys: list[str] = ["", ""]
        self._mood_box: MoodBox | None = None
        self._pending_mood_box: MoodBox | None = None
        # What runs across the mood map: the tempo, or the energy (Bright or dark only).
        self._mood_across: MoodAcross = "tempo"
        self._closed = False
        self.timings: dict[str, ViewTimes] = {}
        self._paint_started: dict[str, float] = {}
        self._wired_tables: set[int] = set()
        self.selection = GenreSelection(self)
        self.selection.changed.connect(self._selection_changed)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_read)
        self._runner.failed.connect(self._on_failed)
        # The selection's exact count and its largest styles, on their own worker (never behind
        # a figure's read).
        self._exact: tuple[frozenset[tuple[object, ...]], Drill, int] | None = None
        # 0.8.64: a range change (every marked cell kept) or a move of the plays (the cells
        # counted from them) left selected cells waiting for the shown figure's very same marks
        # when it is drawn (until then the selection is counting, never opened).
        # Why (range, library, plays); empty: nothing waits.
        self._rebind_why: set[str] = set()
        self._source_marks = True
        self._count_runner = TaskRunner(self)
        self._count_runner.succeeded.connect(lambda _phase, result: self._counted(result))
        self._count_runner.failed.connect(lambda _phase, message: self._count_failed(message))
        self._count_timer = QTimer(self)
        self._count_timer.setSingleShot(True)
        self._count_timer.setInterval(120)
        self._count_timer.timeout.connect(self._count_selection)
        # The families' fixed order of the last figure (the panel's colours).
        self._family_order: tuple[str, ...] = ()
        # 0.8.64: the year range (None: every year) by the Year choice, the ranges before it
        # (Esc and a double-click on a chart go back one step), the tracks per year read for
        # each filter row and Year choice, and which reasons a click has shown in this view.
        self._range: tuple[int, int] | None = None
        self._range_history: list[tuple[int, int] | None] = []
        self._year_counts: dict[tuple[object, ...], YearCounts | None] = {}
        self._years_runner = TaskRunner(self)
        self._years_runner.succeeded.connect(lambda _phase, result: self._years_done(result))
        self._years_runner.failed.connect(lambda _phase, _message: self._years_done(None))
        self._years_in_flight: tuple[tuple[object, ...], int] | None = None
        self._years_again = False
        # 0.8.64: one generation for what is drawn. Every input that changes it (a write to the
        # library, the plays' published read or account, the Year choice, the range, the view,
        # the filter row, the other controls) steps it and records which input changed when.
        # Every worker result (figure, strip, count, opening) carries the generation it began
        # under and is dropped when an input it depends on changed since (never kept, even
        # while the tab is hidden).
        self._generation = 0
        self._changed_at: dict[str, int] = {}
        # The view the generation last stepped for (review T1016c: showing the same view again
        # changes nothing drawn, so it never drops a result begun for it).
        self._generation_view: str | None = None
        self._open_sequence = 0
        self._reasons_shown: set[tuple[str, str]] = set()
        self._artists_key: tuple[object, ...] | None = None
        # 0.8.64, Played in: the Year choice before it (a view that can't follow Played in counts
        # by it), and why the plays have no dates now (None: not read yet; "": they have).
        self._plain_basis = "original"
        self._played_problem: str | None = None
        # Which copies of the plays the figures read, for whose plays (None: not known yet):
        # a newer read seen on any view reads every plays figure and the selection again. Last,
        # the published read as the status names it (None: only Owned and played asks it).
        self._plays_seen: (
            tuple[str | None, tuple[object, ...], tuple[object, ...] | None] | None
        ) = None
        # A pick opened straight from a chart by its marks (the tracks counted from the plays).
        self._open_runner = TaskRunner(self)
        self._open_runner.succeeded.connect(lambda _phase, result: self._open_counted(result))
        self._open_runner.failed.connect(lambda _phase, message: self._open_failed(message))
        self._played_runner = TaskRunner(self)
        self._played_runner.succeeded.connect(lambda _phase, result: self._played_done(result))
        self._played_runner.failed.connect(lambda _phase, _message: self._played_done(None))
        # 0.8.64 (review T1016h): a poll while a check runs asks for one more check after it
        # (the running one finishes and is used, never thrown away).
        self._played_again = False
        # 0.8.65: what the automation server adds to the plays' status, asked after the local
        # answer is shown (a slow or silent server holds nothing back).
        self._server_runner = TaskRunner(self)
        self._server_runner.succeeded.connect(lambda _phase, result: self._server_answered(result))
        # The section's one status poll: it asks Owned and played's control for the status
        # (whose read checks the plays) or checks them itself, while Owned and played is shown
        # and, shown or not, while any failure waits to be read again.
        self._status_poll = QTimer(self)
        self._status_poll.setInterval(IDLE_POLL_MS)
        self._status_poll.timeout.connect(self._poll_plays)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)
        bar = FlowLayout(spacing=6, fit_width=True, center_rows=True)
        self.group_bar = QTabBar()
        self.group_bar.setObjectName("genresTimeViewBar")
        self.group_bar.setAccessibleName(msg.GTIME_VIEWS())
        self.group_bar.setExpanding(False)
        self.group_bar.setDrawBase(False)
        self.group_bar.setUsesScrollButtons(True)
        # Keep each group of controls intact when the toolbar needs another line.
        bar.addWidget(self.group_bar)
        self.choices: dict[str, SharedChoice] = {}
        self.measure = self._segmented(
            "genresTimeMeasure", msg.GTIME_COUNT(), _options(MEASURES), bar, "measure"
        )
        self.choices["measure"].set_tooltip(msg.GTIME_COUNT_TIP())
        self.basis = QComboBox()
        self.basis.setObjectName("genresTimeBasis")
        self.basis.setAccessibleName(msg.GTIME_YEAR())
        for value, text in _options(BASES):
            self.basis.addItem(text, value)
        # Restore the Year choice before anything listens or reads.
        if basis is not None:
            self.set_basis(basis)
        if not self.played_chosen():
            self._plain_basis = str(self.basis.currentData())
        self.basis.currentIndexChanged.connect(lambda _index: self._basis_changed())
        self._add_choice("basis", msg.GTIME_YEAR(), self.basis, bar)
        self.choices["basis"].set_tooltip(msg.GTIME_BASIS_TIP())
        self.level = self._segmented("genresTimeLevel", "", _options(LEVELS), bar, "level")
        self.level.setAccessibleName(msg.GTIME_LEVELS())
        self.choices["level"].set_tooltip(msg.GTIME_LEVEL_TIP())
        outer.addLayout(bar)
        # The year range: a second row of the shared choices (its strip needs the width).
        self.years = YearRangeBar()
        self.years.range_edited.connect(self._range_edited)
        self.years.blocked.connect(lambda reason: self._choice_blocked("years", reason))
        outer.addWidget(self.years)

        self.error_banner = QFrame()
        self.error_banner.setObjectName("genresTimeErrorBanner")
        banner = QHBoxLayout(self.error_banner)
        banner.setContentsMargins(14, 10, 14, 10)
        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        banner.addWidget(self.error_label, 1)
        retry = QPushButton(msg.GTIME_RETRY())
        retry.setObjectName("genresTimeRetryButton")
        retry.clicked.connect(self._try_again)
        banner.addWidget(retry)
        self.error_banner.hide()
        outer.addWidget(self.error_banner)

        body = QHBoxLayout()
        body.setSpacing(10)
        self.pane = QFrame()
        self.pane.setObjectName("genresTimeCard")
        pane = QVBoxLayout(self.pane)
        pane.setContentsMargins(14, 10, 14, 10)
        pane.setSpacing(8)
        header = FlowLayout(spacing=8, fit_width=True, center_rows=True)
        self.title_label = QLabel("")
        self.title_label.setObjectName("genresTimeCardTitle")
        header.addWidget(self.title_label)
        self.chart_switch = Segmented("genresTimeChart", msg.GTIME_CHART())
        self.chart_switch.changed.connect(self._chart_chosen)
        header.addWidget(self.chart_switch)
        self.across_switch = Segmented("genresTimeAcross", msg.GTIME_ACROSS())
        self.across_switch.changed.connect(self._across_chosen)
        header.addWidget(self.across_switch)
        self.mode_switch = Segmented("genresTimeMode", msg.GTIME_SHOW())
        self.mode_switch.changed.connect(self._mode_chosen)
        header.addWidget(self.mode_switch)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("genresTimeStatus")
        header.addWidget(self.status_label)
        self.table_button = QPushButton(msg.GTIME_TABLE())
        self.table_button.setObjectName("genresTimeTableButton")
        self.table_button.setProperty("kind", "quiet")
        self.table_button.setCheckable(True)
        self.table_button.setAccessibleName(msg.GTIME_TABLE_NAME())
        self.table_button.setToolTip(msg.GTIME_TABLE_TIP())
        self.table_button.toggled.connect(self._show_table)
        header.addWidget(self.table_button)
        pane.addLayout(header)
        self.note_label = QLabel("")
        self.note_label.setObjectName("genresTimeCardNote")
        self.note_label.setWordWrap(True)
        pane.addWidget(self.note_label)
        # Why a shared choice does not change this view (after a click on its disabled control).
        self.choice_note = QLabel("")
        self.choice_note.setObjectName("genresTimeChoiceNote")
        self.choice_note.setWordWrap(True)
        self.choice_note.hide()
        pane.addWidget(self.choice_note)
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("genresTimeScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget()
        holder.setObjectName("genresTimeScrollBody")
        holder_layout = QVBoxLayout(holder)
        holder_layout.setContentsMargins(0, 0, 4, 4)
        self.views = ViewStack()
        holder_layout.addWidget(self.views)
        holder_layout.addStretch(1)
        # A view that fills (``GenreViewSpec.fills``) takes the stretch from the space below it.
        self._holder_layout = holder_layout
        self.scroll_area.setWidget(holder)
        self.scroll_area.viewport().installEventFilter(self)
        pane.addWidget(self.scroll_area, 1)
        body.addWidget(self.pane, 1)
        self.panel = SelectionPanel()
        self.show_button = self.panel.show_button
        self.clear_button = self.panel.clear_button
        self.selection_label = self.panel.summary
        self.show_button.clicked.connect(self.open_selection)
        self.clear_button.clicked.connect(self._clear_chart_selection)
        body.addWidget(self.panel)
        outer.addLayout(body, 1)

        for spec in views if views is not None else default_views():
            self.register_view(spec)
        self.group_bar.currentChanged.connect(self._group_changed)
        self._swarm_timer = QTimer(self)
        self._swarm_timer.setSingleShot(True)
        self._swarm_timer.setInterval(180)
        self._swarm_timer.timeout.connect(self._repack_swarm)
        self._swarm_width = 0.0
        self._shown_once = False
        self._show_selection()

    # -- views ------------------------------------------------------------------------------------
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        width = 232 if self.width() < 1000 else SELECTION_PANEL_WIDTH
        self.panel.setFixedWidth(max(width, self.panel.minimumSizeHint().width()))

    def show_status_in_header(self, display: Callable[[str], None]) -> None:
        self.status_label.hide()
        self.status_changed.connect(display)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def register_view(self, spec: GenreViewSpec) -> None:
        """Add a view (its group's tab now; its widget the first time it is shown)."""

        if spec.view in self._specs:
            raise ValueError(f"A Genre explorer view is already named {spec.view!r}.")
        self._specs[spec.view] = spec
        if spec.modes:
            self._modes[spec.view] = spec.modes[0][0]
        placeholder = QWidget()
        placeholder.setObjectName(f"genresTimePlaceholder_{spec.view}")
        self.views.addWidget(placeholder)
        groups = [self.group_bar.tabData(index) for index in range(self.group_bar.count())]
        if spec.group not in groups:
            order = [key for key, _title in GROUPS]
            rank = order.index(spec.group) if spec.group in order else len(order)
            position = sum(
                1 for key in groups if (order.index(key) if key in order else len(order)) <= rank
            )
            title = _group_title(spec.group, spec.group.capitalize())
            self.group_bar.blockSignals(True)
            index = self.group_bar.insertTab(position, title.replace("&", "&&"))
            self.group_bar.setTabData(index, spec.group)
            self.group_bar.blockSignals(False)
        self._group_views.setdefault(spec.group, spec.view)
        if not self._current_view:
            self._current_view = spec.view
            self.group_bar.setCurrentIndex(self._group_index(spec.group))

    def _group_index(self, group: str) -> int:
        for index in range(self.group_bar.count()):
            if self.group_bar.tabData(index) == group:
                return index
        return -1

    def view_ids(self) -> list[str]:
        return list(self._specs)

    def group_views(self, group: str) -> list[str]:
        found = [view for view, spec in self._specs.items() if spec.group == group]
        known = {view: index for index, view in enumerate(VIEW_ORDER)}
        return sorted(found, key=lambda view: (known.get(view, len(known)), found.index(view)))

    def current_view(self) -> str:
        return self._current_view or next(iter(self._specs))

    def current_group(self) -> str:
        return self._specs[self.current_view()].group

    def mode(self, view: str) -> str:
        return self._modes.get(view, "")

    def set_mode(self, view: str, mode: str) -> None:
        """Choose a view's own switch (Counts or Share; Same scale or Each row)."""

        if view == "played" and mode in {"years", "all"}:
            self.set_basis("played" if mode == "years" else self._plain_basis)
            return
        spec = self._specs[view]
        if mode not in {value for value, _text in spec.modes}:
            raise ValueError(f"{view} has no {mode!r} choice.")
        if view == "keywheel":
            self._modes[view] = mode
            if view == self.current_view():
                self.mode_switch.set_value(mode, quiet=True)
                card = self._cards.get(view)
                if card is not None and isinstance(card.content, KeyWheelChart):
                    chart = card.content
                    chart.set_numbers(mode == "numbers")
                    if card.showing_table():
                        card.table.set_model(
                            chart.table_model(),
                            self.selection.keys(),
                            self._swatches(chart),
                        )
            return
        if view == "moodtempo":
            self._show_mood(mode, self._mood_across if mode == "brightness" else "tempo")
            return
        if self._modes.get(view) != mode:
            self._advance("mode")  # another chart of the view (review T1016c)
        self._modes[view] = mode
        if view == self.current_view():
            self.mode_switch.set_value(mode, quiet=True)
            self.load_current()

    def mood_across(self) -> MoodAcross:
        """What runs across the mood map."""

        return self._mood_across

    def set_mood_across(self, across: str) -> None:
        """Put the tempo or the energy across the mood map. The energy is the calm to intense
        reading, so with it across the map is Bright or dark; Calm or intense and Grid go by
        tempo, and choosing one of them brings the tempo back."""

        if across not in {"tempo", "energy"}:
            raise ValueError(f"The mood map has no {across!r} across it.")
        mode = "brightness" if across == "energy" else self.mode("moodtempo")
        self._show_mood(mode, cast(MoodAcross, across))

    def _show_mood(self, mode: str, across: MoodAcross) -> None:
        if (mode, across) != (self._modes.get("moodtempo"), self._mood_across):
            # Another map counts other songs for the same dot: what was selected on the old one
            # goes, and a selection made in another view stays.
            self._forget_mood_box()
            self.selection.set_picks(
                [p for p in self.selection.picks() if p.kind not in {"mood_box", "mood_centre"}]
            )
            self._advance("mode")  # another chart of the view (review T1016c)
        self._modes["moodtempo"], self._mood_across = mode, across
        if self.current_view() == "moodtempo":
            self.mode_switch.set_value(mode, quiet=True)
            self.across_switch.set_value(across, quiet=True)
            self.load_current()

    def _across_chosen(self, across: str) -> None:
        if self.current_view() == "moodtempo" and across:
            self.set_mood_across(across)

    def show_view(self, view: str) -> None:
        if view in PLAYED_VIEW_ALIASES:
            self.set_basis("played")
            view = "played"
        if view not in self._specs:
            raise ValueError(f"Unknown Genre explorer view: {view}")
        self._current_view = view
        spec = self._specs[view]
        self._group_views[spec.group] = view
        self._visited_groups.add(spec.group)
        index = self._group_index(spec.group)
        if self.group_bar.currentIndex() != index:
            self.group_bar.blockSignals(True)
            self.group_bar.setCurrentIndex(index)
            self.group_bar.blockSignals(False)
        self._view_changed()

    def card(self, view: str) -> ViewCard | None:
        return self._cards.get(view)

    def built_views(self) -> list[str]:
        return list(self._cards)

    def chart(self, view: str) -> GenreChart | None:
        card = self._cards.get(view)
        return None if card is None else chart_of(card.content)

    def _ensure_card(self, view: str) -> ViewCard:
        card = self._cards.get(view)
        if card is not None:
            return card
        spec = self._specs[view]
        body = spec.build(self)
        if isinstance(body, FingerprintsView):
            body.sort.setCurrentIndex(body.sort.findData(self._fingerprint_sort))
            body.sort.changed.connect(self._fingerprint_sort_changed)
            body.pin_wanted.connect(self._pin_fingerprint)
            body.unpin_wanted.connect(self._unpin_fingerprint)
            body.search.search_wanted.connect(self._music_search)
        card = ViewCard(spec, body)
        index = list(self._specs).index(view)
        self.views.replace(index, card)
        self._cards[view] = card
        if isinstance(body, LifecycleView):
            body.set_legend(card.legend)
        if isinstance(body, BandEvolutionView):
            body.artist_wanted.connect(self._band_wanted)
            body.grouping_changed.connect(lambda _value: self._band_regroup())
            body.search_wanted.connect(self._band_search)
            for band_chart in body.charts:
                self._wire_chart(band_chart)
        if isinstance(body, SwarmView):
            body.chart.relayout_wanted.connect(self._swarm_width_changed)
        chart = chart_of(body)
        if chart is not None:
            self._wire_chart(chart)
            if isinstance(body, OwnedPlayedView):
                self._wire_chart(body.strip)
            elif isinstance(body, (FingerprintsView, MoodTempoView)):
                body.arranged.connect(self._show_selection)
            # A drag across the chart zooms to its years (where the year range zooms the view).
            chart.set_zoomable(spec.uses_years)
        else:
            self._wire_external(view, body)
        if spec.fills:
            body.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        return card

    def _wire_chart(self, chart: GenreChart) -> None:
        if isinstance(chart, FingerprintsChart):
            chart.likeness_changed.connect(self._refresh_fingerprints_table)
            chart.likeness_changed.connect(self._show_selection)
        # Always: the charts show an analysis of what is selected, so a click never leaves for
        # Library here. The "Clicking a chart" setting is for the other Analytics charts.
        chart.set_plain_click_selects(True)
        chart.set_selected_keys(self.selection.keys())
        chart.picked.connect(self._picked)
        chart.opened.connect(self._opened)
        chart.clear_requested.connect(self._clear_chart_selection)
        chart.open_selection_requested.connect(self.open_selection)
        chart.zoom_requested.connect(self._zoom_requested)
        chart.zoom_back_requested.connect(self.zoom_back)

    def _new_mood_map(self) -> MoodTempoView:
        view = MoodTempoView()
        view.chart.box_requested.connect(self._mood_brushed)
        return view

    def _mood_brushed(self, box: MoodBox) -> None:
        drawn = (self.mode("moodtempo"), self._mood_across)
        if self.current_view() == "moodtempo" and drawn == (box.axis, box.across):
            self._clear_picks()
            self._mood_box = self._pending_mood_box = box
            self._advance("mood_box")
            self.load_current()

    def _clear_picks(self) -> None:
        self._forget_mood_box()
        self.selection.clear()

    def _forget_mood_box(self) -> None:
        if self._mood_box is not None:
            self._mood_box = self._pending_mood_box = None
            self._advance("mood_box")

    def _clear_chart_selection(self) -> None:
        had_box = self._mood_box is not None
        self._clear_picks()
        if had_box and self.current_view() == "moodtempo":
            self.load_current()

    def _wire_external(self, view: str, body: QWidget) -> None:
        """Another part's view joins the shared selection through its own signals."""

        changed = getattr(body, "selection_changed", None)
        if changed is not None:
            changed.connect(lambda found, view=view: self._external_selection(view, found))
        invalidated = getattr(body, "picks_invalidated", None)
        if invalidated is not None:
            invalidated.connect(lambda keys, view=view: self._drop_external_picks(view, keys))
        activated = getattr(body, "activated", None)
        if activated is not None:
            activated.connect(lambda found, view=view: self._external_open(view, found))

    def _drop_external_picks(self, view: str, keys: frozenset[str] | None) -> None:
        """A changed figure or filter invalidates only the affected picks in its own view."""
        self.selection.set_picks(
            [
                pick
                for pick in self.selection.picks()
                if pick.key[:2] != ("external", view)
                or (keys is not None and pick.key[2] not in keys)
            ]
        )

    def _external_pick(self, view: str, found: object) -> Pick | None:
        if found is None:
            return None
        key = str(getattr(found, "key", "") or getattr(found, "label", ""))
        marks = tuple(getattr(found, "marks", ()) or ())
        label = str(getattr(found, "label", key))
        return Pick(
            ("external", view, key),
            label,
            int(getattr(found, "count", 0) or 0),
            None,
            marks=marks,
            display_label=str(getattr(found, "display_label", "") or ""),
        )

    def _external_selection(self, view: str, found: object) -> None:
        pick = self._external_pick(view, found)
        if pick is None:
            self._clear_picks()
        elif QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier:
            self.selection.toggle(pick)
        else:
            # Switching views keeps the selection. A plain click starts a new one.
            self.selection.select_only(pick)

    def _external_open(self, view: str, found: object) -> None:
        """Activation (Enter, a double-click) in another part's view: select its mark and
        open it in Library. 0.8.64 (review T1016c): a mark with the data layer's marks opens
        by them, as a chart's mark does (its own sequenced opening; the selection's count may
        not have answered yet)."""

        pick = self._external_pick(view, found)
        if pick is None:
            return
        self.selection.select_only(pick)
        sequence = self._next_opening()
        if pick.marks and self._source_marks:
            self._open_by_marks(pick, sequence)
            return
        drill = self.selection_drill()
        if drill is not None:
            self._emit_opening(drill, sequence)

    def _charts(self) -> list[GenreChart]:
        return [chart for card in self._cards.values() for chart in charts_of(card.content)]

    def _group_changed(self, index: int) -> None:
        group = str(self.group_bar.tabData(index) or "")
        views = self.group_views(group)
        view = self._group_views.get(group) if group in self._visited_groups else None
        view = view or (views[0] if views else "")
        if view:
            self._current_view = view
            self._view_changed()

    def _chart_chosen(self, view: str) -> None:
        if view in self._specs and view != self._current_view:
            self.show_view(view)

    def _mode_chosen(self, mode: str) -> None:
        view = self.current_view()
        if view in {"keywheel", "moodtempo"} and mode:
            self.set_mode(view, mode)
            return
        if mode and self._modes.get(view) != mode:
            # 0.8.64 (review T1016c): another chart (By year played, All time; Counts, Share):
            # an opening or a count begun for the other one never lands.
            self._advance("mode")
            self._modes[view] = mode
            self.load_current()

    def _view_changed(self) -> None:
        view = self.current_view()
        spec = self._specs[view]
        card = self._ensure_card(view)
        self._follow_view(view)
        self.views.setCurrentWidget(card)
        if view != self._generation_view:
            self._discard_extra_read()
            # 0.8.64 (review T1016c): only another view steps it (the tab shown again, or the
            # same view chosen again, changes nothing drawn).
            self._generation_view = view
            self._advance("view")
        if self._rebind_pending and not self._draws(view):
            # Cells waiting for a redraw this view will never make: a plain selection now.
            self._abandon_rebind()
        if self._shown_once:
            # 0.8.64: whether Played in can count, and whether the plays moved (a read made
            # elsewhere, or one Plex refused), on every view.
            self.check_plays()
        group_views = self.group_views(spec.group)
        self.chart_switch.set_choices([(name, self._specs[name].title) for name in group_views])
        self.chart_switch.set_value(view, quiet=True)
        self.mode_switch.set_choices(spec.modes)
        if spec.modes:
            self.mode_switch.set_value(self._modes.get(view, spec.modes[0][0]), quiet=True)
        self.across_switch.set_choices(spec.across)
        if spec.across:
            self.across_switch.set_value(self._mood_across, quiet=True)
        group_title = _group_title(spec.group, spec.title)
        self.title_label.setText(msg.GTIME_GENRES_OVER() if spec.group == "time" else group_title)
        self.note_label.setText(spec.description)
        self._apply_choices(spec)
        # A view that draws to its own size takes the whole height below the bar.
        self._holder_layout.setStretch(0, 1 if spec.fills else 0)
        self._holder_layout.setStretch(1, 0 if spec.fills else 1)
        self.table_button.blockSignals(True)
        self.table_button.setChecked(card.showing_table())
        self.table_button.setText(msg.GTIME_CHART() if card.showing_table() else msg.GTIME_TABLE())
        self.table_button.blockSignals(False)
        self._offer_height()
        self.load_current()

    # -- controls ---------------------------------------------------------------------------------
    def _segmented(
        self,
        name: str,
        label: str,
        choices: Sequence[tuple[str, str]],
        row: FlowLayout,
        key: str,
    ) -> Segmented:
        control = Segmented(name, label or name, choices)
        control.changed.connect(lambda _value: self._controls_changed())
        self._add_choice(key, label, control, row)
        return control

    def _add_choice(self, key: str, label: str, control: QWidget, row: FlowLayout) -> None:
        holder = SharedChoice(key, label, control)
        holder.blocked.connect(lambda reason, key=key: self._choice_blocked(key, reason))
        self.choices[key] = holder
        row.addWidget(holder)

    def _choice_blocked(self, choice: str, reason: str) -> None:
        """Explain a temporary disabled state on the first click in this view."""

        view = self.current_view()
        if (view, choice) in self._reasons_shown and self.choice_note.isVisible():
            return
        self._reasons_shown.add((view, choice))
        self.choice_note.setText(reason)
        self.choice_note.show()

    def _apply_choices(self, spec: GenreViewSpec) -> None:
        """Show only controls that can change this view. Keep their values between views."""

        for key in ("measure", "level"):
            self.choices[key].setVisible(spec.follows(key))
            self.choices[key].set_applies(spec.follows(key), spec.reason(key))
        # The Year choice also says which year the range counts by.
        basis_applies = spec.uses_basis or spec.uses_years
        self.choices["basis"].setVisible(basis_applies)
        self.choices["basis"].set_applies(basis_applies, spec.reason("basis"))
        if basis_applies:
            self.choices["basis"].set_tooltip(
                msg.GTIME_BASIS_TIP()
                if spec.uses_basis
                else msg.GTIME_NO_AXIS(tip=msg.GTIME_BASIS_TIP(), title=spec.title)
            )
        self.years.setVisible(spec.uses_years)
        self.years.set_applies(spec.uses_years, spec.reason("years"))
        self._apply_played(spec)
        self.choice_note.hide()

    # -- Played in (0.8.64) -----------------------------------------------------------------------
    def played_chosen(self) -> bool:
        """Whether the Year choice is Played in."""

        return str(self.basis.currentData()) == "played"

    def played_state(self, view: str | None = None) -> tuple[bool, str]:
        """Whether ``view`` (the shown one by default) can place plays at the year they were
        played now, else why not (the view can't, or the plays have no dates)."""

        spec = self._specs.get(view or self.current_view())
        if spec is None or not spec.uses_played:
            return False, spec.reason("played") if spec is not None else ""
        problem = self._played_problem
        if problem is None:
            return False, msg.GTIME_CHECKING()
        if self._plays_failures.keys() & {"check", "years"}:
            # 0.8.64 (reviews T1016g, T1016h): the plays' publication, or the years they were
            # played, couldn't be read: the line names whose.
            return False, self.plays_failed()
        if problem == PLAYED_NO_SOURCE:
            return False, msg.GTIME_UNDATED()
        if problem == PLAYED_UNREADABLE:
            return False, msg.GTIME_UNKNOWN()
        return (not problem), problem

    def view_basis(self, view: str | None = None) -> str:
        """The year ``view`` counts by: the Year choice, or the choice before Played in when
        the view can't follow it now."""

        basis = str(self.basis.currentData())
        if basis == "played" and not self.played_state(view)[0]:
            return self._plain_basis
        return basis

    def _played_item(self) -> Any:
        model = self.basis.model()
        index = self.basis.findData("played")
        item = getattr(model, "item", None)
        return item(index) if callable(item) and index >= 0 else None

    def _apply_played(self, spec: GenreViewSpec) -> None:
        """Played in's own state on the Year choice: offered where the view and the plays allow
        it (else greyed with the reason); while it is chosen, Count is plays, or (a view that
        can't follow it) the year range doesn't apply."""

        applies, reason = self.played_state(spec.view)
        item = self._played_item()
        if item is not None:
            undated = (
                spec.view == "played"
                and self._played_problem is not None
                and not self._plays_failures
            )
            offered = applies or undated
            tip = msg.GTIME_PLAYED_TIP() if applies else reason
            if undated and not applies:
                tip = msg.GTIME_AVAILABLE(reason=reason)
            item.setEnabled(offered)
            item.setToolTip(tip)
            item.setData("" if applies else tip, Qt.ItemDataRole.AccessibleDescriptionRole)
        if not self.played_chosen():
            return
        # 0.8.64 (review T1016h): while a read of the plays fails, the Played in range is
        # hidden (no year stays chosen on screen), its line in its place.
        line = self.plays_failed()
        if applies:
            if spec.uses_measure:
                self.choices["measure"].set_applies(False, msg.GTIME_PLAYED_MEASURE())
            if self.choices["basis"].applies:
                self.choices["basis"].set_tooltip(msg.GTIME_PLAYED_TIP())
            if line and spec.uses_years:
                # Review T1016i: said once: on Owned & played its card says it.
                self.years.set_applies(False, line, hidden=True, quiet=spec.view == "played")
            return
        if self.choices["basis"].applies:
            self.choices["basis"].set_tooltip(reason)
        if spec.uses_years:
            quiet = bool(line) and spec.view == "played"
            self.years.set_applies(False, reason, hidden=bool(line), quiet=quiet)

    def _load_played(self) -> None:
        """Check the status, dated plays and publication together on one runner, from the
        local plays cache alone (``_ask_server`` follows with what only the server knows).
        The status sums every play and account, so the views that don't show it go by the
        copies' own names (``plays_version``), which a cache that can't be read refuses too."""

        if self._played_runner.busy:
            self._played_again = True
            return
        control = getattr(self.source, "plays_control", None)
        reader = getattr(self.source, "played_in_problem", None)
        version = getattr(self.source, "plays_version", None)
        account = _played_account(self)
        local = getattr(control, "local_status", None)
        shown = self.current_view() == "played" or local is None or not callable(version)

        def work(_progress: object) -> _PlaysState:
            status: Mapping[str, Any] | None = None
            try:
                if control is not None and shown:
                    status = dict((local or control.status)())
                    if status.get("cache_unreadable"):
                        return _PlaysState(PLAYED_UNREADABLE, None, account, True, status)
                if reader is None:
                    problem = PLAYED_NO_SOURCE
                else:
                    problem = reader() if account is None else reader(account)
                copies = (
                    tuple(version() if account is None else version(account))
                    if callable(version)
                    else ()
                )
            except Exception:
                return _PlaysState(PLAYED_UNREADABLE, None, account, True, status)
            if unreadable_key(copies):
                return _PlaysState(PLAYED_UNREADABLE, None, account, True, status)
            published = (
                None
                if status is None
                else tuple(status.get(key) for key in ("read_at", "read_key", "history_read"))
            )
            return _PlaysState(str(problem), copies, account, status=status, published=published)

        if not self._background():
            self._played_read(work(None))
            return
        if self._played_problem is None:
            self._apply_played(self._specs[self.current_view()])  # "Checking…" until it answers
        self._played_runner.start("genres:played_in", work)

    def _played_done(self, result: object) -> None:
        if self._closed:
            return
        again, self._played_again = self._played_again, False
        self._played_read(result)
        if again:
            self._load_played()

    def _ask_server(self) -> None:
        """Owned and played shown, its local status drawn: ask for what the automation server
        adds (its running read, its last attempt). Only that view's line and buttons follow the
        answer."""

        control: Any = getattr(self.source, "plays_control", None)
        if not hasattr(control, "local_status") or self.current_view() != "played":
            return  # the check has read all there is, or nothing shows it
        if self._background():
            self._server_runner.start("genres:plays_server", lambda _progress: control.status())
        else:
            self._server_answered(control.status())

    def _server_answered(self, answer: object) -> None:
        view = self._owned_view()
        if self._closed or view is None or not isinstance(answer, Mapping):
            return
        if "check" not in self._plays_failures:
            view.apply_status(answer, unreadable=False)

    def check_plays(self) -> None:
        """Whether Played in can count now and whether the plays moved since the figures read
        them (a newer read, one Plex refused): the shown view, Refresh and every status read of
        Owned and played ask, so a read made elsewhere shows on any view."""

        if self._shown_once and not self._closed:
            self._load_played()

    def _played_read(self, result: object) -> None:
        moved = False
        if isinstance(result, _PlaysState):
            if result.account != _played_account(self):
                return  # another account was chosen while this check ran
            problem = result.problem
            if result.copies is not None:
                # The same account's plays in another copy: a newer read (or one refused).
                before = self._plays_seen
                published = result.published
                if before is not None:
                    moved = before[:2] != (result.account, result.copies)
                    if published is None and not moved:
                        published = before[2]  # as Owned and played last saw it
                    moved = moved or (before[2] is not None and before[2] != published)
                self._plays_seen = (result.account, result.copies, published)
        else:
            problem = PLAYED_UNREADABLE
        failed = not isinstance(result, _PlaysState) or result.unreadable
        had_failure = "check" in self._plays_failures
        view = self.current_view()
        played = self._owned_view()
        if played is not None:
            status = result.status if isinstance(result, _PlaysState) else None
            played.apply_status(status, unreadable=failed)
            if status is not None and not failed:
                self._ask_server()
        if failed and not had_failure:
            self._invalidate_plays_figures()
        changed = problem != self._played_problem
        if changed:
            self._played_problem = problem
        self._set_plays_failure("check", ("Plex",) if failed else None)
        if changed:
            spec = self._specs.get(self.current_view())
            if spec is not None:
                self._apply_choices(spec)
        if failed and self._needs_plays_check(view):
            self._hide_plays_figure(view)
        # Every play read that failed (a figure shown or not,
        # the years played), the selection's count and a failed opening are read again at
        # every check until they can be, whether or not the published read moved.
        retry = [origin[5:] for origin in self._plays_failures if origin.startswith("view:")]
        loaded: set[str] = set()
        if moved:
            self._plays_moved()  # with Played in's new state (the figures it reads again)
            if view == "played" or _counts_plays(self._state(view)):
                loaded.add(view)
        if changed and self.played_chosen() and self._shown_once:
            self._load_years()
            self.load_current()
            loaded.add(view)
        elif "years" in self._plays_failures and self._shown_once:
            self._load_years()
        if had_failure and not failed and view not in loaded and self._needs_plays_check(view):
            self.load_current()
            loaded.add(view)
        if self._shown_once:
            for failed_view in retry:
                if failed_view in loaded or f"view:{failed_view}" not in self._plays_failures:
                    continue
                if failed_view == self.current_view():
                    self.load_current()
                elif self._specs.get(failed_view) is not None:
                    self._load(failed_view)
        if (
            self._count_problem
            and len(self.selection)
            and not self._rebind_pending
            and not self._count_timer.isActive()
        ):
            self._count_timer.start()
        opening = self._failure
        if (
            opening is not None
            and opening.read == "open"
            and opening.recheck is not None
            and not self._open_runner.busy
        ):
            opening.recheck()  # whether it can be opened now (Library isn't opened)
        self._arm_poll()

    # -- the fallback when a read of the plays fails (0.8.64, review T1016h) ---------------------
    def plays_failed(self) -> str:
        """The line shown in place of Owned & played's charts and the Played in range while a
        read of the plays fails, naming whose ("": every read succeeded)."""

        if not self._plays_failures:
            return ""
        names: list[str] = []
        for labels in self._plays_failures.values():
            names.extend(label for label in labels if label not in names)
        return (
            msg.GTIME_FAILED_NAMED(names=program_names(names))
            if names
            else msg.GTIME_FAILED_PLAYS()
        )

    def recovering(self) -> bool:
        """Whether a failure shown waits for the status poll: a read of the plays, the
        selection's count, or an opening."""

        failure = self._failure
        return bool(
            self._plays_failures
            or self._count_problem
            or (failure is not None and failure.read == "open")
        )

    def keeps_polling(self) -> bool:
        """0.8.64 (review T1016i): whether the status poll keeps running while Owned and
        played's chart is hidden: its table is shown instead, or a failure shown waits for
        it."""

        return self.recovering() or self._played_table_open()

    def _played_table_open(self) -> bool:
        card = self._cards.get("played")
        return (
            self._shown_once
            and self.current_view() == "played"
            and self.isVisible()
            and card is not None
            and card.showing_table()
        )

    def _set_plays_failure(
        self, origin: str, labels: tuple[str, ...] | None, *, drawn: str = ""
    ) -> None:
        """``origin`` read the plays (``labels`` None) or couldn't read those programs'.
        ``drawn``: the view being drawn now (it draws itself)."""

        before = self.plays_failed()
        if labels is None:
            self._plays_failures.pop(origin, None)
        else:
            self._plays_failures[origin] = labels
        line = self.plays_failed()
        if line != before:
            self._plays_fallback(line, bool(before), drawn)
        self._arm_poll()

    def _plays_fallback(self, line: str, was_hidden: bool, drawn: str) -> None:
        """Hide Owned & played's charts and the Played in range behind ``line``, or show them
        again ("": every read succeeded). Nothing stale stays to act on: the selected marks of
        the plays go, and a chart shown again is drawn afresh."""

        if line and not was_hidden:
            # Review T1016i: an opening still running never lands once the charts hide.
            self._next_opening()
            self._opening = None
            self._hide_error("open")
            picks = self.selection.picks()
            kept = [pick for pick in picks if not _needs_plays(pick)]
            if len(kept) != len(picks):
                self._exact = None
                self.selection.set_picks(kept)
        spec = self._specs.get(self.current_view())
        if spec is not None:
            self._apply_choices(spec)
        card = self._cards.get("played")
        if card is None or not isinstance(card.content, OwnedPlayedView) or drawn == "played":
            return
        if line:
            self._hide_played(card)
            return
        card.content.set_charts_hidden(False)
        card.table.setEnabled(True)
        self._drawn.pop("played", None)
        if self.current_view() == "played" and self._shown_once:
            self.load_current()

    def _hide_played(self, card: ViewCard) -> None:
        body = card.content
        if isinstance(body, OwnedPlayedView):
            body.set_charts_hidden(True)
            # Review T1016i: its table goes too (no old row to open).
            card.table.set_model(TableModel((), (), ()))
        card.table.setEnabled(False)
        card.set_figure_note(self.plays_failed())
        card.legend.set_entries([], {})
        card.set_loading(False)

    def _owned_view(self) -> OwnedPlayedView | None:
        card = self._cards.get("played")
        body = None if card is None else card.content
        return body if isinstance(body, OwnedPlayedView) else None

    def _poll_plays(self) -> None:
        if self._closed or not self.isVisible():
            self._status_poll.stop()
            return
        self.check_plays()
        self._arm_poll()

    def _arm_poll(self) -> None:
        """Keep the status poll running while a failure waits for it (Owned and played shown or
        not); otherwise only Owned and played, while shown, keeps it."""

        timer = self._status_poll
        if self._closed:
            timer.stop()
            return
        view = self._owned_view()
        waiting = self.recovering() and self._shown_once and self.isVisible()
        if waiting or self._played_table_open():
            if not timer.isActive():
                timer.start()
        elif view is None or not view.isVisible():
            timer.stop()

    def plays_changed(self) -> None:
        """A caller reports new plays or an account change."""
        self._plays_moved()
        self.check_plays()

    def _invalidate_plays_figures(self) -> None:
        self._advance("plays")
        self._cache = {
            key: value
            for key, value in self._cache.items()
            if key[0] != "played" and not _counts_plays(key[1])
        }
        self._year_counts = {
            key: value for key, value in self._year_counts.items() if key[1] != "played"
        }

    def _needs_plays_check(self, view: str) -> bool:
        spec = self._specs[view]
        return (
            view == "played"
            or (spec.uses_played and self.played_chosen())
            or _counts_plays(self._state(view))
        )

    def _hide_plays_figure(self, view: str) -> None:
        card = self._cards.get(view)
        if card is None:
            return
        if view == "played":
            self._hide_played(card)
            return
        chart = chart_of(card.content)
        setter = getattr(chart, "set_figure", None)
        if callable(setter):
            setter(None)
        note = self.plays_failed()
        if chart is not None:
            chart.set_unavailable(note)
        card.set_figure_note(note)
        card.table.set_model(TableModel((), (), ()))
        card.legend.set_entries([], {})
        card.set_loading(False)

    def _period_changed(self) -> None:
        body = self._owned_view()
        if body is not None:
            self._play_period = body.period()
            self._plays_moved()

    def _show_release_field(self, centre: QPointF) -> None:
        body = self._owned_view()
        holder = self.scroll_area.widget()
        if body is not None and holder is not None:
            point = body.strip.mapTo(holder, centre).toPoint()
            self.scroll_area.ensureVisible(point.x(), point.y(), 32, 32)

    def _release_changed(self) -> None:
        """The strip shows the other of Owned and Played: the selected years stay, as the
        songs it shows now."""

        body = self._owned_view()
        if body is None:
            return
        self._release_mode = body.strip.mode()
        self._set_legend(self._cards["played"])
        picks = self.selection.picks()
        turned = [body.strip.converted(pick) or pick for pick in picks]
        if turned != picks:
            self.selection.set_picks(turned)

    def _refresh_table(self) -> None:
        """Another table of the shown view (Owned and played has one for each figure)."""

        card = self._cards.get(self.current_view())
        chart = None if card is None else chart_of(card.content)
        if card is not None and chart is not None and card.showing_table():
            card.table.set_model(chart.table_model(), self.selection.keys(), self._swatches(chart))

    def _set_legend(self, card: ViewCard) -> None:
        """The legend of every chart the card shows, each entry once."""

        charts = charts_of(card.content)
        entries: dict[str, tuple[str, QColor, bool]] = {}
        patterns: dict[str, str] = {}
        for each in charts:
            if (each.isHidden() and each is not charts[0]) or not each.legend_below:
                continue
            for entry in each.legend_entries():
                entries.setdefault(entry[0], entry)
            patterns.update(each.legend_patterns())
        card.legend.set_entries(list(entries.values()), patterns)

    def _fingerprint_sort_changed(self, _value: str) -> None:
        card = self._cards["fingerprints"]
        body = card.content
        if isinstance(body, FingerprintsView):
            self._fingerprint_sort = str(body.sort.currentData())
            if card.showing_table():
                card.table.set_model(
                    body.chart.table_model(),
                    self.selection.keys(),
                    self._swatches(body.chart),
                )

    def _plays_moved(self) -> None:
        """The plays moved (a newer read, another account): drop what counted the old ones.

        A selected mark of the plays never opens the old plays' tracks: on the shown view it
        waits for the redrawn figure's mark (Show tracks counting meanwhile); a mark of
        another view is dropped. A count or an opening still running is ignored."""

        self._invalidate_plays_figures()
        view = self.current_view()
        state = self._state(view)
        redrawn = self._shown_once and (view == "played" or _counts_plays(state))
        picks = self.selection.picks()
        if any(_shows_plays(pick) for pick in picks):
            self._exact = None
            if redrawn:
                self._rebind_why.add("plays")
                self._show_selection()
            else:
                self.selection.set_picks([pick for pick in picks if not _shows_plays(pick)])
        if not self._shown_once:
            return
        if self.played_chosen():
            self._load_years()
        if redrawn:
            self.load_current()

    def _controls_changed(self) -> None:
        self._advance("controls")
        self._clear_picks()
        self.load_current()

    def _basis_changed(self) -> None:
        # Another year: the range keeps its numbers (clamped to that year's years once read).
        self._advance("year")
        if not self.played_chosen():
            self._plain_basis = str(self.basis.currentData())
        self._clear_picks()
        self._exact = None
        self._rebind_why.clear()
        spec = self._specs.get(self.current_view())
        if spec is not None:
            self._apply_choices(spec)
        self._load_years()
        self.load_current()

    def set_measure(self, measure: str) -> None:
        self.measure.set_value(measure)

    def set_basis(self, basis: str) -> None:
        if basis in PLAYED_VIEW_ALIASES:
            basis = "played"
        self.basis.setCurrentIndex(max(0, self.basis.findData(basis)))

    def set_level(self, level: str) -> None:
        self.level.set_value(level)

    def _query(
        self,
        view: str,
        *,
        level: str | None = None,
        granularity: str = "year",
        top: int = SUBGENRE_SERIES,
    ) -> TimelineQuery:
        basis = self.view_basis(view)
        measure = self.effective_measure(view)
        return TimelineQuery(
            filters=self._filters,
            # 0.8.64: Played in counts plays.
            measure=measure,
            basis=basis,
            level=level or str(self.level.currentData()),
            granularity=granularity,
            top=top,
            years=self.year_span(view),
            # Every plays figure counts whose plays Owned and played chose (Played in, and
            # Count = Plays by a track's own year), so another account changes them together.
            account=_played_account(self) if measure == "plays" else None,
        )

    # -- the year range ---------------------------------------------------------------------------
    def year_range(self) -> tuple[int, int] | None:
        """The chosen years (first, last), or None for every year."""

        return self._range

    def year_span(self, view: str | None = None) -> YearSpan | None:
        """The range by the Year choice, for ``view`` (the shown one by default): None for every
        year, or when the year range does not zoom that view."""

        spec = self._specs.get(view or self.current_view())
        if self._range is None or spec is None or not spec.uses_years:
            return None
        basis = str(self.basis.currentData())
        if basis == "played" and not self.played_state(spec.view)[0]:
            return None  # the range is of years played: a view that can't follow it has none
        if basis not in {"original", "release", "added", "played"}:
            return None
        first, last = self._range
        return YearSpan(first, last, basis)  # type: ignore[arg-type]

    def _years_of(self, view: str) -> dict[str, YearSpan]:
        # A source asked for a view's figure gets ``years`` only with a range (an older source
        # without it still shows every year).
        span = self.year_span(view)
        return {} if span is None else {"years": span}

    def set_year_range(self, first: int | None, last: int | None = None) -> None:
        """Zoom to ``first``-``last`` (None: every year), as the year range bar does."""

        self._change_range(None if first is None else (first, last if last is not None else first))

    def zoom_back(self) -> None:
        """Back one step: the range before the last change (every year when there was none)."""

        if self._range_history:
            self._change_range(self._range_history.pop(), record=False)
        elif self._range is not None:
            self._change_range(None, record=False)

    def _range_edited(self, chosen: object) -> None:
        if chosen is None or (isinstance(chosen, tuple) and len(chosen) == 2):
            self._change_range(chosen)

    def _zoom_requested(self, first: int, last: int) -> None:
        # A drag zooms in: within the range already chosen.
        if self._range is not None:
            first, last = max(first, self._range[0]), min(last, self._range[1])
            if first > last:
                return
        self._change_range((first, last))

    def _normal(self, chosen: tuple[int, int] | None) -> tuple[int, int] | None:
        """``chosen`` kept to the years the strip has. Every one of them is every year, unless
        some tracks have no year by the Year choice: the range then stays (it leaves them out,
        as the note says; All years brings them back)."""

        if chosen is None:
            return None
        first, last = sorted(chosen)
        bounds = self.years.bounds()
        if bounds is None:
            return first, last
        low, high = bounds
        first, last = max(low, min(first, high)), max(low, min(last, high))
        if first <= low and last >= high and not self.years.has_undated():
            return None
        return first, last

    def _change_range(self, chosen: tuple[int, int] | None, *, record: bool = True) -> None:
        chosen = self._normal(chosen)
        if chosen == self._range:
            self.years.set_range(chosen)
            return
        old = self._range
        if record:
            self._range_history.append(old)
            del self._range_history[:-20]
        self._range = chosen
        self._advance("range")
        self.years.set_range(chosen)
        self._exact = None
        self._trim_selection(old, chosen)
        if self._shown_once:
            self.load_current()

    def _trim_selection(self, old: tuple[int, int] | None, new: tuple[int, int] | None) -> None:
        """Keep the selected years (and decades whose years in the range did not change) still
        inside the new range; drop the rest, whole genres too (their tracks follow the range)."""

        kept: list[Pick] = []
        for pick in self.selection.picks():
            key = pick.key
            if pick.kind != "cell" or len(key) < 4 or not key[2].isdigit():
                continue
            year = int(key[2])
            if key[3] == "decade":
                if _decade_years(year, old) == _decade_years(year, new):
                    kept.append(pick)
            elif new is None or new[0] <= year <= new[1]:
                kept.append(pick)
        # The kept cells still hold the old range's marks (a folded cell's styles, too): they
        # take the redrawn figure's very same marks (see _rebind_selection). A view without a
        # time chart has nothing to take them from: nothing is kept.
        card = self._cards.get(self.current_view())
        chart = chart_of(card.content) if card is not None else None
        if chart is None or not chart.time_axis:
            kept = []
        if kept:
            self._rebind_why.add("range")
        else:
            self._rebind_why.clear()
        self._forget_mood_box()  # also when a box is pending and there is no pick yet
        self.selection.set_picks(kept)
        # The controls follow at once (the same picks kept emit no change): Show tracks waits.
        self._show_selection()

    @property
    def _rebind_pending(self) -> bool:
        """Whether selected cells wait for the redrawn figure's marks (see ``_rebind_why``)."""

        return bool(self._rebind_why)

    def _waiting(self, pick: Pick) -> bool:
        """Whether a selected pick waits for the redrawn figure's mark: every marked cell
        after a range change or a library write, the cells counted from the plays after they
        moved."""

        if not pick.marks:
            return False
        return bool(self._rebind_why & {"range", "library"}) or (
            "plays" in self._rebind_why and _shows_plays(pick)
        )

    def _kept_without_match(self, pick: Pick, view: str) -> Pick | None:
        """A waiting pick the redrawn figure has no very same pick for: a plain cell keeps its
        own marks (after a range change they take the new range: still that style or family,
        never another chart's cell sharing its key); a cell counted from plays that moved, or a
        folded "Other" (which styles it holds depends on the figure), is dropped.

        0.8.64 (review T1016c): after a library write alone, any other mark (a whole genre
        picked in Every genre, a song, an album) keeps its own marks too and is counted again
        from the written library: it stands for the same tracks whatever the shown chart."""

        if "plays" in self._rebind_why and _shows_plays(pick):
            return None
        if any(isinstance(mark, GenreMark) and mark.kind == "rest" for mark in pick.marks):
            return None
        if "range" not in self._rebind_why:
            return pick
        cells = [mark for mark in pick.marks if isinstance(mark, GenreMark) and mark.kind == "cell"]
        if len(cells) != len(pick.marks):
            return None
        span = self.year_span(view)
        first = span.first if span is not None else None
        last = span.last if span is not None else None
        marks = tuple(figure_mark(mark, year_from=first, year_to=last) for mark in cells)
        return None if None in marks else replace(pick, marks=marks)

    def _rebind_selection(self, view: str) -> None:
        """0.8.64: the waiting cells become the shown figure's own picks of the very same mark
        (its key, kind and genre or family, apart from the year range and whose plays): its
        marks, tracks and label now. Never by the key alone (a style and its family share one):
        a cell without such a pick keeps its own marks or is dropped (``_kept_without_match``)."""

        if not self._rebind_pending or view != self.current_view():
            return
        card = self._cards.get(view)
        drawn: dict[tuple[object, ...], Pick] = {}
        selected = self.selection.picks()
        for chart in charts_of(card.content) if card is not None else ():
            for pick in chart.redrawn_picks(selected):
                drawn.setdefault(_pick_identity(pick), pick)
        rebound: list[Pick] = []
        for pick in self.selection.picks():
            if not self._waiting(pick):
                rebound.append(pick)
                continue
            match = drawn.get(_pick_identity(pick)) or self._kept_without_match(pick, view)
            if match is not None:
                rebound.append(match)
        self._rebind_why.clear()
        self.selection.set_picks(rebound)
        self._show_selection()
        if len(self.selection):
            self._count_timer.start()  # the exact count of the redrawn figure's marks

    def _abandon_rebind(self) -> None:
        """The redraw the waiting cells wait for will not come (it failed, or the view draws
        nothing): they are dropped, and the rest of the selection is plain and usable. After a
        library write alone (review T1016c) a pick keeps its own marks as a redraw without its
        pick would keep them (``_kept_without_match``), counted again."""

        if not self._rebind_pending:
            return
        view = self.current_view()
        kept: list[Pick] = []
        for pick in self.selection.picks():
            if not self._waiting(pick):
                kept.append(pick)
            elif "range" not in self._rebind_why:
                found = self._kept_without_match(pick, view)
                if found is not None:
                    kept.append(found)
        self._rebind_why.clear()
        self.selection.set_picks(kept)
        self._show_selection()
        if len(self.selection):
            self._count_timer.start()

    def _draws(self, view: str) -> bool:
        """Whether ``view`` draws a figure of this section's own (one a waiting selection can
        take its marks from)."""

        spec = self._specs.get(view)
        if spec is None or spec.load is not None:
            return False
        if view == "band":
            return self._band_work() is not None
        return self._state(view) is not None and self._work(view) is not None

    # -- the generation of what is drawn (0.8.64) -----------------------------------------------
    def _advance(self, *inputs: str) -> None:
        """An input of what is drawn changed: one step of the section's generation."""

        self._generation += 1
        for name in inputs:
            self._changed_at[name] = self._generation
        # 0.8.64 (review T1016h): any change (the mode, the view, the year, the library, the
        # plays...) ends a failed opening's message and Try again: they never open a mark of
        # what was shown before.
        self._hide_error("open")

    def _holds(self, started: int, *inputs: str) -> bool:
        """Whether a result begun at generation ``started`` still holds: none of ``inputs``
        changed since."""

        return all(self._changed_at.get(name, 0) <= started for name in inputs)

    def _figure_inputs(self, view: str, state: object) -> tuple[str, ...]:
        """What a view's figure depends on beyond its state: the library, and the plays when
        it counts them (their copy is not part of the state)."""

        inputs: tuple[str, ...] = ("library",)
        if view in EXTRA_VIEWS:
            inputs += ("extra_view",)
        if view == "played" or _counts_plays(state):
            inputs += ("plays",)
        return inputs

    def _years_key(self) -> tuple[object, ...]:
        """What the strip's counts depend on: the filter row and the Year choice (and, for
        Played in, whose plays)."""

        basis = str(self.basis.currentData())
        if basis == "played":
            return (self._filters, basis, _played_account(self))
        return (self._filters, basis)

    def _load_years(self) -> None:
        """Read the tracks per year by the Year choice (the strip), once per filter row."""

        key = self._years_key()
        if key[1] == "played" and "check" in self._plays_failures:
            return
        if key in self._year_counts:
            self._set_years_unread(False)  # kept counts were read (review T1016g)
            self._show_years(key)
            return
        reader = getattr(self.source, "year_counts", None)
        if reader is None:
            self._year_counts[key] = None
            self._set_years_unread(False)
            self._show_years(key)
            return
        filters, basis = cast(AnalyticsFilters, key[0]), str(key[1])
        account = key[2] if len(key) > 2 else None
        generation = self._generation

        # Worker contexts do not inherit the GUI catalog used for the year filter note.
        catalog = current_catalog()

        def work(_progress: object) -> object:
            with using_catalog(catalog), long_lived_build():
                if basis != "played":
                    return key, reader(filters, basis), generation
                try:
                    return key, reader(filters, basis, account), generation
                except PlexPlaysUnreadable:
                    # 0.8.64 (reviews T1016g, T1016h): Plex's years played couldn't be read
                    # (never kept).
                    unread = YearCounts(basis, unreadable=True, unreadable_sources=("Plex",))
                    return key, unread, generation
                except PlaysUnreadable:
                    return key, YearCounts(basis, unreadable=True), generation

        if self._years_runner.busy:
            flight = self._years_in_flight
            inputs = ("library", "plays") if basis == "played" else ("library",)
            self._years_again = (
                flight is None or flight[0] != key or not self._holds(flight[1], *inputs)
            )
            return
        if not self._background():
            try:
                self._years_read(work(None))
            except Exception:  # the strip stays empty; the views still read
                self._years_read((key, None, generation))
            return

        self._years_in_flight = (key, generation)
        self._years_runner.start("genres:years", work)

    def _years_done(self, result: object) -> None:
        self._years_in_flight = None
        again, self._years_again = self._years_again, False
        if not self._closed:
            self._years_read(result)
            if again:
                self._load_years()

    def _years_read(self, result: object) -> None:
        if not isinstance(result, tuple) or len(result) != 3:
            return
        key, counts, generation = result
        inputs = ("library", "plays") if len(key) > 1 and key[1] == "played" else ("library",)
        if not self._holds(int(generation), *inputs):
            return  # read before the library (or the plays) changed: never kept
        if not isinstance(counts, YearCounts):
            counts = None
        unread = counts is not None and counts.unreadable
        if not unread:
            # 0.8.64 (review T1016g): years played that couldn't be read are never kept (read
            # again at every later check of the plays).
            if len(self._year_counts) > 16:
                self._year_counts.clear()
            self._year_counts[key] = counts
        if key == self._years_key():
            self._set_years_unread(unread, counts.unreadable_sources if counts else ())
            self._show_years(key)

    def _set_years_unread(self, unread: bool, labels: tuple[str, ...] = ()) -> None:
        """0.8.64 (reviews T1016g, T1016h): whether the strip's years played couldn't be read
        (``labels``: whose). Played in then can't count and its range is hidden behind the
        line naming them (never an empty year) until a later check reads them."""

        if unread == ("years" in self._plays_failures) and (
            not unread or self._plays_failures.get("years") == labels
        ):
            return
        before = self.played_state()
        self._set_plays_failure("years", labels if unread else None)
        if self.played_state() == before:
            return
        spec = self._specs.get(self.current_view())
        if spec is not None:
            self._apply_choices(spec)
        if self.played_chosen() and self._shown_once:
            self.load_current()

    def _show_years(self, key: tuple[object, ...]) -> None:
        counts = self._year_counts.get(key)
        self.years.set_counts(counts)
        # The numbers kept, within this year's years (all of them: every year).
        chosen = self._normal(self._range)
        if chosen != self._range:
            self._change_range(chosen, record=False)
        else:
            self.years.set_range(self._range)

    # -- the Analytics workspace's hooks ----------------------------------------------------------
    def set_filters(self, filters: AnalyticsFilters) -> None:
        if filters == self._filters:
            return
        self._filters = filters
        self._advance("filters")
        # Different filters can produce the same mark key and count for different tracks.
        self._exact = None
        self._cache.clear()
        self._artists = None
        self._clear_picks()
        if self._shown_once:
            self._load_years()
            self.load_current()

    def _discard_extra_read(self) -> None:
        view = self._generation_view
        if view is not None and view in EXTRA_VIEWS:
            self._wanted.pop(view, None)
            self._advance("extra_view")

    def hideEvent(self, event: QHideEvent) -> None:
        # Minimizing sends a spontaneous hide. Restore keeps this tab and does not call
        # shown(), so the pending figure still has to lift its loading veil.
        if not event.spontaneous() or not self.window().isMinimized():
            self._discard_extra_read()
        super().hideEvent(event)

    def shown(self) -> None:
        """The tab was opened: build the current view and read its figure (cached when fresh)."""

        self._shown_once = True
        self._load_years()
        self._view_changed()
        self._arm_poll()  # review T1016h: a failure still shown polls again

    def mark_stale(self) -> None:
        self._advance("library")
        self._cache.clear()
        self._year_counts.clear()
        self._artists = None
        # A read begun before the write stays in flight under its generation: asking for its
        # view again reads again (the library changed since it began), and its answer or
        # failure is the replaced read's (review T1016d: it never touches the shown chart).
        # The selection is counted again from the written library: on a view that draws,
        # its cells take the redrawn figure's (with their new tracks); elsewhere it is counted.
        self._exact = None
        if any(pick.marks for pick in self.selection.picks()) and self._draws(self.current_view()):
            self._rebind_why.add("library")
            self._show_selection()
        elif len(self.selection) and not self._rebind_pending:
            self._count_timer.start()
        for hook in self.stale_hooks:
            hook()
        if self.isVisible() and self._shown_once:
            self._load_years()
            self.load_current()

    def refresh(self) -> None:
        # 0.8.64: Refresh also sees a new read of the plays (or one Plex refused).
        self.check_plays()
        view = self.current_view()
        state = self._state(view)
        if state is not None:
            self._cache.pop((view, state), None)
        self.load_current()

    def _try_again(self) -> None:
        """The banner's Try again: the very action it reports. 0.8.64 (reviews T1016f,
        T1016g): a failed artist search searches its own text again and a failed opening
        opens its pick again (never the newest request, and the chart is not read again for
        them); a failed figure is read again, as Refresh does."""

        failure = self._failure
        if failure is not None and failure.retry is not None:
            failure.retry()
            return
        self.refresh()

    def shutdown(self) -> None:
        self._closed = True
        self._wanted.clear()
        played = self._cards.get("played")
        if played is not None and isinstance(played.content, OwnedPlayedView):
            played.content.shutdown()
        self._count_timer.stop()
        self._status_poll.stop()
        self._runner.discard()
        self._count_runner.discard()
        self._music_runner.discard()
        self._years_runner.discard()
        self._played_runner.discard()
        self._server_runner.discard()
        self._open_runner.discard()
        shutdown = getattr(self.covers, "shutdown", None)
        if callable(shutdown):
            shutdown()

    @property
    def reading(self) -> bool:
        return self._runner.busy

    # -- reads ------------------------------------------------------------------------------------
    def _swarm_axis(self) -> float:
        card = self._cards.get("every")
        chart = None if card is None else chart_of(card.content)
        width = self.scroll_area.viewport().width() - 40
        if isinstance(chart, GenreSwarm):
            return float(chart.axis_width(max(width, chart.width())))
        return float(max(400.0, width - 300))

    def _grouping(self) -> str:
        card = self._cards.get("band")
        if card is not None and isinstance(card.content, BandEvolutionView):
            return card.content.grouping_value()
        return "genre"

    def _state(self, view: str) -> tuple[object, ...] | None:
        span = self.year_span(view)
        if view == "stream":
            return (self._query(view, top=SUBGENRE_SERIES), self.mode("stream"))
        if view == "lifecycle":
            return (self._query(view, top=LIFECYCLE_MAX),)
        if view == "decades":
            query = self._query(view, granularity="decade", top=GRID_ROWS - 1)
            return (query, self.mode("decades"))
        if view == "names":
            return (self._filters,)
        if view == "fingerprints":
            return (self._filters, span, self._fingerprint_pins)
        if view == "moodtempo":
            return (
                self._filters,
                view,
                span,
                self.mode(view),
                self._mood_across,
                self._mood_box,
            )
        if view == "keywheel":
            return (self._filters, view, span)
        if view == "played":
            level = str(self.level.currentData())
            return (
                self._filters,
                level,
                self.played_chosen(),
                _played_account(self),
                span,
                self._play_period,
            )
        if view == "families":
            return (self._query(view, level="families"),)
        if view == "every":
            # The packing width the read was asked for (0: the shown width when it was asked),
            # so a scroll bar coming or going meanwhile does not leave the figure unshown.
            return (self._filters, round(self._swarm_width, -1), span)
        if view == "band":
            basis = self.view_basis(view)
            return (
                self._filters,
                tuple(self._band_keys),
                self._grouping(),
                basis,
                span,
            )
        return None

    def _work(self, view: str) -> Callable[[], object] | None:
        source = self.source
        years = self._years_of(view)
        if view == "stream":
            query = self._query(view, top=SUBGENRE_SERIES)
            mode = "expand" if self.mode("stream") == "share" else "wiggle"
            return lambda: prepare_stream(source.timeline(query), mode)
        if view == "names":
            filters = self._filters
            return lambda: source.names(filters)
        if view == "fingerprints":
            filters = self._filters
            pins = self._fingerprint_pins
            return lambda: source.fingerprints(filters, years=years.get("years"), pins=pins)
        if view == "moodtempo" and self.mode(view) != "grid":
            mood_map = getattr(source, "mood_map", None)
            if callable(mood_map):
                axis, across = cast(MoodAxis, self.mode(view)), self._mood_across
                filters, box = self._filters, self._mood_box
                if box is not None and (box.axis, box.across) != (axis, across):
                    box = None

                def read_map() -> object:
                    figure = mood_map(filters, axis, across=across, box=box, **years)
                    if figure.tracks:
                        return figure
                    grid = source.fact_grid(filters, "mood", **years)
                    return replace(grid, note=f"{map_note(figure)} {grid.note}".strip())

                return read_map
        if view in {"moodtempo", "keywheel"}:
            filters, rows_by = self._filters, "key" if view == "keywheel" else "mood"
            return lambda: source.fact_grid(filters, rows_by, **years)
        if view == "played":
            filters, level = self._filters, str(self.level.currentData())
            account = _played_account(self)
            period = self._play_period
            if self.played_chosen():
                # Only a range of years played excludes plays without dates.
                ranged: dict[str, Any] = dict(years)
                if period == "last_12_months":
                    ranged["period"] = period
                return lambda: source.played_by_year(filters, level, account, **ranged)
            # Whose plays only when one is chosen, the years only with a range (an older
            # source without them still shows the setting's plays over every year).
            options: dict[str, Any] = dict(years)
            if account is not None:
                options["account"] = account
            if period == "last_12_months":
                options["period"] = period
            return lambda: source.owned_played(filters, level, **options)
        if view == "lifecycle":
            query = self._query(view, top=LIFECYCLE_MAX)
            return lambda: prepare_lifecycle(source.timeline(query))
        if view == "decades":
            query = self._query(view, granularity="decade", top=GRID_ROWS - 1)
            per_row = self.mode("decades") == "row"
            return lambda: prepare_grid(source.timeline(query), per_row)
        if view == "families":
            query = self._query(view, level="families")
            return lambda: prepare_multiples(source.timeline(query))
        if view == "every":
            filters, measure = self._filters, str(self.measure.currentData())
            width = self._swarm_width or self._swarm_axis()
            return lambda: prepare_swarm(source.every_genre(filters, measure, **years), width)
        if view == "band":
            return self._band_work()
        return None

    def _band_work(self) -> Callable[[], object] | None:
        keys = tuple(self._band_keys)
        if not any(keys):
            return None
        grouping = self._grouping()
        basis = self.view_basis("band")
        filters = self._filters
        source = self.source
        ranged = self._years_of("band")

        def work() -> object:
            # Both artists in one read, on one year scale (side by side, comparable).
            bands = [
                source.band(key, filters, grouping, basis, **ranged) if key else None
                for key in keys
            ]
            spans: list[tuple[int, int]] = []
            for band in bands:
                if band is None:
                    continue
                known = [a.year for a in band.albums if a.year] + [
                    s.year for s in band.songs if s.year
                ]
                if known:
                    spans.append((min(known), max(known)))
            years = (
                (min(span[0] for span in spans), max(span[1] for span in spans))
                if len(spans) > 1
                else None
            )
            return BandFigures(
                tuple(
                    None if band is None else prepare_band(band, grouping, years) for band in bands
                )
            )

        return work

    def load_current(self) -> None:
        if self._closed:
            return
        view = self.current_view()
        spec = self._specs[view]
        if spec.load is not None:
            # Another part's view reads its own figures.
            card = self._cards.get(view)
            if card is not None and spec.load_years:
                basis = self.view_basis(view)
                spec.load(card.content, self._filters, basis=basis, years=self.year_span(view))
            elif card is not None:
                spec.load(card.content, self._filters)
            return
        if view == "band":
            self._load_band()
            return
        self._load(view)

    def _load(self, view: str) -> None:
        if "check" in self._plays_failures and self._needs_plays_check(view):
            self._hide_plays_figure(view)
            return
        state = self._state(view)
        work = self._work(view)
        card = self._cards.get(view)
        if state is None or work is None or card is None:
            return
        cached = self._cache.get((view, state))
        if cached is not None:
            self._apply(view, cached, state, self._generation)
            return
        card.set_loading(True)
        if view == self.current_view():
            self._set_status(msg.GTIME_READING())
        flight = self._in_flight
        if (
            flight is not None
            and flight[:2] == (view, state)
            and self._holds(flight[2], *self._figure_inputs(view, state))
        ):
            return  # already being read (the tab opening and the view shown both asked)
        if not self._background():
            started = time.perf_counter()
            try:
                figure = work()
            except Exception as exc:  # shown as a banner, never a completion message
                self._show_error(str(exc) or type(exc).__name__, view)
                self._abandon_rebind()
                return
            self._accept(
                _Read(view, state, figure, time.perf_counter() - started, self._generation)
            )
            return
        self._wanted[view] = (state, work)
        self._start_next()

    def _start_next(self) -> None:
        if self._closed or self._runner.busy or not self._wanted:
            return
        current = self.current_view()
        view = current if current in self._wanted else next(iter(self._wanted))
        state, work = self._wanted.pop(view)
        generation = self._generation
        self._in_flight = (view, state, generation)
        if view in {"artists", "search"}:

            def answer(_progress: object) -> object:
                # 0.8.64 (review T1016f): the answer carries the generation its read began
                # under, as its flight does (not the one it was queued under): a request queued
                # before a library write and read after it reads the written library.
                found = _built(work)
                return (
                    replace(found, generation=generation) if isinstance(found, _Artists) else found
                )

            self._runner.start(f"genres:{view}", answer)
            return

        # Build display notes in the same catalog as the view that requested them.
        catalog = current_catalog()

        def run(_progress: object) -> object:
            started = time.perf_counter()
            with using_catalog(catalog):
                figure = _built(work)
            return _Read(view, state, figure, time.perf_counter() - started, generation)

        self._runner.start(f"genres:{view}", run)

    def _on_read(self, _phase: str, result: object) -> None:
        self._in_flight = None
        if self._closed:
            return
        if isinstance(result, _Read):
            self._accept(result)
        elif isinstance(result, _Artists):
            self._artists_read(result)
        self._start_next()

    def _on_failed(self, phase: str, message: str) -> None:
        flight, self._in_flight = self._in_flight, None
        if self._closed:
            return
        view = self.current_view()
        read = None if flight is None else flight[0]
        if flight is not None and (
            not self._still_wanted(flight) or (read != "search" and _shown_by(flight[0]) != view)
        ):
            # 0.8.64 (reviews T1016c, T1016d): a read a newer request replaced (another
            # range, a library write), or one of a chart no longer shown, failed: nothing it
            # stood for is shown, so no banner, the shown chart keeps its veil, and the
            # selection waits for the newer read.
            self._start_next()
            return
        if flight is not None and read == "search":
            # 0.8.64 (reviews T1016e, T1016g): a search failing leaves the figure as it is; its
            # Try again searches that very text (kept with the band view while another is
            # shown).
            state = flight[1]
            text = str(state[1]) if isinstance(state, tuple) and len(state) == 3 else ""
            self._show_error(message, "band", read="search", retry=lambda: self._band_search(text))
        elif read == "artists":
            # 0.8.64 (review T1016e): the band view's artists come before its figure for new
            # choices, so their failure leaves a figure drawn for other choices unavailable.
            self._show_error(message, "band", read=read)
        else:
            self._show_error(message, view)
        if phase == f"genres:{view}" and view not in self._wanted:
            self._abandon_rebind()  # the redraw a waiting selection waited for failed
        self._start_next()

    def _still_wanted(self, flight: tuple[str, object, int]) -> bool:
        """Whether a read begun as ``flight`` (view, state, generation) is still the one its
        view would ask for now: the same state, and nothing it depends on changed since."""

        view, state, generation = flight
        if view == "artists":
            # 0.8.64 (review T1016e): the band view's artists for its scope now (its filter row
            # and range), begun since the last library write.
            wanted: object = ("artists", self._filters, self._years_of("band"))
            return state == wanted and self._holds(generation, "library")
        if view == "search":
            # The band view's latest search, for its scope now (a newer search replaces it).
            scope = state[2] if isinstance(state, tuple) and len(state) == 3 else None
            return (
                state == self._search_wanted
                and scope == self._band_scope()
                and self._holds(generation, "library")
            )
        if view not in self._specs:
            return True
        return state == self._state(view) and self._holds(
            generation, *self._figure_inputs(view, state)
        )

    def _accept(self, read: _Read) -> None:
        if not self._holds(read.generation, *self._figure_inputs(read.view, read.state)):
            # Read before the library (or the plays it counts) changed: never kept; the view
            # asked again when that changed.
            return
        self._cache.pop((read.view, read.state), None)
        if not figure_unreadable(read.figure):
            # 0.8.64 (review T1016g): a figure whose plays couldn't be read is drawn (its note
            # says so) but never kept: the view reads it again until they can be.
            self._cache[(read.view, read.state)] = read.figure
        while len(self._cache) > FIGURE_CACHE:
            self._cache.pop(next(iter(self._cache)))
        times = self.timings.setdefault(read.view, ViewTimes())
        times.read = read.seconds
        if read.state == self._state(read.view):
            self._apply(read.view, read.figure, read.state, read.generation)

    def _apply(self, view: str, figure: object, state: object, generation: int) -> None:
        card = self._cards.get(view)
        if card is None:
            return
        if (
            view == "moodtempo"
            and isinstance(figure, FactGridFigure)
            and self.mode(view) != "grid"
            and callable(getattr(self.source, "mood_map", None))
        ):
            self._forget_mood_box()
            self._modes[view], self._mood_across = "grid", "tempo"
            if view == self.current_view():
                self.mode_switch.set_value("grid", quiet=True)
                self.across_switch.set_value("tempo", quiet=True)
            state = self._state(view)
        self._drawn[view] = (state, generation)
        # 0.8.64 (reviews T1016g, T1016h): a figure whose plays couldn't be read is read again
        # at every poll (and hides Owned & played's charts meanwhile); one that read them, or
        # counts none, ends its view's failure.
        self._set_plays_failure(f"view:{view}", figure_failed(figure), drawn=view)
        started = time.perf_counter()
        # Every chart of the card lays out once, after its figure, note, legend and height.
        held = [chart for chart in card.findChildren(GenreChart)]
        with ExitStack() as stack:
            for chart in held:
                stack.enter_context(chart.layout_held())
            self._apply_held(view, figure, card, started)
        self._rebind_selection(view)
        if view == "fingerprints":
            self._select_pinned(card)
        # The step includes the one layout made as the charts were released.
        times = self.timings.get(view)
        if times is not None and times.steps:
            times.applied = time.perf_counter() - started
            times.steps[-1] = times.applied
            times.worst_step = max(times.worst_step, times.applied)

    def _apply_held(self, view: str, figure: object, card: ViewCard, started: float) -> None:
        body = card.content
        chart: GenreChart | None
        note = ""
        if isinstance(body, BandEvolutionView) and isinstance(figure, BandFigures):
            for band_chart, band_figure in zip(body.charts, figure.figures, strict=False):
                if band_figure is not None or band_chart is body.charts[1]:
                    band_chart.set_figure(band_figure)
            chart = body.charts[0]
        elif isinstance(body, LifecycleView) and isinstance(figure, LifecycleFigure):
            body.set_figure(figure)
            chart = body.chart
            note = figure.timeline.display_note
        elif isinstance(body, OwnedPlayedView) and self._plays_failures:
            # 0.8.64 (review T1016h): a read of the plays failed: no chart (All time or By year
            # played), the line naming whose in its place.
            body.set_charts_hidden(True, figure)
            card.table.set_model(TableModel((), (), ()))
            card.table.setEnabled(False)  # review T1016i: no old row of its table opens
            chart = body.chart
            note = self.plays_failed()
        else:
            if isinstance(body, OwnedPlayedView):
                body.set_charts_hidden(False)
                card.table.setEnabled(True)
            chart = chart_of(body)
            own = isinstance(body, (OwnedPlayedView, FingerprintsView, MoodTempoView))
            setter = getattr(body if own else chart, "set_figure", None)
            if callable(setter):
                setter(figure)
            if isinstance(chart, KeyWheelChart):
                chart.set_numbers(self.mode(view) == "numbers")
            note = figure_note(figure)
        if isinstance(figure, MoodMapFigure) and figure.selection and view == self.current_view():
            selected = selection_pick(figure.selection)
            if self._pending_mood_box == figure.selection.box:
                self._pending_mood_box = None
                if selected.tracks:
                    self.selection.select_only(selected)
            else:  # the box read again: its picks, and its families', as they are now
                drawn = {pick.key: pick for pick in (selected, *family_picks(figure.selection))}
                self.selection.set_picks(
                    [drawn.get(pick.key, pick) for pick in self.selection.picks()]
                )
        card.set_figure_note(note)
        timeline = getattr(figure, "timeline", None)
        if isinstance(timeline, GenreTimeline) and timeline.families:
            self._family_order = timeline.families
        if chart is not None:
            # 0.8.64 (review T1016g): plays that couldn't be read draw no figure: the chart
            # says so in its place (never an empty chart, a zero or an empty year).
            chart.set_unavailable(note if figure_unreadable(figure) else "")
            for each in charts_of(body):
                each.set_selected_keys(self.selection.keys())
            # Two artists: both artists' genres, each once.
            self._set_legend(card)
            if card.showing_table():
                card.table.set_model(
                    chart.table_model(), self.selection.keys(), self._swatches(chart)
                )
            self._watch_paint(view, chart)
        card.set_loading(False)
        # 0.8.64 (review T1016e): only the shown view's figure answers for the banner and the
        # status; a chart drawn out of sight never takes the shown chart's failure and its Try
        # again away. Review T1016g: it ends only its own figure's failure (a failed search
        # or opening of this view keeps its banner and Try again).
        shown = view == self.current_view()
        if shown:
            failure = self._failure
            if failure is not None and failure.read not in {"search", "music", "open"}:
                self._hide_error()
            self._offer_height()
        times = self.timings.setdefault(view, ViewTimes())
        times.applied = time.perf_counter() - started
        times.steps.append(times.applied)
        times.worst_step = max(times.worst_step, times.applied)
        if shown:
            self._set_status(
                msg.GTIME_ELAPSED(
                    seconds=display_number(times.read, decimals=1)
                    if viewing_draft()
                    else f"{times.read:.1f}"
                )
                if times.read
                else ""
            )

    def _watch_paint(self, view: str, chart: GenreChart) -> None:
        # The first paint after a figure: timed by an event filter on the chart.
        self._paint_started[view] = time.perf_counter()
        chart.removeEventFilter(self)
        chart.installEventFilter(self)
        chart.setProperty("genresView", view)

    def _offer_height(self) -> None:
        """The shown chart fills the panel's free height (under its note and legend)."""

        card = self._cards.get(self.current_view())
        if card is None:
            return
        chart = chart_of(card.content)
        if chart is None:
            return
        spare = 16
        if card.legend.isVisibleTo(card):
            spare += card.legend.height() + 8
        if card.figure_note.isVisibleTo(card):
            spare += card.figure_note.sizeHint().height() + 8
        room = max(0, self.scroll_area.viewport().height() - spare)
        if isinstance(card.content, (OwnedPlayedView, FingerprintsView, MoodTempoView)):
            card.content.set_available_height(room)
        else:
            chart.set_available_height(room)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize and watched is self.scroll_area.viewport():
            self._offer_height()
        if event.type() == QEvent.Type.Paint and isinstance(watched, GenreChart):
            view = str(watched.property("genresView") or "")
            if view in self._paint_started:
                started = time.perf_counter()
                watched.removeEventFilter(self)
                handled = watched.event(event)
                painted = time.perf_counter() - started
                times = self.timings.setdefault(view, ViewTimes())
                times.painted = painted
                times.steps.append(painted)
                times.worst_step = max(times.worst_step, painted)
                self._paint_started.pop(view, None)
                return handled
        return super().eventFilter(watched, event)

    def _drawn_current(self, view: str) -> bool:
        """Whether a card shows the figure its view's controls ask for now: drawn for the
        current state, and nothing it depends on changed since."""

        drawn = self._drawn.get(view)
        if drawn is None:
            return False
        state, generation = drawn
        return state == self._state(view) and self._holds(
            generation, *self._figure_inputs(view, state)
        )

    def _show_error(
        self,
        message: str,
        view: str,
        *,
        read: str | None = None,
        retry: Callable[[], None] | None = None,
    ) -> None:
        """The banner with Try again for a failed read of ``view``. 0.8.64 (review T1016d):
        the card of a failed figure (``read`` None: ``view``'s own; "artists": the band
        view's) leaves its loading state: unveiled, and enabled only when it shows the figure
        its controls ask for (else it stays disabled, so the old figure can't open its marks).

        Review T1016e: ``read`` names what failed when it is not ``view``'s figure (the band
        view's "artists" or "search"), so a later answer of that read ends the banner. Review
        T1016g: ``retry`` is what Try again does (a search: that very text again)."""

        card = self._cards.get(view) if read in {None, "artists"} else None
        if card is not None:
            if view not in self._specs or self._drawn_current(view):
                card.set_loading(False)
            else:
                card.set_unavailable()
        self._show_failure(_Failure(message, read or view, view, retry, self._generation))

    def _show_failure(self, failure: _Failure) -> None:
        """The banner for ``failure``, with its own Try again. 0.8.64 (review T1016g): a
        failed search or opening of a view not shown now is kept with that view (shown when it
        is); a figure's failure there is read again when its view is shown."""

        if failure.view and failure.view != self.current_view():
            if failure.read in {"search", "music"}:
                self._kept[failure.view] = failure
            return
        self._set_status("")
        if failure.plays:
            reason = (
                msg.GTIME_PLEX_UNREAD()
                if failure.message == PLAYS_UNREAD
                else failure.message[:300].rstrip(".")
            )
            text = msg.GTIME_RETRY_LATER(reason=reason)
        else:
            text = msg.GTIME_READ_ERROR(reason=failure.message[:300])
        self.error_label.setText(text)
        self._failure = failure
        self.error_banner.show()

    def _follow_view(self, view: str) -> None:
        """0.8.64 (review T1016g): the banner follows the view its failure belongs to. Another
        view shown: a failed search or opening is kept with its own view (its Try again would
        act on that view), a figure's failure leaves (it is read again when its view is
        shown); ``view`` shown again: its kept failure comes back while what it failed for
        still stands."""

        failure = self._failure
        if failure is not None and failure.view != view:
            if failure.read in {"search", "music"}:
                self._kept[failure.view] = failure
            self._hide_error()
        kept = self._kept.pop(view, None)
        if (
            kept is not None
            and self._failure is None
            and self._holds(kept.generation, *kept.inputs)
        ):
            self._show_failure(kept)

    def _hide_error(self, read: str | None = None) -> None:
        """No banner: whatever failed (``read`` None), or only a failure of ``read`` (shown or
        kept with its view)."""

        if read is not None:
            self._kept = {view: kept for view, kept in self._kept.items() if kept.read != read}
            if self._failure is None or self._failure.read != read:
                return
        self._failure = None
        self.error_banner.hide()

    # -- the fingerprints' search and pinned cards -------------------------------------------------
    def _music_scope(self) -> tuple[object, ...]:
        """What the search finds music for: the filter row and the fingerprints' years."""

        return (self._filters, self.year_span("fingerprints"))

    def _music_search(self, text: str) -> None:
        """Find the library's artists, albums and songs that answer ``text``."""

        self._music_wanted = text
        if self._music_runner.busy:
            return  # the latest text is searched when this one is done
        self._music_asked = text
        filters, source = self._filters, self.source
        years = self._years_of("fingerprints")
        scope, generation = self._music_scope(), self._generation

        catalog = current_catalog()

        def search(_progress: object = None) -> _Music:
            with using_catalog(catalog):
                return _Music(text, source.find_music(text, filters, **years), scope, generation)

        if self._background():
            self._music_runner.start("genres:music", search)
            return
        try:
            found = search()
        except Exception as exc:  # shown as a banner, never a completion message
            self._music_failed("", str(exc) or type(exc).__name__)
            return
        self._music_found("", found)

    def _music_found(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, _Music):
            return
        if (
            result.text != self._music_wanted
            or result.scope != self._music_scope()
            or not self._holds(result.generation, "library")
        ):
            self._music_search(self._music_wanted)
            return
        self._hide_error("music")
        card = self._cards.get("fingerprints")
        if card is not None and isinstance(card.content, FingerprintsView):
            card.content.search.set_matches(result.text, result.found)

    def _music_failed(self, _phase: str, message: str) -> None:
        if self._closed:
            return
        text = self._music_wanted
        if text != self._music_asked:
            self._music_search(text)  # a later text waits: only its own answer counts
            return
        card = self._cards.get("fingerprints")
        if card is not None and isinstance(card.content, FingerprintsView):
            card.content.search.fail()
        self._show_error(
            message, "fingerprints", read="music", retry=lambda: self._music_again(text)
        )

    def _music_again(self, text: str) -> None:
        self._hide_error("music")
        card = self._cards.get("fingerprints")
        if card is not None and isinstance(card.content, FingerprintsView):
            card.content.search.ask_again(text)

    def _pin_fingerprint(self, pin: object) -> None:
        """Pin an artist's, an album's or a song's artist's fingerprint first, and select it."""

        if not isinstance(pin, FingerprintPin):
            return
        others = [item for item in self._fingerprint_pins if item != pin]
        self._fingerprint_pins = (pin, *others)[:MAX_PINNED]
        self._select_pin = True
        self._load("fingerprints")

    def _unpin_fingerprint(self, key: object) -> None:
        """Remove a pinned card (its pick key), and every pin that drew it."""

        card = self._cards.get("fingerprints")
        chart = None if card is None else chart_of(card.content)
        figure = chart.figure if isinstance(chart, FingerprintsChart) else None
        if figure is None or len(figure.pinned) != len(self._fingerprint_pins):
            return
        self._fingerprint_pins = tuple(
            pin
            for pin, drawn in zip(self._fingerprint_pins, figure.pinned, strict=True)
            if drawn.pick_key != key
        )
        self._select_pin = False
        self._load("fingerprints")

    def _select_pinned(self, card: ViewCard) -> None:
        """The card just pinned is selected, at the top of the board."""

        if not self._select_pin or not isinstance(card.content, FingerprintsView):
            return
        self._select_pin = False
        pinned = card.content.chart.pinned()
        pick = pinned[0].pick() if pinned else None
        if pick is not None:
            # Not as a click: a click on the one selected artist clears the selection.
            self.selection.select_only(pick)
        if pinned:
            self.scroll_area.verticalScrollBar().setValue(0)

    # -- the band view ----------------------------------------------------------------------------
    def _load_band(self) -> None:
        card = self._cards.get("band")
        if card is None:
            return
        wanted_key = self._band_scope()
        if self._artists is not None and self._artists_key != wanted_key:
            self._artists = None
        if self._artists is None:
            filters = self._filters
            source = self.source
            years = self._years_of("band")
            self._artists_key = wanted_key
            generation = self._generation

            def read_artists() -> _Artists:
                return _Artists("", source.artists(filters, **years), wanted_key, generation)

            if not self._drawn_current("band"):
                # 0.8.64 (review T1016e): the figure for these choices is read once their
                # artists are: meanwhile (and if that read fails) the figure drawn for other
                # choices can't open its marks against the controls shown now.
                card.set_loading(True)
                self._set_status(msg.GTIME_READING())
            if not self._background():
                try:
                    found = read_artists()
                except Exception as exc:  # shown as a banner, never a completion message
                    self._show_error(str(exc) or type(exc).__name__, "band", read="artists")
                    return
                self._artists_read(found)
                return
            # The latest request replaces a queued one (two quick range edits: one read, the
            # second's); the one in flight for these very choices is not asked again.
            state = ("artists", filters, years)
            flight = self._in_flight
            if (
                flight is None
                or flight[:2] != ("artists", state)
                or not self._holds(flight[2], "library")
            ):
                self._wanted["artists"] = (state, read_artists)
                self._start_next()
            return
        if any(self._band_keys):
            self._load("band")

    def _band_scope(self) -> tuple[object, ...]:
        """What the band view's artists are read for: the filter row and its year range."""

        return (self._filters, self.year_span("band"))

    def _artists_read(self, found: _Artists) -> None:
        if found.scope != self._band_scope():
            return  # read for an earlier filter row or range: the newer request follows
        if not self._holds(found.generation, "library"):
            return  # read before a library write: the view asks again when it is shown
        card = self._cards.get("band")
        view = card.content if card is not None else None
        if found.text:
            # A search's answer: its artists join the suggestions. 0.8.64 (review T1016e):
            # only the latest search's (a newer one replaced it), and it ends an earlier
            # search's failure.
            if self._search_wanted != ("search", found.text, found.scope):
                return
            self._hide_error("search")
            if isinstance(view, BandEvolutionView):
                view.add_artists(found.artists)
            return
        self._artists = found.artists
        self._hide_error("artists")
        if isinstance(view, BandEvolutionView):
            view.set_artists(found.artists)
        if any(self._band_keys):
            self._load("band")
        else:
            self._band_auto_pick()
        if card is not None and self._band_work() is None:
            # No artist to draw: the view's search is usable, and its reading is done
            # (0.8.64, review T1016f).
            card.set_loading(False)
            if self.current_view() == "band":
                self._set_status("")

    def _band_search(self, text: str) -> None:
        """Suggest the Library's artists whose name contains ``text`` (read on the worker)."""

        filters = self._filters
        source = self.source
        years = self._years_of("band")
        scope = self._band_scope()
        generation = self._generation
        if not text.strip():
            return

        def search() -> _Artists:
            return _Artists(text, source.search_artists(text, filters, **years), scope, generation)

        state = ("search", text, scope)
        # 0.8.64 (review T1016e): the latest search; an earlier one's answer is dropped.
        self._search_wanted = state
        if not self._background():
            try:
                found = search()
            except Exception as exc:  # shown as a banner, never a completion message
                self._show_error(
                    str(exc) or type(exc).__name__,
                    "band",
                    read="search",
                    retry=lambda: self._band_search(text),
                )
                return
            self._artists_read(found)
            return
        self._wanted["search"] = (state, search)
        self._start_next()

    def _band_auto_pick(self) -> None:
        # The largest artist until the user picks one, so the view is never empty.
        if not self._band_keys[0] and self._artists:
            # The largest artist, never a compilation's "Various Artists".
            first = next(
                (
                    a
                    for a in self._artists
                    if a.name.casefold() not in {"various artists", "various", "va"}
                ),
                self._artists[0],
            )
            card = self._cards.get("band")
            if card is not None and isinstance(card.content, BandEvolutionView):
                card.content.search.setText(first.name)
            self._band_keys[0] = first.key
            self._load("band")

    def _band_wanted(self, slot: int, key: str) -> None:
        self._band_keys[slot] = key
        self._clear_picks()
        self._load("band")

    def _band_regroup(self) -> None:
        if any(self._band_keys):
            self._clear_picks()
            self._load("band")

    # -- the swarm's packing follows its width ----------------------------------------------------
    def _swarm_width_changed(self, width: float) -> None:
        if abs(width - self._swarm_width) > 24:
            self._swarm_width = width
            self._swarm_timer.start()

    def _repack_swarm(self) -> None:
        if self.current_view() == "every":
            started = time.perf_counter()
            self._load("every")
            times = self.timings.setdefault("every", ViewTimes())
            times.relayout = time.perf_counter() - started

    # -- picks and the selection ------------------------------------------------------------------
    def _picked(self, pick: Pick, additive: bool) -> None:
        if additive:
            self.selection.toggle(pick)
        elif self.selection.keys() == {pick.key}:
            self._clear_picks()
        else:
            self.selection.select_only(pick)

    def _opened(self, pick: Pick) -> None:
        # A double-click (or Enter with nothing selected) opens that one mark's tracks.
        self.open_pick(pick)

    def open_pick(self, pick: Pick) -> None:
        """Open one pick's tracks in Library. 0.8.64: a pick counted from the plays opens by
        its marks, as Show N tracks does (the data layer gives the tracks it counted)."""

        if self._plays_failures and self.current_view() == "played":
            return  # review T1016i: Owned & played's charts are hidden: nothing of them opens
        sequence = self._next_opening()
        if pick.marks and self._source_marks and _needs_plays(pick):
            self._open_by_marks(pick, sequence)
            return
        if pick.drill is not None:
            self._emit_opening(pick.drill, sequence)

    def _next_opening(self) -> int:
        """The next Library opening's number: any opening still waiting is superseded."""

        self._open_sequence = next(_OPENINGS)
        return self._open_sequence

    def _emit_opening(self, drill: Drill, sequence: int) -> None:
        self.drill_requested.emit({**drill, "chart": SECTION_TITLE, "sequence": sequence})

    def _open_by_marks(self, pick: Pick, sequence: int, *, navigate: bool = True) -> None:
        source, filters, level = self.source, self._filters, self._level()
        marks, label = list(pick.marks), pick.label
        # 0.8.64: a played mark opens the tracks its figure drew, as Show tracks does (passed
        # only when it has them).
        from beatneat.domain.analytics import played_from_drill

        drawn: dict[str, Sequence[int]] = dict(played_from_drill(pick.drill)) if pick.drill else {}
        drawn_args: tuple[dict[str, Sequence[int]], ...] = (drawn,) if drawn else ()
        opening = _Opened(
            None,
            pick.drill,
            sequence,
            self._generation,
            view=self.current_view(),
            pick=pick,
            navigate=navigate,
        )
        self._opening = opening

        def work(_progress: object) -> object:
            try:
                with long_lived_build():
                    found = source.selection(marks, filters, label, level, *drawn_args)
            except (PlaysUnreadable, PlexPlaysUnreadable) as exc:
                # 0.8.64 (review T1016g): the plays behind the mark couldn't be read: never an
                # empty Library list, the banner says so.
                words = str(exc) if isinstance(exc, PlaysUnreadable) else ""
                return replace(opening, error=words or PLAYS_UNREAD, plays=True)
            except Exception as exc:  # reported with the opening (Try again opens it again)
                return replace(opening, error=str(exc) or type(exc).__name__)
            return replace(opening, found=found)

        if not self._background():
            self._open_counted(work(None))
            return

        def start() -> None:
            self._open_runner.start("genres:open", work)

        self._open_runner.replace_when_idle(start)

    def _open_failed(self, message: str) -> None:
        """The opening's worker itself failed: the latest opening's failure."""

        opening = self._opening
        if opening is not None:
            self._open_counted(replace(opening, error=message or msg.GTIME_UNREAD()))

    def _open_counted(self, result: object) -> None:
        if not isinstance(result, _Opened) or self._closed:
            return
        if result.sequence != self._open_sequence:
            return  # a newer opening: never lands
        if not self._holds(result.generation, *_INPUTS):
            # What it opened changed meanwhile (review T1016h: the mode, the view, the year or
            # anything else): it never lands, nor does its failure.
            return
        if result.error:
            # 0.8.64 (reviews T1016g, T1016h): a failed opening's banner and Try again (that
            # very pick) stay until anything changes; meanwhile the status poll checks whether
            # it can be opened (without opening Library).
            pick = result.pick
            sequence = result.sequence
            retry = None if pick is None else (lambda: self.open_pick(pick))
            recheck = (
                None
                if pick is None
                else (lambda: self._open_by_marks(pick, sequence, navigate=False))
            )
            failure = _Failure(
                result.error,
                "open",
                result.view,
                retry,
                result.generation,
                plays=result.plays,
                recheck=recheck,
            )
            self._show_failure(failure)
            self._arm_poll()
            return
        self._hide_error("open")  # it can be opened (again)
        if not result.navigate:
            return  # the poll's check: Library is opened only by the user
        drill = result.found[0] if result.found is not None else result.fallback
        if drill is not None:
            self._emit_opening(drill, result.sequence)

    def selection_plan(self) -> SelectionPlan:
        """How the selected marks open together, and how many tracks that is:

        * every mark has the data layer's marks: ``reads.selection`` opens their union and
          counts it exactly (on the worker; ``exact`` is None until it answers);
        * every mark knows its tracks (the band view): those tracks, each once (at most
          ``MAX_FACETS``);
        * every mark has a drill-down (no data layer): the facets together, each once;
        * otherwise they cannot open together (a time chart's genre beside a song)."""

        picks = self.selection.picks()
        if not picks:
            return SelectionPlan("none", None, 0)
        labels = [pick.label for pick in picks]
        more = f" and {len(labels) - 3:,} more" if len(labels) > 3 else ""
        label = ", ".join(labels[:3]) + more
        if self._rebind_pending:
            # Cells kept through a range change wait for the redrawn figure's marks.
            return SelectionPlan("counting", None, self.selection.track_count(), label)
        if all(pick.marks for pick in picks) and self._source_marks:
            exact = self._exact
            if exact is not None and exact[0] == self.selection.identity():
                return SelectionPlan("marks", exact[1], exact[2], label)
            return SelectionPlan("counting", None, self.selection.track_count(), label)
        if all(pick.track_ids for pick in picks):
            ids = sorted({track for pick in picks for track in pick.track_ids})
            if len(ids) > MAX_FACETS:
                return SelectionPlan("too_many", None, len(ids), label)
            facets = [{"dimension": "track", "value": str(track), "label": label} for track in ids]
            drill: Drill = {
                "kind": "library",
                "facet": facets[0],
                "facets": facets,
                "label": label,
                "level": "tracks",
            }
            return SelectionPlan("tracks", drill, len(ids), label)
        drills = [pick.drill for pick in picks if pick.drill is not None]
        if len(drills) == len(picks):
            combined = combine_drills(drills, label)
            if combined is None:
                return SelectionPlan("too_many", None, self.selection.track_count(), label)
            return SelectionPlan("drills", combined, self.selection.track_count(), label)
        return SelectionPlan("apart", None, 0, label)

    def selection_drill(self) -> Drill | None:
        return self.selection_plan().drill

    def open_selection(self) -> None:
        drill = self.selection_drill()
        if drill is not None:
            self._emit_opening(drill, self._next_opening())

    def effective_measure(self, view: str | None = None) -> str:
        """What ``view`` (the shown one by default) counts: plays under Played in (Count is
        greyed then), else the Count choice."""

        if self.view_basis(view) == "played":
            return "plays"
        return str(self.measure.currentData())

    def _level(self) -> str:
        spec = self._specs.get(self.current_view())
        if spec is not None and not spec.uses_measure:
            return "tracks"
        # 0.8.64: under Played in the selection lists tracks, whatever Count was before.
        measure = self.effective_measure()
        return measure if measure in {"albums", "artists"} else "tracks"

    def _styles_target(self, picks: Sequence[Pick]) -> tuple[str, frozenset[str], str] | None:
        """The family whose largest styles the panel lists: every pick a family's year, decade
        or whole (at the families level), all of one family."""

        if str(self.level.currentData()) != "families" or not picks:
            return None
        families = {pick.key[1] for pick in picks if len(pick.key) > 1}
        if len(families) != 1 or any(pick.kind not in {"cell", "genre"} for pick in picks):
            return None
        family = next(iter(families))
        if family not in self._family_order:
            return None
        if any(pick.kind == "genre" for pick in picks):
            return family, frozenset(), "year"
        grains = {pick.key[3] for pick in picks if len(pick.key) > 3}
        grain = "decade" if grains == {"decade"} else "year"
        chosen: set[str] = set()
        for pick in picks:
            if grain == "year" and pick.key[3] == "decade" and pick.key[2].isdigit():
                # A decade beside a year: its ten years.
                chosen.update(str(int(pick.key[2]) + offset) for offset in range(10))
            else:
                chosen.add(pick.key[2])
        periods = frozenset(chosen)
        return family, periods, grain

    def _count_selection(self) -> None:
        """Ask the data layer for the selection's drill-down and exact count, and the selected
        family's largest styles (on the selection's own worker)."""

        picks = self.selection.picks()
        if not picks or self._rebind_pending:
            return
        keys = self.selection.identity()
        generation = self._generation
        # Counted from the plays: a count begun before they moved is counted again.
        plays = any(_needs_plays(pick) for pick in picks)
        want_count = all(pick.marks for pick in picks) and self._source_marks
        marks = [mark for pick in picks for mark in pick.marks]
        # 0.8.64: a played mark's tracks as its figure drew them, so Show tracks opens what the
        # bars show (as opening one bar does), even after a newer read moved the plays.
        from beatneat.domain.analytics import played_from_drill

        drawn: dict[str, Sequence[int]] = {
            value: tracks
            for pick in picks
            if pick.drill
            for value, tracks in played_from_drill(pick.drill)
        }
        # Passed only when a mark has drawn tracks (a source may take the first four alone).
        drawn_args: tuple[dict[str, Sequence[int]], ...] = (drawn,) if drawn else ()
        plan = self.selection_plan()
        filters, level, source = self._filters, self._level(), self.source
        target = self._styles_target(picks)
        query = None
        if target is not None:
            family, chosen_periods, grain = target
            basis = self.view_basis()
            played = basis == "played"
            query = TimelineQuery(
                filters=filters,
                # 0.8.64: under Played in, the styles played most (whose plays: Owned and
                # played's choice), each style's tracks played in the selected years counted
                # once (a track played in two of them is one track, as Library lists it).
                measure="plays" if played else "tracks",
                basis=basis,
                level="subgenres",
                granularity=grain,
                top=TOP_STYLES + 1,
                family=family,
                years=self.year_span(),
                account=_played_account(self) if played else None,
                # The styles of the selected years are ranked within them (by any Year).
                key_periods=chosen_periods or None,
            )
        if not want_count and query is None:
            return
        periods = target[1] if target is not None else frozenset()

        catalog = current_catalog()

        def work(_progress: object) -> object:
            try:
                with using_catalog(catalog), long_lived_build():
                    return count(_progress)
            except (PlaysUnreadable, PlexPlaysUnreadable) as exc:
                # 0.8.64 (review T1016g): the plays behind the marks couldn't be read: the
                # selection says so (never a count of none) and is counted again later.
                words = (str(exc) if isinstance(exc, PlaysUnreadable) else "") or PLAYS_UNREAD
                with using_catalog(catalog):
                    problem = msg.GTIME_PENDING(
                        reason=msg.GTIME_PLEX_UNREAD()
                        if words == PLAYS_UNREAD
                        else words.rstrip(".")
                    )
            except Exception as exc:  # the selection says why (counted again later)
                with using_catalog(catalog):
                    problem = msg.GTIME_COUNT_ISSUE(reason=str(exc) or type(exc).__name__)
            return _Counted(keys, want_count, None, (), generation, plays, problem)

        def count(_progress: object) -> object:
            found = (
                source.selection(marks, filters, plan.label, level, *drawn_args)
                if want_count
                else None
            )
            styles: list[tuple[str, int, str]] = []
            if query is not None:
                timeline = source.timeline(query)
                chosen = [
                    j
                    for j, period in enumerate(timeline.periods)
                    if not periods or period.key in periods
                ]
                styles = sorted(
                    (
                        (item.label, _style_tracks(item, chosen), item.family)
                        for item in timeline.series
                        if not item.other
                    ),
                    key=lambda row: -row[1],
                )[:TOP_STYLES]
            return _Counted(keys, want_count, found, tuple(styles), generation, plays)

        if not self._background():
            self._counted(work(None))
            return
        self._count_runner.discard()
        if self._count_runner.busy:
            self._count_timer.start()
            return
        self._count_runner.start("genres:selection", work)

    def _counted(self, result: object) -> None:
        # Only the current selection's answer counts (the same keys with other marks, as after
        # a range or Year change, are another selection).
        if not isinstance(result, _Counted) or result.keys != self.selection.identity():
            return
        inputs = ("library", "plays") if result.plays else ("library",)
        if not self._holds(result.generation, "filters", *inputs):
            # A count started under older filters, library or plays cannot open these tracks.
            if not self._rebind_pending:
                self._count_timer.start()
            return
        if result.problem:
            # 0.8.64 (review T1016g): never a count of none: the selection says why, and is
            # counted again at every later check of the plays until it can be.
            self._count_problem = result.problem
            self._exact = None
            self._show_selection()
            self._arm_poll()  # review T1016i: polled again even with Owned & played closed
            return
        self._count_problem = ""
        if result.wanted_count:
            if result.found is None:
                # The source has no marks after all: open the facets together.
                self._source_marks = False
            else:
                drill, tracks = result.found
                self._exact = (result.keys, drill, int(tracks))
        colours = FamilyColours(self._family_order, theme_of(self))
        self.panel.show_styles(
            [
                (label, tracks, colours.family(family))
                for label, tracks, family in result.styles
                if tracks
            ]
            or self._box_styles()
        )
        self._show_selection()

    def _box_styles(self) -> list[tuple[str, int, QColor]]:
        """The largest styles of the one selected mood box, counted with its other figures."""

        card, picks = self._cards.get("moodtempo"), self.selection.picks()
        if card is None or len(picks) != 1 or picks[0].kind != "mood_box":
            return []
        body = card.content
        return body.box_styles(picks[0].key) if isinstance(body, MoodTempoView) else []

    def _count_failed(self, message: str) -> None:
        """The count's worker itself failed: the selection says so (counted again later)."""

        if len(self.selection):
            self._count_problem = msg.GTIME_COUNT_ISSUE(reason=message)
            self._exact = None
            self._show_selection()
            self._arm_poll()

    def _selection_changed(self) -> None:
        if self._mood_box is not None and not any(
            p.kind == "mood_box" for p in self.selection.picks()
        ):
            self._forget_mood_box()
            if self.current_view() == "moodtempo":
                self.load_current()
        self._count_problem = ""
        keys = self.selection.keys()
        for chart in self._charts():
            chart.set_selected_keys(keys)
        ordered_keys = [pick.key for pick in self.selection.picks()]
        for card in self._cards.values():
            sync = getattr(card.content, "sync_selection", None)
            if sync is not None:
                sync(ordered_keys)
            if card.showing_table():
                card.table.show_selected(keys)
        self.panel.show_styles([])
        self._show_selection()
        if len(self.selection):
            self._count_timer.start()

    def _show_selection(self) -> None:
        count = len(self.selection)
        plan = self.selection_plan()
        ready = plan.drill is not None
        self.show_button.setEnabled(count > 0 and ready)
        unread = plan.kind == "counting" and self._count_problem
        if not count or unread:
            text = msg.GTIME_SHOW_TRACKS()
        elif plan.kind == "counting":
            text = msg.GTIME_COUNTING()
        else:
            text = msg.GTIME_SHOW_TOTAL(n=plan.tracks)
        self.show_button.setText(text)
        self.show_button.setAccessibleName(text)
        self.clear_button.setEnabled(count > 0)
        self.panel.hint.setVisible(count == 0)
        if not count:
            self.panel.summary.setText(msg.GTIME_EMPTY())
            self.panel.detail.setText("")
            return
        picks = self.selection.picks()
        tracks = msg.GTIME_N_TRACKS(n=plan.tracks)
        labels = [pick.display_label or pick.label for pick in picks]
        summary = ", ".join(labels[:3])
        if len(labels) > 3:
            summary = msg.GTIME_AND(first=summary, second=msg.GTIME_MORE(count=len(labels) - 3))
        self.panel.summary.setText(summary)
        if unread:
            words = self._count_problem
        elif count == 1 and picks[0].facts:
            words = "\n".join(picks[0].facts)
        elif count == 1 and picks[0].detail:
            words = f"{tracks} · {picks[0].detail}"
        elif all(pick.played_ids is not None for pick in picks):
            played = {record for pick in picks for record in pick.played_ids or ()}
            words = msg.GTIME_ONCE(tracks=tracks, count=len(played))
        elif self.current_view() == "fingerprints" and all(
            pick.kind in {"artist", PINNED_ALBUM} for pick in picks
        ):
            kinds = [pick.kind.removeprefix("pinned ") for pick in picks]
            each = [
                (msg.GTIME_N_ARTISTS if kind == "artist" else msg.GTIME_N_ALBUMS)(
                    n=kinds.count(kind)
                )
                for kind in dict.fromkeys(kinds)
            ]
            names = each[0] if len(each) == 1 else msg.GTIME_AND(first=each[0], second=each[1])
            words = f"{names} · {tracks}"
        else:
            words = f"{msg.GTIME_N_MARKS(n=count)} · {tracks}"
        card = self._cards.get(self.current_view())
        if count == 1 and card is not None and isinstance(card.content, FingerprintsView):
            words = "\n".join(filter(None, (words, card.content.closest_line())))
        if (
            count == 1
            and card is not None
            and isinstance(card.content, MoodTempoView)
            and picks[0].kind == "mood_box"
            and len(picks[0].key) == 2
        ):
            words = "\n".join(filter(None, (words, card.content.box_line())))
        if plan.kind == "too_many":
            words += ". " + msg.GTIME_LIMIT(count=MAX_FACETS)
        elif plan.kind == "apart":
            words += ". " + msg.GTIME_APART()
        self.panel.detail.setText(words)

    # -- the table --------------------------------------------------------------------------------
    def _show_table(self, shown: bool) -> None:
        view = self.current_view()
        card = self._cards.get(view)
        if card is None:
            return
        chart = chart_of(card.content)
        if isinstance(card.content, BandEvolutionView):
            chart = card.content.charts[0]
        if shown and chart is not None:
            table = card.table
            if id(table) not in self._wired_tables:
                table.picks_selected.connect(self._table_selected)
                table.pick_opened.connect(self.open_pick)
                self._wired_tables.add(id(table))
            table.set_model(chart.table_model(), self.selection.keys(), self._swatches(chart))
        card.show_table(shown)
        self.table_button.setText(msg.GTIME_CHART() if shown else msg.GTIME_TABLE())
        # 0.8.64 (review T1016i): Owned and played's table keeps the status poll its chart had.
        self._arm_poll()

    def _refresh_fingerprints_table(self) -> None:
        card = self._cards.get("fingerprints")
        if card is not None and card.showing_table():
            chart = chart_of(card.content)
            if isinstance(chart, FingerprintsChart):
                card.table.update_likeness(chart.table_model())

    def _swatches(self, chart: GenreChart) -> dict[str, tuple[QColor, str]]:
        patterns = chart.legend_patterns()
        return {
            label: (colour, patterns.get(label, ""))
            for label, colour, _line in chart.legend_entries()
            if label in patterns
        }

    def _table_selected(self, picks: list[Pick]) -> None:
        if picks:
            self.selection.set_picks(picks)

    # -- export -----------------------------------------------------------------------------------
    def _ask_save_path(self, suggested: str, file_filter: str) -> Path | None:
        name, _selected = QFileDialog.getSaveFileName(
            self, msg.GTIME_EXPORT(), suggested, file_filter
        )
        return Path(name) if name else None

    def export_csv(self, path: Path | None = None) -> Path | None:
        """The current view's figures as CSV (the table's rows)."""

        chart = self.chart(self.current_view())
        if isinstance(self._cards.get("band"), ViewCard) and self.current_view() == "band":
            content = self._cards["band"].content
            if isinstance(content, BandEvolutionView):
                chart = content.charts[0]
        if chart is None:
            return None
        # CSV stays in the source language even when the on-screen table is translated.
        with using_catalog(load_catalog("en")):
            model = chart.table_model()
        if not model.rows:
            return None
        target = path or self._save_path(f"genres-{self.current_view()}.csv", msg.GTIME_CSV())
        if target is None:
            return None
        with target.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            spec = self._specs[self.current_view()]
            writer.writerow([spec.export_title or spec.title])
            writer.writerow(model.headings)
            writer.writerows([text for text, _key in row] for row in model.rows)
        return target

    def export_png(self, path: Path | None = None) -> Path | None:
        card = self._cards.get(self.current_view())
        if card is None:
            return None
        target = path or self._save_path(f"genres-{self.current_view()}.png", msg.GTIME_PNG())
        if target is None:
            return None
        with whole_pictures():
            for chart in card.findChildren(GenreChart):
                chart.finish_picture()
            picture = card.grab()
        if not picture.save(str(target), "PNG"):
            raise OSError(msg.GTIME_SAVE_ERROR(path=str(target)))
        return target


__all__ = [
    "GUI_STEP_BUDGET",
    "SECTION_DESCRIPTION",
    "SECTION_TAB",
    "SECTION_TITLE",
    "GenreLegend",
    "GenreSelection",
    "GenreTable",
    "GenreViewSpec",
    "GenresTimeSection",
    "LifecycleView",
    "SwarmView",
    "ViewCard",
    "ViewTimes",
    "chart_of",
    "charts_of",
    "combine_drills",
    "default_views",
]
