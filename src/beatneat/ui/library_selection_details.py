"""Library selection details. Index reads and thumbnail requests stay off the window thread."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
from threading import Event
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QFont, QFontMetrics, QPainter, QPalette, QPixmap, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.selection_facts import selection_parts
from beatneat.domain.library import InventoryFilter
from beatneat.messages import display_number
from beatneat.ui import messages_library as msg
from beatneat.ui import review_messages as words
from beatneat.ui.library_labels import badge_word
from beatneat.ui.service_task import Progress, TaskRunner

if TYPE_CHECKING:
    from beatneat.ui.activity_strip import StripStatusLabel

_BLOCK = 100
_ROOT = QModelIndex()
type Index = QModelIndex | QPersistentModelIndex


@dataclass(frozen=True, slots=True)
class Selection:
    """An ordered snapshot. Select all reuses the existing tuple without copying it."""

    ids: tuple[int, ...]
    inventory_filter: InventoryFilter | None = None
    excluded: frozenset[int] = frozenset()

    @property
    def count(self) -> int:
        return len(self.ids) - len(self.excluded)

    def page(self, start: int) -> tuple[int, ...]:
        if not self.excluded:
            return self.ids[start : start + _BLOCK]
        return tuple(islice((i for i in self.ids if i not in self.excluded), start, start + _BLOCK))


@contextmanager
def _reader(factory: SessionFactory, stop: Event) -> Iterator[Session]:
    """Interrupt only this worker's read, removing the hook before returning its connection."""
    with factory() as session:
        db = session.connection().connection.driver_connection
        if db is None:
            raise RuntimeError("The Library is closed.")
        db.set_progress_handler(lambda: int(stop.is_set()), 2000)
        try:
            yield session
        finally:
            db.set_progress_handler(None, 0)


class Songs(QAbstractTableModel):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.count = 0
        self.blocks: OrderedDict[int, tuple[InventoryRecord, ...]] = OrderedDict()

    def replace(self, count: int) -> None:
        self.beginResetModel()
        self.blocks.clear()
        self.count = count
        self.endResetModel()

    def rowCount(self, parent: Index = _ROOT) -> int:
        return 0 if parent.isValid() else self.count

    def columnCount(self, parent: Index = _ROOT) -> int:
        return 0 if parent.isValid() else 1

    def record(self, row: int) -> InventoryRecord | None:
        block, offset = divmod(row, _BLOCK)
        records = self.blocks.get(block)
        if not records or offset >= len(records):
            return None
        self.blocks.move_to_end(block)
        return records[offset]

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if index.isValid() and role in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.AccessibleTextRole,
            Qt.ItemDataRole.ToolTipRole,
        ):
            record = self.record(index.row())
            if record is None:
                return msg.LIBRARY_SELECTION_LOADING()
            return " · ".join(filter(None, (record.title or record.filename, record.artist)))
        return None

    def add(self, block: int, records: tuple[InventoryRecord, ...]) -> None:
        if len(self.blocks) >= 10:
            self.blocks.popitem(last=False)
        self.blocks[block] = records
        self.dataChanged.emit(
            self.index(block * _BLOCK, 0), self.index(block * _BLOCK + len(records) - 1, 0)
        )


