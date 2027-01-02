"""The Albums view: the Albums half of Library's Tracks | Albums switch.

Find albums whose covers need attention, and fix them through the existing flows. Every cover it
helps fix is written by *Write a cover* (scope "This album's files"), Review or (0.8.17)
*Use the album's main cover on N tracks…* (the details panel's and the selection bar's one amber
button, for Mixed covers albums), each through the one write confirmation and the existing cover
write; the selection bar's red "Move N files to the Recycle Bin…" goes through the remove
confirmation.

Widgets only (``ui/albums_controller.py`` reads, filters and acts):

* the filter row: Filter albums (album or album artist), the cover filter chips (Needs attention,
  No cover, Some missing, All, each with its count) and **More filters** (Check cover, Small cover,
  Mixed covers, Not identified); a filter whose facts do not exist yet is listed disabled with why
  and how to read them;
* the options row: Sort (every useful order) with its direction, One-track albums (Show, Hide,
  Group as Singles), Grid | List, the tile size (Small, Medium, Large, a slider) and Details;
* the count line, the once-only offer to read the cover facts, the Singles chip;
* the selection bar (albums and their tracks; Use the album's main cover…, Choose a cover…,
  Research, Identify, Show tracks, Show in Review, More, Move N files to the Recycle Bin…,
  Clear);
* the grid (a virtualized ``QListView`` whose delegate paints each visible tile) or the list (a
  ``QTableView`` over the same model), and the empty states;
* the details panel: the cover, its source and size, why the album is flagged, the actions.

Covers are thumbnails the controller reads off the GUI thread; a placeholder shows until one
lands. Each tile shows at most one badge (``design_system.COVER_STATE_VOCABULARY`` and Approved,
Ready, Applied from ``STATE_VOCABULARY``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from PySide6.QtCore import (
    QAbstractItemModel,
    QAbstractTableModel,
    QEvent,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QFontMetrics,
    QFontMetricsF,
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QMenu,
    QPushButton,
    QScrollArea,
    QSlider,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.album_completeness import INCOMPLETE_FILTER, AlbumCompleteness
from beatneat.application.album_index import (
    FACT_FILTERS,
    SORTS,
    AlbumEntry,
    AlbumRows,
    AlbumStates,
)
from beatneat.messages import Message, display_date, display_number, viewing_draft
from beatneat.ui import library_labels, messages_albums
from beatneat.ui import messages_pages as msg
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import NO_ACTION_ICON, STATE_GLYPH_SHAPES, paint_state_glyph
from beatneat.ui.design_system import (
    ALL_STATES_BY_KEY,
    STATE_KEY_ROLE,
    StateBadge,
    StateBadgeDelegate,
    paint_state_badge,
    state_badge_width,
)
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.library_workspace import RowChecks, SelectionActionBar
from beatneat.ui.removal_wording import albums_removal_tooltip
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.segment_width import keep_room_for_checked_words
from beatneat.ui.table_fit import TableFit, add_fit_action, fit_table, fitter_for
from beatneat.ui.wrapping_row import WrappingRowLayout

# The cover's side at each tile size, at Medium text (the Text size factor scales it).
TILE_SIZES: Final[dict[str, int]] = {"small": 120, "medium": 160, "large": 224}
TILE_SIZE_ORDER: Final = ("small", "medium", "large")
TILE_SIZE_LABELS: Final[dict[str, Message]] = {
    "small": words.LIBRARY_TILE_SMALL,
    "medium": words.LIBRARY_TILE_MEDIUM,
    "large": words.LIBRARY_TILE_LARGE,
}
# The details panel's width (the design system's size-side-panel) at every Text size.
DETAILS_WIDTH: Final = 400
DETAILS_COVER: Final = 232
# The sort direction's arrows (up: ascending, down: descending).
ARROW_UP: Final = "↑"
ARROW_DOWN: Final = "↓"
# The pseudo album that stands for every one-track album under Group as Singles.
SINGLES_KEY: Final = "\x00singles"
ALBUM_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 160
STATES_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 161
COMPLETENESS_LABEL_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 162
# The chips shown in the row; the rest are in More filters.
CHIP_FILTERS: Final = ("needs_attention", "no_cover", "some_missing", "all")
MORE_FILTERS: Final = (
    "check_cover",
    "small_cover",
    "mixed_covers",
    "not_identified",
    INCOMPLETE_FILTER,
)
_FILTERS: Final[dict[str, Message]] = {
    "needs_attention": words.LIBRARY_ALBUM_ATTENTION,
    "no_cover": words.LIBRARY_BADGE_NO_COVER,
    "some_missing": msg.LIBRARY_MISSING_COVERS,
    "check_cover": words.LIBRARY_BADGE_CHECK_COVER,
    "small_cover": words.LIBRARY_BADGE_SMALL_COVER,
    "mixed_covers": words.LIBRARY_BADGE_MIXED_COVERS,
    "not_identified": words.LIBRARY_ALBUM_NOT_IDENTIFIED,
    "all": words.LIBRARY_ALBUM_ALL,
    INCOMPLETE_FILTER: words.LIBRARY_ALBUM_INCOMPLETE,
}


def album_filter_label(key: str, *, lower: bool = False) -> str:
    message = _FILTERS.get(key)
    if message is None:
        return ""
    return message.text.lower() if lower and not viewing_draft() else message()


ONE_TRACK_LABELS: Final = (
    ("show", words.LIBRARY_SINGLES_SHOW),
    ("hide", words.LIBRARY_SINGLES_HIDE),
    ("singles", words.LIBRARY_SINGLES_GROUP),
)
# The list's columns: key, title. The first six show; the others are in the column menu.
_COLUMN_MESSAGES: Final = (
    ("cover", words.LIBRARY_COVER),
    ("album", words.LIBRARY_ALBUM),
    ("album_artist", words.LIBRARY_ALBUM_ARTIST),
    ("year", words.LIBRARY_YEAR),
    ("tracks", words.LIBRARY_TRACKS),
    ("cover_state", words.LIBRARY_COVER_STATE),
    ("genre", words.LIBRARY_GENRE),
    ("formats", words.LIBRARY_ALBUM_FORMATS),
    ("added", words.LIBRARY_ALBUM_ADDED),
    ("missing", words.LIBRARY_ALBUM_UNCOVERED),
    ("in_review", words.LIBRARY_ALBUM_QUEUED),
    ("completeness", words.LIBRARY_ALBUM_COMPLETENESS),
)
# Keep stable English column titles for existing layout and non-display consumers.
COLUMNS: Final = tuple((key, title.text) for key, title in _COLUMN_MESSAGES)
_SORTS: Final[dict[str, Message]] = {
    "album_artist": words.LIBRARY_ALBUM_ARTIST,
    "album": words.LIBRARY_ALBUM,
    "year": words.LIBRARY_YEAR,
    "tracks": words.LIBRARY_TRACKS,
    "genre": words.LIBRARY_GENRE,
    "cover_state": words.LIBRARY_COVER_STATE,
    "missing_covers": words.LIBRARY_ALBUM_SORT_UNCOVERED,
    "recently_added": words.LIBRARY_ALBUM_SORT_ADDED,
    "in_review": words.LIBRARY_ALBUM_SORT_QUEUED,
}
VISIBLE_COLUMNS: Final = 6
COVER_COLUMN: Final = 0
STATE_COLUMN: Final = 5
COMPLETENESS_COLUMN: Final = len(COLUMNS) - 1
COLUMN_SORTS: Final[dict[str, str]] = {
    "album": "album",
    "album_artist": "album_artist",
    "year": "year",
    "tracks": "tracks",
    "cover_state": "cover_state",
    "genre": "genre",
    "added": "recently_added",
    "missing": "missing_covers",
    "in_review": "in_review",
}
SORT_COLUMNS: Final[dict[str, int]] = {
    sort: index
    for index, (key, _title) in enumerate(COLUMNS)
    for column_key, sort in COLUMN_SORTS.items()
    if key == column_key
}
LIST_COLUMN_WIDTHS: Final = (52, 260, 200, 72, 72, 150, 140, 110, 110, 90, 90, 110)


def cover_state_column_width(font: QFont) -> int:
    """The widest cover-state badge at ``font`` (the Cover state column's content width)."""

    return (
        max(
            state_badge_width(font, library_labels.badge_word(state.key))
            for state in ALL_STATES_BY_KEY.values()
        )
        + 12
    )


# 0.8.15: the list's columns fit the width (ui/table_fit.py): Album, Album artist and
# Genre share it; the cover keeps its size and the short columns their content width.
LIST_FIT: Final = TableFit(
    elastic={1: 12, 2: 10, 6: 8},
    compact={
        3: "0000",
        4: "0,000",
        5: cover_state_column_width,
        7: "MP3, FLAC, M4A",
        8: "0000-00-00",
        9: "0,000",
        COMPLETENESS_COLUMN: "000 of 000",
        10: "0,000",
    },
)


def plural(count: int, singular: str, plural_form: str | None = None) -> str:
    return f"{count:,} {singular if count == 1 else (plural_form or singular + 's')}"


def tracks_line(entry: AlbumEntry) -> str:
    """ "2019 · 11 tracks", "2 discs · 24 tracks", "1 track: <song>" (the tile's third line)."""

    if entry.key == SINGLES_KEY:
        return words.LIBRARY_SINGLES_OPEN()
    parts: list[str] = []
    if entry.year_text:
        parts.append(entry.year_text)
    if entry.tracks == 1:
        song = (entry.first_title or "").strip()
        parts.append(
            words.LIBRARY_ALBUM_SINGLE_NAME(title=song) if song else words.LIBRARY_SINGLE_TRACK()
        )
    elif entry.discs > 1:
        parts.append(
            words.LIBRARY_ALBUM_DISCS(
                count=display_number(entry.discs) if viewing_draft() else str(entry.discs)
            )
        )
        parts.append(words.LIBRARY_ALBUM_TRACKS(n=entry.tracks))
    else:
        parts.append(words.LIBRARY_ALBUM_TRACKS(n=entry.tracks))
    return " · ".join(parts)


def cover_badge_key(states: AlbumStates | None) -> str | None:
    """Keep session history in Why without hiding that every track now lacks a cover."""
    if states is None:
        return None
    if states.applied and states.no_cover:
        return "no_cover"
    return "mixed_covers" if states.mixed_covers else states.badge


def badge_word(states: AlbumStates | None) -> str:
    key = cover_badge_key(states)
    state = ALL_STATES_BY_KEY.get(key) if key else None
    return "" if state is None else library_labels.badge_word(state.key)


def accessible_tile_name(entry: AlbumEntry, states: AlbumStates | None) -> str:
    """ "Glasshouse, Juniper Vale, 2019, 11 tracks, No cover" (a tile's accessible name)."""

    if entry.key == SINGLES_KEY:
        return words.LIBRARY_ALBUM_SINGLES_NAME(owner=entry.owner)
    parts = [
        entry.title or words.LIBRARY_UNTITLED_ALBUM(),
        entry.owner or words.LIBRARY_UNKNOWN_ARTIST(),
    ]
    if entry.year_text:
        parts.append(entry.year_text)
    parts.append(words.LIBRARY_ALBUM_TRACKS(n=entry.tracks))
    word = badge_word(states)
    if word:
        parts.append(word)
    if states is not None and states.live_show:
        parts.append(words.LIBRARY_ALBUM_LIVE())
    return ", ".join(parts)


def local_day(stored: str) -> str:
    """A stored ISO time as the local day ("2026-11-10"), or "" when it cannot be read."""

    if not stored:
        return ""
    try:
        value = datetime.fromisoformat(stored.replace(" ", "T"))
    except ValueError:
        return stored[:10]
    if value.tzinfo is None:
        from datetime import UTC

        value = value.replace(tzinfo=UTC)
    local = value.astimezone().date()
    return display_date(local) if viewing_draft() else local.isoformat()


# -- the model -----------------------------------------------------------------------------


class AlbumsModel(QAbstractTableModel):
    """The albums one filter shows, in one order: the grid's items and the list's rows."""

    sort_requested = Signal(str, bool)

    def __init__(
        self,
        *,
        thumbnail: Callable[[AlbumEntry], QPixmap | None] = lambda _entry: None,
        why: Callable[[AlbumEntry], str] = lambda _entry: "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._rows = AlbumRows(())
        self._states: Mapping[str, AlbumStates] = {}
        self._completeness: Mapping[str, AlbumCompleteness] | None = None
        self._rows_by_key: dict[str, int] = {}
        self._thumbnail = thumbnail
        self._why = why

    # -- contents --------------------------------------------------------------------------

    def set_rows(self, rows: Sequence[AlbumEntry], states: Mapping[str, AlbumStates]) -> None:
        self.beginResetModel()
        self._rows = rows if isinstance(rows, AlbumRows) else AlbumRows.from_entries(rows)
        self._states = states
        self._rows_by_key = {key: row for row, key in enumerate(self._rows.keys())}
        self.endResetModel()

    @property
    def rows(self) -> tuple[AlbumEntry, ...]:
        return tuple(self._rows)

    def set_completeness(self, known: Mapping[str, AlbumCompleteness] | None) -> None:
        self._completeness = known
        if self._rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._rows) - 1, COMPLETENESS_COLUMN),
            )

    def entry(self, row: int) -> AlbumEntry | None:
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def states(self, key: str) -> AlbumStates | None:
        return self._states.get(key)

    def row_of(self, key: str) -> int:
        return self._rows_by_key.get(key, -1)

    def thumbnail_ready(self, key: str) -> None:
        row = self._rows_by_key.get(key)
        if row is not None:
            index = self.index(row, COVER_COLUMN)
            self.dataChanged.emit(index, index, [int(Qt.ItemDataRole.DecorationRole)])

    # -- Qt --------------------------------------------------------------------------------

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self._rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(COLUMNS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if orientation == Qt.Orientation.Horizontal and 0 <= section < len(COLUMNS):
            if role == Qt.ItemDataRole.DisplayRole:
                return _COLUMN_MESSAGES[section][1]()
            if role == Qt.ItemDataRole.ToolTipRole and COLUMNS[section][0] in COLUMN_SORTS:
                title = _COLUMN_MESSAGES[section][1]()
                return words.LIBRARY_ALBUM_SORT_BY(
                    column=title if viewing_draft() else title.lower()
                )
        return None

    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        entry = self.entry(index.row()) if index.isValid() else None
        if entry is None:
            return None
        column = COLUMNS[index.column()][0]
        states = self._states.get(entry.key)
        if role == ALBUM_ROLE:
            return entry
        if role == STATES_ROLE:
            return states
        evidence = None if self._completeness is None else self._completeness.get(entry.key)
        if role == COMPLETENESS_LABEL_ROLE:
            if evidence is not None:
                return words.LIBRARY_ALBUM_COMPLETE_COUNT(
                    present=evidence.present, n=evidence.expected
                )
            if entry.tagged_completeness is not None:
                present, expected = entry.tagged_completeness
                return words.LIBRARY_ALBUM_COMPLETE_COUNT(present=present, n=expected)
            return ""
        if column == "completeness" and role in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.AccessibleTextRole,
            Qt.ItemDataRole.ToolTipRole,
        ):
            if entry.key == SINGLES_KEY:
                return ""
            if evidence is None and entry.tagged_completeness is not None:
                return self.data(index, COMPLETENESS_LABEL_ROLE)
            if self._completeness is None:
                return words.LIBRARY_READING_ALBUM()
            return (
                words.LIBRARY_UNKNOWN_ALBUM()
                if evidence is None
                else words.LIBRARY_ALBUM_COVERAGE(present=evidence.present, total=evidence.expected)
            )
        if role == Qt.ItemDataRole.DisplayRole:
            return self._display(entry, states, column)
        if role == Qt.ItemDataRole.DecorationRole and column == "cover":
            return self._thumbnail(entry) if entry.key != SINGLES_KEY else None
        if role == STATE_KEY_ROLE and column == "cover_state":
            return cover_badge_key(states)
        if role == Qt.ItemDataRole.ToolTipRole:
            why = self._why(entry) if entry.key != SINGLES_KEY else ""
            head = " · ".join(value for value in (entry.title, entry.owner) if value)
            return f"{head}\n{why}" if why else head
        if role == Qt.ItemDataRole.AccessibleTextRole:
            accessible = accessible_tile_name(entry, states)
            label = self.data(index, COMPLETENESS_LABEL_ROLE)
            review = (
                words.LIBRARY_ALBUM_REVIEW_COUNT(count=states.in_review)
                if states and states.in_review
                else ""
            )
            return ", ".join(
                value for value in (accessible, label, review) if isinstance(value, str) and value
            )
        if role == Qt.ItemDataRole.AccessibleDescriptionRole:
            return self._why(entry) if entry.key != SINGLES_KEY else ""
        if role == Qt.ItemDataRole.TextAlignmentRole and column in {"year", "tracks", "missing"}:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    @staticmethod
    def _display(entry: AlbumEntry, states: AlbumStates | None, column: str) -> object:
        if column == "album":
            return entry.title
        if column == "album_artist":
            return entry.owner
        if column == "year":
            return entry.year_text
        if column == "tracks":
            return display_number(entry.tracks)
        if column == "cover_state":
            return badge_word(states)
        if column == "genre":
            return entry.genre or ""
        if column == "formats":
            return ", ".join(value.upper() for value in entry.formats)
        if column == "added":
            return local_day(entry.added_at)
        if column == "missing":
            return display_number(entry.tracks_without_cover)
        if column == "in_review":
            count = 0 if states is None else states.in_review
            return display_number(count) if count else ""
        if column == "cover":
            return ""
        return None

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        if 0 <= column < len(COLUMNS):
            key = COLUMN_SORTS.get(COLUMNS[column][0])
            if key is not None:
                self.sort_requested.emit(key, order == Qt.SortOrder.DescendingOrder)


