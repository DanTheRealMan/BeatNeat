"""The contact sheet of the Folder artwork page (0.9.9): one card for each folder.

A card shows the cover the folder has now and the best one found, the album, both sizes and what
was decided. The sheet stands in the place of the page's results table and follows its rows; the
table keeps the ticks and the selection, so every rule of the shared page stays the same. Only
the cards in view are painted, and their pictures are decoded off the window's thread.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Final

from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.cover_pictures import CoverPictures
from beatneat.ui.cover_tiles import paint_covers
from beatneat.ui.design_system import (
    COVER_STATE_BY_KEY,
    STATE_BY_KEY,
    StatePresentation,
    paint_state_badge,
)
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.folder_art_review import FolderPicture, FolderReview, review_of
from beatneat.ui.tool_model import ToolRow

_Index = QModelIndex | QPersistentModelIndex
_GAP: Final = 10
_PADDING: Final = 10
_COVER: Final = 72
_ARROW: Final = 22
# A change of a few rows moves only those cards; more rows are listed anew.
_FEW: Final = 32
_BADGES: Final = {
    "waiting": STATE_BY_KEY["ready"],
    "clear": STATE_BY_KEY["ready"],
    "approved": STATE_BY_KEY["approved"],
    "kept": STATE_BY_KEY["up_to_date"],
    "skipped": STATE_BY_KEY["not_started"],
    "shared": COVER_STATE_BY_KEY["mixed_covers"],
    "current": STATE_BY_KEY["up_to_date"],
    "left_out": STATE_BY_KEY["not_started"],
}
_STATE_WORDS: Final = {
    "waiting": words.FOLDER_ART_WAITING,
    "clear": words.FOLDER_ART_WAITING,
    "approved": words.FOLDER_ART_CHIP_CHOSEN,
    "kept": words.FOLDER_ART_CHIP_KEPT,
    "skipped": words.FOLDER_ART_CHIP_SKIPPED,
    "shared": words.FOLDER_ART_CARD_SHARED,
    "current": words.TOOLS_BADGE_UP_TO_DATE,
    "left_out": words.FOLDER_ART_CHIP_OUT,
}


def state_words(lane: str) -> str:
    return _STATE_WORDS[lane]()


def badge_of(lane: str) -> StatePresentation:
    """The folder's state as a badge: a mark, a color and the words of its chip."""

    return replace(_BADGES[lane], word=state_words(lane))


def no_cover_words(review: FolderReview, none: Message) -> str:
    """In place of a picture: ``none``, but nobody knows it of a folder that was not read."""

    return (words.LIBRARY_PIPELINE_NOT_CHECKED if review.facts.get("unread") else none)()


def cover_words(review: FolderReview) -> str:
    """The sizes on a card: "300 → 1,200 px", or what there is instead."""

    if review.mixed_albums:
        return words.FOLDER_ART_CARD_ALBUMS(n=int(review.facts["album_count"]))
    now, new = review.now if review.counts else None, review.proposed
    if now is None:
        return (
            no_cover_words(review, words.FOLDER_ART_CARD_NONE)
            if new is None
            else words.FOLDER_ART_CARD_FIRST(new=new.sides)
        )
    if new is None or new.digest == now.digest or new.sides == now.sides:
        return words.FOLDER_ART_CARD_ONLY(now=now.sides)
    return words.FOLDER_ART_CARD_SIZES(now=now.sides, new=new.sides)


def card_covers(review: FolderReview) -> tuple[tuple[FolderPicture, ...], ...]:
    """The pictures now and new. Tracks with different covers, and the albums that share a
    folder, show up to four of them together."""

    if review.mixed_albums:
        return () if review.now is None else (review.now,), review.poster_samples
    now = tuple(picture for picture, _count in review.counts[:4])
    return now, () if review.proposed is None else (review.proposed,)


