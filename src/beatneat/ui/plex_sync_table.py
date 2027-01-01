"""Sync to Plex lists each change with its own tick.

Only the cover rows of one album share a tick. The model holds all rows and the view asks
only for the cells it paints.

0.9.10: under the chips "Matches" and "Not compared", and before any comparison, the list holds
the songs themselves: the track, its file and its state. A whole library stands there, so a search
or another order goes through it in short steps between which the window answers.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from heapq import merge
from pathlib import PureWindowsPath
from typing import Any, Final

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRect,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeyEvent, QPainter, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QStyle,
    QStyleOptionViewItem,
    QTableView,
)

from beatneat.db.engine import SessionFactory
from beatneat.ui import review_messages as msg
from beatneat.ui.design_system import option_tokens
from beatneat.ui.plex_sync_rows import (
    ALL,
    CHIPS,
    MATCHES,
    NEEDS,
    NEW,
    SPLIT,
    STAYS,
    UNREAD,
    SyncReview,
    SyncRow,
)
from beatneat.ui.table_fit import CELL_PADDING, TableFit, fit_table, show_column
from beatneat.ui.table_widgets import PersistentTableBehavior, SortableHeaderView
from beatneat.ui.tool_changes import LEFT_OUT_ROLE, ChangeCellDelegate

TICK, TRACK, FIELD, IN_FILE, IN_PLEX, AFTER = range(6)
WHERE_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 20
SAME_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 21
_COLUMNS: Final = (
    None,
    msg.PLEX_SYNC_COLUMN_TRACK,
    msg.PLEX_SYNC_COLUMN_FIELD,
    msg.PLEX_SYNC_COLUMN_FILE,
    msg.PLEX_SYNC_COLUMN_PLEX,
    msg.PLEX_SYNC_COLUMN_AFTER,
)
_COLUMN_IDS: Final = ("Tick", "Track", "Field", "In your file", "In Plex now", "After sync")
_WIDTHS: Final = (34, 260, 110, 180, 180, 180)
# The chips under which the list holds songs, not changes.
SONGS: Final = frozenset({MATCHES, UNREAD})
# A list of up to so many rows is searched and sorted at once, a longer one in steps of as many.
_STEP: Final = 4_000


def _field_width(font: QFont) -> int:
    """Room for the longest name in the Field column, in the person's text size and language."""

    metrics = QFontMetrics(font)
    named = [message for key, message in CHIPS.items() if key not in {ALL, MATCHES, NEEDS, *STAYS}]
    named.append(msg.PLEX_SYNC_ARTIST_ITEM)
    # A cell of this list has wider margins than CELL_PADDING counts with.
    return max(metrics.horizontalAdvance(message()) for message in named) + CELL_PADDING + 12


_FIT: Final = TableFit(
    elastic={TRACK: 12, IN_FILE: 8, IN_PLEX: 8, AFTER: 8},
    compact={FIELD: _field_width},
    weights={TRACK: 2.2, IN_FILE: 1.3, IN_PLEX: 1.3, AFTER: 1.6},
)
_TICKS: Final = {
    None: Qt.CheckState.PartiallyChecked,
    True: Qt.CheckState.Checked,
    False: Qt.CheckState.Unchecked,
}
type _Index = QModelIndex | QPersistentModelIndex


