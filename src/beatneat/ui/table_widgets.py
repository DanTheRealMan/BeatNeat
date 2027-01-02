"""Shared accessible selection widgets for tabular workspaces."""

from __future__ import annotations

import contextlib
import hashlib
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import nullcontext, suppress
from functools import cache
from typing import cast

import shiboken6
from PySide6.QtCore import (
    QAbstractItemModel,
    QEvent,
    QItemSelection,
    QItemSelectionModel,
    QItemSelectionRange,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPoint,
    QRect,
    Qt,
    QTimer,
    Signal,
    SignalInstance,
    Slot,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QHelpEvent,
    QHideEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPalette,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QHeaderView,
    QLabel,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionButton,
    QStyleOptionViewItem,
    QTableView,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.gui_yield import tracking as gui_tracked
from beatneat.db.engine import SessionFactory
from beatneat.db.ui_state_repository import (
    LIST_PAGE_SIZES,
    DuplicatesViewState,
    ListLayoutState,
    TableLayoutState,
)
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.list_layout_store import layout_store
from beatneat.ui.path_words import path_end
from beatneat.ui.table_fit import TableFit, TableFitter, explain_cut_titles, fitter_for
from beatneat.ui.table_paint import TextItemDelegate, TextTableModel

_ROW_CHECKBOX_SIZE = 24
_ROW_CHECKBOX_LEFT_PAD = 4
_MIN_COLUMN_WIDTH = 56
PIPELINE_ROW_TONE_ROLE = int(Qt.ItemDataRole.UserRole) + 100
# 0.8.36 (part RB): a model attribute: True when each row has one tone in every column.
ROW_UNIFORM_TONES = "row_uniform_tones"

type ServerSortCallback = Callable[[int, bool], None]


def _row_spans(selection: QItemSelection) -> list[tuple[int, int]]:
    """The selection's rows as merged (top, bottom) spans, ascending (0.8.34; 0.8.62: each
    range read once, half the time for a selection of 10,000 ranges)."""

    spans = sorted(
        (top, bottom)
        for top, bottom in (
            (each.top(), each.bottom()) for each in cast("Iterable[QItemSelectionRange]", selection)
        )
        if bottom >= top >= 0
    )
    merged: list[tuple[int, int]] = []
    for top, bottom in spans:
        if merged and top <= merged[-1][1] + 1:
            if bottom > merged[-1][1]:
                merged[-1] = (merged[-1][0], bottom)
            continue
        merged.append((top, bottom))
    return merged


def selection_rows(selection: QItemSelection) -> list[int]:
    """The rows a selection (or a ``selectionChanged`` delta) covers, ascending (0.8.34).

    Read from the selection's ranges: ``selectedRows`` made a ``QModelIndex`` per row (and
    checked every column of it), 0.1-0.5 s for a selection of 146,369 Library rows."""

    return [row for top, bottom in _row_spans(selection) for row in range(top, bottom + 1)]


def selected_rows(selection_model: QItemSelectionModel) -> list[int]:
    """The selected rows of a row-selecting table, ascending (0.8.34)."""

    return selection_rows(selection_model.selection())


def selected_spans(selection_model: QItemSelectionModel) -> list[tuple[int, int]]:
    """The selected rows of a row-selecting table as merged (top, bottom) spans, ascending
    (0.8.62: what Review's decisions read instead of a model index per selected row)."""

    return _row_spans(selection_model.selection())


def selection_spans(selection: QItemSelection) -> list[tuple[int, int]]:
    """The rows of a selection as merged (top, bottom) spans, ascending (0.8.62)."""

    return _row_spans(selection)


def selected_row_count(selection_model: QItemSelectionModel) -> int:
    """How many rows a row-selecting table has selected, counted from its ranges (0.8.34)."""

    return sum(bottom - top + 1 for top, bottom in _row_spans(selection_model.selection()))


def first_selected_row(selection_model: QItemSelectionModel) -> int | None:
    """The first selected row, or None (0.8.34)."""

    spans = _row_spans(selection_model.selection())
    return spans[0][0] if spans else None


def _row_checkbox_rect(cell_rect: QRect) -> QRect:
    """Return the full first-column checkbox control hit rectangle."""

    return QRect(cell_rect)


def _paint_inactive_sort_indicator(
    header: QHeaderView, painter: QPainter, rect: QRect, logical_index: int
) -> None:
    if (
        not header.isSortIndicatorShown()
        or logical_index == header.sortIndicatorSection()
        or rect.width() < 40
    ):
        return
    color = header.palette().color(header.foregroundRole())
    color.setAlpha(95)
    painter.save()
    painter.setPen(color)
    painter.drawText(
        rect.adjusted(0, 0, -8, 0),
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        "↕",
    )
    painter.restore()


class SortableHeaderView(QHeaderView):
    """Header that keeps inactive columns visibly sortable."""

    def __init__(self, parent: QTableView) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setSectionsClickable(True)

    def paintSection(self, painter: QPainter, rect: QRect, logical_index: int) -> None:
        super().paintSection(painter, rect, logical_index)
        _paint_inactive_sort_indicator(self, painter, rect, logical_index)


class RowSelectionCheckBox(QCheckBox):
    """Native checkbox with a minimum accessible target around its indicator."""

    activated = Signal()

    def hitButton(self, position: QPoint) -> bool:
        # The filename is the native checkbox label, so its whole cell is one
        # predictable first-click target rather than a focus-only dead zone.
        return self.rect().contains(position)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Activate the row's file without changing checkbox ownership semantics."""

        if event.button() == Qt.MouseButton.LeftButton:
            self.activated.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Make filename activation available without a pointer."""

        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            self.activated.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class _SelectionCellBackgroundDelegate(QStyledItemDelegate):
    """Paint the first-cell surface once; its native checkbox owns the label."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        background_only = QStyleOptionViewItem(option)
        self.initStyleOption(background_only, index)
        background_only.text = ""
        widget = background_only.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(
            QStyle.ControlElement.CE_ItemViewItem,
            background_only,
            painter,
            widget,
        )


_SELECTED = QStyle.StateFlag.State_Selected
_SELECTION_STATES = QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus
_ITEM_TEXT_RECT = QStyle.SubElement.SE_ItemViewItemText
_BACKGROUND_ROLE = int(Qt.ItemDataRole.BackgroundRole)


def _text_bounds(style: QStyle, option: QStyleOptionViewItem, widget: QWidget | None) -> QRect:
    # QCommonStyle draws text one pixel inside the horizontal focus margin.
    # Both custom paint paths need that same inset, independently of the leading bar.
    rect = style.subElementRect(_ITEM_TEXT_RECT, option, widget)
    margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, option, widget) + 1
    return rect.adjusted(margin, 0, -margin, 0)


@cache
def _selection_bar_colours() -> dict[int, QColor]:
    """Each theme's ``accent`` (the selection's leading bar) by its ``accent-soft`` (the
    selection's fill, the views' palette Highlight from the style sheet), made once."""

    from beatneat.ui.theme import THEME_TOKENS

    return {
        QColor(tokens["accent_bg"]).rgb(): QColor(tokens["accent"])
        for tokens in THEME_TOKENS.values()
    }


