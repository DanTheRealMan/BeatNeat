"""Fast style options for the text cells in Library and Review."""

from __future__ import annotations

from typing import ClassVar

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtWidgets import QStyledItemDelegate, QStyleOptionViewItem

_HAS_DISPLAY = QStyleOptionViewItem.ViewItemFeature.HasDisplay
_RIGHT_CENTERED = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


class TextTableModel(QAbstractTableModel):
    """Paint contract for text cells with no decoration, font, check state or tint."""

    right_aligned_columns: ClassVar[frozenset[int]] = frozenset()

    def text_for_paint(self, row: int, column: int) -> str | None:
        """Return the same string as DisplayRole with a single model lookup."""
        raise NotImplementedError

    def fill_text_option(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        column = index.column()
        text = self.text_for_paint(index.row(), column)
        option.index = index if isinstance(index, QModelIndex) else self.index(index.row(), column)
        if text is not None:
            option.features |= _HAS_DISPLAY
            option.text = text.replace("\n", "\u2028")
        if column in self.right_aligned_columns:
            option.displayAlignment = _RIGHT_CENTERED
        # As in QStyledItemDelegate, a cell must not start the widget's state animations.
        option.styleObject = None  # type: ignore[assignment]  # Qt uses a null style object.


class TextItemDelegate(QStyledItemDelegate):
    """Keep Qt's style and use the prepared display values when the model provides them."""

    def initStyleOption(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        model = index.model()
        if isinstance(model, TextTableModel) and index.isValid():
            model.fill_text_option(option, index)
        else:
            super().initStyleOption(option, index)