# -- painting ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TileGeometry:
    cover: int
    padding: int
    title_height: int
    line_height: int
    badge_height: int

    @property
    def size(self) -> QSize:
        height = (
            self.padding
            + self.cover
            + 6
            + self.title_height
            + self.line_height * 3
            + self.badge_height
            + self.padding
            + 4
        )
        return QSize(self.cover + self.padding * 2, height)


def tile_geometry(font: QFont, cover: int) -> TileGeometry:
    bold = QFont(font)
    bold.setWeight(QFont.Weight.DemiBold)
    metrics = QFontMetrics(font)
    return TileGeometry(
        cover=cover,
        padding=8,
        title_height=QFontMetrics(bold).height() + 2,
        line_height=metrics.height() + 1,
        badge_height=metrics.height() + 8,
    )


def _rounded(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def paint_cover(
    painter: QPainter,
    rect: QRectF,
    pixmap: QPixmap | None,
    tokens: Mapping[str, str],
    font: QFont,
    *,
    empty: bool,
    caption: str = "",
) -> None:
    """The cover square: the picture (fitted, centred), else the "No cover" placeholder or the
    loading one."""

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    radius = 6.0
    clip = _rounded(rect, radius)
    if pixmap is not None and not pixmap.isNull():
        painter.fillPath(clip, QColor(tokens.get("sunk", "#000000")))
        ratio = pixmap.devicePixelRatio() or 1.0
        width = pixmap.width() / ratio
        height = pixmap.height() / ratio
        scale = min(rect.width() / max(1.0, width), rect.height() / max(1.0, height))
        target = QRectF(0, 0, width * scale, height * scale)
        target.moveCenter(rect.center())
        painter.setClipPath(clip)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))
        painter.setClipping(False)
    elif empty:
        painter.fillPath(clip, QColor(tokens.get("raised", "#202020")))
        pen = QPen(QColor(tokens.get("line_strong", "#808080")), 1, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawPath(_rounded(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius))
        _paint_caption(
            painter,
            rect,
            caption or words.LIBRARY_BADGE_NO_COVER(),
            QColor(tokens.get("text2", "#a0a0a0")),
            font,
        )
    else:
        painter.fillPath(clip, QColor(tokens.get("sunk", "#101010")))
        if caption:
            _paint_caption(painter, rect, caption, QColor(tokens.get("muted", "#808080")), font)
    painter.restore()


def _paint_caption(
    painter: QPainter, rect: QRectF, caption: str, color: QColor, font: QFont
) -> None:
    """The placeholder's words, centred; a design-system glyph (the "No cover" ∅) is painted as
    its vector shape (``action_icons.STATE_GLYPH_SHAPES``), since the bundled fonts lack it."""

    shape = STATE_GLYPH_SHAPES.get(caption)
    if shape is None:
        painter.setPen(color)
        painter.setFont(font)
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), caption)
        return
    side = min(rect.width(), rect.height(), max(7.0, QFontMetricsF(font).height() * 0.75))
    box = QRectF(0, 0, side, side)
    box.moveCenter(rect.center())
    paint_state_glyph(painter, shape, box, color)