class _SemanticRowBackgroundDelegate(TextItemDelegate):
    """Paint a tinted row's colour across every cell, and the selection from the tokens.

    0.8.36 (part RD, V-02): the selection is the solid ``accent-soft`` fill (the views' palette
    Highlight, which the style sheet sets from the tokens) with one ``accent`` bar on the first
    visual column. The cell's surface is drawn with the selected and focus states cleared, so the
    platform style (Windows 11 draws its accent colour at the left of every cell) adds nothing.
    Unselected neutral cells take the plain path; nothing is allocated per cell beyond what Qt's
    own delegate does.

    0.8.36 (part RB): a model whose rows have one tone in every column says so
    (``ROW_UNIFORM_TONES``); what the paint reads of a row (since part RD its background, the
    row's tint: the pipeline tone is no longer read here) is then read once per paint of the
    view instead of once per cell (the Library's table at 1920 x 1080 called the model about 80
    times a row for its tones; its paint took about a fifth less).
    """

    def __init__(self, parent: QTableView) -> None:
        super().__init__(parent)
        self._backgrounds: dict[int, object] = {}
        parent.viewport().installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Paint:
            self._backgrounds.clear()  # a new paint of the view: the model may have changed
        return False

    def _background(
        self, index: QModelIndex | QPersistentModelIndex, model: QAbstractItemModel | None
    ) -> object:
        """The cell's background; a row-uniform model's row is read once per paint (part RB)."""

        if not getattr(model, ROW_UNIFORM_TONES, False):
            return index.data(_BACKGROUND_ROLE)
        row = index.row()
        if row in self._backgrounds:
            return self._backgrounds[row]
        background = index.data(_BACKGROUND_ROLE)
        self._backgrounds[row] = background
        return background

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        selected = bool(option.state & _SELECTED)
        model = index.model()
        if isinstance(model, TextTableModel) and not selected:
            styled = QStyleOptionViewItem(option)
            model.fill_text_option(styled, index)
            widget = styled.widget
            style = widget.style() if widget is not None else QApplication.style()
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, styled, painter, widget)
            return

        background = None if isinstance(model, TextTableModel) else self._background(index, model)
        color = background.color() if isinstance(background, QBrush) else background
        tinted = isinstance(color, QColor) and color.isValid() and color.alpha() > 0
        if not selected and not tinted:
            super().paint(painter, option, index)
            return

        # Draw the surface without its text and without the selected state, then the tint or
        # the selection, then the text exactly once.
        painter.save()
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        styled.state &= ~_SELECTION_STATES
        text = styled.text
        styled.text = ""
        widget = styled.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, styled, painter, widget)
        if selected:
            fill = option.palette.color(QPalette.ColorRole.Highlight)
            fill.setAlpha(255)
            painter.fillRect(option.rect.adjusted(0, 0, 0, -1), fill)
            header = widget.horizontalHeader() if isinstance(widget, QTableView) else None
            leading = (
                header.visualIndex(index.column()) == 0
                if header is not None
                else index.column() == 0
            )
            if leading:
                bar = _selection_bar_colours().get(fill.rgb(), fill)
                rect = option.rect
                painter.fillRect(rect.left(), rect.top(), 3, rect.height() - 1, bar)
        elif tinted:
            painter.fillRect(option.rect, cast(QColor, color))
        text_rect = _text_bounds(style, styled, widget)
        elided = styled.fontMetrics.elidedText(text, styled.textElideMode, text_rect.width())
        painter.setPen(
            styled.palette.color(
                QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
            )
        )
        painter.setFont(styled.font)
        painter.drawText(text_rect, int(styled.displayAlignment), elided)
        painter.restore()


@cache
def _review_selection_colours() -> dict[int, tuple[QColor, QColor]]:
    from beatneat.ui.theme import THEME_TOKENS

    return {
        QColor(tokens["accent_bg"]).rgb(): (QColor(tokens["accent"]), QColor(tokens["line"]))
        for tokens in THEME_TOKENS.values()
    }


class ReviewQueueTextDelegate(_SemanticRowBackgroundDelegate):
    """Reuse Qt's text geometry across selected Review rows in one viewport paint.

    Review's text-only cells have the same style within a column. The opaque selection covers
    the neutral surface except for the theme's one-pixel bottom divider. Draw both directly
    and ask Qt for the text rectangle once per column and cell size. The native delegate still
    paints unselected cells, palettes outside the bundled themes, and scaled viewports.
    """

    def __init__(self, table: QTableView) -> None:
        super().__init__(table)
        self._table = table
        self._geometry: dict[tuple[int, int, int], tuple[QRect, int]] = {}
        self._ink: tuple[QColor, QColor, QColor, QColor] | None = None
        self._font: tuple[QFont, QFontMetrics, Qt.TextElideMode] | None = None
        self._theme_read = False
        self._leading = -1

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Paint:
            self._geometry.clear()
            self._ink = None
            self._font = None
            self._theme_read = False
        return super().eventFilter(watched, event)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        model = index.model()
        if not isinstance(model, TextTableModel) or not option.state & _SELECTED:
            super().paint(painter, option, index)
            return
        if not self._theme_read:
            self._theme_read = True
            palette = option.palette
            fill = palette.color(QPalette.ColorRole.Highlight)
            colours = _review_selection_colours().get(fill.rgb())
            if colours is not None and self._table.viewport().devicePixelRatioF() == 1.0:
                fill.setAlpha(255)
                accent, line = colours
                self._ink = (fill, accent, line, palette.color(QPalette.ColorRole.HighlightedText))
                self._font = (
                    QFont(option.font),
                    QFontMetrics(option.fontMetrics),
                    option.textElideMode,
                )
                self._leading = self._table.horizontalHeader().logicalIndex(0)
        if self._ink is None or self._font is None:
            super().paint(painter, option, index)
            return

        fill, accent, line, text_pen = self._ink
        font, metrics, elide_mode = self._font
        column = index.column()
        rect = option.rect
        painter.fillRect(rect.adjusted(0, 0, 0, -1), fill)
        painter.fillRect(rect.left(), rect.bottom(), rect.width(), 1, line)
        if column == self._leading:
            painter.fillRect(rect.left(), rect.top(), 3, rect.height() - 1, accent)
        text = model.text_for_paint(index.row(), column)
        if not text:
            return

        key = (column, rect.width(), rect.height())
        geometry = self._geometry.get(key)
        if geometry is None:
            styled = QStyleOptionViewItem(option)
            self.initStyleOption(styled, index)
            styled.state &= ~_SELECTION_STATES
            styled.text = ""
            styled.rect = QRect(0, 0, rect.width(), rect.height())
            inset = _text_bounds(self._table.style(), styled, self._table)
            geometry = (inset, int(styled.displayAlignment))
            self._geometry[key] = geometry
        inset, alignment = geometry
        elided = metrics.elidedText(text.replace("\n", "\u2028"), elide_mode, inset.width())
        painter.save()
        painter.setPen(text_pen)
        painter.setFont(font)
        painter.drawText(inset.translated(rect.topLeft()), alignment, elided)
        painter.restore()


type EmptyText = str | Callable[[], str]


class EmptyStateOverlay(QObject):
    """An ``EmptyState`` centred in an item view while its model has no rows.

    The state sits in a layout on the view's viewport (no event filter, nothing per paint) and
    is shown or hidden when the model's rows change. ``message`` (text or a callable) is read on
    each refresh, so it can name the filter; an empty message hides the state (a list still
    loading says nothing). ``action`` runs when its button is pressed. ``title`` (0.8.59, text or
    a callable) names the empty list above the sentence.
    """

    def __init__(
        self,
        view: QAbstractItemView,
        message: EmptyText,
        *,
        action_text: EmptyText = "",
        action: Callable[[], None] | None = None,
        title: EmptyText = "",
    ) -> None:
        super().__init__(view)
        from beatneat.ui.design_system import EmptyState

        self.setObjectName("emptyStateOverlay")
        self._view = view
        self._message = message
        self._action_text = action_text
        self._action = action
        self._title = title
        self._model: QAbstractItemModel | None = None
        viewport = view.viewport()
        layout = viewport.layout()
        if layout is None:
            layout = QVBoxLayout(viewport)
            layout.setContentsMargins(0, 0, 0, 0)
        self.state = EmptyState(viewport)
        self.state.hide()
        self.state.action_requested.connect(self._act)
        layout.addWidget(self.state)
        layout.setAlignment(self.state, Qt.AlignmentFlag.AlignCenter)
        self._watch(cast(QAbstractItemModel | None, view.model()))
        self.refresh()

    def set_message(
        self, message: EmptyText, *, action_text: EmptyText = "", title: EmptyText = ""
    ) -> None:
        """Change what the empty view says (the next step's words, the title), then refresh."""

        self._message = message
        self._action_text = action_text
        self._title = title
        self.refresh()

    def set_action(self, action: Callable[[], None] | None) -> None:
        self._action = action

    def _watch(self, model: QAbstractItemModel | None) -> None:
        if model is self._model:
            return
        if self._model is not None and shiboken6.isValid(self._model):
            for signal in self._signals(self._model):
                with contextlib.suppress(RuntimeError, TypeError):
                    signal.disconnect(self.refresh)
        self._model = model
        if model is not None:
            for signal in self._signals(model):
                signal.connect(self.refresh)

    @staticmethod
    def _signals(model: QAbstractItemModel) -> tuple[SignalInstance, ...]:
        return (model.modelReset, model.rowsInserted, model.rowsRemoved, model.layoutChanged)

    @Slot()
    def refresh(self, *_args: object) -> None:
        """Show the state when the view has no rows and a message to give."""

        # A QTableWidget or QListWidget deletes its own model with itself, and the model resets
        # on the way out: the view (or this state) may already be gone.
        if not (shiboken6.isValid(self._view) and shiboken6.isValid(self.state)):
            return
        model = cast(QAbstractItemModel | None, self._view.model())
        self._watch(model)
        empty = model is None or model.rowCount() == 0
        text = self._message() if callable(self._message) else self._message
        if empty and text:
            action_text = self._action_text() if callable(self._action_text) else self._action_text
            title = self._title() if callable(self._title) else self._title
            self.state.set_message(
                text, action_text if self._action is not None else "", title=title
            )
            self.state.show()
        elif self.state.isVisible() or not self.state.isHidden():
            self.state.hide()

    def showing(self) -> bool:
        """Whether the empty state is shown (the view has no rows and a message)."""

        return shiboken6.isValid(self.state) and not self.state.isHidden()

    def _act(self) -> None:
        if self._action is not None:
            self._action()


