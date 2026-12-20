"""The covers a search found, under the proposal's covers (0.8.58).

The evidence drawer's Covers section keeps the whole gallery (``artworkThumbnailList``) with its
actions. Since 0.8.5 the drawer is closed by default, so the found covers were out of sight while
the proposed cover's caption still said "Choose an artwork candidate below". This strip shows the
same covers as small thumbnails under the current and proposed covers of the Proposal card.

It is a second view of the gallery: it shares the gallery's model and selection, so choosing a
cover in either chooses it in both. It shows only while the gallery holds covers. Choosing writes
nothing; Enter or a double-click shows the chosen cover at full size.
"""

from __future__ import annotations

from typing import Final

import shiboken6
from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QSize, Qt, Signal, Slot
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListView,
    QListWidget,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from beatneat.ui.deferred_layout import deferred_layout_timer

STRIP_ICON: Final = QSize(56, 56)
STRIP_CELL: Final = QSize(68, 68)


class _ThumbnailOnly(QStyledItemDelegate):
    """Paints the thumbnail without the gallery's caption (the caption is the tooltip and the
    accessible text)."""

    def initStyleOption(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        super().initStyleOption(option, index)
        option.text = ""
        option.features &= ~QStyleOptionViewItem.ViewItemFeature.HasDisplay

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        return STRIP_CELL


class ReviewCoverStrip(QListView):
    """The gallery's covers in one scrolling row (see the module)."""

    # Enter or a double-click on a cover: show the chosen cover at full size.
    open_requested = Signal()

    def __init__(self, gallery: QListWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewCoverStrip")
        self._height_timer = deferred_layout_timer(self, self._fit_height)
        self.setAccessibleName("Covers found for this proposal")
        self.setToolTip(
            "Choose a cover to propose it; nothing is written. Enter or a double-click shows it "
            "at full size. Covers in the evidence (E) has the other cover actions."
        )
        self.setModel(gallery.model())
        self.setSelectionModel(gallery.selectionModel())
        self.setItemDelegate(_ThumbnailOnly(self))
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(False)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setUniformItemSizes(True)
        self.setIconSize(STRIP_ICON)
        self.setGridSize(STRIP_CELL)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._fit_height()
        self.activated.connect(lambda _index: self.open_requested.emit())
        model = gallery.model()
        model.rowsInserted.connect(self._sync_visibility)
        model.rowsRemoved.connect(self._sync_visibility)
        model.modelReset.connect(self._sync_visibility)
        self.hide()

    def count(self) -> int:
        model = self.model()
        return 0 if model is None else model.rowCount()

    @Slot()
    def _sync_visibility(self) -> None:
        # The gallery and its model end with the window, before or after this view.
        if not shiboken6.isValid(self):
            return
        model = self.model()
        if model is None or not shiboken6.isValid(model):
            return
        self.setVisible(model.rowCount() > 0)
        self._fit_height()
        current = self.currentIndex()
        if current.isValid():
            self.scrollTo(current)

    def _fit_height(self) -> None:
        """One row of covers, with room for the scroll bar only while they do not all fit."""

        frame = 2 * self.frameWidth()
        overflow = self.count() * STRIP_CELL.width() > self.width() - frame
        bar = self.horizontalScrollBar().sizeHint().height() if overflow else 0
        height = STRIP_CELL.height() + frame + bar + 4
        if self.minimumHeight() != height or self.maximumHeight() != height:
            self.setFixedHeight(height)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if shiboken6.isValid(self) and event.size().width() != event.oldSize().width():
            self._height_timer.start()