class AlbumTileDelegate(QStyledItemDelegate):
    """Paint one album tile: cover, album, album artist, year and tracks, one badge.

    Rows stay neutral; hover takes the raised surface, the selection the accent's soft fill and
    border with a checked box, and keyboard focus the 2 px focus ring. Only visible tiles are
    painted, and each asks for its thumbnail as it paints.
    """

    CHECK = 18

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.cover_side = TILE_SIZES["medium"]

    def geometry(self, font: QFont) -> TileGeometry:
        return tile_geometry(font, self.cover_side)

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        # In the grid each item is its whole cell (the grid fills its width); the tile is
        # painted centred in it.
        size = self.geometry(option.font).size
        view = self.parent()
        if isinstance(view, QListView) and view.gridSize().isValid():
            size = size.expandedTo(view.gridSize())
        return size

    def check_rect(self, option_rect: QRect) -> QRect:
        inset = max(0, (option_rect.width() - self.geometry(QFont()).size.width()) // 2)
        return QRect(
            option_rect.left() + inset + 14, option_rect.top() + 14, self.CHECK, self.CHECK
        )

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        entry = index.data(ALBUM_ROLE)
        if not isinstance(entry, AlbumEntry):
            return
        states = index.data(STATES_ROLE)
        states = states if isinstance(states, AlbumStates) else None
        widget = option.widget
        tokens = theme_tokens(widget) if widget is not None else {}
        geometry = self.geometry(option.font)
        # The tile sits centred at the top of its grid cell (the cell carries the gaps).
        tile = geometry.size
        inset = max(0, (option.rect.width() - tile.width()) // 2)
        rect = QRectF(
            option.rect.left() + inset,
            option.rect.top(),
            min(tile.width(), option.rect.width()),
            min(tile.height(), option.rect.height()),
        ).adjusted(2, 2, -2, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        focused = bool(option.state & QStyle.StateFlag.State_HasFocus)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if selected or hovered:
            fill = tokens.get("accent_bg" if selected else "raised", "#202020")
            border = tokens.get("accent" if selected else "line", "#404040")
            painter.setPen(QPen(QColor(border), 1.5 if selected else 1.0))
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(rect, 10, 10)
        if focused:
            painter.setPen(QPen(QColor(tokens.get("focus", "#7c8cf8")), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 10, 10)
        painter.restore()

        left = option.rect.left() + inset + geometry.padding
        top = option.rect.top() + geometry.padding
        cover_rect = QRectF(left, top, geometry.cover, geometry.cover)
        small = QFont(option.font)
        if entry.key == SINGLES_KEY:
            self._paint_singles(painter, cover_rect, tokens, small)
        else:
            pixmap = index.data(Qt.ItemDataRole.DecorationRole)
            paint_cover(
                painter,
                cover_rect,
                pixmap if isinstance(pixmap, QPixmap) else None,
                tokens,
                small,
                empty=entry.with_cover == 0,
                caption=(
                    words.LIBRARY_BADGE_NO_COVER()
                    if entry.with_cover == 0
                    else words.LIBRARY_ALBUM_COVERAGE(present=entry.with_cover, total=entry.tracks)
                    if entry.with_cover < entry.tracks
                    else ""
                ),
            )
        if selected or hovered:
            self._paint_check(painter, self.check_rect(option.rect), tokens, selected)

        text_left = left
        width = geometry.cover
        y = top + geometry.cover + 6
        bold = QFont(option.font)
        bold.setWeight(QFont.Weight.DemiBold)
        painter.save()
        painter.setFont(bold)
        painter.setPen(QColor(tokens.get("text", "#e8ecf4")))
        title_metrics = QFontMetrics(bold)
        painter.drawText(
            QRect(text_left, y, width, geometry.title_height),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            title_metrics.elidedText(
                entry.title or words.LIBRARY_UNTITLED_ALBUM(), Qt.TextElideMode.ElideRight, width
            ),
        )
        y += geometry.title_height
        metrics = QFontMetrics(option.font)
        painter.setFont(option.font)
        painter.setPen(QColor(tokens.get("text2", "#a5afc2")))
        painter.drawText(
            QRect(text_left, y, width, geometry.line_height),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            metrics.elidedText(
                entry.owner or words.LIBRARY_UNKNOWN_ARTIST(), Qt.TextElideMode.ElideRight, width
            ),
        )
        y += geometry.line_height
        painter.setPen(QColor(tokens.get("muted", "#8c97ac")))
        line = tracks_line(entry)
        if states is not None and states.live_show:
            line += words.LIBRARY_LIVE_SUFFIX()
        painter.drawText(
            QRect(text_left, y, width, geometry.line_height),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            metrics.elidedText(line, Qt.TextElideMode.ElideRight, width),
        )
        y += geometry.line_height
        complete = index.data(COMPLETENESS_LABEL_ROLE)
        completeness = complete if isinstance(complete, str) else ""
        review = (
            words.LIBRARY_ALBUM_REVIEW_COUNT(count=states.in_review)
            if states and states.in_review
            else ""
        )
        counts = " · ".join(value for value in (completeness, review) if value)
        painter.drawText(
            QRect(text_left, y, width, geometry.line_height),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            metrics.elidedText(counts, Qt.TextElideMode.ElideRight, width),
        )
        y += geometry.line_height
        painter.restore()
        key = cover_badge_key(states)
        state = ALL_STATES_BY_KEY.get(key) if key else None
        if state is not None and tokens:
            paint_state_badge(
                painter,
                QRectF(text_left, y + 2, width, geometry.badge_height - 2),
                state,
                tokens,
                option.font,
                word=library_labels.badge_word(state.key),
            )

    @staticmethod
    def _paint_check(
        painter: QPainter, rect: QRect, tokens: Mapping[str, str], checked: bool
    ) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        box = QRectF(rect)
        painter.setPen(
            QPen(QColor(tokens.get("accent" if checked else "line_strong", "#888")), 1.5)
        )
        painter.setBrush(QColor(tokens.get("accent" if checked else "surface", "#111")))
        painter.drawRoundedRect(box, 4, 4)
        if checked:
            pen = QPen(QColor(tokens.get("accent_ink", "#000")), 2.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(
                QPointF(box.left() + box.width() * 0.25, box.top() + box.height() * 0.52),
                QPointF(box.left() + box.width() * 0.43, box.top() + box.height() * 0.72),
            )
            painter.drawLine(
                QPointF(box.left() + box.width() * 0.43, box.top() + box.height() * 0.72),
                QPointF(box.left() + box.width() * 0.76, box.top() + box.height() * 0.3),
            )
        painter.restore()

    @staticmethod
    def _paint_singles(
        painter: QPainter, rect: QRectF, tokens: Mapping[str, str], font: QFont
    ) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        offset = rect.width() * 0.06
        for step in (2, 1, 0):
            card = rect.adjusted(offset * step, 0, -offset * (2 - step), -offset * (2 - step))
            card.translate(0, offset * step)
            painter.setPen(QPen(QColor(tokens.get("line_strong", "#888")), 1))
            painter.setBrush(QColor(tokens.get("raised2" if step else "raised", "#222")))
            painter.drawRoundedRect(card, 6, 6)
        painter.setPen(QColor(tokens.get("text2", "#aaa")))
        painter.setFont(font)
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), words.LIBRARY_SINGLES())
        painter.restore()


class CoverCellDelegate(QStyledItemDelegate):
    """The list's Cover column: the same cached thumbnail, fitted to the row height."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        surface = QStyleOptionViewItem(option)
        self.initStyleOption(surface, index)
        surface.text = ""
        surface.features = surface.features & ~QStyleOptionViewItem.ViewItemFeature.HasDecoration
        # 0.8.34 (part SB): no icon either. With the cover still set as the item's icon, the
        # style made a selected-state copy of it for a selected row and logged four QPainter
        # warnings per row ("Paint device returned engine == 0"); the cover is drawn below.
        surface.icon = QIcon()
        surface.decorationSize = QSize()
        widget = surface.widget
        style = widget.style() if widget is not None else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, surface, painter, widget)
        entry = index.data(ALBUM_ROLE)
        if not isinstance(entry, AlbumEntry) or entry.key == SINGLES_KEY:
            return
        side = max(8, option.rect.height() - 4)
        rect = QRectF(option.rect.left() + 4, option.rect.top() + 2, side, side)
        pixmap = index.data(Qt.ItemDataRole.DecorationRole)
        tokens = theme_tokens(widget) if widget is not None else {}
        tiny = QFont(option.font)
        tiny.setPointSizeF(max(6.0, tiny.pointSizeF() * 0.7))
        paint_cover(
            painter,
            rect,
            pixmap if isinstance(pixmap, QPixmap) else None,
            tokens,
            tiny,
            empty=entry.with_cover == 0,
            caption="∅" if entry.with_cover == 0 else "",
        )


# -- the views -----------------------------------------------------------------------------


class AlbumsGridView(QListView):
    """The cover grid: virtualized (uniform items, only visible tiles painted).

    Arrows move between tiles, Home/End and Page Up/Down as in any list; Space adds the focused
    tile to (or takes it from) the selection; Enter opens the details; Esc clears the selection.
    """

    open_requested = Signal()
    escape_pressed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("albumsGrid")
        self.setAccessibleName(words.LIBRARY_ALBUMS())
        self.setViewMode(QListView.ViewMode.ListMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setLayoutMode(QListView.LayoutMode.Batched)
        self.setBatchSize(600)
        self.setSpacing(6)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionRectVisible(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalScrollBar().setSingleStep(24)
        self.setToolTip(words.LIBRARY_ALBUM_SELECT_TIP())
        self.tile_delegate = AlbumTileDelegate(self)
        self.setItemDelegate(self.tile_delegate)
        self.row_checks = RowChecks()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # Handle the box before QListView can replace the selection with just this tile.
        point = event.position().toPoint()
        index = self.indexAt(point)
        if (
            event.button() == Qt.MouseButton.LeftButton
            and index.isValid()
            and self.tile_delegate.check_rect(self.visualRect(index)).contains(point)
        ):
            self.row_checks.toggle(self.selectionModel(), index, event.modifiers())
            event.accept()
            return
        self.row_checks.anchor = QPersistentModelIndex()
        super().mousePressEvent(event)

    def fit_grid(self) -> None:
        """Share the viewport's width evenly between the tiles of a row, so the grid fills the
        width at every window size (each tile stays centred in its cell)."""

        delegate = getattr(self, "tile_delegate", None)
        if not isinstance(delegate, AlbumTileDelegate):
            return  # a font or style change while the view is still being built
        # A grid ignores the spacing, so each cell carries the gap the spacing used to give.
        tile = delegate.geometry(self.font()).size
        gap = self.spacing()
        width = max(1, self.viewport().width())
        columns = max(1, width // (tile.width() + gap))
        size = QSize(max(tile.width() + gap, width // columns), tile.height() + gap)
        if self.gridSize() != size:
            self.setGridSize(size)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.fit_grid()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # Small or Large text changes a tile's height: the cells follow.
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.fit_grid()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        modifiers = event.modifiers()
        if key == Qt.Key.Key_Space and not modifiers & Qt.KeyboardModifier.AltModifier:
            current = self.currentIndex()
            if current.isValid() and self.selectionModel() is not None:
                if not event.isAutoRepeat():
                    self.row_checks.toggle(self.selectionModel(), current, modifiers)
                event.accept()
                return
        if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and modifiers in {
            Qt.KeyboardModifier.NoModifier,
            Qt.KeyboardModifier.KeypadModifier,
        }:
            self.open_requested.emit()
            event.accept()
            return
        if key == Qt.Key.Key_Escape and modifiers == Qt.KeyboardModifier.NoModifier:
            if self.selectionModel() is not None and self.selectionModel().hasSelection():
                self.clearSelection()
            else:
                self.escape_pressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class AlbumsTableView(QTableView):
    """The list: the same model, sorted in memory (the whole index), rows at the Row height."""

    open_requested = Signal()
    escape_pressed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("albumsList")
        self.setAccessibleName(words.LIBRARY_ALBUMS())
        # The window's Row height applies its default row size only (22,269 rows would each be
        # resized otherwise: MainWindow._apply_display_scale).
        self.setProperty("uniformRows", True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSortingEnabled(True)
        self.setAlternatingRowColors(False)
        self.setWordWrap(False)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        header = self.horizontalHeader()
        header.setObjectName("albumsListHeader")
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        # The list fills the width: its columns fit it (``LIST_FIT``, set with the model; no
        # stretched last section, which would count a hidden column's width).
        header.setSortIndicatorShown(True)
        header.setToolTip(words.LIBRARY_ALBUM_SORT_TIP())
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_column_menu)
        self.setItemDelegateForColumn(COVER_COLUMN, CoverCellDelegate(self))
        self.setItemDelegateForColumn(STATE_COLUMN, StateBadgeDelegate(self))

    def setModel(self, model: QAbstractItemModel | None) -> None:
        super().setModel(model)
        fitter = fitter_for(self)
        with fitter.setting_widths() if fitter is not None else nullcontext():
            for column, width in enumerate(LIST_COLUMN_WIDTHS):
                self.setColumnWidth(column, width)
            for column in range(VISIBLE_COLUMNS, COMPLETENESS_COLUMN):
                self.setColumnHidden(column, True)
        if model is not None and model.columnCount() == len(COLUMNS) and fitter is None:
            # 0.8.15: the columns fit the width (a column the user resized keeps its width).
            fit_table(self, LIST_FIT, default_widths=LIST_COLUMN_WIDTHS, menu=False)

    def column_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setObjectName("albumsColumnMenu")
        for column, (key, title) in enumerate(_COLUMN_MESSAGES):
            if column == VISIBLE_COLUMNS:
                menu.addSection(words.LIBRARY_ALBUM_MORE_COLUMNS())
            action = menu.addAction(title())
            action.setObjectName(f"albumsColumnAction_{key}")
            action.setCheckable(True)
            action.setChecked(not self.isColumnHidden(column))
            action.setEnabled(column not in {COVER_COLUMN, 1})
            action.toggled.connect(
                lambda shown, section=column: self.setColumnHidden(section, not shown)
            )
        menu.addSeparator()
        add_fit_action(menu, self)
        return menu

    def _show_column_menu(self, position: QPoint) -> None:
        self.column_menu().exec(self.horizontalHeader().mapToGlobal(position))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            self.open_requested.emit()
            event.accept()
            return
        if key == Qt.Key.Key_Escape:
            if self.selectionModel() is not None and self.selectionModel().hasSelection():
                self.clearSelection()
            else:
                self.escape_pressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


# -- the details panel ---------------------------------------------------------------------

# 0.8.61: More > Add to MusicBrainz…'s tooltip while it is offered (disabled, it says why not).
ADD_TO_MUSICBRAINZ_TIP: Final = words.LIBRARY_MB_RELEASE_TIP.text


@dataclass(frozen=True, slots=True)
class DetailsFacts:
    """What the details panel shows of one album, in words."""

    title: str
    subtitle: str
    badge: str | None
    rows: tuple[tuple[str, str], ...]
    why: str
    choose_enabled: bool
    choose_reason: str
    in_review: bool
    # 0.8.17: Use the album's main cover for a Mixed covers album: "reading" (its plan
    # is being read), "offer" (``main_cover_tracks`` odd tracks), "better" (its main cover is
    # small: Find a better cover…), "none" (left out, ``main_cover_reason`` says why) or None
    # (not Mixed covers: no button). 0.8.19: "choose" (its pictures tie: Choose the
    # album's main cover…, picked in the write confirmation).
    main_cover: str | None = None
    main_cover_tracks: int = 0
    main_cover_reason: str = ""
    # 0.8.61: More > Add to MusicBrainz… is offered (research looked for every track and found
    # nothing), else ``add_to_musicbrainz_reason`` says why not and what to do first.
    add_to_musicbrainz: bool = False
    add_to_musicbrainz_reason: str = ""


class AlbumDetailsPanel(QFrame):
    """One album: its cover, source, size and facts, why it is flagged, and the actions."""

    action_requested = Signal(str)
    cover_activated = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("albumDetailsPanel")
        self.setAccessibleName(words.LIBRARY_ALBUM_DETAILS())
        self.setFixedWidth(DETAILS_WIDTH)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setObjectName("albumDetailsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        body = QWidget(scroll)
        body.setObjectName("albumDetailsBody")
        layout = QVBoxLayout(body)
        # The panel's style supplies the rest of the vertical inset around the scroll area.
        layout.setContentsMargins(16, 4, 16, 4)
        layout.setSpacing(8)
        self.cover = QLabel(body)
        self.cover.setObjectName("albumDetailsCover")
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setFixedSize(DETAILS_COVER, DETAILS_COVER)
        self.cover.setToolTip(words.LIBRARY_ALBUM_FULL_COVER())
        self.cover.setAccessibleName(words.LIBRARY_ALBUM_PICTURE())
        self.cover.installEventFilter(self)
        layout.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignHCenter)
        self.title = QLabel(body)
        self.title.setObjectName("albumDetailsTitle")
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.title)
        self.subtitle = QLabel(body)
        self.subtitle.setObjectName("albumDetailsSubtitle")
        self.subtitle.setWordWrap(True)
        self.subtitle.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.subtitle)
        self.badge_row = QHBoxLayout()
        self.badge_row.setContentsMargins(0, 0, 0, 0)
        self.badge_row.addStretch(1)
        layout.addLayout(self.badge_row)
        self.badge: StateBadge | None = None
        self.grid_host = QWidget(body)
        self.grid_host.setObjectName("albumDetailsFacts")
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 4, 0, 4)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(6)
        self.grid.setColumnStretch(1, 1)
        layout.addWidget(self.grid_host)
        caption = QLabel(words.LIBRARY_ALBUM_WHY_TITLE(), body)
        caption.setObjectName("albumDetailsCaption")
        layout.addWidget(caption)
        self.why = QLabel(body)
        self.why.setObjectName("albumDetailsWhy")
        self.why.setWordWrap(True)
        self.why.setTextFormat(Qt.TextFormat.PlainText)
        self.why.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.why)
        actions_caption = QLabel(words.LIBRARY_ALBUM_ACTIONS(), body)
        actions_caption.setObjectName("albumDetailsCaption")
        layout.addWidget(actions_caption)
        actions = QGridLayout()
        actions.setHorizontalSpacing(8)
        actions.setVerticalSpacing(8)
        self.choose_cover_button = self._button(
            body,
            words.LIBRARY_CHOOSE_ALBUM_COVER(),
            "albumDetailsChooseCoverButton",
            "choose_cover",
            words.LIBRARY_CHOOSE_ALBUM_COVER_TIP(),
        )
        # 0.8.36 (V-01): it opens Write a cover, which changes files: a write.
        self.choose_cover_button.setProperty("kind", "write")
        self.research_button = self._button(
            body,
            words.LIBRARY_RESEARCH(),
            "albumDetailsResearchButton",
            "research",
            words.LIBRARY_RESEARCH_ONE_TIP(),
        )
        self.show_tracks_button = self._button(
            body,
            words.LIBRARY_ALBUM_SHOW_TRACKS(),
            "albumDetailsShowTracksButton",
            "show_tracks",
            words.LIBRARY_ALBUM_SHOW_TRACKS_TIP(),
        )
        # 0.8.21: a push button with a menu, the size of the buttons beside it.
        self.more_button = QPushButton(words.LIBRARY_MORE(), body)
        self.more_button.setObjectName("albumDetailsMoreButton")
        self.more_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.more_button.setProperty("menuButton", True)
        self.more_button.setAccessibleName(words.LIBRARY_ALBUM_MORE_TIP())
        self.more_menu = QMenu(self.more_button)
        self.more_menu.setObjectName("albumDetailsMoreMenu")
        self.more_menu.setToolTipsVisible(True)
        self.more_actions: dict[str, QAction] = {}
        for key, text, tooltip in (
            ("show_in_review", words.LIBRARY_SHOW_REVIEW(), words.LIBRARY_ALBUM_REVIEW_TIP()),
            ("identify", words.LIBRARY_IDENTIFY(), words.LIBRARY_ALBUM_IDENTIFY_TIP()),
            (
                "stand_in",
                words.LIBRARY_FIND_STANDIN(),
                words.LIBRARY_FIND_STANDIN_TIP(),
            ),
            (
                "folder_posters",
                words.LIBRARY_FOLDER_ART(),
                words.LIBRARY_ALBUM_FOLDER_TIP_SHORT(),
            ),
            ("sync_plex", words.LIBRARY_ALBUM_PLEX(), words.LIBRARY_ALBUM_PLEX_TIP()),
            (
                "play",
                words.LIBRARY_ALBUM_PLAY(),
                words.LIBRARY_ALBUM_PLAY_TIP(),
            ),
            ("why_split", messages_albums.WHY_SPLIT_TITLE(), messages_albums.SPLIT_TIP()),
            ("add_to_musicbrainz", words.LIBRARY_MB_ADD(), words.LIBRARY_MB_RELEASE_TIP()),
        ):
            action = self.more_menu.addAction(text)
            action.setObjectName(f"albumDetailsMore_{key}")
            action.setToolTip(tooltip)
            action.triggered.connect(
                lambda _checked=False, value=key: self.action_requested.emit(value)
            )
            self.more_actions[key] = action
        self.more_button.setMenu(self.more_menu)
        self.choose_cover_button.setProperty("actionIcon", "artwork")
        self.show_tracks_button.setProperty("actionIcon", "filter")
        # 0.8.17: the Mixed covers fix, the panel's one amber (write) button; shown only
        # for a Mixed covers album. Its words count the odd tracks once the plan is read.
        self.main_cover_button = self._button(
            body,
            words.LIBRARY_ALBUM_MAIN(),
            "albumDetailsMainCoverButton",
            "main_cover_album",
            words.LIBRARY_ALBUM_MAIN_TIP(),
        )
        self.main_cover_button.setProperty("kind", "write")
        self.main_cover_button.setProperty("actionIcon", "artwork")
        self.main_cover_button.hide()
        self.main_cover_note = QLabel(body)
        self.main_cover_note.setObjectName("albumDetailsMainCoverNote")
        self.main_cover_note.setWordWrap(True)
        self.main_cover_note.setTextFormat(Qt.TextFormat.PlainText)
        self.main_cover_note.hide()
        actions.addWidget(self.main_cover_button, 0, 0, 1, 2)
        actions.addWidget(self.main_cover_note, 1, 0, 1, 2)
        actions.addWidget(self.choose_cover_button, 2, 0)
        actions.addWidget(self.research_button, 2, 1)
        actions.addWidget(self.show_tracks_button, 3, 0)
        actions.addWidget(self.more_button, 3, 1)
        layout.addLayout(actions)
        tracks_caption = QLabel(words.LIBRARY_ALBUM_TRACKS_TITLE(), body)
        tracks_caption.setObjectName("albumDetailsCaption")
        layout.addWidget(tracks_caption)
        self.tracks_host = QWidget(body)
        self.tracks_host.setObjectName("albumDetailsTracks")
        self.tracks_layout = QVBoxLayout(self.tracks_host)
        self.tracks_layout.setContentsMargins(0, 0, 0, 0)
        self.tracks_layout.setSpacing(2)
        layout.addWidget(self.tracks_host)
        self.completeness_note = QLabel(body)
        self.completeness_note.setObjectName("albumDetailsCompleteness")
        self.completeness_note.setTextFormat(Qt.TextFormat.PlainText)
        self.completeness_note.setWordWrap(True)
        self.completeness_note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.completeness_note)
        self.copy_completeness = self._button(
            body,
            words.LIBRARY_ALBUM_CSV(),
            "albumDetailsCompletenessCSV",
            "copy_completeness",
            words.LIBRARY_ALBUM_CSV_TIP(),
        )
        layout.addWidget(self.copy_completeness)
        layout.addStretch(1)
        scroll.setWidget(body)
        self.fields: list[tuple[str, str]] = []
        self.track_lines: list[str] = []
        self.show_empty()

    def _button(
        self, parent: QWidget, text: str, name: str, action: str, tooltip: str
    ) -> QPushButton:
        button = QPushButton(text, parent)
        button.setObjectName(name)
        button.setToolTip(tooltip)
        button.setAccessibleName(text.rstrip("…"))
        button.clicked.connect(
            lambda _checked=False, value=action, source=button: self.action_requested.emit(
                str(source.property("mainCoverAction") or value)
            )
        )
        return button

    def eventFilter(self, watched: object, event: QEvent) -> bool:
        if watched is self.cover and event.type() == QEvent.Type.MouseButtonDblClick:
            self.cover_activated.emit()
            return True
        return super().eventFilter(watched, event)  # type: ignore[arg-type]

    def show_empty(self) -> None:
        self.cover.clear()
        self.cover.setText(words.LIBRARY_ALBUM_SELECT())
        self.title.setText(words.LIBRARY_ALBUM_NONE())
        self.subtitle.setText(words.LIBRARY_ALBUM_SELECT_HINT())
        self._set_badge(None)
        self._set_rows(())
        self.why.setText("\u2014")
        for button in (self.choose_cover_button, self.research_button, self.show_tracks_button):
            button.setEnabled(False)
        self.more_button.setEnabled(False)
        self.set_main_cover(None)
        self.set_tracks(())
        self.completeness_note.hide()
        self.copy_completeness.hide()

    def set_completeness(self, report: AlbumCompleteness | None, *, loaded: bool) -> None:
        lines = [words.LIBRARY_ALBUM_READ_CACHE()]
        if loaded:
            lines = [words.LIBRARY_ALBUM_UNKNOWN_COMPLETE()]
        if report is not None:
            lines = [
                words.LIBRARY_ALBUM_COMPLETE(
                    coverage=words.LIBRARY_ALBUM_COMPLETE_COUNT(
                        present=report.present, n=report.expected
                    )
                )
            ]
            if report.missing_discs:
                discs = ", ".join(str(disc) for disc in report.missing_discs)
                lines.append(words.LIBRARY_ALBUM_DISCS_MISSING(discs=discs))
            lines.extend(
                words.LIBRARY_ALBUM_TRACK_MISSING(
                    disc=str(track.disc), track=str(track.position), title=track.title
                )
                for track in report.missing
            )
            if report.extra:
                lines.append(words.LIBRARY_ALBUM_TRACKS_EXTRA(count=len(report.extra)))
                lines.extend(
                    words.LIBRARY_ALBUM_TRACK_EXTRA(title=track.title or track.path)
                    for track in report.extra
                )
            if report.folders > 1:
                lines.append(words.LIBRARY_ALBUM_FOLDERS(folders=report.folders))
        self.completeness_note.setText("\n".join(lines))
        self.completeness_note.show()
        self.copy_completeness.setVisible(report is not None)

    def show_facts(self, facts: DetailsFacts) -> None:
        self.title.setText(facts.title)
        self.subtitle.setText(facts.subtitle)
        self._set_badge(facts.badge)
        self._set_rows(facts.rows)
        self.why.setText(facts.why)
        self.why.setAccessibleName(words.LIBRARY_ALBUM_WHY(reason=facts.why))
        self.choose_cover_button.setEnabled(facts.choose_enabled)
        self.choose_cover_button.setToolTip(
            facts.choose_reason or words.LIBRARY_CHOOSE_ALBUM_COVER_TIP()
        )
        for button in (self.research_button, self.show_tracks_button):
            button.setEnabled(True)
        self.more_button.setEnabled(True)
        self.more_actions["show_in_review"].setEnabled(facts.in_review)
        self.more_actions["stand_in"].setEnabled(facts.choose_enabled)
        add_release = self.more_actions["add_to_musicbrainz"]
        add_release.setEnabled(facts.add_to_musicbrainz)
        add_release.setToolTip(
            words.LIBRARY_MB_RELEASE_TIP()
            if facts.add_to_musicbrainz
            else facts.add_to_musicbrainz_reason or words.LIBRARY_MB_RELEASE_TIP()
        )
        self.set_main_cover(facts.main_cover, facts.main_cover_tracks, facts.main_cover_reason)

    def set_main_cover(self, state: str | None, tracks: int = 0, reason: str = "") -> None:
        """Show the Mixed covers fix for the album (see ``DetailsFacts.main_cover``)."""

        button, note = self.main_cover_button, self.main_cover_note
        button.setVisible(state is not None)
        note.setVisible(bool(state in {"none", "better", "choose"} and reason))
        note.setText(reason)
        if state is None:
            return
        if state == "choose":
            button.setText(words.LIBRARY_ALBUM_CHOOSE_MAIN())
            button.setProperty("kind", "write")
            button.setProperty("mainCoverAction", "main_cover_album")
            button.setEnabled(True)
            button.setToolTip(words.LIBRARY_ALBUM_TIE())
        elif state == "better":
            button.setText(words.LIBRARY_ALBUM_BETTER())
            button.setProperty("kind", "primary")
            button.setProperty("mainCoverAction", "choose_cover")
            button.setToolTip(words.LIBRARY_ALBUM_BETTER_TIP())
            button.setEnabled(True)
        else:
            button.setText(
                words.LIBRARY_ALBUM_USE_COVER(n=tracks)
                if state == "offer"
                else words.LIBRARY_ALBUM_MAIN()
            )
            button.setProperty("kind", "write")
            button.setProperty("mainCoverAction", "main_cover_album")
            button.setEnabled(state == "offer" and tracks > 0)
            button.setToolTip(
                words.LIBRARY_ALBUM_READ_OTHERS()
                if state == "reading"
                else reason or words.LIBRARY_ALBUM_MAIN_TIP()
            )
        button.setAccessibleName(button.text().rstrip("…"))
        style = button.style()
        style.unpolish(button)
        style.polish(button)

    def set_cover(self, pixmap: QPixmap | None, *, empty: bool) -> None:
        if pixmap is None or pixmap.isNull():
            self.cover.clear()
            self.cover.setText(
                words.LIBRARY_BADGE_NO_COVER() if empty else words.LIBRARY_ALBUM_READ_COVER()
            )
            return
        ratio = max(1.0, self.devicePixelRatioF())
        target = round(DETAILS_COVER * ratio)
        scaled = pixmap.scaled(
            target,
            target,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(ratio)
        self.cover.setPixmap(scaled)

    def set_tracks(self, lines: Sequence[str], pictures: Sequence[QPixmap | None] = ()) -> None:
        while self.tracks_layout.count():
            item = self.tracks_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        self.track_lines = list(lines)
        for index, line in enumerate(lines):
            label = QLabel(line, self.tracks_host)
            label.setObjectName("albumDetailsTrack")
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            picture = pictures[index] if index < len(pictures) else None
            if picture is None:
                self.tracks_layout.addWidget(label)
            else:
                row = QWidget(self.tracks_host)
                layout = QHBoxLayout(row)
                layout.setContentsMargins(0, 0, 0, 0)
                icon = QLabel(row)
                icon.setPixmap(picture)
                icon.setAccessibleName(line)
                layout.addWidget(icon)
                layout.addWidget(label, 1)
                self.tracks_layout.addWidget(row)

    def _set_badge(self, key: str | None) -> None:
        if self.badge is not None:
            self.badge_row.removeWidget(self.badge)
            self.badge.deleteLater()
            self.badge = None
        if key is not None and key in ALL_STATES_BY_KEY:
            self.badge = StateBadge(key, self.grid_host.parentWidget())
            self.badge.setObjectName("albumDetailsBadge")
            self.badge.setText(library_labels.badge_word(key))
            self.badge.setAccessibleName(self.badge.text())
            self.badge.setAccessibleDescription(library_labels.badge_meaning(key))
            self.badge.setToolTip(self.badge.accessibleDescription())
            self.badge_row.insertWidget(0, self.badge)

    def _set_rows(self, rows: Sequence[tuple[str, str]]) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        self.fields = list(rows)
        for row, (label, value) in enumerate(rows):
            name = QLabel(label, self.grid_host)
            name.setObjectName("albumDetailsLabel")
            name.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            text = QLabel(value or "\u2014", self.grid_host)
            text.setObjectName("albumDetailsValue")
            text.setWordWrap(True)
            text.setTextFormat(Qt.TextFormat.PlainText)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            text.setAccessibleName(f"{label}: {value or words.LIBRARY_ALBUM_NO_VALUE()}")
            self.grid.addWidget(name, row, 0)
            self.grid.addWidget(text, row, 1)


# -- the workspace view --------------------------------------------------------------------


class AlbumsView(QWidget):
    """The Albums view's widgets; ``AlbumsController`` fills them and acts on their signals."""

    filter_changed = Signal(str)
    text_changed = Signal(str)
    sort_changed = Signal(str, bool)
    one_track_changed = Signal(str)
    layout_changed = Signal(str)
    tile_size_changed = Signal(str)
    details_toggled = Signal(bool)
    action_requested = Signal(str)
    facts_offer = Signal(str)
    singles_left = Signal()
    scan_requested = Signal()
    show_all_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("libraryAlbumsView")
        self.setAccessibleName(words.LIBRARY_ALBUMS())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._filter = "needs_attention"
        self._counts: dict[str, int] = {}
        self._facts_available = False
        self._facts_loaded = False
        self._text_factor = 1.0
        self._tile_size = "medium"
        layout.addWidget(self._build_filter_row())
        layout.addWidget(self._build_options_row())
        count_row = QHBoxLayout()
        count_row.setSpacing(12)
        self.count_line = QLabel(self)
        self.count_line.setObjectName("albumsCountLine")
        self.count_line.setWordWrap(True)
        self.count_line.setAccessibleName(words.LIBRARY_ALBUM_COUNT())
        count_row.addWidget(self.count_line, 1)
        self.reading_label = QLabel(self)
        self.reading_label.setObjectName("albumsReadingLabel")
        self.reading_label.hide()
        count_row.addWidget(self.reading_label)
        count_row.addWidget(self.details_toggle)
        layout.addLayout(count_row)
        layout.addWidget(self._build_facts_banner())
        layout.addWidget(self._build_singles_chip())
        layout.addWidget(self._build_selection_bar())

        self.model = AlbumsModel(parent=self)
        self.content_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.content_splitter.setObjectName("albumsContentSplitter")
        self.content_splitter.setChildrenCollapsible(False)
        self.stack = QStackedWidget(self.content_splitter)
        self.stack.setObjectName("albumsViewStack")
        self.grid = AlbumsGridView(self.stack)
        self.grid.setModel(self.model)
        # A filtered write can remove the last row and the details pane in the same
        # event. Redraw even the gaps between the new cells after Qt relays out the grid.
        self.grid_refresh = QTimer(self.grid)
        self.grid_refresh.setSingleShot(True)
        self.grid_refresh.timeout.connect(self.grid.viewport().update)
        self.model.modelReset.connect(self.grid_refresh.start)
        self.table = AlbumsTableView(self.stack)
        self.table.setModel(self.model)
        self.table.setSelectionModel(self.grid.selectionModel())
        self.empty_state = self._build_empty_state()
        self.stack.addWidget(self.grid)
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_state)
        self.details = AlbumDetailsPanel(self.content_splitter)
        self.details.hide()
        self.content_splitter.addWidget(self.stack)
        self.content_splitter.addWidget(self.details)
        self.content_splitter.setStretchFactor(0, 1)
        self.content_splitter.setStretchFactor(1, 0)
        layout.addWidget(self.content_splitter, 1)
        self.album_tracks = QFrame(self)
        self.album_tracks.setObjectName("albumTracksBelowCards")
        tracks_layout = QVBoxLayout(self.album_tracks)
        tracks_layout.setContentsMargins(10, 6, 10, 8)
        self.album_tracks_title = QLabel()
        self.album_tracks_title.setObjectName("albumTracksBelowCardsTitle")
        self.album_tracks_title.setTextFormat(Qt.TextFormat.PlainText)
        tracks_layout.addWidget(self.album_tracks_title)
        self.album_track_list = QListWidget()
        self.album_track_list.setObjectName("albumTrackList")
        self.album_track_list.setAccessibleName(words.LIBRARY_ALBUM_TRACKS_NAME())
        self.album_track_list.setMaximumHeight(128)
        self.album_track_list.setUniformItemSizes(True)
        tracks_layout.addWidget(self.album_track_list)
        layout.addWidget(self.album_tracks)
        self.album_tracks.hide()
        self.details.action_requested.connect(self.action_requested)
        for view in (self.grid, self.table):
            view.open_requested.connect(self._open_details)
            view.escape_pressed.connect(self._escape)
            view.doubleClicked.connect(lambda _index: self.action_requested.emit("activate"))
        self.model.sort_requested.connect(self._sort_from_header)
        self._dimmer: QGraphicsOpacityEffect | None = None
        self.apply_tile_size("medium")

    # -- building --------------------------------------------------------------------------

    def _build_filter_row(self) -> QWidget:
        row = QWidget(self)
        row.setObjectName("albumsFilterRow")
        layout = QVBoxLayout(row) if viewing_draft() else QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.search_box = QLineEdit(row)
        self.search_box.setObjectName("albumsSearchBox")
        self.search_box.setAccessibleName(words.LIBRARY_ALBUM_FILTER())
        self.search_box.setPlaceholderText(words.LIBRARY_ALBUM_FILTER_BY())
        enable_search_clear(self.search_box)
        self.search_box.setMinimumWidth(180)
        self.search_box.textChanged.connect(self.text_changed)
        layout.addWidget(self.search_box, 0 if viewing_draft() else 1)
        chips = QWidget(row)
        chips.setObjectName("albumsCoverFilter")
        chips.setAccessibleName(words.LIBRARY_ALBUM_FILTER_COVER())
        chips_layout = WrappingRowLayout(chips) if viewing_draft() else QHBoxLayout(chips)
        chips_layout.setContentsMargins(0, 0, 0, 0)
        chips_layout.setSpacing(6)
        from PySide6.QtWidgets import QSizePolicy

        from beatneat.ui import messages_pages as messages
        from beatneat.ui.local_choices import SearchCombo

        row.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self._filter_row = row
        self.cover_status = SearchCombo(chips)
        self.cover_status.setObjectName("albumsCoverStatus")
        self.cover_status.setAccessibleName(messages.LIBRARY_COVER_STATUS())
        self.cover_status.setPlaceholderText(messages.LIBRARY_COVER_STATUS())
        self.cover_status.setMinimumContentsLength(10)
        self.cover_status.setSizeAdjustPolicy(
            SearchCombo.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.cover_status.setMinimumWidth(130)
        self.cover_status.hide()
        chips_layout.addWidget(self.cover_status)
        self.chip_group = QButtonGroup(chips)
        self.chip_group.setExclusive(True)
        self.chips: dict[str, QPushButton] = {}
        for key in CHIP_FILTERS:
            chip = QPushButton(album_filter_label(key), chips)
            chip.setObjectName(f"albumsChip_{key}")
            chip.setProperty("filterChip", True)
            chip.setProperty("actionIcon", NO_ACTION_ICON)
            chip.setCheckable(True)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.clicked.connect(lambda _checked=False, value=key: self.filter_changed.emit(value))
            self.chip_group.addButton(chip)
            chips_layout.addWidget(chip)
            self.chips[key] = chip
            self.cover_status.addItem(chip.text(), key)
        self.cover_status.activated.connect(
            lambda index: self.filter_changed.emit(str(self.cover_status.itemData(index)))
        )
        self.more_filters_button = QToolButton(chips)
        self.more_filters_button.setObjectName("albumsMoreFiltersButton")
        self.more_filters_button.setText(words.LIBRARY_ALBUM_MORE_FILTERS())
        self.more_filters_button.setProperty("filterChip", True)
        self.more_filters_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.more_filters_button.setCheckable(True)
        self.more_filters_button.setAccessibleName(words.LIBRARY_ALBUM_MORE_FILTERS())
        self.more_filters_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_filters_menu = QMenu(self.more_filters_button)
        self.more_filters_menu.setObjectName("albumsMoreFiltersMenu")
        self.more_filters_menu.setToolTipsVisible(True)
        self.more_filters_actions: dict[str, QAction] = {}
        for key in MORE_FILTERS:
            action = self.more_filters_menu.addAction(album_filter_label(key))
            action.setObjectName(f"albumsFilterAction_{key}")
            action.setCheckable(True)
            action.triggered.connect(
                lambda _checked=False, value=key: self.filter_changed.emit(value)
            )
            self.more_filters_actions[key] = action
        self.more_filters_menu.addSeparator()
        self.read_facts_action = self.more_filters_menu.addAction(words.LIBRARY_ALBUM_READ())
        self.read_facts_action.setObjectName("albumsReadFactsAction")
        self.read_facts_action.setToolTip(words.LIBRARY_ALBUM_READ_TIP())
        self.read_facts_action.triggered.connect(lambda: self.facts_offer.emit("read"))
        self.more_filters_button.setMenu(self.more_filters_menu)
        chips_layout.addWidget(self.more_filters_button)
        layout.addWidget(chips)
        row.installEventFilter(self)
        return row

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is getattr(self, "_filter_row", None) and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Show,
            QEvent.Type.FontChange,
        ):
            self._fit_cover_menu()
        return super().eventFilter(watched, event)

    def _fit_cover_menu(self) -> None:
        wanted = self.more_filters_button.sizeHint().width() + sum(
            chip.sizeHint().width() + 6 for chip in self.chips.values()
        )
        if not viewing_draft():
            wanted += self.search_box.minimumWidth() + 8
        compact = self._filter_row.width() < wanted
        words = self.cover_status.currentText() or self.cover_status.placeholderText()
        button_width = self.cover_status.fontMetrics().horizontalAdvance(words) + 48
        self.cover_status.setMinimumWidth(max(130, button_width))
        row_layout = self._filter_row.layout()
        if isinstance(row_layout, QHBoxLayout):
            narrow = (
                self._filter_row.width()
                < button_width
                + self.search_box.minimumWidth()
                + self.more_filters_button.sizeHint().width()
                + 14
            )
            row_layout.setDirection(
                QHBoxLayout.Direction.TopToBottom if narrow else QHBoxLayout.Direction.LeftToRight
            )
        for chip in self.chips.values():
            if compact and chip.hasFocus():
                self.cover_status.show()
                self.cover_status.setFocus()
            chip.setVisible(not compact)
        if not compact and self.cover_status.hasFocus():
            self.chips.get(self._filter, self.chips["all"]).setFocus()
        self.cover_status.setVisible(compact)

    def show_album_tracks(
        self,
        entry: AlbumEntry | None,
        lines: Sequence[str] = (),
        pictures: Sequence[QPixmap | None] = (),
    ) -> None:
        self.album_tracks.setVisible(entry is not None)
        if entry is None:
            return
        title = entry.title or words.LIBRARY_UNTITLED_ALBUM()
        self.album_tracks_title.setText(f"{title} · {words.LIBRARY_ALBUM_TRACKS(n=entry.tracks)}")
        self.album_track_list.clear()
        self.album_track_list.addItems(lines)
        self.album_track_list.setIconSize(QSize(32, 32))
        for index, picture in enumerate(pictures):
            if picture is not None:
                self.album_track_list.item(index).setIcon(QIcon(picture))

    def _segment(self, parent: QWidget, text: str, name: str, position: str) -> QPushButton:
        button = QPushButton(text, parent)
        button.setObjectName(name)
        button.setProperty("segment", True)
        button.setProperty("segmentPosition", position)
        button.setProperty("actionIcon", NO_ACTION_ICON)
        button.setCheckable(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        # Its words turn bold when checked: room for them (padding 14 px each side).
        keep_room_for_checked_words(button, 28)
        return button

    def _build_options_row(self) -> QWidget:
        row = QWidget(self)
        row.setObjectName("albumsOptionsRow")
        layout = WrappingRowLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.sort_combo = QComboBox(row)
        self.sort_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.sort_combo.setObjectName("albumsSortCombo")
        self.sort_combo.setAccessibleName(words.LIBRARY_ALBUM_SORT())
        self.sort_combo.setToolTip(words.LIBRARY_ALBUM_SORT_ALL())
        for key in SORTS:
            self.sort_combo.addItem(words.LIBRARY_ALBUM_SORT_MENU(column=_SORTS[key]()), key)
        self.sort_combo.currentIndexChanged.connect(lambda _index: self._emit_sort())
        sorting = QHBoxLayout()
        sorting.addWidget(self.sort_combo)
        # A compact arrow: the order's word is its accessible name and tooltip.
        self.direction_button = QPushButton(ARROW_UP, row)
        self.direction_button.setObjectName("albumsSortDirectionButton")
        self.direction_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.direction_button.setCheckable(True)
        self.direction_button.setMinimumWidth(32)
        self.direction_button.setToolTip(words.LIBRARY_ALBUM_ASC())
        self.direction_button.toggled.connect(self._direction_toggled)
        sorting.addWidget(self.direction_button)
        layout.addLayout(sorting)
        self.one_track_combo = QComboBox(row)
        self.one_track_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.one_track_combo.setObjectName("albumsOneTrackCombo")
        self.one_track_combo.setAccessibleName(words.LIBRARY_ALBUM_SINGLES())
        self.one_track_combo.setToolTip(words.LIBRARY_ALBUM_SINGLES_TIP())
        for choice, label in ONE_TRACK_LABELS:
            self.one_track_combo.addItem(label(), choice)
        self.one_track_combo.currentIndexChanged.connect(
            lambda _index: self.one_track_changed.emit(str(self.one_track_combo.currentData()))
        )
        layout.addWidget(self.one_track_combo)
        layout.addStretch(1)
        layout_switch = QWidget(row)
        layout_switch.setObjectName("albumsLayoutSwitch")
        layout_switch.setAccessibleName(words.LIBRARY_ALBUM_GRID_LIST())
        switch_layout = QHBoxLayout(layout_switch)
        switch_layout.setContentsMargins(0, 0, 0, 0)
        switch_layout.setSpacing(0)
        self.grid_button = self._segment(
            layout_switch, words.LIBRARY_ALBUM_GRID(), "albumsGridButton", "first"
        )
        self.list_button = self._segment(
            layout_switch, words.LIBRARY_ALBUM_LIST(), "albumsListButton", "last"
        )
        self.grid_button.setToolTip(words.LIBRARY_ALBUM_GRID_TIP())
        self.list_button.setToolTip(words.LIBRARY_ALBUM_LIST_TIP())
        self._layout_group = QButtonGroup(layout_switch)
        self._layout_group.setExclusive(True)
        for button, layout_key in ((self.grid_button, "grid"), (self.list_button, "list")):
            self._layout_group.addButton(button)
            switch_layout.addWidget(button)
            button.clicked.connect(
                lambda _checked=False, value=layout_key: self.layout_changed.emit(value)
            )
        layout.addWidget(layout_switch)
        self.tile_size_label = QLabel(words.LIBRARY_ALBUM_SIZE(), row)
        self.tile_size_label.setObjectName("albumsTileSizeLabel")
        sizing = QHBoxLayout()
        sizing.addWidget(self.tile_size_label)
        self.tile_slider = QSlider(Qt.Orientation.Horizontal, row)
        self.tile_slider.setObjectName("albumsTileSizeSlider")
        self.tile_slider.setAccessibleName(words.LIBRARY_ALBUM_TILE_SIZE())
        self.tile_slider.setRange(0, len(TILE_SIZE_ORDER) - 1)
        self.tile_slider.setPageStep(1)
        self.tile_slider.setSingleStep(1)
        self.tile_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.tile_slider.setTickInterval(1)
        self.tile_slider.setFixedWidth(96)
        self.tile_slider.setToolTip(words.LIBRARY_ALBUM_SIZES_TIP())
        self.tile_slider.valueChanged.connect(
            lambda value: self.tile_size_changed.emit(TILE_SIZE_ORDER[int(value)])
        )
        sizing.addWidget(self.tile_slider)
        layout.addLayout(sizing)
        self.details_toggle = QPushButton(words.LIBRARY_ALBUM_INFO(), row)
        self.details_toggle.setObjectName("albumsDetailsToggle")
        self.details_toggle.setProperty("actionIcon", NO_ACTION_ICON)
        self.details_toggle.setCheckable(True)
        self.details_toggle.setAccessibleName(words.LIBRARY_ALBUM_SHOW())
        self.details_toggle.setToolTip(words.LIBRARY_ALBUM_SHOW_TIP())
        self.details_toggle.toggled.connect(self._details_toggled)
        return row

    def _build_facts_banner(self) -> QFrame:
        banner = QFrame(self)
        banner.setObjectName("albumsFactsBanner")
        banner.setAccessibleName(words.LIBRARY_ALBUM_UNREAD())
        layout = QHBoxLayout(banner)
        layout.setContentsMargins(12, 8, 8, 8)
        layout.setSpacing(10)
        explanation = QVBoxLayout()
        explanation.setSpacing(2)
        title = QLabel(words.LIBRARY_ALBUM_NEED_FACTS(), banner)
        title.setObjectName("albumsFactsBannerTitle")
        title.setWordWrap(True)
        explanation.addWidget(title)
        body = QLabel(
            words.LIBRARY_ALBUM_FACTS_INFO(),
            banner,
        )
        body.setObjectName("albumsFactsBannerBody")
        body.setWordWrap(True)
        explanation.addWidget(body)
        layout.addLayout(explanation, 1)
        self.facts_read_button = QPushButton(words.LIBRARY_ALBUM_READ(), banner)
        self.facts_read_button.setObjectName("albumsReadFactsButton")
        self.facts_read_button.setToolTip(words.LIBRARY_ALBUM_READ_ACTION())
        self.facts_read_button.clicked.connect(lambda: self.facts_offer.emit("read"))
        layout.addWidget(self.facts_read_button)
        self.facts_dismiss_button = QPushButton(words.LIBRARY_ALBUM_LATER(), banner)
        self.facts_dismiss_button.setObjectName("albumsFactsDismissButton")
        self.facts_dismiss_button.setProperty("kind", "quiet")
        self.facts_dismiss_button.setToolTip(words.LIBRARY_ALBUM_LATER_TIP())
        self.facts_dismiss_button.clicked.connect(lambda: self.facts_offer.emit("dismiss"))
        layout.addWidget(self.facts_dismiss_button)
        self.facts_read_button.setProperty("actionIcon", "artwork")
        self.facts_dismiss_button.setProperty("actionIcon", NO_ACTION_ICON)
        banner.hide()
        self.facts_banner = banner
        return banner

    def _build_singles_chip(self) -> QFrame:
        chip = QFrame(self)
        chip.setObjectName("albumsSinglesChip")
        layout = QHBoxLayout(chip)
        layout.setContentsMargins(12, 4, 6, 4)
        self.singles_label = QLabel(words.LIBRARY_ALBUM_IN_SINGLES(), chip)
        self.singles_label.setObjectName("albumsSinglesLabel")
        layout.addWidget(self.singles_label, 1)
        back = QPushButton(words.LIBRARY_ALBUM_BACK(), chip)
        back.setObjectName("albumsSinglesBackButton")
        back.setProperty("kind", "quiet")
        back.setToolTip(words.LIBRARY_ALBUM_BACK_TIP())
        back.clicked.connect(self.singles_left)
        layout.addWidget(back)
        back.setProperty("actionIcon", "back")
        chip.hide()
        self.singles_chip = chip
        return chip

    def _build_selection_bar(self) -> QFrame:
        bar = QFrame(self)
        bar.setObjectName("albumsSelectionBar")
        bar.setAccessibleName(words.LIBRARY_ALBUM_ACTIONS_SELECTED())
        bar.setProperty("hasSelection", False)
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 8, 6)
        row.setSpacing(8)
        self.selection_count_label = QLabel(words.LIBRARY_ALBUM_UNSELECTED(), bar)
        self.selection_count_label.setObjectName("albumsSelectionCount")
        row.addWidget(self.selection_count_label)

        def button(text: str, name: str, action: str, tooltip: str) -> QPushButton:
            created = QPushButton(text)
            created.setObjectName(name)
            created.setToolTip(tooltip)
            created.setAccessibleName(text.rstrip("…"))
            created.setEnabled(False)
            created.clicked.connect(
                lambda _checked=False, value=action: self.action_requested.emit(value)
            )
            return created

        self.research_button = button(
            words.LIBRARY_RESEARCH(),
            "albumsResearchButton",
            "research",
            words.LIBRARY_ALBUMS_RESEARCH_TIP(),
        )
        self.research_button.setProperty("kind", "primary")
        # 0.8.17: the Mixed covers fix for the selected albums (one confirmation).
        self.main_cover_button = button(
            words.LIBRARY_ALBUM_MAIN(),
            "albumsMainCoverButton",
            "main_cover",
            words.LIBRARY_ALBUMS_MAIN_TIP(),
        )
        self.main_cover_button.setProperty("kind", "write")
        self.choose_cover_button = button(
            words.LIBRARY_CHOOSE_ALBUM_COVER(),
            "albumsChooseCoverButton",
            "choose_cover",
            words.LIBRARY_ALBUMS_CHOOSE_TIP(),
        )
        self.choose_cover_button.setProperty("kind", "write")
        self.identify_button = button(
            words.LIBRARY_IDENTIFY(),
            "albumsIdentifyButton",
            "identify",
            words.LIBRARY_ALBUMS_IDENTIFY_TIP(),
        )
        self.show_tracks_button = button(
            words.LIBRARY_ALBUM_SHOW_TRACKS(),
            "albumsShowTracksButton",
            "show_tracks",
            words.LIBRARY_ALBUMS_SHOW_TIP(),
        )
        self.show_in_review_button = button(
            words.LIBRARY_SHOW_REVIEW(),
            "albumsShowInReviewButton",
            "show_in_review",
            words.LIBRARY_ALBUMS_REVIEW_TIP(),
        )
        self.selection_actions = SelectionActionBar(
            object_name="albumsSelectionActions",
            accessible_name=words.LIBRARY_ALBUM_ACTIONS_SELECTED(),
            parent=bar,
        )
        self.selection_actions.more_button.setToolTip(words.LIBRARY_ALBUMS_OTHER_TIP())
        for widget in (
            self.main_cover_button,
            self.research_button,
            self.choose_cover_button,
            self.identify_button,
            self.show_tracks_button,
            self.show_in_review_button,
        ):
            self.selection_actions.addWidget(widget)
        self.deep_research_button = button(
            words.LIBRARY_ALBUM_DEEP(),
            "albumsDeepResearchButton",
            "deep_research",
            words.LIBRARY_ALBUM_DEEP_TIP(),
        )
        self.stand_in_button = button(
            words.LIBRARY_FIND_STANDIN(),
            "albumsStandInButton",
            "stand_in",
            words.LIBRARY_ALBUM_STANDIN_TIP(),
        )
        self.folder_posters_button = button(
            words.LIBRARY_FOLDER_ART(),
            "albumsFolderPostersButton",
            "folder_posters",
            words.LIBRARY_ALBUMS_FOLDER_TIP(),
        )
        self.sync_plex_button = button(
            words.LIBRARY_ALBUM_PLEX(),
            "albumsSyncPlexButton",
            "sync_plex",
            words.LIBRARY_ALBUMS_PLEX_TIP(),
        )
        self.play_button = button(
            words.LIBRARY_ALBUM_PLAY(),
            "albumsPlayButton",
            "play",
            words.LIBRARY_ALBUM_PLAY_TIP(),
        )
        self.selection_actions.add_group(
            words.LIBRARY_ALBUM_RESEARCH_GROUP(), (self.deep_research_button,)
        )
        self.selection_actions.add_group(
            words.LIBRARY_ALBUM_COVERS_GROUP(), (self.stand_in_button, self.folder_posters_button)
        )
        self.selection_actions.add_group("Plex", (self.sync_plex_button,))
        self.selection_actions.add_group(words.LIBRARY_ALBUM_LISTEN_GROUP(), (self.play_button,))
        row.addWidget(self.selection_actions, 1)
        self.recycle_button = button(
            words.LIBRARY_ALBUM_REMOVE(),
            "albumsRecycleButton",
            "recycle",
            albums_removal_tooltip("managed_recovery"),
        )
        self.recycle_button.setProperty("kind", "remove")
        row.addWidget(self.recycle_button)
        self.clear_selection_button = button(
            words.LIBRARY_CLEAR(),
            "albumsSelectionClear",
            "clear_selection",
            words.LIBRARY_ALBUM_CLEAR_TIP(),
        )
        self.clear_selection_button.setProperty("kind", "quiet")
        row.addWidget(self.clear_selection_button)
        # Icons named for what each button does (the window decorates the rest by its words).
        for widget, icon in (
            (self.research_button, "research"),
            (self.main_cover_button, "artwork"),
            (self.choose_cover_button, "artwork"),
            (self.show_tracks_button, "filter"),
            (self.show_in_review_button, "approve"),
            (self.stand_in_button, "artwork"),
            (self.folder_posters_button, "folder"),
            (self.clear_selection_button, NO_ACTION_ICON),
        ):
            widget.setProperty("actionIcon", icon)
        self.selection_bar = bar
        return bar

    def _build_empty_state(self) -> QFrame:
        frame = QFrame(self.stack)
        frame.setObjectName("albumsEmptyState")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(24, 40, 24, 24)
        layout.setSpacing(8)
        layout.addStretch(1)
        self.empty_title = QLabel(words.LIBRARY_ALBUM_EMPTY(), frame)
        self.empty_title.setObjectName("albumsEmptyTitle")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty_title)
        self.empty_body = QLabel(frame)
        self.empty_body.setObjectName("albumsEmptyBody")
        self.empty_body.setWordWrap(True)
        self.empty_body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty_body)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.empty_button = QPushButton(words.LIBRARY_ALBUM_SCAN(), frame)
        self.empty_button.setObjectName("albumsEmptyButton")
        self.empty_button.clicked.connect(self._empty_action)
        buttons.addWidget(self.empty_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        layout.addStretch(2)
        self._empty_kind = "no_albums"
        return frame

    # -- state from the controller -----------------------------------------------------------

    def set_text_factor(self, factor: float) -> None:
        self._text_factor = max(0.5, float(factor))
        self.apply_tile_size(self._tile_size)

    def cover_side(self, size: str | None = None) -> int:
        return round(TILE_SIZES.get(size or self._tile_size, 160) * self._text_factor)

    def apply_tile_size(self, size: str) -> None:
        if size not in TILE_SIZES:
            size = "medium"
        self._tile_size = size
        self.grid.tile_delegate.cover_side = self.cover_side(size)
        self.tile_slider.setToolTip(words.LIBRARY_ALBUM_TILE_CURRENT(size=TILE_SIZE_LABELS[size]()))
        position = TILE_SIZE_ORDER.index(size)
        if self.tile_slider.value() != position:
            self.tile_slider.blockSignals(True)
            self.tile_slider.setValue(position)
            self.tile_slider.blockSignals(False)
        self.tile_slider.setAccessibleDescription(TILE_SIZE_LABELS[size]())
        # Uniform items: the grid measures one item again and lays every tile out anew.
        self.grid.fit_grid()
        self.grid.doItemsLayout()

    def set_layout_choice(self, layout: str) -> None:
        self.grid_button.setChecked(layout == "grid")
        self.list_button.setChecked(layout == "list")
        self.tile_slider.setEnabled(layout == "grid")
        self._layout = layout
        self._show_page()
        if layout == "list" and (fitter := fitter_for(self.table)) is not None:
            # Use the revealed viewport immediately, before the first paint.
            fitter.apply()

    @property
    def layout_choice(self) -> str:
        return getattr(self, "_layout", "grid")

    def current_view(self) -> QAbstractItemView:
        return self.table if self.layout_choice == "list" else self.grid

    def set_sort_choice(self, sort: str, descending: bool) -> None:
        index = self.sort_combo.findData(sort)
        self.sort_combo.blockSignals(True)
        self.sort_combo.setCurrentIndex(max(0, index))
        self.sort_combo.blockSignals(False)
        self.direction_button.blockSignals(True)
        self.direction_button.setChecked(descending)
        self.direction_button.blockSignals(False)
        self._show_direction(descending)
        self.direction_button.setAccessibleName(
            words.LIBRARY_ALBUM_SORT_DESC() if descending else words.LIBRARY_ALBUM_SORT_ASC()
        )
        column = SORT_COLUMNS.get(sort)
        header = self.table.horizontalHeader()
        header.blockSignals(True)
        if column is None:
            header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        else:
            header.setSortIndicator(
                column,
                Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder,
            )
        header.blockSignals(False)

    def set_one_track_choice(self, one_track: str) -> None:
        index = self.one_track_combo.findData(one_track)
        self.one_track_combo.blockSignals(True)
        self.one_track_combo.setCurrentIndex(max(0, index))
        self.one_track_combo.blockSignals(False)

    def set_details_visible(self, shown: bool) -> None:
        self.details_toggle.blockSignals(True)
        self.details_toggle.setChecked(shown)
        self.details_toggle.blockSignals(False)
        self._apply_details(shown)

    def set_filter_choice(self, album_filter: str) -> None:
        self._filter = album_filter
        for key, chip in self.chips.items():
            chip.setChecked(key == album_filter)
        if album_filter not in self.chips:
            # An exclusive group keeps one chip checked: uncheck them all through it.
            self.chip_group.setExclusive(False)
            for chip in self.chips.values():
                chip.setChecked(False)
            self.chip_group.setExclusive(True)
        for key, action in self.more_filters_actions.items():
            action.setChecked(key == album_filter)
        self._render_filter_words()

    def set_counts(
        self, counts: Mapping[str, int], *, facts_available: bool, facts_loaded: bool
    ) -> None:
        self._counts = dict(counts)
        self._facts_available = facts_available
        self._facts_loaded = facts_loaded
        self._render_filter_words()

    def _render_filter_words(self) -> None:
        counts = self._counts
        for key, chip in self.chips.items():
            count = counts.get(key)
            text = (
                album_filter_label(key)
                if count is None
                else f"{album_filter_label(key)} {display_number(count)}"
            )
            chip.setText(text)
            chip.setAccessibleName(
                words.LIBRARY_ALBUM_FOR_FILTER(name=album_filter_label(key, lower=True))
                if count is None
                else words.LIBRARY_ALBUM_FILTER_COUNT(
                    name=album_filter_label(key, lower=True), n=count
                )
            )
        for key, action in self.more_filters_actions.items():
            label = album_filter_label(key)
            count = counts.get(key)
            if key in FACT_FILTERS and not self._facts_available:
                action.setEnabled(False)
                action.setText(words.LIBRARY_ALBUM_FILTER_UNREAD(name=label))
                action.setToolTip(words.LIBRARY_ALBUM_FILTER_UNREAD_TIP(name=label))
            elif key in {"check_cover", "not_identified"} and not self._facts_loaded:
                action.setEnabled(True)
                action.setText(words.LIBRARY_ALBUM_FILTER_READING(name=label))
                action.setToolTip(
                    words.LIBRARY_ALBUM_FILTER_READING_TIP(hint=self._filter_tooltip(key))
                )
            else:
                action.setEnabled(True)
                action.setText(label if count is None else f"{label} {display_number(count)}")
                action.setToolTip(self._filter_tooltip(key))
        self.read_facts_action.setVisible(not self._facts_available)
        if self._filter in self.more_filters_actions:
            count = counts.get(self._filter)
            label = album_filter_label(self._filter)
            self.more_filters_button.setText(
                label if count is None else f"{label} {display_number(count)}"
            )
            self.more_filters_button.setChecked(True)
        else:
            self.more_filters_button.setText(words.LIBRARY_ALBUM_MORE_FILTERS())
            self.more_filters_button.setChecked(False)
        for i, chip in enumerate(self.chips.values()):
            self.cover_status.setItemText(i, chip.text())
        self.cover_status.setCurrentIndex(self.cover_status.findData(self._filter))
        self.cover_status.setToolTip(
            self.cover_status.currentText() or self.cover_status.accessibleName()
        )
        self._fit_cover_menu()

    @staticmethod
    def _filter_tooltip(key: str) -> str:
        return {
            "check_cover": (words.LIBRARY_ALBUM_CHECK_TIP()),
            "small_cover": (words.LIBRARY_ALBUM_SMALL_TIP()),
            "mixed_covers": words.LIBRARY_ALBUM_MIXED_TIP(),
            "not_identified": words.LIBRARY_ALBUM_UNIDENTIFIED_TIP(),
            INCOMPLETE_FILTER: words.LIBRARY_ALBUM_INCOMPLETE_TIP(),
        }.get(key, "")

    def set_count_line(self, text: str) -> None:
        self.count_line.setText(text)
        self.count_line.setAccessibleDescription(text)

    def set_reading(self, text: str) -> None:
        """ "Reading albums…" while a read runs: the previous grid stays, dimmed."""

        self.reading_label.setText(text)
        self.reading_label.setVisible(bool(text))
        reading = bool(text) and self.model.rowCount() > 0
        if reading and self._dimmer is None:
            self._dimmer = QGraphicsOpacityEffect(self.stack)
            self._dimmer.setOpacity(0.55)
            self.stack.setGraphicsEffect(self._dimmer)
        elif not reading and self._dimmer is not None:
            self.stack.setGraphicsEffect(None)  # type: ignore[arg-type]
            self._dimmer = None

    @property
    def dimmed(self) -> bool:
        return self._dimmer is not None

    def set_facts_offer(self, shown: bool) -> None:
        self.facts_banner.setVisible(shown)

    def set_singles(self, label: str | None) -> None:
        self.singles_chip.setVisible(label is not None)
        if label is not None:
            self.singles_label.setText(label)

    def set_empty(
        self, kind: str | None, *, title: str = "", body: str = "", button: str = ""
    ) -> None:
        """No albums at all (``no_albums``), none for the filter (``filtered``), or None."""

        self._empty_kind = kind or ""
        if kind is not None:
            self.empty_title.setText(title)
            self.empty_body.setText(body)
            self.empty_button.setText(button)
            self.empty_button.setVisible(bool(button))
        self._show_page()

    def _show_page(self) -> None:
        if self._empty_kind:
            self.stack.setCurrentWidget(self.empty_state)
        else:
            self.stack.setCurrentWidget(self.current_view())

    def _empty_action(self) -> None:
        if self._empty_kind == "no_albums":
            self.scan_requested.emit()
        else:
            self.show_all_requested.emit()

    def set_selection_summary(self, albums: int, tracks: int) -> None:
        self.selection_count_label.setText(
            words.LIBRARY_ALBUM_UNSELECTED()
            if albums == 0
            else f"{words.LIBRARY_ALBUM_SELECTED_COUNT(n=albums)} · "
            f"{words.LIBRARY_ALBUM_TRACKS(n=tracks)}"
        )
        self.selection_bar.setProperty("hasSelection", albums > 0)
        style = self.selection_bar.style()
        if style is not None:
            style.unpolish(self.selection_bar)
            style.polish(self.selection_bar)
        self.research_button.setText(
            words.LIBRARY_ALBUMS_RESEARCH() if albums > 1 else words.LIBRARY_RESEARCH()
        )
        self.research_button.setAccessibleName(self.research_button.text())
        self.recycle_button.setText(
            words.LIBRARY_ALBUM_REMOVE()
            if albums == 0
            else words.LIBRARY_ALBUM_REMOVE_FILES(n=tracks)
        )
        self.recycle_button.setAccessibleName(self.recycle_button.text().rstrip("…"))

    def set_removal_destination(self, destination: str) -> None:
        """Remove files…'s tooltip names where the files go (Where removed local files go)."""

        tip = albums_removal_tooltip(destination)
        self.recycle_button.setProperty("defaultTip", tip)
        self.recycle_button.setToolTip(tip)

    def set_action_state(self, name: str, enabled: bool, reason: str = "") -> None:
        button = {
            "research": self.research_button,
            "main_cover": self.main_cover_button,
            "choose_cover": self.choose_cover_button,
            "identify": self.identify_button,
            "show_tracks": self.show_tracks_button,
            "show_in_review": self.show_in_review_button,
            "deep_research": self.deep_research_button,
            "stand_in": self.stand_in_button,
            "folder_posters": self.folder_posters_button,
            "sync_plex": self.sync_plex_button,
            "play": self.play_button,
            "recycle": self.recycle_button,
            "clear_selection": self.clear_selection_button,
        }[name]
        button.setEnabled(enabled)
        default = button.property("defaultTip")
        if default is None:
            button.setProperty("defaultTip", button.toolTip())
            default = button.toolTip()
        button.setToolTip(str(default) if enabled or not reason else f"{reason}\n\n{default}")

    # -- reacting ----------------------------------------------------------------------------

    def _emit_sort(self) -> None:
        sort = str(self.sort_combo.currentData())
        self.sort_changed.emit(sort, self.direction_button.isChecked())

    def _direction_toggled(self, descending: bool) -> None:
        self._show_direction(descending)
        self._emit_sort()

    def _show_direction(self, descending: bool) -> None:
        self.direction_button.setText(ARROW_DOWN if descending else ARROW_UP)
        self.direction_button.setToolTip(
            words.LIBRARY_ALBUM_DESC() if descending else words.LIBRARY_ALBUM_ASC()
        )
        self.direction_button.setAccessibleName(
            words.LIBRARY_ALBUM_SORT_DESC() if descending else words.LIBRARY_ALBUM_SORT_ASC()
        )

    @property
    def descending(self) -> bool:
        return self.direction_button.isChecked()

    def _sort_from_header(self, sort: str, descending: bool) -> None:
        self.set_sort_choice(sort, descending)
        self.sort_changed.emit(sort, descending)

    def _details_toggled(self, shown: bool) -> None:
        self._apply_details(shown)
        self.details_toggled.emit(shown)

    def _apply_details(self, shown: bool) -> None:
        self.details.setVisible(shown)
        self.details_toggle.setAccessibleName(
            words.LIBRARY_ALBUM_HIDE() if shown else words.LIBRARY_ALBUM_SHOW()
        )
        if shown:
            width = max(self.content_splitter.width(), DETAILS_WIDTH + 480)
            self.content_splitter.setSizes((width - DETAILS_WIDTH, DETAILS_WIDTH))

    def _open_details(self) -> None:
        current = self.current_view().currentIndex()
        entry = current.data(ALBUM_ROLE) if current.isValid() else None
        if isinstance(entry, AlbumEntry) and entry.key == SINGLES_KEY:
            self.action_requested.emit("activate")
            return
        if not self.details_toggle.isChecked():
            self.details_toggle.setChecked(True)
        self.details.choose_cover_button.setFocus()

    def _escape(self) -> None:
        if self.details_toggle.isChecked():
            self.details_toggle.setChecked(False)


__all__ = [
    "ALBUM_ROLE",
    "CHIP_FILTERS",
    "COLUMNS",
    "DETAILS_WIDTH",
    "MORE_FILTERS",
    "SINGLES_KEY",
    "STATES_ROLE",
    "TILE_SIZES",
    "TILE_SIZE_ORDER",
    "AlbumDetailsPanel",
    "AlbumTileDelegate",
    "AlbumsGridView",
    "AlbumsModel",
    "AlbumsTableView",
    "AlbumsView",
    "DetailsFacts",
    "accessible_tile_name",
    "cover_badge_key",
    "local_day",
    "tracks_line",
]