def attach_empty_state(
    view: QAbstractItemView,
    message: EmptyText,
    *,
    action_text: EmptyText = "",
    action: Callable[[], None] | None = None,
    title: EmptyText = "",
) -> EmptyStateOverlay:
    """Give ``view`` an EmptyState (see ``EmptyStateOverlay``); one per view."""

    existing = view.findChild(EmptyStateOverlay, "emptyStateOverlay")
    if isinstance(existing, EmptyStateOverlay) and existing.parent() is view:
        existing.set_action(action)
        existing.set_message(message, action_text=action_text, title=title)
        return existing
    return EmptyStateOverlay(view, message, action_text=action_text, action=action, title=title)


class RowHelp(QLabel):
    """Plain text placed clear of the hovered row after the caller's usual delay."""

    def __init__(self, table: QTableView) -> None:
        super().__init__(table, Qt.WindowType.ToolTip | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.table = table
        self.setObjectName("rowHelp")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setBackgroundRole(QPalette.ColorRole.ToolTipBase)
        self.setForegroundRole(QPalette.ColorRole.ToolTipText)
        self.setAutoFillBackground(True)
        self.setMargin(6)
        self.target = QRect()
        self.timeout = QTimer(self, singleShot=True, interval=10000)
        self.timeout.timeout.connect(self.hide)
        table.viewport().setMouseTracking(True)
        table.horizontalScrollBar().valueChanged.connect(self.hide)
        table.verticalScrollBar().valueChanged.connect(self.hide)

    def show_at(self, position: QPoint, text: str, target: QRect) -> None:
        from beatneat.ui.review_hover_card import place_card

        viewport = self.table.viewport()
        visible = viewport.rect()
        pointer = viewport.mapToGlobal(position)
        cell = self.table.visualRect(self.table.indexAt(position))
        row = QRect(0, cell.y(), visible.width(), cell.height()).intersected(visible)
        row.moveTopLeft(viewport.mapToGlobal(row.topLeft()))
        window = self.table.window()
        area = QRect(window.mapToGlobal(QPoint()), window.size()).intersected(
            self.table.screen().availableGeometry()
        )
        if self.isVisible() and self.target == target and self.text() == text:
            return
        self.hide()
        QToolTip.hideText()
        if not row.contains(pointer) or area.width() < 80:
            return
        self.target = QRect(target)
        self.setFont(self.table.font())
        self.setText(text)
        self.ensurePolished()
        width = min(
            area.width() - 24,
            max(320, self.fontMetrics().averageCharWidth() * 64),
            self.sizeHint().width() + 4,
        )
        if width < self.minimumSizeHint().width():
            return
        height = self.heightForWidth(width) + 4
        self.resize(width, height)
        where = place_card(self.size(), row, pointer, area)
        bounds = QRect(where, self.size())
        if not area.contains(bounds) or row.intersects(bounds):
            return
        self.move(where)
        self.show()
        if row.intersects(self.frameGeometry()) or not area.contains(self.frameGeometry()):
            self.hide()
            return
        if app := QApplication.instance():
            app.installEventFilter(self)
        self.timeout.start()

    def hideEvent(self, event: QHideEvent) -> None:
        self.timeout.stop()
        if app := QApplication.instance():
            app.removeEventFilter(self)
        super().hideEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(event, QKeyEvent) and event.key() == Qt.Key.Key_Escape:
            if event.type() == QEvent.Type.ShortcutOverride:
                event.accept()
                return True
            if event.type() == QEvent.Type.KeyPress:
                self.hide()
                return True
        if (
            watched is self.table.viewport()
            and isinstance(event, QMouseEvent)
            and not self.target.contains(event.position().toPoint())
        ):
            self.hide()
        if watched in (self.table, self.table.viewport(), self.table.window()) and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Move,
            QEvent.Type.Hide,
            QEvent.Type.Leave,
            QEvent.Type.Wheel,
            QEvent.Type.WindowDeactivate,
            QEvent.Type.FontChange,
        ):
            self.hide()
        return False