class FolderSheetModel(QAbstractListModel):
    """The listed folders, in the order of the page's rows."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._rows: list[ToolRow] = []
        self._at: dict[str, int] = {}

    def rowCount(self, parent: _Index | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self._rows)

    def row(self, index: int) -> ToolRow | None:
        return self._rows[index] if 0 <= index < len(self._rows) else None

    def index_of(self, key: str) -> int:
        return self._at.get(key, -1)

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        row = self.row(index.row()) if index.isValid() else None
        if (review := review_of(row)) is None or row is None:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return review.title
        if role == Qt.ItemDataRole.ToolTipRole:
            # The card cuts long names: the tip has them whole, above the folder.
            facts = " · ".join(filter(None, (cover_words(review), review.album_artist)))
            return "\n".join(filter(None, (review.title, facts, row.tooltip)))
        if role == Qt.ItemDataRole.UserRole:
            return row
        if role == Qt.ItemDataRole.AccessibleTextRole:
            name = ", ".join(filter(None, (review.title, review.album_artist)))
            return words.FOLDER_ART_CARD_SPOKEN(
                album=name, covers=cover_words(review), state=state_words(review.lane)
            )
        return None

    def set_rows(self, rows: Sequence[ToolRow]) -> bool:
        """List ``rows``. True when the list was built anew; a few changed or missing folders
        change in place, so the sheet stays where the person reads it."""

        known = self._rows
        wanted = {row.key for row in rows}
        gone = [index for index, row in enumerate(known) if row.key not in wanted]
        kept = [row.key for row in known if row.key in wanted]
        if len(gone) > _FEW or kept != [row.key for row in rows] or not known:
            self.beginResetModel()
            self._rows = list(rows)
            self._number()
            self.endResetModel()
            return True
        for index in reversed(gone):
            self.beginRemoveRows(QModelIndex(), index, index)
            del self._rows[index]
            self.endRemoveRows()
        changed = [
            index
            for index, (old, new) in enumerate(zip(self._rows, rows, strict=True))
            if old is not new
        ]
        self._rows = list(rows)
        self._number()
        if changed:
            self.dataChanged.emit(self.index(changed[0]), self.index(changed[-1]))
        return False

    def _number(self) -> None:
        self._at = {row.key: index for index, row in enumerate(self._rows)}


def _smaller(font: QFont) -> QFont:
    small = QFont(font)
    if font.pointSizeF() > 0:
        small.setPointSizeF(max(6.0, font.pointSizeF() * 0.85))
    else:
        small.setPixelSize(max(8, round(font.pixelSize() * 0.85)))
    return small


@dataclass(frozen=True, slots=True)
class _Card:
    title: int
    line: int
    badge: int

    @property
    def size(self) -> QSize:
        height = _PADDING + _COVER + 8 + self.title + self.line + 4 + self.badge + _PADDING
        return QSize(2 * (_COVER + _PADDING) + _ARROW + 8, height)


def _card(font: QFont) -> _Card:
    height = QFontMetrics(font).height()
    return _Card(title=height + 2, line=height + 2, badge=height + 8)


class FolderCardDelegate(QStyledItemDelegate):
    """Paints one card. Selected: the accent border; the state has a mark and words."""

    def __init__(self, view: QListView, pictures: CoverPictures) -> None:
        super().__init__(view)
        self._pictures = pictures

    def sizeHint(self, option: QStyleOptionViewItem, index: _Index) -> QSize:
        """A card fills its place in the grid; ``paint`` leaves the gaps."""

        view = self.parent()
        size = view.gridSize() if isinstance(view, QListView) else QSize()
        return size if size.isValid() else _card(option.font).size

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: _Index) -> None:
        row = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row, ToolRow) or (review := review_of(row)) is None:
            return
        tokens = theme_tokens(option.widget)
        card = _card(option.font)
        rect = QRectF(option.rect).adjusted(1, 1, -_GAP, -_GAP)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        border = "accent" if selected else "line_strong" if hovered else "line"
        painter.setPen(QPen(QColor(tokens[border]), 2.0 if selected else 1.0))
        painter.setBrush(QColor(tokens["surface"]))
        painter.drawRoundedRect(rect, 10, 10)
        if option.state & QStyle.StateFlag.State_HasFocus and selected:
            painter.setPen(QPen(QColor(tokens["focus"]), 1.0, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(4, 4, -4, -4), 7, 7)
        painter.restore()

        left, top = rect.left() + _PADDING, rect.top() + _PADDING
        width = rect.width() - 2 * _PADDING
        now, new = card_covers(review)
        small = _smaller(option.font)
        none = no_cover_words(review, words.LIBRARY_BADGE_NO_COVER)
        for place, covers in ((left, now), (left + _COVER + _ARROW, new)):
            box = QRectF(place, top, _COVER, _COVER)
            paint_covers(
                painter, box, covers, self._pictures, tokens, small, option.widget, caption=none
            )
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(tokens["text2"]), 1.5))
        middle, start = top + _COVER / 2, left + _COVER + 5
        painter.drawLine(int(start), int(middle), int(start + _ARROW - 11), int(middle))
        tip = start + _ARROW - 11
        painter.drawLine(int(tip - 4), int(middle - 4), int(tip), int(middle))
        painter.drawLine(int(tip - 4), int(middle + 4), int(tip), int(middle))

        bold = QFont(option.font)
        bold.setWeight(QFont.Weight.DemiBold)
        line = QRectF(left, top + _COVER + 8, width, card.title)
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        elide = Qt.TextElideMode.ElideRight
        painter.setFont(bold)
        painter.setPen(QColor(tokens["text"]))
        painter.drawText(
            line, flags, QFontMetrics(bold).elidedText(review.title, elide, int(width))
        )
        line.moveTop(line.bottom())
        line.setHeight(card.line)
        painter.setFont(option.font)
        painter.setPen(QColor(tokens["text2"]))
        facts = " · ".join(filter(None, (cover_words(review), review.album_artist)))
        painter.drawText(
            line, flags, QFontMetrics(option.font).elidedText(facts, elide, int(width))
        )
        painter.restore()
        paint_state_badge(
            painter,
            QRectF(left, line.bottom() + 4, width, card.badge),
            badge_of(review.lane),
            tokens,
            option.font,
        )


class FolderSheetView(QListView):
    """The cards, as many to a line as fit. Arrows, Home, End and Page Up and Down move."""

    def __init__(self, pictures: CoverPictures, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("folderArtSheet")
        self.setAccessibleName(words.FOLDER_ART_SHEET())
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalScrollBar().setSingleStep(24)
        self.cards = FolderCardDelegate(self, pictures)
        self.setItemDelegate(self.cards)
        pictures.ready.connect(self.viewport().update)

    def fit_grid(self) -> None:
        """Share the width evenly between the cards of a line."""

        if not hasattr(self, "cards"):
            return  # a font change while the view is still being built
        card = _card(self.font()).size
        width = max(1, self.viewport().width())
        columns = max(1, width // (card.width() + _GAP))
        size = QSize(max(1, width // columns), card.height() + _GAP)
        if self.gridSize() != size:
            self.setGridSize(size)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.fit_grid()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.fit_grid()

    def keyboardSearch(self, search: str) -> None:
        """Letters decide on a folder here; they do not look for a name."""


class FolderSheet(QWidget):
    """The cards and, for the clear upgrades, the line that offers to choose them all."""

    # The person went to another card: its key.
    moved = Signal(str)
    clear_chosen = Signal()

    def __init__(self, pictures: CoverPictures, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("folderArtSheetPage")
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        self.banner = QFrame()
        self.banner.setObjectName("toolPageSummary")
        line = QHBoxLayout(self.banner)
        line.setContentsMargins(12, 8, 12, 8)
        line.setSpacing(12)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.banner_title = QLabel()
        self.banner_title.setObjectName("toolPageHeadline")
        self.banner_title.setWordWrap(True)
        texts.addWidget(self.banner_title)
        self.banner_note = QLabel(words.FOLDER_ART_CLEAR_NOTE())
        self.banner_note.setObjectName("toolPageNote")
        self.banner_note.setWordWrap(True)
        texts.addWidget(self.banner_note)
        line.addLayout(texts, 1)
        self.choose_clear = QPushButton()
        self.choose_clear.setObjectName("folderArtChooseClear")
        self.choose_clear.setProperty("actionIcon", "none")
        self.choose_clear.clicked.connect(self.clear_chosen)
        line.addWidget(self.choose_clear, 0, Qt.AlignmentFlag.AlignVCenter)
        self.banner.hide()
        column.addWidget(self.banner)
        self.view = FolderSheetView(pictures)
        self.model = FolderSheetModel(self.view)
        self.view.setModel(self.model)
        self.view.selectionModel().currentChanged.connect(self._moved)
        column.addWidget(self.view, 1)
        self.setMinimumHeight(280)
        self.setFocusProxy(self.view)

    def sizeHint(self) -> QSize:
        return QSize(700, 340)

    def show_rows(self, rows: Sequence[ToolRow], selected: str) -> None:
        """Follow the page's rows and its selection."""

        self.model.set_rows(rows)
        self.select(selected)

    def select(self, key: str) -> None:
        index = self.model.index_of(key)
        selection = self.view.selectionModel()
        if index < 0:
            selection.clear()
            return
        if self.view.currentIndex().row() == index and selection.hasSelection():
            return
        selection.setCurrentIndex(
            self.model.index(index), QItemSelectionModel.SelectionFlag.ClearAndSelect
        )
        self.view.scrollTo(self.model.index(index))

    def show_clear(self, count: int) -> None:
        """Offer to choose the ``count`` clear upgrades that are listed; 0 offers nothing."""

        if count:
            self.banner_title.setText(words.FOLDER_ART_CLEAR_TITLE(n=count))
            self.choose_clear.setText(words.FOLDER_ART_CLEAR_BUTTON(n=count))
        self.banner.setVisible(bool(count))

    def _moved(self, current: QModelIndex, _previous: QModelIndex) -> None:
        row = self.model.row(current.row()) if current.isValid() else None
        if row is not None:
            self.moved.emit(row.key)


__all__ = [
    "FolderSheet",
    "FolderSheetModel",
    "badge_of",
    "card_covers",
    "cover_words",
    "no_cover_words",
    "paint_covers",
    "state_words",
]