class SyncRowsModel(QAbstractTableModel):
    """The rows a chip and the search let through, in the chosen order, and the ticked tracks."""

    ticks_changed = Signal()
    # The list stands again after a search or another order of a long list.
    listed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.review = SyncReview()
        self.chosen: set[int] = set()
        self._start_empty = False
        self.off: set[tuple[int, str]] = set()
        self._counts: Counter[int] = Counter()
        self._merge_heads: set[int] = set()
        self._paired: set[int] = set()
        self._partial: set[int] = set()
        self._album: dict[int, int] = {}
        self._moving: list[int] = []
        self._whole: list[int] = []
        self.parted = 0
        self.ticked_rows = self.ticked_new = self.waiting_merges = 0
        self.left: dict[int, str] = {}  # tracks whose tick Sync took off, with the reason
        self._shown: Sequence[int] = ()
        self._chip, self._words = ALL, ""
        self._sort: tuple[int, bool] = (-1, False)
        self._steps: Iterator[Sequence[int] | None] | None = None
        self._next = QTimer(self)
        self._next.setInterval(0)
        self._next.timeout.connect(self._step)

    # What is listed -------------------------------------------------------------------------

    def set_review(self, review: SyncReview, chip: str = ALL, *, start_empty: bool = False) -> None:
        """Prepared comparisons wait for explicit choices, including on later pages."""

        self.review = review
        self._start_empty = start_empty
        self._reset_ticks(False if start_empty else None)
        self.left = {}
        self._chip, self._words = chip, ""
        self._list()

    def grow(self, review: SyncReview) -> None:
        """The comparison went on: its new rows stand at the end of the list, or where the search
        and the order put them. (The rows of its earlier parts keep their places.)"""

        first = len(self.review.sent)
        self.review = review
        self._add_ticks(review.sent[first:], False if self._start_empty else None)
        shown, places = self._shown, review.places(self._chip)
        if self._words or self._sort[0] >= 0 or self._chip == UNREAD:
            self._list()
        elif len(places) > len(shown):
            self.beginInsertRows(QModelIndex(), len(shown), len(places) - 1)
            self._shown = places
            self.endInsertRows()

    def set_filter(self, chip: str, words: str) -> None:
        words = words.strip().casefold()
        if (chip, words) != (self._chip, self._words):
            self._chip, self._words = chip, words
            self._list()

    @property
    def searching(self) -> bool:
        return self._words != ""

    @property
    def lists_songs(self) -> bool:
        """Whether the list holds songs (the track, its file and its state), not changes."""

        return self._chip in SONGS and not self.review.ended

    def sort_by(self, column: int, descending: bool) -> None:
        self._sort = (column, descending)
        self._list()

    def _list(self) -> None:
        """Put the chip's rows in the list: at once, or in steps for a long list. Until those are
        done the list stays as it is, but not with rows of another comparison."""

        places = self.review.places(self._chip)
        self._next.stop()
        self._steps = None
        if len(places) <= _STEP or (not self._words and self._sort[0] < 0):
            self._show([*self._ordered(places)][-1] or ())
            return
        self._show(())
        self._steps = self._ordered(places)
        self._next.start()

    def _step(self) -> None:
        shown = next(self._steps, ()) if self._steps is not None else ()
        if shown is not None:
            self._next.stop()
            self._steps = None
            self._show(shown)

    @property
    def listing(self) -> bool:
        """Whether a search or another order of a long list is still under way."""

        return self._next.isActive()

    def _show(self, shown: Sequence[int]) -> None:
        self.beginResetModel()
        self._shown = shown
        self.endResetModel()
        self.listed.emit()

    def _ordered(self, places: Sequence[int]) -> Iterator[Sequence[int] | None]:
        """``places`` that the search lets through, in the chosen order. None after each step but
        the last, which gives them all."""

        if self._words:
            found: list[int] = []
            for first in range(0, len(places), _STEP):
                found += filter(self._found, places[first : first + _STEP])
                yield None
            places = found
        column, descending = self._sort
        if column >= 0:
            runs = []
            for first in range(0, len(places), _STEP):
                part = places[first : first + _STEP]
                runs.append(sorted(part, key=self._key, reverse=descending))
                yield None
            places = []
            for place in merge(*runs, key=self._key, reverse=descending):
                places.append(place)
                if len(places) % _STEP == 0:
                    yield None
        yield places

    def _found(self, place: int) -> bool:
        title, where = self.review.words(place)
        return self._words in title.casefold() or self._words in where.casefold()

    def _key(self, place: int) -> tuple[Any, ...]:
        column = self._sort[0]
        if column in {TICK, TRACK} or place < 0:
            title, where = self.review.words(place)
            if place < 0 and column == IN_FILE:
                return (_file_name(self.review.songs.path[~place]).casefold(),)
            named = (title.casefold(), where.casefold())
            if column == TICK and place >= 0:
                return (self.ticked(self.review.rows[place]) is False, *named)
            return (*named, place) if column in {TICK, TRACK} else ("",)
        return (self._value(self.review.rows[place], column).casefold(),)

    def row_at(self, index: _Index) -> SyncRow | None:
        return (
            self.review.row(self._shown[index.row()])
            if index.isValid() and index.row() < len(self._shown)
            else None
        )

    def same_track(self, index: _Index) -> Sequence[SyncRow]:
        """Every row of the file at ``index``."""

        if not index.isValid() or index.row() >= len(self._shown):
            return ()
        place = self._shown[index.row()]
        return self.review.same(place) if place >= 0 else ()

    # Ticks ----------------------------------------------------------------------------------

    def ticked(self, row: SyncRow) -> bool:
        return bool(row.tracks) and (row.tracks[0], row.chip) not in self.off

    def partial_move(self) -> bool:
        """Plex cannot send just half of a move between albums."""
        return bool(self._partial)

    def _reset_ticks(self, chosen: bool | None = None) -> None:
        self.chosen.clear()
        self.off.clear()
        self._counts.clear()
        self._merge_heads.clear()
        self._paired.clear()
        self._partial.clear()
        self._album.clear()
        self._moving.clear()
        self._whole.clear()
        self.parted = 0
        self.ticked_rows = self.ticked_new = self.waiting_merges = 0
        self._add_ticks(self.review.sent, chosen)

    def _add_ticks(self, rows: Iterable[SyncRow], chosen: bool | None = None) -> None:
        """Count each merge once on the bar and once per member in the track selection."""
        moving: set[int] = set()
        for row in rows:
            merge = row.kind == "split"
            if merge:
                self._merge_heads.add(row.tracks[0])
            elif row.chip in {"album", "album_artist"}:
                track = row.tracks[0]
                if track in moving:
                    self._paired.add(track)
                moving.add(track)
            if chosen or (chosen is None and not merge):
                self._counts.update(row.tracks)
                self.chosen.update(row.tracks)
                self.ticked_rows += 1
                self.ticked_new += row.chip == NEW
            else:
                self.off.update((t, row.chip) for t in row.tracks)
                self.waiting_merges += merge
        # An album stays together only if none move or all move to the same place.
        for size, tracks in self.review.parts[len(self._moving) :]:
            self._album.update(dict.fromkeys(tracks, len(self._moving)))
            count = len(self.chosen.intersection(tracks))
            whole = size if len(set(tracks.values())) == 1 else -1
            self._moving.append(count)
            self._whole.append(whole)
            self.parted += count not in (0, whole)

    def omissions(self) -> dict[str, frozenset[str]]:
        fields: dict[str, set[str]] = {}
        for track, chip in self.off:
            if track in self.chosen or self.ticked_new:
                fields.setdefault(self.review.tracks[track].path, set()).add(chip)
                if track not in self.chosen:
                    fields[self.review.tracks[track].path].add("observer")
        if self.ticked_new:
            for track in self.review.apart - self.chosen:
                fields.setdefault(self.review.tracks[track].path, set()).update(
                    ("observer", "album_artist")
                )
        return {path: frozenset(keys) for path, keys in fields.items()}

    def tick(self, row: SyncRow, chosen: bool, *, position: int | None = None) -> None:
        if row.left_out or not self.review.changing.issuperset(row.tracks):
            return
        tracks = self.review.together(row.tracks) if row.chip == "artwork" else row.tracks
        self._set_ticks(
            ((t, row.chip) for t in tracks), chosen, position if len(tracks) == 1 else None
        )

    def choose(self, tracks: Collection[int], chosen: bool) -> None:
        wanted = set(tracks)
        self._set_ticks(
            (
                (t, row.chip)
                for row in self.review.sent
                if not wanted.isdisjoint(row.tracks)
                for t in row.tracks
            ),
            chosen,
        )

    def _set_ticks(
        self, keys: Iterable[tuple[int, str]], chosen: bool, position: int | None = None
    ) -> None:
        delta = 1 if chosen else -1
        for key in keys:
            if (key in self.off) != chosen:
                continue
            track, chip = key
            if chosen:
                self.off.remove(key)
                self.chosen.add(track)
            else:
                self.off.add(key)
            self._counts[track] += delta
            if not self._counts[track]:
                self.chosen.discard(track)
            if self._counts[track] == int(chosen) and track in self._album:
                album = self._album[track]
                together = (0, self._whole[album])
                self.parted -= self._moving[album] not in together
                self._moving[album] += delta
                self.parted += self._moving[album] not in together
            if chip == SPLIT:
                if track not in self._merge_heads:
                    continue
                self.waiting_merges -= delta
            elif chip == NEW:
                self.ticked_new += delta
            elif track in self._paired and chip in {"album", "album_artist"}:
                self._partial.symmetric_difference_update((track,))
            self.ticked_rows += delta
        self._ticked(position)

    def leave_out(self, tracks: Collection[int], why: str) -> None:
        """Untick these tracks; their rows say why, until they are ticked again."""

        self.left.update(dict.fromkeys(tracks, why))
        self.choose(tracks, False)

    def why_left(self, row: SyncRow) -> str:
        """Why Sync took the row's tick off ("": it did not, or you ticked it again)."""

        if not self.left or self.ticked(row) is not False:
            return ""
        return next((self.left[track] for track in row.tracks if track in self.left), "")

    def tick_all(self, chosen: bool) -> None:
        self._reset_ticks(chosen)
        self._ticked()

    def _ticked(self, position: int | None = None) -> None:
        if self._shown:
            self.dataChanged.emit(
                self.index(position or 0, TICK),
                self.index(len(self._shown) - 1 if position is None else position, TICK),
                [Qt.ItemDataRole.CheckStateRole],
            )
        self.ticks_changed.emit()

    # The model's cells ----------------------------------------------------------------------

    def rowCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._shown)

    def columnCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(_COLUMNS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation != Qt.Orientation.Horizontal or not 0 <= section < len(_COLUMNS):
            return None
        column = _COLUMNS[section]
        if column is None:
            return (
                msg.PLEX_SYNC_CHOOSE_TRACKS() if role == Qt.ItemDataRole.AccessibleTextRole else ""
            )
        if section == AFTER and self.review.ended:
            column = msg.PLEX_SYNC_COLUMN_REASON
        elif self.lists_songs:
            column = {IN_FILE: msg.PLEX_SYNC_COLUMN_NAME, AFTER: msg.PLEX_SYNC_COLUMN_STATE}.get(
                section, column
            )
        return column() if role == Qt.ItemDataRole.DisplayRole else None

    def flags(self, index: _Index) -> Qt.ItemFlag:
        flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        row = self.row_at(index)
        if index.column() == TICK and row is not None and not (row.left_out or self.review.ended):
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def _value(self, row: SyncRow, column: int) -> str:
        if column == IN_FILE and self.lists_songs:
            return _file_name(self.review.file(row))
        return {
            TRACK: row.title,
            FIELD: row.label,
            IN_FILE: row.file_value,
            IN_PLEX: row.plex_value,
            AFTER: row.result if row.kind == "artist" else row.left_out or row.result,
        }.get(column, "")

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        row = self.row_at(index)
        if row is None:
            return None
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._value(row, column)
        if role == Qt.ItemDataRole.CheckStateRole:
            if column != TICK or row.left_out or self.review.ended:
                return None
            return _TICKS[self.ticked(row)]
        if role == LEFT_OUT_ROLE:
            return bool(row.left_out) if column == TICK else None
        if role in {Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.AccessibleTextRole}:
            if column == TICK:
                why = self.why_left(row)
                if role == Qt.ItemDataRole.AccessibleTextRole:
                    return f"{row.title}. {why}" if why else row.title
                return why or None
            if column == TRACK and row.where:
                return f"{row.title} · {row.where}"
            if column == IN_FILE and self.lists_songs:
                return self.review.file(row)
            return self._value(row, column)
        if column == TRACK and role == WHERE_ROLE:
            return row.where
        if column == TRACK and role == SAME_ROLE:
            above = self.review.row(self._shown[index.row() - 1]) if index.row() else None
            return (
                above is not None
                and above.tracks == row.tracks != ()
                and {"split", "artist"}.isdisjoint({above.kind, row.kind})
            )
        return None

    def setData(self, index: _Index, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:
        row = self.row_at(index)
        if role != Qt.ItemDataRole.CheckStateRole or index.column() != TICK or row is None:
            return False
        self.tick(row, Qt.CheckState(value) == Qt.CheckState.Checked, position=index.row())
        return True


def _file_name(path: str) -> str:
    return PureWindowsPath(path).name


class _SyncDelegate(ChangeCellDelegate):
    """The track with its artist and album in one line, the value now struck through and the
    value after in bold."""

    def initStyleOption(self, option: QStyleOptionViewItem, index: _Index) -> None:
        super().initStyleOption(option, index)
        column = index.column()
        model = index.model()
        if not isinstance(model, SyncRowsModel) or model.review.ended:
            return
        row = model.row_at(index)
        if row is None or row.left_out:
            return
        if column == AFTER:
            option.font.setWeight(QFont.Weight.DemiBold)
        elif column == IN_PLEX and row.kind == "field":
            option.font.setStrikeOut(True)
            muted = QColor(option_tokens(option, option.widget).get("text2", "#808080"))
            for role in (QPalette.ColorRole.Text, QPalette.ColorRole.HighlightedText):
                option.palette.setColor(role, muted)

    def _paint_cell(self, painter: QPainter, option: QStyleOptionViewItem, index: _Index) -> None:
        if index.column() != TRACK:
            super()._paint_cell(painter, option, index)
            return
        shown = QStyleOptionViewItem(option)
        self.initStyleOption(shown, index)
        title, shown.text = shown.text, ""
        widget = shown.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, shown, painter, widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, shown, widget) + 1
        area = shown.rect.adjusted(margin, 0, -margin, 0)
        if area.width() <= 0:
            return
        tokens = option_tokens(shown, widget)
        muted = QColor(tokens.get("text2", "#808080"))
        same = bool(index.data(SAME_ROLE))
        where = str(index.data(WHERE_ROLE) or "")
        captioned = same or where != ""
        caption = msg.PLEX_SYNC_SAME_TRACK() if same else where
        title_font = QFont(shown.font)
        if not same:
            title_font.setWeight(QFont.Weight.DemiBold)
        text = shown.palette.color(QPalette.ColorRole.Text)
        bold, plain = QFontMetrics(title_font), QFontMetrics(shown.font)
        title_width = bold.horizontalAdvance(title) + 1
        gap = 8
        if captioned:
            # The title keeps at least three fifths of the cell.
            wanted = plain.horizontalAdvance(caption) + 1
            title_width = min(title_width, max(area.width() - gap - wanted, area.width() * 3 // 5))
        title_width = min(title_width, area.width())
        align = int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        elide = Qt.TextElideMode.ElideRight
        painter.save()
        try:
            painter.setFont(title_font)
            painter.setPen(muted if same else text)
            box = QRect(area.left(), area.top(), title_width, area.height())
            painter.drawText(box, align, bold.elidedText(title, elide, title_width))
            left = area.left() + title_width + gap
            if captioned and area.right() - left > 2 * plain.averageCharWidth():
                painter.setFont(shown.font)
                painter.setPen(muted)
                box = QRect(left, area.top(), area.right() - left, area.height())
                painter.drawText(box, align, plain.elidedText(caption, elide, box.width()))
        finally:
            painter.restore()


class SyncTable(QTableView):
    """The list itself; Space ticks the selected row from any column."""

    def __init__(
        self,
        locked: Callable[[], bool],
        *,
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("plexSyncReviewTable")
        self.setAccessibleName(msg.PLEX_SYNC_TABLE())
        self._locked = locked
        self.rows = SyncRowsModel(self)
        self.setModel(self.rows)
        self.setHorizontalHeader(SortableHeaderView(self))
        self.setItemDelegate(_SyncDelegate(self, locked))
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setWordWrap(False)
        self.setTabKeyNavigation(False)
        self.verticalHeader().hide()
        self.layout_state: PersistentTableBehavior | None = None
        if session_factory is not None:
            self.layout_state = PersistentTableBehavior(
                self,
                session_factory,
                table_id="plex-sync-review",
                column_ids=_COLUMN_IDS,
                default_widths=_WIDTHS,
                default_sort_column=-1,
                remember_order=True,
                server_sort=self.rows.sort_by,
                fit=_FIT,
            )
        else:
            fit_table(self, _FIT, default_widths=_WIDTHS)
            self.setColumnWidth(TICK, _WIDTHS[TICK])

    def show_review(
        self, review: SyncReview, chip: str = ALL, *, start_empty: bool = False
    ) -> None:
        """List a comparison, its songs, or what an update left: then only the track and the
        reason."""

        self.rows.set_review(review, chip, start_empty=start_empty)
        self.show_columns()
        if self.rows.rowCount():
            self.selectRow(0)

    def show_columns(self) -> None:
        """The columns that the listed rows have words for."""

        ended, songs = self.rows.review.ended, self.rows.lists_songs
        for column in (TICK, FIELD, IN_FILE, IN_PLEX):
            show_column(self, column, not (ended or (songs and column != IN_FILE)))
        self.horizontalHeader().viewport().update()

    def same_track(self) -> Sequence[SyncRow]:
        """Every row of the selected row's file."""

        return self.rows.same_track(self.selectionModel().currentIndex())

    def selected(self) -> SyncRow | None:
        current = self.selectionModel().currentIndex()
        return self.rows.row_at(current)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        row = self.selected()
        if event.key() == Qt.Key.Key_Space and row is not None and not self._locked():
            self.rows.tick(row, not self.rows.ticked(row), position=self.currentIndex().row())
            event.accept()
            return
        super().keyPressEvent(event)


__all__ = ["AFTER", "FIELD", "IN_FILE", "IN_PLEX", "TICK", "TRACK", "SyncRowsModel", "SyncTable"]