class SelectionCheckBoxTableView(QTableView):
    """Shared track table with native single, range, and keyboard row selection.

    The historical class name remains as a compatibility alias for callers, but
    track selection is deliberately owned by the table itself: a plain click
    selects one row, Shift-click selects an inclusive range, and Up/Down moves
    the active single-row selection.
    """

    file_activated = Signal(object)
    # It shows a cell's complete value on hover itself (``viewportEvent``); ``ui/table_fit.py``
    # adds the same to tables that do not.
    shows_full_text = True

    def __init__(self, parent: QWidget | None = None, *, review_text: bool = False) -> None:
        super().__init__(parent)
        self._selection_anchor = QPersistentModelIndex()
        self._initial_selection_suspended = False
        # 0.8.36 (part RA): a filtered list never selects its first row by
        # itself after its rows change (``set_auto_initial_selection``).
        self._auto_initial_selection = True
        self._checkbox_layout_refresh = QTimer(self)
        self._checkbox_layout_refresh.setSingleShot(True)
        self._checkbox_layout_refresh.timeout.connect(self.refresh_accessible_checkboxes)
        # 0.8.33: one deferred check per burst of model changes (a list filled a row at a time
        # posted a timer per row: 20,000 for Review's queue).
        self._initial_selection_check = QTimer(self)
        self._initial_selection_check.setSingleShot(True)
        self._initial_selection_check.setInterval(0)
        self._initial_selection_check.timeout.connect(self._ensure_initial_row_selection)
        self.setProperty("checkboxSelectionOnly", False)
        delegate = ReviewQueueTextDelegate if review_text else _SemanticRowBackgroundDelegate
        self.setItemDelegate(delegate(self))
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        super().setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

    def setSelectionMode(self, _mode: QAbstractItemView.SelectionMode) -> None:
        """Use one consistent selection model in every track list."""

        super().setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

    def show_cell_help(self, event: QHelpEvent, text: str, box: QRect) -> None:
        QToolTip.showText(event.globalPos(), text, self.viewport(), box)

    def viewportEvent(self, event: QEvent) -> bool:
        """Show the complete value for the exact table cell under the pointer."""

        if event.type() == QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            index = self.indexAt(event.pos())
            if index.isValid():
                # 0.8.10: a cell's own tooltip (the Library's full path) comes first.
                tooltip = index.data(Qt.ItemDataRole.ToolTipRole)
                value = (
                    tooltip
                    if isinstance(tooltip, str) and tooltip
                    else index.data(Qt.ItemDataRole.DisplayRole)
                )
                cell_text = "" if value is None else str(value)
                if cell_text:
                    self.show_cell_help(event, cell_text, self.visualRect(index))
                    return True
            QToolTip.hideText()
            event.ignore()
            return True
        return super().viewportEvent(event)

    def selectAll(self) -> None:
        """Select every row through the programmatic checkbox selection path."""

        model = cast(QAbstractItemModel | None, self.model())
        if model is None or model.rowCount() == 0 or model.columnCount() == 0:
            return
        selection = QItemSelection(
            model.index(0, 0),
            model.index(model.rowCount() - 1, model.columnCount() - 1),
        )
        self.selectionModel().select(
            selection,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )

    def selectRow(self, row: int) -> None:
        """Select one row for tests and internal navigation despite NoSelection."""

        model = cast(QAbstractItemModel | None, self.model())
        if model is None or not 0 <= row < model.rowCount():
            return
        self.selectionModel().select(
            model.index(row, 0),
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )

    def setModel(self, model: QAbstractItemModel | None) -> None:
        super().setModel(model)
        if model is None:
            return
        model.modelReset.connect(self._schedule_initial_row_selection)
        model.rowsInserted.connect(self._schedule_initial_row_selection)
        model.rowsRemoved.connect(self._schedule_initial_row_selection)
        self._schedule_initial_row_selection()

    def _schedule_initial_row_selection(self, *_args: object) -> None:
        if self._initial_selection_suspended or not self._auto_initial_selection:
            return
        self._ensure_initial_row_selection()
        if not self._initial_selection_check.isActive():
            self._initial_selection_check.start()  # one deferred check for the whole burst

    def set_auto_initial_selection(self, enabled: bool) -> None:
        """Whether a reset, an insertion or a removal of rows selects the first row when
        nothing is selected (the default). 0.8.36: a filtered list (Library,
        Review) keeps the user's selection when it is still in the rows and otherwise selects
        nothing, so no action is armed on a track the user did not pick; ``select_initial_row``
        still selects the first row when asked."""

        self._auto_initial_selection = enabled

    def suspend_initial_row_selection(self, suspended: bool) -> None:
        """Prevent model rebuilds from transiently selecting and scrolling to row zero."""

        self._initial_selection_suspended = suspended

    def select_initial_row(self) -> None:
        """Select the first row now when nothing is selected (0.7.74: after a batched reload)."""

        if not self._initial_selection_suspended:
            self._ensure_initial_row_selection()

    def _ensure_initial_row_selection(self) -> None:
        """Select the first loaded row when a track list has no active selection."""

        model = cast(QAbstractItemModel | None, self.model())
        if model is None or model.rowCount() == 0 or self.selectionModel().hasSelection():
            return
        self.selectRow(0)
        self.setCurrentIndex(model.index(0, 0))

    def _schedule_checkbox_layout_refresh(self, *_args: object) -> None:
        """Rebind row controls after the view has consumed a sorted layout change."""

        self._checkbox_layout_refresh.start(0)

    def refresh_accessible_checkboxes(self, *_args: object) -> None:
        """Remove legacy embedded selectors left by a model/view refresh."""

        for checkbox in self.viewport().findChildren(RowSelectionCheckBox):
            checkbox.hide()
            checkbox.deleteLater()

    def _install_inserted_rows(self, _parent: QModelIndex, first: int, last: int) -> None:
        for row in range(first, last + 1):
            self._install_checkbox(row)

    def _refresh_changed_checkboxes(
        self,
        top_left: QModelIndex,
        bottom_right: QModelIndex,
        _roles: Sequence[int],
    ) -> None:
        model = self.model()
        for row in range(top_left.row(), bottom_right.row() + 1):
            checkbox = self.indexWidget(model.index(row, 0))
            if not isinstance(checkbox, RowSelectionCheckBox):
                continue
            tone = model.data(model.index(row, 0), PIPELINE_ROW_TONE_ROLE)
            checkbox.setProperty("pipelineTone", tone if isinstance(tone, str) else None)
            checkbox.style().unpolish(checkbox)
            checkbox.style().polish(checkbox)

    @staticmethod
    def _row_number(row: int) -> str:
        return display_number(row + 1) if viewing_draft() else str(row + 1)

    def _install_checkbox(self, row: int) -> None:
        model = cast(QAbstractItemModel | None, self.model())
        if model is None:
            return
        index = model.index(row, 0)
        existing = cast(QWidget | None, self.indexWidget(index))
        if isinstance(existing, RowSelectionCheckBox):
            self._configure_checkbox(existing, row, index)
            return
        if existing is not None:
            return
        label = str(
            model.data(index, Qt.ItemDataRole.DisplayRole)
            or words.LIBRARY_ROW_NAME(number=self._row_number(row))
        )
        checkbox = RowSelectionCheckBox(label, self.viewport())
        checkbox.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        checkbox.setCursor(Qt.CursorShape.PointingHandCursor)
        checkbox.setMinimumHeight(_ROW_CHECKBOX_SIZE)
        checkbox.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        persistent_index = QPersistentModelIndex(index)
        checkbox.clicked.connect(
            lambda checked, selected_index=persistent_index: self._set_row_checked(
                selected_index,
                checked,
                extend_range=bool(
                    QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
                ),
            )
        )
        checkbox.activated.connect(
            lambda selected_index=persistent_index: self.file_activated.emit(selected_index)
        )
        self.setIndexWidget(index, checkbox)
        self._configure_checkbox(checkbox, row, index)

    def _configure_checkbox(
        self, checkbox: RowSelectionCheckBox, row: int, index: QModelIndex
    ) -> None:
        """Refresh row-relative labels and state without replacing the widget."""

        model = self.model()
        label = str(
            model.data(index, Qt.ItemDataRole.DisplayRole)
            or words.LIBRARY_ROW_NAME(number=self._row_number(row))
        )
        context_label = {
            "inventoryTable": words.LIBRARY_ROW_LIBRARY,
            "reviewQueueTable": words.LIBRARY_ROW_REVIEW,
            "scopeRootsTable": words.LIBRARY_ROW_SCOPE,
        }.get(self.objectName())
        context = (
            context_label() if context_label else self.accessibleName() or words.LIBRARY_ROW_TABLE()
        )
        detail = model.data(index, Qt.ItemDataRole.UserRole)
        selected = self.selectionModel().isRowSelected(row, QModelIndex())
        row_tone = model.data(index, PIPELINE_ROW_TONE_ROLE)
        # 0.9.10: a folder's end tells it from the others; its tip and name say the whole path.
        checkbox.setText(path_end(label) if self.objectName() == "scopeRootsTable" else label)
        checkbox.setObjectName(f"rowSelectionCheckBox{row}")
        checkbox.setProperty("alternateRow", row % 2 == 1)
        checkbox.setProperty("pipelineTone", row_tone if isinstance(row_tone, str) else None)
        checkbox.setProperty("rowSelected", selected)
        checkbox.setAccessibleName(
            words.LIBRARY_ROW_SELECT(context=context, number=self._row_number(row), label=label)
        )
        detail_description = (
            " " + words.LIBRARY_ROW_PATH(path=label)
            if self.objectName() == "scopeRootsTable"
            else " " + words.LIBRARY_ROW_FULL_PATH(path=detail)
            if isinstance(detail, str) and detail
            else ""
        )
        file_activation = self.objectName() in {
            "inventoryTable",
            "reviewQueueTable",
        }
        checkbox.setAccessibleDescription(
            words.LIBRARY_ROW_TOGGLE(context=context)
            + (" " + words.LIBRARY_ROW_OPEN() if file_activation else "")
            + detail_description
        )
        # This embedded control owns first-column pointer events, so it follows the same
        # exact-cell tooltip rule as viewportEvent.
        checkbox.setToolTip(label)
        if checkbox.isChecked() != selected:
            checkbox.blockSignals(True)
            checkbox.setChecked(selected)
            checkbox.blockSignals(False)
        style = checkbox.style()
        if style is not None:
            style.unpolish(checkbox)
            style.polish(checkbox)

    def _set_row_checked(
        self,
        index: QPersistentModelIndex,
        checked: bool,
        *,
        extend_range: bool = False,
    ) -> None:
        if not index.isValid():
            return
        model = self.model()
        if extend_range and self._selection_anchor.isValid():
            first_row, last_row = sorted((self._selection_anchor.row(), index.row()))
            last_column = max(0, model.columnCount() - 1)
            selection = QItemSelection(
                model.index(first_row, 0), model.index(last_row, last_column)
            )
            self.selectionModel().select(
                selection,
                QItemSelectionModel.SelectionFlag.Rows | QItemSelectionModel.SelectionFlag.Select,
            )
            return
        flag = (
            QItemSelectionModel.SelectionFlag.Select
            if checked
            else QItemSelectionModel.SelectionFlag.Deselect
        )
        self.selectionModel().select(index, QItemSelectionModel.SelectionFlag.Rows | flag)
        if checked:
            self._selection_anchor = index
        elif self._selection_anchor == index:
            self._selection_anchor = QPersistentModelIndex()

    def _sync_accessible_checkboxes(self, *_args: object) -> None:
        model = cast(QAbstractItemModel | None, self.model())
        if model is None:
            return
        selection_model = self.selectionModel()
        for row in range(model.rowCount()):
            checkbox = self.indexWidget(model.index(row, 0))
            if not isinstance(checkbox, QCheckBox):
                continue
            checked = selection_model.isRowSelected(row, QModelIndex())
            if checkbox.isChecked() != checked:
                checkbox.blockSignals(True)
                checkbox.setChecked(checked)
                checkbox.blockSignals(False)
            checkbox.setProperty("rowSelected", checked)
            checkbox.style().unpolish(checkbox)
            checkbox.style().polish(checkbox)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        index = self.indexAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and index.isValid():
            self.file_activated.emit(QPersistentModelIndex(index))
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class ScopeSelectionCheckBoxTableView(SelectionCheckBoxTableView):
    """Folder/file scope editor retaining explicit inclusion checkboxes."""

    def __init__(self, parent: QWidget | None = None) -> None:
        QTableView.__init__(self, parent)
        self._selection_anchor = QPersistentModelIndex()
        self._checkbox_layout_refresh = QTimer(self)
        self._checkbox_layout_refresh.setSingleShot(True)
        self._checkbox_layout_refresh.timeout.connect(self.refresh_accessible_checkboxes)
        self.setProperty("checkboxSelectionOnly", True)
        self.setItemDelegate(_SemanticRowBackgroundDelegate(self))
        self.setItemDelegateForColumn(0, _SelectionCellBackgroundDelegate(self))
        QTableView.setSelectionMode(self, QAbstractItemView.SelectionMode.NoSelection)

    def setSelectionMode(self, _mode: QAbstractItemView.SelectionMode) -> None:
        QTableView.setSelectionMode(self, QAbstractItemView.SelectionMode.NoSelection)

    def setModel(self, model: QAbstractItemModel | None) -> None:
        QTableView.setModel(self, model)
        if model is None:
            return
        model.modelReset.connect(self.refresh_accessible_checkboxes)
        model.rowsInserted.connect(self._install_inserted_rows)
        model.rowsRemoved.connect(self.refresh_accessible_checkboxes)
        model.layoutChanged.connect(self._schedule_checkbox_layout_refresh)
        model.dataChanged.connect(self._refresh_changed_checkboxes)
        self.selectionModel().selectionChanged.connect(self._sync_accessible_checkboxes)
        self.refresh_accessible_checkboxes()

    def refresh_accessible_checkboxes(self, *_args: object) -> None:
        model = cast(QAbstractItemModel | None, self.model())
        if model is None:
            return
        active: set[RowSelectionCheckBox] = set()
        for row in range(model.rowCount()):
            self._install_checkbox(row)
            checkbox = self.indexWidget(model.index(row, 0))
            if isinstance(checkbox, RowSelectionCheckBox):
                active.add(checkbox)
        for checkbox in self.viewport().findChildren(RowSelectionCheckBox):
            if checkbox not in active:
                checkbox.hide()
                checkbox.deleteLater()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        index = self.indexAt(event.position().toPoint())
        if index.isValid():
            self.selectionModel().setCurrentIndex(index, QItemSelectionModel.SelectionFlag.NoUpdate)
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            event.accept()
            return
        QTableView.mousePressEvent(self, event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.indexAt(event.position().toPoint()).isValid():
            event.accept()
            return
        QTableView.mouseReleaseEvent(self, event)


class SelectAllCheckBox(QCheckBox):
    """Tri-state display whose user action always means select all or none."""

    coalesce_input_paints = False
    _INPUT_EVENTS = frozenset(
        (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.MouseMove,
            QEvent.Type.KeyPress,
            QEvent.Type.KeyRelease,
        )
    )

    def event(self, event: QEvent) -> bool:
        if (
            not self.coalesce_input_paints
            or event.type() not in self._INPUT_EVENTS
            or not self.updatesEnabled()
        ):
            return super().event(event)
        # The native button repaints synchronously during press and release, flushing the
        # queue's pending focus and selection paints too. Let Qt paint the final state once.
        self.setUpdatesEnabled(False)
        try:
            return super().event(event)
        finally:
            if shiboken6.isValid(self):
                self.setUpdatesEnabled(True)

    def nextCheckState(self) -> None:
        self.setCheckState(
            Qt.CheckState.Unchecked
            if self.checkState() is Qt.CheckState.Checked
            else Qt.CheckState.Checked
        )


class CheckableHeaderView(QHeaderView):
    """Sortable header with one select/unselect-all checkbox for the loaded rows."""

    toggled_all = Signal(bool)

    def __init__(
        self,
        parent: QTableView,
        *,
        auto_toggle_parent: bool = True,
        coalesce_input_paints: bool = False,
    ) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._check_state = Qt.CheckState.Unchecked
        self._checked = False
        # 0.8.10: the logical section that holds the checkbox (the Library shows its
        # Title column first and hides the File column).
        self.checkbox_section = 0
        self.setSectionsClickable(True)
        self.checkbox = SelectAllCheckBox(self.viewport())
        self.checkbox.coalesce_input_paints = coalesce_input_paints
        self.checkbox.setObjectName("selectAllRowsCheckBox")
        self.checkbox.setAccessibleName(words.LIBRARY_ALL_LOADED())
        self.checkbox.setAccessibleDescription(words.LIBRARY_ALL_LOADED_TIP())
        self.checkbox.setTristate(True)
        self.checkbox.stateChanged.connect(self._native_checkbox_changed)
        target_extent = self._checkbox_target_extent()
        self.setMinimumHeight(max(self.minimumHeight(), target_extent))
        self.setMinimumSectionSize(max(self.minimumSectionSize(), self._checkbox_gutter() + 24))
        self.sectionResized.connect(lambda *_args: self._position_checkbox())
        self.geometriesChanged.connect(self._position_checkbox)
        if auto_toggle_parent:
            self.toggled_all.connect(self._toggle_parent_rows)
        if parent.model() is not None:
            parent.selectionModel().selectionChanged.connect(self._sync_from_parent_selection)
            parent.model().modelReset.connect(self._sync_from_parent_selection)
            parent.model().rowsInserted.connect(self._sync_from_parent_selection)
            parent.model().rowsRemoved.connect(self._sync_from_parent_selection)
        self._position_checkbox()

    def setSelectionModel(self, selection_model: QItemSelectionModel) -> None:
        """Keep a selection model of the header's own, always empty (0.8.62).

        The header never shows the table's selection (its sections are not highlighted), yet Qt
        asked, for each section it painted and for the sections beside it, whether that whole
        column was selected. With every row selected that walked every row, a Python ``flags``
        call per row and column in Review: 2.2 s after Ctrl+A over 57,130 rows. The table keeps
        its own selection model; the select-all box follows it (``_sync_from_parent_selection``).

        The header keeps the selection model Qt makes for it when it gets the table's model
        (``QAbstractItemView.setModel``, a child of the header) and ignores the table's. One made
        here in Python (``QItemSelectionModel(model, self)``, the first version) kept every closed
        window alive: PySide's references from it to the model are invisible to the garbage
        collector, so a window, its models and all they referenced were never freed (about 8 GB
        per serial Qt shard in the 0.8.62 matrix). Only a flag is kept, never the object."""

        own = selection_model.parent() is self
        if not own and getattr(self, "_has_own_selection", False):
            return  # the table's selection: the header keeps its own for the same model
        self._has_own_selection = own
        QHeaderView.setSelectionModel(self, selection_model)

    @Slot(bool)
    def _toggle_parent_rows(self, checked: bool) -> None:
        table = self.parent()
        if not isinstance(table, QTableView):
            return
        if checked:
            table.selectAll()
        else:
            table.clearSelection()

    @Slot()
    def _sync_from_parent_selection(self, *_args: object) -> None:
        table = self.parent()
        if not isinstance(table, QTableView) or table.model() is None:
            return
        total = table.model().rowCount()
        # 0.8.34: counted from the selection's ranges (no index object per selected row).
        selected = selected_row_count(table.selectionModel())
        self.set_check_state(
            Qt.CheckState.Unchecked
            if selected == 0 or total == 0
            else Qt.CheckState.Checked
            if selected == total
            else Qt.CheckState.PartiallyChecked
        )

    @Slot(int)
    def _native_checkbox_changed(self, state: int) -> None:
        checked = Qt.CheckState(state) is Qt.CheckState.Checked
        self._check_state = Qt.CheckState(state)
        self._checked = checked
        self.toggled_all.emit(checked)

    def set_checked(self, checked: bool) -> None:
        self.set_check_state(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)

    def set_check_state(self, state: Qt.CheckState) -> None:
        """Paint none, some, or all selected rows without parallel selection state."""

        if state is not self._check_state:
            self._check_state = state
            self._checked = state is Qt.CheckState.Checked
            self.checkbox.blockSignals(True)
            self.checkbox.setCheckState(state)
            self.checkbox.blockSignals(False)
            self.updateSection(self.checkbox_section)

    def set_checkbox_section(self, section: int) -> None:
        """Put the select-all checkbox in another logical section (0.8.10)."""

        self.checkbox_section = section
        self._position_checkbox()
        self.viewport().update()

    def _checkbox_rect(self) -> QRect:
        extent = self._checkbox_target_extent()
        section = self.checkbox_section
        section_rect = QRect(
            self.sectionPosition(section) - self.offset(),
            0,
            self.sectionSize(section),
            self.height(),
        )
        top = section_rect.top() + max(0, (section_rect.height() - extent) // 2)
        return QRect(
            section_rect.left() + _ROW_CHECKBOX_LEFT_PAD,
            top,
            extent,
            min(extent, section_rect.height()),
        )

    def _checkbox_target_extent(self) -> int:
        option = QStyleOptionButton()
        option.initFrom(self.checkbox)
        indicator = self.checkbox.style().subElementRect(
            QStyle.SubElement.SE_CheckBoxIndicator, option, self.checkbox
        )
        focus_margin = max(
            0,
            self.checkbox.style().pixelMetric(
                QStyle.PixelMetric.PM_FocusFrameHMargin, option, self.checkbox
            ),
        )
        return max(24, indicator.width() + focus_margin * 2, indicator.height())

    def _checkbox_gutter(self) -> int:
        return _ROW_CHECKBOX_LEFT_PAD * 2 + self._checkbox_target_extent()

    def checkbox_gutter(self) -> int:
        """The room the select-all checkbox takes in its section (``ui/table_fit.py``)."""

        return self._checkbox_gutter()

    def paintSection(self, painter: QPainter, rect: QRect, logical_index: int) -> None:
        if logical_index != self.checkbox_section:
            super().paintSection(painter, rect, logical_index)
            _paint_inactive_sort_indicator(self, painter, rect, logical_index)
            return
        indented = QRect(rect)
        indented.setLeft(indented.left() + self._checkbox_gutter())
        super().paintSection(painter, indented, logical_index)
        _paint_inactive_sort_indicator(self, painter, rect, logical_index)
        self._position_checkbox()

    def _position_checkbox(self) -> None:
        checkbox_rect = self._checkbox_rect()
        visible_rect = checkbox_rect.intersected(self.viewport().rect())
        self.checkbox.setVisible(visible_rect == checkbox_rect and not checkbox_rect.isEmpty())
        if self.checkbox.isVisible():
            self.checkbox.setGeometry(checkbox_rect)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._position_checkbox()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        self._position_checkbox()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        point = event.position().toPoint()
        if self.logicalIndexAt(point) == self.checkbox_section and self._checkbox_rect().contains(
            point
        ):
            if event.button() == Qt.MouseButton.LeftButton:
                self.checkbox.click()
            event.accept()
            return
        super().mousePressEvent(event)


class ScopeCheckableHeaderView(CheckableHeaderView):
    """Visible select-all checkbox for the non-track Scan Scope editor."""

    def __init__(self, parent: QTableView) -> None:
        super().__init__(parent)
        target_extent = self._checkbox_target_extent()
        self.setMinimumHeight(max(self.minimumHeight(), target_extent))
        self.setMinimumSectionSize(max(self.minimumSectionSize(), self._checkbox_gutter() + 24))
        self.sectionResized.connect(lambda *_args: self._position_checkbox())
        self.geometriesChanged.connect(self._position_checkbox)
        self._position_checkbox()

    def paintSection(self, painter: QPainter, rect: QRect, logical_index: int) -> None:
        if logical_index != 0:
            QHeaderView.paintSection(self, painter, rect, logical_index)
            _paint_inactive_sort_indicator(self, painter, rect, logical_index)
            return
        indented = QRect(rect)
        indented.setLeft(indented.left() + self._checkbox_gutter())
        QHeaderView.paintSection(self, painter, indented, logical_index)
        _paint_inactive_sort_indicator(self, painter, rect, logical_index)
        self._position_checkbox()

    def _position_checkbox(self) -> None:
        checkbox_rect = self._checkbox_rect()
        visible_rect = checkbox_rect.intersected(self.viewport().rect())
        self.checkbox.setVisible(visible_rect == checkbox_rect and not checkbox_rect.isEmpty())
        if self.checkbox.isVisible():
            self.checkbox.setGeometry(checkbox_rect)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        point = event.position().toPoint()
        if self.logicalIndexAt(point) == 0 and self._checkbox_rect().contains(point):
            if event.button() == Qt.MouseButton.LeftButton:
                self.checkbox.click()
            event.accept()
            return
        QHeaderView.mousePressEvent(self, event)


class PersistentTableBehavior(QObject):
    """Own shared sortable, resizable, restart-safe table behavior.

    This lightweight object is parented to the table's header so its signal
    connections live exactly as long as the table.

    ``stretch_last`` (0.8.14): the last visible column takes the width the others leave, so the
    table fills its pane at every width (Library's track list, Review's queue). The width that
    column gets from stretching is not the user's: it is neither remembered nor saved, so its
    saved width stays the one it had before stretching (used when another column follows it).

    ``fit`` (0.8.15, ``ui/table_fit.py``): the columns fit the table's width instead (elastic
    columns share it, compact ones keep their content width); a column the user resized keeps
    the user's width, which is remembered with the layout (``user_columns``); the widths the fit
    gives are never saved as the user's. ``stretch_last`` is ignored then.
    """

    def __init__(
        self,
        table: QTableView,
        session_factory: SessionFactory,
        *,
        table_id: str,
        default_widths: Sequence[int],
        default_sort_column: int = 0,
        default_descending: bool = False,
        previous_column_count: int | None = None,
        server_sort: ServerSortCallback | None = None,
        responsive_drop_columns: Sequence[tuple[int, int]] = (),
        flex_column: int | None = None,
        stretch_last: bool = False,
        fit: TableFit | None = None,
        content_fit_columns: Sequence[int] = (),
        remember_order: bool = False,
        column_ids: Sequence[str] | None = None,
        default_page_size: int | None = None,
        sortable: bool = True,
        sorts_loaded_rows: bool = False,
    ) -> None:
        header = table.horizontalHeader()
        super().__init__(header)
        model = table.model()
        if model is None:
            raise ValueError("Persistent table behavior requires an installed model.")
        if len(default_widths) != model.columnCount():
            raise ValueError("Default table widths must match the current column count.")
        self._table = table
        self._session_factory = session_factory
        self._table_id = table_id
        existing_fitter = fitter_for(table) if remember_order else None
        if existing_fitter is not None:
            fit = existing_fitter.fit
        self._column_ids = (
            (tuple(column_ids) if column_ids is not None else table_column_ids(model))
            if remember_order
            else ()
        )
        if remember_order and len(self._column_ids) != model.columnCount():
            raise ValueError("List column IDs must match the current column count.")
        self._page_size = default_page_size
        self._server_sort = server_sort
        self._responsive_drop_columns = tuple(responsive_drop_columns)
        self._flex_column = flex_column
        self._saving_suspended = True
        self._responsive_resize = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(180)
        self._save_timer.timeout.connect(self._save)

        header.setSectionsClickable(sortable)
        header.setSortIndicatorShown(sortable)
        if (
            default_page_size is not None
            and sortable
            and server_sort is None
            and not sorts_loaded_rows
        ):
            header.setToolTip(words.LIBRARY_SORT_PAGE())
            header.setAccessibleDescription(words.LIBRARY_SORT_PAGE_NAME())
        explain_cut_titles(header)
        header.setMinimumSectionSize(_MIN_COLUMN_WIDTH)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(stretch_last and fit is None)

        defaults = tuple(max(_MIN_COLUMN_WIDTH, int(width)) for width in default_widths)
        list_state = None
        layouts = layout_store(session_factory)
        if self._column_ids:
            default_order = tuple(
                self._column_ids[header.logicalIndex(visual)] for visual in range(header.count())
            )
            list_state = layouts.list_layout(session_factory, table_id, default_order)
        saved = (
            None
            if list_state
            else layouts.table_layout(session_factory, table_id, column_count=model.columnCount())
        )
        if list_state is None and saved is None and previous_column_count is not None:
            previous = layouts.table_layout(
                session_factory, table_id, column_count=previous_column_count
            )
            if previous is not None:
                saved = TableLayoutState(
                    widths=previous.widths + defaults[previous_column_count:],
                    sort_column=previous.sort_column,
                    descending=previous.descending,
                    user_columns=previous.user_columns,
                )
        self.restored_sort = saved is not None or (
            list_state is not None and list_state.sort_column is not None
        )
        widths = saved.widths if saved else defaults
        sort_column = saved.sort_column if saved else default_sort_column
        descending = saved.descending if saved else default_descending
        self._user_columns: set[int] = set()
        if saved is not None:
            if fit is not None:
                self._user_columns = _user_columns(saved, defaults, fit)
            elif self._column_ids:
                self._user_columns = {
                    column for column, width in enumerate(widths) if width != defaults[column]
                }
        if list_state is not None:
            widths = tuple(
                list_state.widths.get(key, default)
                for key, default in zip(self._column_ids, defaults, strict=True)
            )
            self._user_columns = {
                column for column, key in enumerate(self._column_ids) if key in list_state.widths
            }
            if list_state.sort_column is not None:
                sort_column = self._column_ids.index(list_state.sort_column)
                descending = list_state.descending
            if default_page_size is not None and list_state.page_size is not None:
                self._page_size = list_state.page_size
            for visual, key in enumerate(list_state.columns):
                header.moveSection(header.visualIndex(self._column_ids.index(key)), visual)
        self._preferred_widths = list(widths)
        self._defaults = defaults
        self._fitter: TableFitter | None = None
        self._owns_fitter = fit is not None and existing_fitter is None
        with existing_fitter.setting_widths() if existing_fitter is not None else nullcontext():
            for column, width in enumerate(widths):
                table.setColumnWidth(column, width)
        order = Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder
        header.setSortIndicator(sort_column, order)

        header.sectionResized.connect(self._schedule_save)
        header.sortIndicatorChanged.connect(self._sort_indicator_changed)
        if self._column_ids:
            header.setSectionsMovable(True)
            header.setFirstSectionMovable(True)
            header.sectionMoved.connect(self._schedule_layout_save)
            table.installEventFilter(self)
        if sortable and server_sort is None:
            table.setSortingEnabled(True)
            table.sortByColumn(sort_column, order)
        elif server_sort is not None:
            table.setSortingEnabled(False)
            header.setSortIndicatorShown(True)
            header.sectionClicked.connect(self._server_header_clicked)
            server_sort(sort_column, descending)
        self._saving_suspended = False
        if fit is not None:
            self._fitter = existing_fitter or TableFitter(
                table,
                fit,
                default_widths=defaults,
                user_widths={column: widths[column] for column in self._user_columns},
            )
            if existing_fitter is not None:
                for column in self._user_columns:
                    existing_fitter.set_user_width(column, widths[column])
            self._fitter.user_widths_cleared.connect(self._user_widths_cleared)
        self._content_fit_timer: QTimer | None = None
        if content_fit_columns:
            self._content_fit_timer = QTimer(self)
            self._content_fit_timer.setSingleShot(True)
            self._content_fit_timer.timeout.connect(
                lambda: self.fit_to_contents(columns=content_fit_columns)
            )
            for changed in (
                model.rowsInserted,
                model.rowsRemoved,
                model.dataChanged,
                model.modelReset,
            ):
                changed.connect(self._schedule_content_fit)
            self._schedule_content_fit()
        if self._responsive_drop_columns:
            table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            table.installEventFilter(self)
            table.viewport().installEventFilter(self)
            QTimer.singleShot(0, self._apply_responsive_layout)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize and self._responsive_drop_columns:
            QTimer.singleShot(0, self._apply_responsive_layout)
        if event.type() == QEvent.Type.Hide and watched is self._table:
            self.flush()
        return super().eventFilter(watched, event)

    @property
    def fitter(self) -> TableFitter | None:
        """The table's fitter (``fit=``), else None."""

        return self._fitter

    @property
    def page_size(self) -> int | None:
        return self._page_size

    def set_page_size(self, size: int) -> None:
        """Remember the given list's page size after the controller accepts it."""
        if self._page_size is None or size not in LIST_PAGE_SIZES:
            raise ValueError("List page size must be one of the rows-per-page choices.")
        if size != self._page_size:
            self._page_size = size
            self._schedule_layout_save()

    def remember_current_sort(self) -> None:
        """Queue a sort applied with the header's signals blocked."""
        self._schedule_layout_save()

    def flush(self) -> None:
        """Save any unsaved preferences before the list is hidden or replaced."""
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save()

    def release(self) -> None:
        "Flush and retire this binding before replacing the column schema."
        self.flush()
        self._saving_suspended = True
        if self._content_fit_timer is not None:
            self._content_fit_timer.stop()
        if self._owns_fitter and self._fitter is not None:
            self._fitter.release()
        self._fitter = None
        self._table.removeEventFilter(self)
        self.setParent(None)
        self.deleteLater()

    @Slot()
    def _schedule_content_fit(self) -> None:
        if not self._saving_suspended and self._content_fit_timer is not None:
            self._content_fit_timer.start()

    def fit_to_contents(
        self, *, columns: Sequence[int] | None = None, minimums: Mapping[int, int] | None = None
    ) -> None:
        """Size the untouched visible sections without remembering those automatic widths."""
        header = self._table.horizontalHeader()
        selected = range(header.count()) if columns is None else columns
        limits = minimums or {}
        self._responsive_resize = True
        try:
            with self._fitter.setting_widths() if self._fitter is not None else nullcontext():
                for section in selected:
                    if section in self._user_columns or header.isSectionHidden(section):
                        continue
                    self._table.resizeColumnToContents(section)
                    if self._table.columnWidth(section) < limits.get(section, 0):
                        self._table.setColumnWidth(section, limits[section])
        finally:
            self._responsive_resize = False
        if self._fitter is not None:
            self._fitter.apply()

    @Slot(int, int, int)
    def _schedule_layout_save(self, *_args: int) -> None:
        if not self._saving_suspended:
            self._save_timer.start()

    @Slot(int, int, int)
    def _schedule_save(self, _column: int, _old_size: int, _new_size: int) -> None:
        if self._responsive_resize or self._is_stretched(_column):
            return
        fitter = self._fitter
        if fitter is not None or self._column_ids:
            if (fitter is not None and fitter.applying) or _old_size <= 0 or _new_size <= 0:
                return  # the fit's width, or a column shown or hidden: not the user's
            if not self._saving_suspended:
                self._user_columns.add(_column)
        if 0 <= _column < len(self._preferred_widths):
            self._preferred_widths[_column] = max(_MIN_COLUMN_WIDTH, min(_new_size, 2000))
        self._schedule_layout_save()

    @Slot()
    def _user_widths_cleared(self) -> None:
        """Fit columns to the window: the user's widths go back to the defaults."""

        for column in self._user_columns:
            if 0 <= column < len(self._preferred_widths) and column < len(self._defaults):
                self._preferred_widths[column] = self._defaults[column]
        self._user_columns.clear()
        self._save_timer.start()

    def _is_stretched(self, column: int) -> bool:
        """The column is the stretched last visible one (its width follows the table's)."""

        header = self._table.horizontalHeader()
        if not header.stretchLastSection():
            return False
        for visual in range(header.count() - 1, -1, -1):
            logical = header.logicalIndex(visual)
            if not header.isSectionHidden(logical):
                return logical == column
        return False

    @Slot(int)
    def _server_header_clicked(self, column: int) -> None:
        header = self._table.horizontalHeader()
        descending = (
            header.sortIndicatorSection() == column
            and header.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
        )
        header.setSortIndicator(
            column,
            Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder,
        )

    @Slot(int, Qt.SortOrder)
    def _sort_indicator_changed(self, column: int, order: Qt.SortOrder) -> None:
        if self._saving_suspended:
            return
        if self._server_sort is not None:
            self._server_sort(column, order == Qt.SortOrder.DescendingOrder)
        self._save_timer.start()

    @Slot()
    def _save(self) -> None:
        model = self._table.model()
        if model is None or model.columnCount() < 1:
            return
        header = self._table.horizontalHeader()
        if self._column_ids:
            if header.count() != len(self._column_ids) or header.count() > 400:
                return
            sort_column = header.sortIndicatorSection()
            state_for_list = ListLayoutState(
                columns=tuple(
                    self._column_ids[header.logicalIndex(index)] for index in range(header.count())
                ),
                widths={
                    self._column_ids[column]: self._preferred_widths[column]
                    for column in self._user_columns
                    if 0 <= column < len(self._column_ids)
                },
                sort_column=self._column_ids[sort_column]
                if 0 <= sort_column < header.count()
                else None,
                descending=header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder,
                page_size=self._page_size,
            )
            save_list_preferences(self._session_factory, self._table_id, state_for_list)
            return
        state = TableLayoutState(
            widths=tuple(self._preferred_widths),
            sort_column=max(0, header.sortIndicatorSection()),
            descending=header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder,
            user_columns=None if self._fitter is None else tuple(sorted(self._user_columns)),
        )
        layout_store(self._session_factory).stage_table(self._table_id, state)
        _queue_layout_save(self._session_factory)

    @Slot()
    def _apply_responsive_layout(self) -> None:
        available = self._table.viewport().width()
        if available <= 0:
            return
        for column, threshold in self._responsive_drop_columns:
            self._table.setColumnHidden(column, available < threshold)
        visible = [
            column
            for column in range(len(self._preferred_widths))
            if not self._table.isColumnHidden(column)
        ]
        if not visible:
            return
        preferred = {column: self._preferred_widths[column] for column in visible}
        preferred_total = sum(preferred.values())
        fitted = dict(preferred)
        if preferred_total > available:
            minimum_total = _MIN_COLUMN_WIDTH * len(visible)
            usable = max(0, available - minimum_total)
            capacity = sum(max(0, width - _MIN_COLUMN_WIDTH) for width in preferred.values())
            for column in visible:
                extra = max(0, preferred[column] - _MIN_COLUMN_WIDTH)
                fitted[column] = _MIN_COLUMN_WIDTH + (
                    round(usable * extra / capacity) if capacity else 0
                )
        elif self._flex_column in visible:
            fitted[self._flex_column] += available - preferred_total
        difference = available - sum(fitted.values())
        fitted[visible[-1]] = max(_MIN_COLUMN_WIDTH, fitted[visible[-1]] + difference)
        self._responsive_resize = True
        try:
            for column, width in fitted.items():
                self._table.setColumnWidth(column, width)
        finally:
            self._responsive_resize = False


LAYOUT_SAVE_NOTICE = words.ACTIVITY_FEED_LAYOUT_ERROR.text


class _LayoutSaveFeedback(QObject):
    changed = Signal(object, bool)


@cache
def layout_save_feedback() -> _LayoutSaveFeedback:
    return _LayoutSaveFeedback()


_LAYOUT_SAVER: ThreadPoolExecutor | None = None


def _layout_saver() -> ThreadPoolExecutor:
    """One thread that saves the tables' layouts, in the order they were changed (0.8.36)."""

    global _LAYOUT_SAVER
    if _LAYOUT_SAVER is None:
        layout_save_feedback()  # Construct the Qt signal on the window's thread.
        _LAYOUT_SAVER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="table-layouts")
    return _LAYOUT_SAVER


def retry_list_preferences(factory: SessionFactory) -> Future[None]:
    """Queue a retry without waiting for a disk operation on the window's thread."""
    return _layout_saver().submit(_flush_layouts, factory)


def _flush_layouts(factory: SessionFactory) -> None:
    store = layout_store(factory)
    had_failure = store.save_failed
    # The store logs the first failure and keeps every staged record.
    with suppress(OSError):
        store.flush(factory)
    failed = store.save_failed
    if had_failure != failed:
        layout_save_feedback().changed.emit(factory, failed)


def _queue_layout_save(factory: SessionFactory, *, defer: bool = False) -> None:
    if defer or gui_tracked():
        retry_list_preferences(factory)
    else:
        _flush_layouts(factory)


def remember_table_layout(
    table: QTableView,
    factory: SessionFactory | None,
    list_id: str,
    *,
    column_ids: Sequence[str] | None = None,
    default_page_size: int | None = None,
) -> PersistentTableBehavior | None:
    # Bind a fixed-schema table after its display defaults and any fitter are installed.
    header = table.horizontalHeader()
    explain_cut_titles(header)
    if factory is None:
        return None
    widths = tuple(
        header.sectionSize(index) or header.defaultSectionSize() for index in range(header.count())
    )
    stretch = {
        index: 8.0
        for index in range(header.count())
        if header.sectionResizeMode(index) == QHeaderView.ResizeMode.Stretch
    }
    content = tuple(
        index
        for index in range(header.count())
        if header.sectionResizeMode(index) == QHeaderView.ResizeMode.ResizeToContents
    )
    return PersistentTableBehavior(
        table,
        factory,
        table_id=list_id,
        fit=TableFit(elastic=stretch, weights=dict.fromkeys(stretch, 1.0)) if stretch else None,
        content_fit_columns=content,
        column_ids=column_ids,
        default_widths=widths,
        default_sort_column=header.sortIndicatorSection(),
        default_descending=header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder,
        stretch_last=header.stretchLastSection(),
        remember_order=True,
        default_page_size=default_page_size,
        sortable=table.isSortingEnabled(),
    )


def fit_table_contents(table: QTableView, *, minimums: Mapping[int, int] | None = None) -> None:
    """Repeat a table's original content sizing while keeping manually set widths."""
    behavior = table.horizontalHeader().findChild(PersistentTableBehavior)
    if behavior is not None:
        behavior.fit_to_contents(minimums=minimums)
        return
    table.resizeColumnsToContents()
    for column, minimum in (minimums or {}).items():
        table.setColumnWidth(column, max(table.columnWidth(column), minimum))


def table_column_ids(model: QAbstractItemModel) -> tuple[str, ...]:
    """Use the schema's stable labels for a table with fixed headers."""
    labels = tuple(
        str(model.headerData(index, Qt.Orientation.Horizontal) or "")
        for index in range(model.columnCount())
    )
    counts = Counter(labels)
    keys = tuple(
        label if label and counts[label] == 1 else f"{label}#{index}"
        for index, label in enumerate(labels)
    )
    keys = tuple(
        key
        if len(key) <= 160
        else f"column-{hashlib.sha256(key.encode('utf-8', 'surrogatepass')).hexdigest()}"
        for key in keys
    )
    reserved = set(keys)
    used: set[str] = set()
    unique = []
    for index, key in enumerate(keys):
        if key in used:
            suffix = index
            while f"column-{suffix}" in reserved or f"column-{suffix}" in used:
                suffix += 1
            key = f"column-{suffix}"
        used.add(key)
        unique.append(key)
    return tuple(unique)


def save_list_preferences(factory: SessionFactory, list_id: str, state: ListLayoutState) -> None:
    layout_store(factory).stage_list(list_id, state)
    _queue_layout_save(factory)


def save_duplicates_preferences(factory: SessionFactory, state: DuplicatesViewState) -> None:
    layout_store(factory).stage_duplicates_view(state)
    _queue_layout_save(factory)


def _user_columns(state: TableLayoutState, defaults: Sequence[int], fit: TableFit) -> set[int]:
    """The columns a fitted table keeps at the remembered width.

    A layout saved since 0.8.15 names them. One saved before does not: an elastic or compact
    column whose remembered width differs from its default was resized by the user then (every
    other column keeps its remembered width anyway).
    """

    if state.user_columns is not None:
        return set(state.user_columns)
    fitted = set(fit.elastic) | set(fit.compact)
    return {
        column
        for column in fitted
        if column < len(state.widths)
        and column < len(defaults)
        and abs(state.widths[column] - defaults[column]) > 4
        and state.widths[column] > _MIN_COLUMN_WIDTH
    }