class _SongDelegate(QStyledItemDelegate):
    def __init__(self, view: QTableView, model: Songs) -> None:
        super().__init__(view)
        self.rows = model
        self.cover: Callable[[InventoryRecord], QPixmap | None] | None = None
        self.resting = False

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: Index) -> None:
        record = self.rows.record(index.row())
        painter.save()
        try:
            rect = option.rect
            palette = option.palette
            role = QPalette.ColorRole
            selected = bool(option.state & QStyle.StateFlag.State_Selected)
            if selected:
                painter.fillRect(rect, palette.highlight())
            mid = rect.center().y()
            x = rect.x() + 6
            box = rect.adjusted(6, mid - 13 - rect.top(), 0, 0)
            box.setSize(QSize(26, 26))
            image = self.cover(record) if record and self.resting and self.cover else None
            if image is None:
                painter.fillRect(box, palette.mid())
            else:
                painter.drawPixmap(box, image)
            if record is None:
                for y, width in ((mid - 10, 120), (mid + 4, 84)):
                    painter.fillRect(x + 35, y, min(width, rect.width() - 48), 8, palette.mid())
                return
            font = QFont(option.font)
            for i, value in enumerate((record.title or record.filename, record.artist or "")):
                if i:
                    font.setPointSizeF(max(8, font.pointSizeF() - 1))
                painter.setFont(font)
                color = (
                    role.HighlightedText if selected else (role.PlaceholderText if i else role.Text)
                )
                painter.setPen(palette.color(color))
                line = rect.adjusted(41, 0, -5, 0)
                line.setHeight(rect.height() // 2)
                line.moveTop(rect.top() + i * line.height())
                painter.drawText(
                    line,
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                    QFontMetrics(font).elidedText(value, Qt.TextElideMode.ElideRight, line.width()),
                )
        finally:
            painter.restore()


def _label(text: str = "", name: str = "") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    if name:
        label.setObjectName(name)
    return label


def _button(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setAccessibleName(text)
    button.setMinimumHeight(26)
    return button


def _size(amount: int) -> str:
    for divisor, unit in ((10**12, "TB"), (10**9, "GB"), (10**6, "MB"), (1000, "KB"), (1, "B")):
        if amount >= divisor or divisor == 1:
            value = amount / divisor
            return display_number(value, decimals=1 if value < 10 and value % 1 else 0) + " " + unit
    return ""


class SelectionDetails(QWidget):
    """Two serial readers: paging remains independent of the slower totals."""

    partial = Signal(int, object)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.hide()
        self.selection = Selection(())
        self.generation = 0
        self.factory: SessionFactory | None = None
        self.status: StripStatusLabel | None = None
        self._notice_revision: int | None = None
        self.limit: int | None = None
        self.facts: dict[str, Any] = {}
        self._stop = Event()
        self._totals = TaskRunner(self)
        self._pages = TaskRunner(self)
        self._totals.failed.connect(self._failed)
        self._pages.failed.connect(self._page_failed)
        self._pages.busy_changed.connect(self._page_idle)
        self._pages.succeeded.connect(self._received_page)
        self.partial.connect(self._update_facts)
        self._start_timer = self._timer(200, self._start)
        self._counting = self._timer(150, self._count)
        self._slow = self._timer(3000, self._still_counting)
        self._rest = self._timer(150, self._covers)
        self._visible = self._timer(0, self._viewport)
        self._message = ""
        self._previous = ""
        self._error = False
        self._page_error = False
        self._compact = False
        self._body = QVBoxLayout(self)
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(7)
        self.heading = _label(name="libraryTrackDetailsTitle")
        self.summary = _label(name="selectionTotals")
        self._body.addWidget(self.heading)
        self._body.addWidget(self.summary)
        self.retry = _button(msg.LIBRARY_SELECTION_RETRY())
        self.retry.clicked.connect(self._retry)
        self._body.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignLeft)
        self.fold = QToolButton()
        self.fold.setText(msg.SHARE())
        self.fold.setAccessibleName(msg.SHARE())
        self.fold.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.fold.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.fold.setMinimumHeight(28)
        self.fold.setCheckable(True)
        self.fold.setObjectName("selectionFold")
        self.fold.toggled.connect(self._folded)
        self._body.addWidget(self.fold)
        self.middle = QScrollArea()
        self.middle.setFrameShape(QFrame.Shape.NoFrame)
        self.middle.setWidgetResizable(True)
        self.middle.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.middle.setAccessibleName(msg.SHARE())
        self._content = QWidget()
        self._grid = QGridLayout(self._content)
        self._grid.setContentsMargins(0, 8, 0, 6)
        self._grid.setVerticalSpacing(5)
        self._grid.setHorizontalSpacing(8)
        self._grid.setColumnMinimumWidth(0, 82)
        self._grid.setColumnStretch(1, 1)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.middle.setWidget(self._content)
        self.middle.setObjectName("selectionMiddle")
        self._body.addWidget(self.middle)
        self.same = self._line(0, msg.LIBRARY_SELECTION_SAME(), True)
        self._tags = []
        for i, field in enumerate(
            (
                words.LIBRARY_ARTIST,
                words.LIBRARY_ALBUM,
                words.LIBRARY_YEAR,
                words.LIBRARY_GENRE,
                words.LIBRARY_TITLE,
                msg.LIBRARY_SELECTION_TRACK,
            )
        ):
            key = _label(field(), "libraryTrackDetailsLabel")
            key.setFixedWidth(82)
            key.setProperty("typeStyle", "label")
            value = _label()
            self._grid.addWidget(key, i + 1, 0)
            self._grid.addWidget(value, i + 1, 1)
            self._tags.append((key, value))
        self.blank = self._line(7, "")
        self.different = self._line(8, "")
        self.different.setObjectName("selectionDifferent")
        self.state_title = self._line(9, words.LIBRARY_STATE(), True)
        self.states = self._line(10, "")
        self.left = self._line(11, msg.LEFT(), True)
        self.review = self._line(12, "")
        self.limit_text = self._line(13, "")
        self.change = _button(msg.CHANGE())
        self.change.setObjectName("selectionChangeLimit")
        self._grid.addWidget(self.change, 14, 0, 1, 2, Qt.AlignmentFlag.AlignLeft)
        row = QHBoxLayout()
        self.caption = _label(msg.LIBRARY_SELECTION_SONGS(), "libraryTrackDetailsLabel")
        self.caption.setProperty("typeStyle", "label")
        self.position = QLabel()
        self.position.setProperty("typeStyle", "caption")
        row.addWidget(self.caption, 1)
        row.addWidget(self.position)
        self._body.addLayout(row)
        self.songs = QTableView()
        self.songs.setObjectName("selectionSongs")
        self.songs.setAccessibleName(msg.LIBRARY_SELECTION_SONGS())
        self.rows = Songs(self.songs)
        self.songs.setModel(self.rows)
        # This single-column list follows the selection order, with no active sort.
        self.songs.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.songs.horizontalHeader().setSortIndicatorShown(True)
        self.songs.horizontalHeader().hide()
        self.songs.horizontalHeader().setStretchLastSection(True)
        self.songs.verticalHeader().hide()
        self.songs.verticalHeader().setDefaultSectionSize(max(36, self.fontMetrics().height() * 2))
        self.songs.setShowGrid(False)
        self.songs.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.songs.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.songs.setMinimumHeight(48)
        self.delegate = _SongDelegate(self.songs, self.rows)
        self.songs.setItemDelegate(self.delegate)
        self.songs.verticalScrollBar().valueChanged.connect(self._scroll)
        self.songs.verticalScrollBar().rangeChanged.connect(self._scroll)
        self._body.addWidget(self.songs, 1)
        self.setFocusProxy(self.songs)

    def _timer(self, ms: int, callback: Callable[[], None]) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(ms)
        timer.timeout.connect(callback)
        return timer

    def _line(self, row: int, text: str, heading: bool = False) -> QLabel:
        label = _label(text, "libraryTrackDetailsLabel" if heading else "")
        if heading:
            label.setProperty("typeStyle", "label")
        self._grid.addWidget(label, row, 0, 1, 2)
        return label

    def clear(self) -> None:
        self.generation += 1
        self._stop.set()
        self._totals.discard()
        self._pages.discard()
        for timer in (self._start_timer, self._slow, self._counting, self._visible, self._rest):
            timer.stop()
        self._activity("")
        self.selection = Selection(())
        self.rows.replace(0)
        self.facts = {}
        self.hide()

    def choose(self, selection: Selection, factory: SessionFactory, limit: int | None) -> None:
        self.clear()
        self._stop = Event()
        self.selection = selection
        self.factory = factory
        self.limit = limit
        self._error = self._page_error = False
        self.heading.setText(words.LIBRARY_SELECTED_TRACKS(n=selection.count))
        self.summary.clear()
        self.summary.hide()
        self.fold.setChecked(False)
        self.retry.hide()
        self.songs.verticalHeader().setDefaultSectionSize(max(36, self.fontMetrics().height() * 2))
        self.rows.replace(selection.count)
        self.songs.scrollToTop()
        self._render()
        self.show()
        self._counting.start()
        self._start_timer.start()
        self._slow.start()

    def _retry(self) -> None:
        if self.factory is not None:
            self.choose(self.selection, self.factory, self.limit)

    def _activity(self, value: str) -> None:
        if self.status is not None:
            if value and not self._message:
                # Counting may finish after a different row was chosen. Never replay the
                # transient Select all receipt as a new status with a fresh revision.
                self._previous = (
                    ""
                    if self.status.revision == self.status.selection_notice
                    else self.status.text()
                )
            if (value and not self._message) or self.status.revision == self._notice_revision:
                self.status.setText(value or self._previous)
                self._notice_revision = self.status.revision if value else None
        self._message = value

    def _count(self) -> None:
        self._activity(msg.TOTALS())
        self._render()

    def _still_counting(self) -> None:
        self._activity(msg.SLOW())
        self._render()

    def _start(self) -> None:
        generation = self.generation
        selection, stop, factory = self.selection, self._stop, self.factory
        if not factory or not selection.count:
            return
        deliver = self.partial.emit

        def work(_progress: Progress) -> None:
            with _reader(factory, stop) as session:
                for part in selection_parts(
                    session,
                    inventory_filter=selection.inventory_filter,
                    ids=selection.ids if selection.inventory_filter is None else None,
                    excluded_ids=tuple(selection.excluded),
                ):
                    if stop.is_set():
                        return
                    if part.get("count", selection.count) != selection.count:
                        raise ValueError("The selection changed.")
                    deliver(generation, part)

        def begin() -> None:
            self._totals.start("selection_summary", work)

        self._totals.replace_when_idle(begin)
        self._scroll()

    def _update_facts(self, generation: int, part: dict[str, Any]) -> None:
        if generation != self.generation or self._error:
            return
        self.facts.update(part)
        if "artists" in part:
            self._slow.stop()
            self._activity("")
        self._render()

    def _failed(self, _phase: str, _reason: str) -> None:
        self._error = True
        self._slow.stop()
        self._activity("")
        self._render()

    def _page_failed(self, _phase: str, _reason: str) -> None:
        self._page_error = True
        self._render()

    def _render(self) -> None:
        facts = self.facts
        count = self.selection.count
        lines = []
        if self._error:
            lines.append(msg.FAILED())
        elif "artists" in facts:
            lines.append(
                msg.ARTISTS(n=facts["artists"])
                + " · "
                + msg.LIBRARY_SELECTION_ALBUMS(n=facts["albums"])
            )
        elif self._message:
            lines.append(self._message)
        if not self._error and "size_bytes" in facts:
            seconds = facts["duration_seconds"]
            length = (
                msg.HOURS(n=round(seconds / 3600))
                if seconds >= 3600
                else msg.MINUTES(n=round(seconds / 60))
            )
            lines.append(length + " · " + _size(facts["size_bytes"]))
            if facts["unknown_lengths"]:
                lines.append(msg.LIBRARY_SELECTION_UNKNOWN(n=facts["unknown_lengths"]))
        if self._page_error:
            lines.append(msg.PAGE_ERROR())
        self.summary.setText("\n".join(lines))
        self.summary.setVisible(bool(lines))
        self.retry.setVisible(self._error or self._page_error)
        ready = "same" in facts
        same = facts.get("same", {})
        different = facts.get("different", [])
        names = []
        for field, (label, value) in zip(
            ("artist", "album", "year", "genre", "title", "track_number"), self._tags, strict=True
        ):
            label.setVisible(field in same)
            value.setVisible(field in same)
            if field in same:
                value.setText(str(same[field]))
            if field in different and (
                field not in ("title", "track_number") or len(different) <= 2
            ):
                names.append(label.text().lower())
        self.blank.setVisible(not same)
        self.blank.setText(
            msg.LIBRARY_SELECTION_NONE() if ready else msg.LIBRARY_SELECTION_COMPARE()
        )
        self.different.setVisible(bool(names))
        self.different.setText(msg.DIFFERENT(fields=", ".join(names)))
        states = sorted(facts.get("states", {}).items(), key=lambda pair: -pair[1])
        self.states.setText(
            " · ".join(display_number(n) + "\u00a0" + badge_word(key) for key, n in states)
            or (msg.COUNT() if self._message else "")
        )
        review = facts.get("review_count", count)
        limited = self.limit is not None and count > self.limit
        self.left.setVisible(limited or review < count)
        self.review.setVisible(review < count)
        self.review.setText(msg.REVIEW(n=review))
        self.limit_text.setVisible(limited)
        self.change.setVisible(limited)
        if limited:
            self.limit_text.setText(msg.LIBRARY_SELECTION_LIMIT(n=self.limit))
        self._fit()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()
        self._scroll()

    def _fit(self) -> None:
        self._compact = self.height() < 370
        self.fold.setVisible(self._compact and not self._error)
        self._folded(self.fold.isChecked())

    def _folded(self, open_: bool) -> None:
        self.fold.setArrowType(Qt.ArrowType.DownArrow if open_ else Qt.ArrowType.RightArrow)
        expanded = self._compact and open_ and not self._error
        for widget in (self.songs, self.caption, self.position):
            widget.setVisible(not expanded)
        self.middle.setVisible(not self._error and (not self._compact or open_))
        if expanded:
            self.middle.setMinimumHeight(48)
            self.middle.setMaximumHeight(16777215)
            return
        self._grid.invalidate()
        height = self._grid.heightForWidth(max(self.width() - 8, 160))
        if height < 0:
            height = self._grid.sizeHint().height()
        self.middle.setFixedHeight(
            min(height + 4, max(72, self.height() - self.summary.sizeHint().height() - 175))
        )

    def _scroll(self) -> None:
        if not self.selection.count or self._start_timer.isActive():
            return
        self.delegate.resting = False
        self._rest.start()
        self._visible.start()

    def _covers(self) -> None:
        self.delegate.resting = True
        self.songs.viewport().update()

    def _viewport(self) -> None:
        count = self.selection.count
        factory = self.factory
        if not count or factory is None or self._start_timer.isActive():
            return
        top = max(0, self.songs.rowAt(0))
        last = self.songs.rowAt(max(0, self.songs.viewport().height() - 1))
        if last < 0:
            last = min(
                count - 1,
                top
                + self.songs.viewport().height()
                // self.songs.verticalHeader().defaultSectionSize(),
            )
        position = (
            msg.ALL(n=count, total=count)
            if top == 0 and last + 1 == count
            else msg.RANGE(first=top + 1, last=last + 1, total=count)
        )
        self.position.setText(position)
        self.songs.setAccessibleName(msg.LIBRARY_SELECTION_SONGS() + ", " + position)
        if self._pages.busy or self._page_error:
            return
        block = next(
            (i for i in range(top // _BLOCK, last // _BLOCK + 1) if i not in self.rows.blocks), None
        )
        if block is None:
            return
        selection, stop = self.selection, self._stop

        def read(_progress: Progress) -> object:
            ids = selection.page(block * _BLOCK)
            with _reader(factory, stop) as session:
                records = InventoryRepository(session).get_by_ids(ids)
            return block, tuple(records[key] for key in ids)

        self._pages.start("selection_songs", read)

    def _page_idle(self, busy: bool) -> None:
        if not busy and self.selection.count:
            self._visible.start()

    def _received_page(self, _phase: str, result: object) -> None:
        block, records = cast(tuple[int, tuple[InventoryRecord, ...]], result)
        self.rows.add(block, records)
        self._visible.start()
